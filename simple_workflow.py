"""Small, manual filing workflow using the existing verified move/undo journal."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import secrets

from flask import g, jsonify, request

import storage


def segment(value):
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError("폴더 이름을 입력하고 앞뒤 공백을 제거하세요.")
    storage.pdf_filename(value)  # Windows reserved names, separators and length.
    if value in (".", "..") or value.endswith((".", " ")):
        raise ValueError("폴더 이름 끝에는 마침표나 공백을 사용할 수 없습니다.")
    return value


def register(app):
    root = app.config["WORKSPACE"]
    with storage.LOCK, storage.connection(root) as db, db:
        # Keep historical location registrations for undo, but pin future work locally.
        db.execute("DELETE FROM settings WHERE key IN ('scan_source','output_base')")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS filing_runs(
                id TEXT PRIMARY KEY, client TEXT NOT NULL, folder TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS filing_rows(
                run_id TEXT NOT NULL REFERENCES filing_runs(id), position INTEGER NOT NULL,
                major TEXT NOT NULL, middle TEXT NOT NULL, minor TEXT NOT NULL,
                group_id TEXT NOT NULL REFERENCES management_groups(id),
                PRIMARY KEY(run_id,position));
        """)

    @app.get("/api/simple/state")
    def simple_state():
        with storage.connection(g.root) as db:
            runs = [dict(r) for r in db.execute("SELECT * FROM filing_runs ORDER BY created_at DESC,id DESC")]
            for run in runs:
                run["rows"] = [dict(r) for r in db.execute(
                    "SELECT * FROM filing_rows WHERE run_id=? ORDER BY position", (run["id"],))]
            documents = []
            for row in db.execute("SELECT * FROM documents WHERE status!='approved' ORDER BY current_path,id"):
                path = Path(row["current_path"])
                if not path.is_absolute() and path.parts and path.parts[0] == "input":
                    doc = dict(row)
                    doc.pop("text", None)
                    doc["exists"] = storage.inside(g.root, path).is_file()
                    documents.append(doc)
            history = [dict(r) for r in db.execute("""
                SELECT h.*,d.title FROM history h JOIN documents d ON d.id=h.document_id
                ORDER BY h.id DESC LIMIT 100""")]
            return jsonify(workspace=str(g.root), runs=runs, documents=documents, history=history)

    @app.post("/api/simple/runs")
    def create_run():
        data = request.get_json() or {}
        client = segment(data.get("client", ""))
        rows = data.get("rows")
        if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
            raise ValueError("분류표를 1~500행 입력하세요.")
        cleaned, seen = [], set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("대분류·중분류·소분류를 확인하세요.")
            values = [row.get(key, "") for key in ("major", "middle", "minor")]
            if not values[0] or (values[2] and not values[1]):
                raise ValueError("대분류는 필수이며 소분류 앞에는 중분류가 필요합니다.")
            parts = tuple(segment(value) if value else "" for value in values)
            if parts in seen:
                raise ValueError("같은 분류 경로가 두 번 입력됐습니다.")
            seen.add(parts)
            cleaned.append(parts)
        timestamp = datetime.now(timezone(timedelta(hours=9)))
        run_id = secrets.token_hex(12)
        folder = (Path("output") / (client + "_" + timestamp.strftime("%Y%m%d_%H%M%S"))).as_posix()
        # Plan and validate everything before any directory or metadata mutation.
        with storage.LOCK, storage.connection(g.root) as db:
            base = storage.output_path(g.root, folder, db)
            if base.exists():
                folder += "_" + run_id[:6]
                base = storage.output_path(g.root, folder, db)
            paths = [storage.output_path(g.root, str(Path(folder).joinpath(*(v for v in row if v))), db)
                     for row in cleaned]
            created = False
            try:
                base.mkdir()
                created = True
                with db:
                    db.execute("INSERT INTO filing_runs VALUES(?,?,?,?)",
                               (run_id, client, folder, timestamp.isoformat()))
                    for i, (values, path) in enumerate(zip(cleaned, paths)):
                        path.mkdir(parents=True, exist_ok=True)
                        group_id = "manual:" + run_id + ":" + str(i)
                        relative = path.relative_to(g.root).as_posix()
                        db.execute("INSERT INTO management_groups(id,name,folder) VALUES(?,?,?)",
                                   (group_id, " / ".join(v for v in values if v), relative))
                        db.execute("INSERT INTO filing_rows VALUES(?,?,?,?,?,?)", (run_id, i, *values, group_id))
            except Exception:
                # Remove only this new empty tree, never pre-existing documents.
                if created:
                    for path in sorted(base.rglob("*"), key=lambda p: len(p.parts), reverse=True):
                        if path.is_dir():
                            path.rmdir()
                    base.rmdir()
                raise
        return jsonify(id=run_id, folder=folder)

    @app.get("/api/simple/templates")
    def templates():
        """Read an existing output subtree as a three-column classification table."""
        with storage.connection(g.root) as db:
            base = storage.output_path(g.root, "output", db, allow_base=True)
            choices = sorted(p.name for p in base.iterdir() if p.is_dir() and p.resolve() == p)
            name = request.args.get("folder", "")
            if not name:
                return jsonify(folders=choices)
            segment(name)
            source = storage.output_path(g.root, "output/" + name, db)
            if not source.is_dir():
                raise ValueError("분류표를 가져올 폴더가 없습니다.")
            rows = []

            def walk(path, parts):
                children = sorted(p for p in path.iterdir() if p.is_dir() and p.resolve() == p)
                if len(parts) == 3 and children:
                    raise ValueError("3단계보다 깊은 폴더입니다. 분류표를 직접 입력하세요.")
                if not children and parts:
                    values = parts + [""] * (3 - len(parts))
                    rows.append(dict(zip(("major", "middle", "minor"), values)))
                    if len(rows) > 500:
                        raise ValueError("분류표는 500행까지 가져올 수 있습니다.")
                for child in children:
                    walk(child, parts + [child.name])

            walk(source, [])
            return jsonify(rows=rows, folders=choices)

    @app.post("/api/simple/documents/<int:document_id>/file")
    def file_document(document_id):
        data = request.get_json() or {}
        with storage.LOCK, storage.connection(g.root) as db:
            row = db.execute("SELECT group_id FROM filing_rows WHERE run_id=? AND position=?",
                             (data.get("run_id"), data.get("position"))).fetchone()
            doc = db.execute("SELECT current_path,status FROM documents WHERE id=?", (document_id,)).fetchone()
            if row is None:
                raise ValueError("거래처 작업과 분류 행을 선택하세요.")
            if doc is None or doc["status"] != "pending" or not Path(doc["current_path"]).is_relative_to("input"):
                raise ValueError("input 폴더의 대기 문서만 정리할 수 있습니다.")
            revision = data.get("revision")
            if not isinstance(revision, int):
                raise ValueError("문서를 다시 선택하세요.")
            return jsonify(storage.transfer(g.root, document_id, "", revision,
                                            group_id=row["group_id"], filename=data.get("filename", "")))
