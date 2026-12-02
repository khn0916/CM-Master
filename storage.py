"""Workspace-scoped SQLite storage and verified, journalled file operations."""
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import csv
import hashlib
import json
import os
import sqlite3
import threading
from grouping import GROUPS, default_group

LOCK = threading.RLock()


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def digest(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def inside(root, relative):
    path = (Path(root) / relative).resolve()
    if not path.is_relative_to(Path(root).resolve()):
        raise ValueError("작업 폴더 안의 경로를 사용하세요.")
    if path.is_relative_to((Path(root) / ".cm-master").resolve()):
        raise ValueError("프로그램 데이터 폴더를 문서 저장 위치로 사용할 수 없습니다.")
    return path


@contextmanager
def connection(root):
    db = sqlite3.connect(Path(root) / ".cm-master" / "data.sqlite3", timeout=20)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        yield db
    finally:
        db.close()


def initialize(root, catalog_path, reset_reads=False):
    root = Path(root).expanduser().resolve()
    (root / ".cm-master").mkdir(parents=True, exist_ok=True)
    (root / "scan").mkdir(exist_ok=True)
    with connection(root) as db:
        db.execute("PRAGMA journal_mode=WAL")
        if db.execute("PRAGMA user_version").fetchone()[0] == 1:
            backup_path = root / ".cm-master" / "before-grouping.sqlite3"
            if not backup_path.exists():
                with sqlite3.connect(backup_path) as backup_db:
                    db.backup(backup_db)
        db.executescript("""
        CREATE TABLE IF NOT EXISTS catalog(
          code TEXT PRIMARY KEY, name TEXT NOT NULL, major TEXT NOT NULL,
          middle TEXT NOT NULL, box TEXT NOT NULL, manager TEXT NOT NULL, folder TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS documents(
          id INTEGER PRIMARY KEY, digest TEXT NOT NULL UNIQUE, original_path TEXT NOT NULL,
          current_path TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL DEFAULT '',
          suggestion TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '',
          final_code TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pending',
          dataset TEXT NOT NULL DEFAULT 'none', revision INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL, error TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS history(
          id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id),
          action TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL,
          previous_code TEXT NOT NULL, code TEXT NOT NULL, previous_status TEXT NOT NULL,
          created_at TEXT NOT NULL, cleanup_pending INTEGER NOT NULL DEFAULT 1,
          reversed INTEGER NOT NULL DEFAULT 0, detail TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS models(
          id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, training TEXT NOT NULL,
          test_snapshot TEXT NOT NULL, metrics TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS management_groups(
            id TEXT PRIMARY KEY, name TEXT NOT NULL, folder TEXT NOT NULL,
            box TEXT NOT NULL DEFAULT '', manager TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        if not db.execute("SELECT 1 FROM catalog").fetchone():
            with open(catalog_path, encoding="utf-8-sig") as handle:
                for row in csv.DictReader(handle):
                    code = row["문서코드"]
                    db.execute("INSERT INTO catalog VALUES(?,?,?,?,?,?,?)", (
                        code, row["문서명"], row["대분류"], row["중분류"], row["보관BOX"], row["관리자"],
                        "분류문서/" + code.split("-")[0] + "/" + code + " " + row["문서명"]))
        additions = {
            "catalog": [("group_id", "TEXT NOT NULL DEFAULT ''")],
            "documents": [("suggestion_group", "TEXT NOT NULL DEFAULT ''"), ("final_group", "TEXT NOT NULL DEFAULT ''")],
            "history": [("previous_group", "TEXT NOT NULL DEFAULT ''"), ("group_id", "TEXT NOT NULL DEFAULT ''")],
            "models": [("label_space", "TEXT NOT NULL DEFAULT 'legacy'")],
        }
        for table, columns in additions.items():
            existing = {row[1] for row in db.execute("PRAGMA table_info(" + table + ")")}
            for name, definition in columns:
                if name not in existing:
                    db.execute("ALTER TABLE " + table + " ADD COLUMN " + name + " " + definition)
        for key, (name, folder) in GROUPS.items():
            db.execute("INSERT OR IGNORE INTO management_groups(id,name,folder) VALUES(?,?,?)", (key,name,folder))
        for row in db.execute("SELECT * FROM catalog").fetchall():
            group_id = default_group(row["code"])
            db.execute("UPDATE catalog SET group_id=? WHERE code=? AND group_id=''", (group_id,row["code"]))
            db.execute("INSERT OR IGNORE INTO management_groups(id,name,folder,box,manager) VALUES(?,?,?,?,?)",
                       (group_id,row["name"],row["folder"],row["box"],row["manager"]))
        if db.execute("PRAGMA user_version").fetchone()[0] < 2:
            for column, legacy_column in (("final_group","final_code"), ("suggestion_group","suggestion")):
                db.execute("UPDATE documents SET " + column + "=COALESCE((SELECT group_id FROM catalog WHERE code=documents." + legacy_column + "),'')")
            for column, legacy_column in (("previous_group","previous_code"), ("group_id","code")):
                db.execute("UPDATE history SET " + column + "=COALESCE((SELECT group_id FROM catalog WHERE code=history." + legacy_column + "),'')")
        db.execute("PRAGMA user_version=2")
        if reset_reads:
            db.execute("UPDATE documents SET status='pending', error='이전 판독이 중단되었습니다. 다시 읽기를 누르세요.' WHERE status='reading'")
        db.commit()
    return root


def catalog(db):
    return [dict(row) for row in db.execute("SELECT * FROM catalog ORDER BY code")]


def discover(root):
    added, duplicates = 0, 0
    with LOCK, connection(root) as db:
        for path in sorted((Path(root) / "scan").rglob("*")):
            if path.suffix.lower() != ".pdf" or not path.is_file():
                continue
            relative = str(path.relative_to(root))
            path = inside(root, relative)
            before = path.stat()
            file_digest = digest(path)
            after = path.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                continue
            existing = db.execute("SELECT id FROM documents WHERE digest=?", (file_digest,)).fetchone()
            if existing:
                duplicates += 1
                continue
            previous = db.execute("SELECT id,status FROM documents WHERE current_path=? ORDER BY id DESC LIMIT 1", (relative,)).fetchone()
            if previous and previous["status"] == "reading":
                continue
            if previous and previous["status"] == "pending":
                db.execute("""UPDATE documents SET digest=?,title=?,text='',suggestion='',suggestion_group='',reason='',error='',
                              dataset='none',revision=revision+1 WHERE id=?""",
                           (file_digest, path.stem, previous["id"]))
            else:
                db.execute("""INSERT INTO documents(digest,original_path,current_path,title,created_at)
                              VALUES(?,?,?,?,?)""", (file_digest, relative, relative, path.stem, now()))
            added += 1
        db.commit()
    return {"added": added, "duplicates": duplicates}


def finish_cleanup(root, db, history):
    source, target = inside(root, history["source"]), inside(root, history["target"])
    row = db.execute("SELECT digest FROM documents WHERE id=?", (history["document_id"],)).fetchone()
    if not target.is_file() or digest(target) != row["digest"]:
        raise ValueError("이동한 사본을 확인할 수 없습니다. 원본을 보존했습니다.")
    if source.exists():
        if digest(source) != row["digest"]:
            raise ValueError("원본이 변경돼 보존했습니다. 경로를 확인하세요.")
        source.unlink()
    db.execute("UPDATE history SET cleanup_pending=0 WHERE id=?", (history["id"],))
    db.commit()


def recover(root):
    errors = []
    with LOCK, connection(root) as db:
        for row in db.execute("SELECT * FROM history WHERE cleanup_pending=1 ORDER BY id").fetchall():
            try:
                finish_cleanup(root, db, row)
            except (OSError, ValueError) as error:
                errors.append(str(error))
    return errors


def transfer(root, document_id, code, revision, undo_id=None, group_id=None):
    with LOCK, connection(root) as db:
        row = db.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
        if row is None:
            raise ValueError("문서를 찾을 수 없습니다.")
        if row["revision"] != revision:
            raise ValueError("다른 화면에서 문서가 변경됐습니다. 다시 선택하세요.")
        if row["status"] == "reading":
            raise ValueError("판독 완료 후 승인하세요.")
        if db.execute("SELECT 1 FROM history WHERE document_id=? AND cleanup_pending=1", (document_id,)).fetchone():
            raise ValueError("이전 이동의 원본 정리가 남아 있습니다. 이동 기록에서 복구를 눌러주세요.")
        source = inside(root, row["current_path"])
        if not source.is_file() or digest(source) != row["digest"]:
            raise ValueError("파일이 없어졌거나 변경됐습니다. 원본을 다시 확인하세요.")
        prior = None
        if undo_id is not None:
            prior = db.execute("SELECT * FROM history WHERE id=? AND document_id=?", (undo_id, document_id)).fetchone()
            last = db.execute("SELECT MAX(id) FROM history WHERE document_id=?", (document_id,)).fetchone()[0]
            if prior is None or prior["reversed"] or prior["action"] != "move" or last != prior["id"]:
                raise ValueError("해당 문서의 마지막 이동만 되돌릴 수 있습니다.")
            code = prior["previous_code"]
            group_id = prior["previous_group"]
            target = inside(root, prior["source"])
            if target.exists():
                raise ValueError("이전 위치에 파일이 있어 되돌릴 수 없습니다.")
        else:
            category = db.execute("SELECT * FROM catalog WHERE code=?", (code,)).fetchone() if code else None
            if group_id is None:
                group_id = category["group_id"] if category else ""
            group = db.execute("SELECT * FROM management_groups WHERE id=?", (group_id,)).fetchone()
            if group is None:
                raise ValueError("관리 묶음을 선택하세요.")
            if code and (category is None or category["group_id"] != group_id):
                raise ValueError("세부분류와 관리 묶음이 맞지 않습니다.")
            directory = inside(root, group["folder"])
            if directory == source.parent:
                raise ValueError("이미 해당 폴더에 있습니다.")
            directory.mkdir(parents=True, exist_ok=True)
            target = directory / source.name
        target.parent.mkdir(parents=True, exist_ok=True)
        suffix = 1
        while True:
            try:
                output = target.open("xb")
                break
            except FileExistsError:
                if prior:
                    raise ValueError("이전 위치에 파일이 생성돼 되돌리기를 중단했습니다.")
                suffix += 1
                target = target.with_name(source.stem + "_" + str(suffix) + source.suffix)
        try:
            with output, source.open("rb") as incoming:
                for block in iter(lambda: incoming.read(1024 * 1024), b""):
                    output.write(block)
                output.flush()
                os.fsync(output.fileno())
            if digest(target) != row["digest"] or digest(source) != row["digest"]:
                raise ValueError("복사 검증에 실패했습니다. 원본을 보존합니다.")
            target_relative = str(target.relative_to(root))
            with db:
                db.execute("""UPDATE documents SET current_path=?, final_code=?, final_group=?, status=?, dataset='none',
                              revision=revision+1 WHERE id=?""",
                           (target_relative, code, group_id, prior["previous_status"] if prior else "approved", document_id))
                event = db.execute("""INSERT INTO history(document_id,action,source,target,previous_code,
                                      code,previous_status,created_at,previous_group,group_id) VALUES(?,?,?,?,?,?,?,?,?,?)""", (
                    document_id, "undo" if prior else "move", row["current_path"], target_relative,
                    row["final_code"], code, row["status"], now(),row["final_group"],group_id))
                if prior:
                    db.execute("UPDATE history SET reversed=1 WHERE id=?", (prior["id"],))
        except Exception:
            target.unlink(missing_ok=True)
            raise
        event = db.execute("SELECT * FROM history WHERE id=?", (event.lastrowid,)).fetchone()
        try:
            finish_cleanup(root, db, event)
            warning = ""
        except (OSError, ValueError) as error:
            warning = "사본과 이력은 저장했습니다. 원본 정리 대기: " + str(error)
        return {"path": target_relative, "warning": warning}
