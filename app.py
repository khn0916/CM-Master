"""Single-user browser application served on the Windows PC owning the workspace."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
from threading import Lock
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

import fitz
from flask import Flask, g, jsonify, render_template, request, send_file, session

import recognition
import storage
import classification_import

BASE = Path(__file__).resolve().parent
EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr")
FOLDER_PICKER_LOCK = Lock()
FOLDER_PICKER = """
import sys
import tkinter as tk
from tkinter import filedialog

window = tk.Tk()
window.withdraw()
window.attributes("-topmost", True)
try:
    selected = filedialog.askdirectory(parent=window, title=sys.argv[2],
                                       initialdir=sys.argv[1], mustexist=True)
    sys.stdout.buffer.write(selected.encode("utf-8"))
finally:
    window.destroy()
"""


def configured_suggestion(db, path, text):
    rules = dict(db.execute("SELECT code,group_id FROM classification_rules").fetchall())
    return recognition.configured_suggestion(Path(path).name, text, rules)


def read_snapshot(source, file_digest, ocr, *, full_document=False):
    with tempfile.TemporaryDirectory(prefix="cm-read-") as folder:
        snapshot = Path(folder) / "document.pdf"
        shutil.copyfile(source, snapshot)
        if storage.digest(snapshot) != file_digest:
            raise ValueError("판독 전에 원본이 변경됐습니다.")
        text, notices = (recognition.read_text(snapshot, ocr, full_document=True) if full_document
                         else recognition.read_text(snapshot, ocr))
    if storage.digest(source) != file_digest:
        raise ValueError("판독 중 원본이 변경됐습니다.")
    return text, notices


def create_app(root, tesseract="", config_path=None, *, simple=False):
    app = Flask(__name__)
    app.secret_key = secrets.token_hex(32)
    app.config.update(WORKSPACE=storage.initialize(root, BASE / "reference" / "catalog.csv", reset_reads=True),
                      TESSERACT=tesseract, MAX_CONTENT_LENGTH=20 * 1024 * 1024,
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict")
    storage.recover(app.config["WORKSPACE"])

    @app.before_request
    def protect_local_files():
        if request.host.split(":")[0] not in ("127.0.0.1", "localhost"):
            return jsonify(error="이 PC의 주소로 접속하세요."), 403
        g.root = app.config["WORKSPACE"]
        if simple and request.method == "POST" and not (
            request.path.startswith("/api/simple/") or request.path == "/api/scan"
            or (request.path.startswith("/api/history/") and request.path.endswith("/undo"))
            or request.path == "/api/recover"
        ):
            return jsonify(error="단계별 작업 화면에서 실행하세요. input/output 위치는 고정입니다."), 400
        if request.method == "POST":
            if not session.get("token") or request.headers.get("X-CSRF-Token") != session["token"]:
                return jsonify(error="화면을 새로고침한 후 다시 실행하세요."), 403
            if request.headers.get("Origin") and request.headers["Origin"] != request.host_url.rstrip("/"):
                return jsonify(error="다른 사이트에서의 파일 변경 요청을 거부했습니다."), 403

    @app.errorhandler(ValueError)
    def value_error(error):
        return jsonify(error=str(error)), 400

    @app.errorhandler(OSError)
    def io_error(error):
        return jsonify(error="파일 접근에 실패했습니다. 경로와 사용 권한을 확인하세요. " + str(error)), 400

    @app.get("/")
    def home():
        session.setdefault("token", secrets.token_hex(32))
        return render_template("simple.html" if simple else "index.html", token=session["token"])

    @app.get("/api/state")
    def state():
        with storage.connection(g.root) as db:
            docs = [dict(row) for row in db.execute("SELECT * FROM documents ORDER BY created_at DESC,id DESC")]
            for row in docs:
                row.pop("text")
            history = [dict(row) for row in db.execute("""SELECT h.*, d.title FROM history h
                          JOIN documents d ON d.id=h.document_id ORDER BY h.id DESC LIMIT 200""")]
            models = [dict(id=r["id"], created_at=r["created_at"], label_space=r["label_space"], metrics=json.loads(r["metrics"]))
                      for r in db.execute("SELECT * FROM models ORDER BY id DESC")]
            return jsonify(workspace=str(g.root), catalog=storage.catalog(db), documents=docs,
                           scan_source=str(storage.scan_source(g.root, db)),
                           output_base=str(storage.output_base(g.root, db)),
                           groups=[dict(r) for r in db.execute("SELECT * FROM management_groups ORDER BY CASE WHEN id LIKE 'legacy:%' THEN 1 ELSE 0 END,name")],
                           rules=[dict(r) for r in db.execute("SELECT * FROM classification_rules ORDER BY code")],
                           aliases={r["key"]:r["value"] for r in db.execute("SELECT * FROM settings")},
                           history=history, models=models, tesseract=app.config["TESSERACT"])

    @app.post("/api/workspace")
    def workspace():
        data = request.get_json()
        folder = data.get("path", "").strip()
        if not folder or not Path(folder).expanduser().is_absolute():
            raise ValueError("작업 폴더의 전체 경로를 입력하세요.")
        aliases = {key: str(data.get(key, "")).strip()
                   for key in ("client_aliases", "contractor_aliases")}
        if any(len(value) > 1000 for value in aliases.values()):
            raise ValueError("기관명은 1000자 이내로 입력하세요.")
        with storage.LOCK:
            destination = storage.initialize(folder, BASE / "reference" / "catalog.csv")
            app.config["WORKSPACE"] = destination
            app.config["TESSERACT"] = data.get("tesseract", "").strip()
            storage.recover(destination)
            with storage.connection(destination) as db, db:
                for key, value in aliases.items():
                    db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",(key,value))
            if config_path:
                target = Path(config_path)
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_suffix(".tmp")
                temporary.write_text(json.dumps({"workspace": str(destination),
                                                "tesseract": app.config["TESSERACT"]}, ensure_ascii=False))
                temporary.replace(target)
        return jsonify(ok=True)

    @app.post("/api/scan")
    def scan():
        return jsonify(storage.discover(g.root))

    @app.post("/api/scan-source")
    def set_scan_source():
        path = str(request.get_json().get("path", "")).strip()
        with storage.LOCK, storage.connection(g.root) as db, db:
            return jsonify(path=str(storage.set_scan_source(g.root, db, path)))

    @app.post("/api/output-base")
    def set_output_base():
        path = str(request.get_json().get("path", "")).strip()
        with storage.LOCK, storage.connection(g.root) as db, db:
            destination = storage.set_output_base(g.root, db, path)
            folders = storage.prepare_classification_folders(g.root, db)
            if folders["errors"]:
                raise ValueError("저장 위치를 적용하지 못했습니다. " + folders["errors"][0])
            return jsonify(path=str(destination), created=len(folders["created"]))

    @app.post("/api/scan-source/pick", defaults={"kind": "scan"})
    @app.post("/api/output-base/pick", defaults={"kind": "output"})
    def pick_folder(kind):
        if not FOLDER_PICKER_LOCK.acquire(blocking=False):
            raise ValueError("이미 열린 폴더 선택 창을 먼저 확인하세요.")
        try:
            with storage.connection(g.root) as db:
                source = storage.output_base(g.root, db) if kind == "output" else storage.scan_source(g.root, db)
            title = "분류한 PDF 저장 위치 선택" if kind == "output" else "스캔 PDF 수신 폴더 선택"
            result = subprocess.run(
                [sys.executable, "-c", FOLDER_PICKER, str(source if source.is_dir() else g.root), title],
                capture_output=True, encoding="utf-8", errors="replace", timeout=180,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
            if result.returncode:
                raise ValueError("폴더 선택 창을 열지 못했습니다. 폴더 경로를 직접 입력하세요.")
            return jsonify(path=result.stdout)
        except subprocess.TimeoutExpired:
            raise ValueError("폴더 선택 시간이 지났습니다. 다시 선택하거나 경로를 직접 입력하세요.") from None
        finally:
            FOLDER_PICKER_LOCK.release()

    @app.get("/api/inbox")
    def inbox():
        with storage.connection(g.root) as db:
            source = storage.scan_source(g.root, db)
        root_key = storage.inbox_location(g.root, source).as_posix()
        try:
            entries = [dict(path=storage.inbox_location(g.root, path).as_posix(), folder=is_folder)
                       for path, is_folder in storage.inbox_entries(source)]
        except (ValueError, OSError):
            return jsonify(root=root_key, entries=[], error="스캔 수신 폴더에 접근할 수 없습니다. 설정에서 확인하세요.")
        return jsonify(root=root_key, entries=entries)

    def read_document(root, document_id, ocr, auto_move=False):
        try:
            with storage.connection(root) as db:
                row = db.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
                source = storage.document_path(root, db, row["current_path"])
                text, notices = read_snapshot(source, row["digest"], ocr, full_document=auto_move)
                notice = " · ".join(notices)
                read_problem = "" if recognition.normalized(text) else notice or "읽을 수 있는 글자를 찾지 못했습니다."
                suggestion, suggestion_group, reason = "", "", ""
                configured = configured_suggestion(db, row["current_path"], text)
                if configured is None:
                    aliases = {r["key"]:r["value"] for r in db.execute("SELECT * FROM settings")}
                    suggestion, suggestion_group, reason = recognition.suggest(
                        text, storage.catalog(db), db.execute("SELECT * FROM models WHERE label_space='group' ORDER BY id DESC LIMIT 1").fetchone(),
                        aliases.get("client_aliases",""),aliases.get("contractor_aliases",""))
                with storage.LOCK:
                    if auto_move:
                        # Re-read the current rules so an edit during OCR cannot send the file to an old folder.
                        configured = configured_suggestion(db, row["current_path"], text)
                        if notices or not recognition.normalized(text):
                            reason = "전체 내용을 확인하지 못해 자동 이동을 보류했습니다."
                        elif configured is None:
                            reason = "등록된 분류코드를 찾지 못해 자동 이동을 보류했습니다."
                        else:
                            reason = configured[1]
                    moving = bool(auto_move and configured and configured[0] and not notices
                                  and recognition.normalized(text))
                    with db:
                        db.execute("""UPDATE documents SET text=?,suggestion=?,suggestion_group=?,reason=?,status=?,
                                      error=?,read_problem=?,revision=revision+1 WHERE id=?""",
                                   (text, suggestion, suggestion_group, reason, "reading" if moving else "pending",
                                    notice, read_problem, document_id))
                    if moving:
                        try:
                            moved = storage.transfer(root, document_id, "", row["revision"] + 1,
                                                     group_id=configured[0], automatic_read=True)
                            if moved["warning"]:
                                with db:
                                    db.execute("UPDATE documents SET error=? WHERE id=?", (moved["warning"], document_id))
                        except (ValueError, OSError) as error:
                            with db:
                                db.execute("UPDATE documents SET status='pending',reason=?,error=? WHERE id=?",
                                           ("자동 이동을 완료하지 못했습니다.", str(error), document_id))
        except Exception as error:
            with storage.connection(root) as db, db:
                message = str(error) or "문서를 읽지 못했습니다."
                db.execute("""UPDATE documents SET status='pending',error=?,read_problem=?,revision=revision+1
                              WHERE id=?""", (message, message, document_id))

    @app.post("/api/documents/<int:document_id>/read")
    def read(document_id):
        return start_read(document_id, auto_move=False)

    @app.post("/api/documents/<int:document_id>/auto-file")
    def auto_file(document_id):
        return start_read(document_id, auto_move=True)

    def start_read(document_id, auto_move):
        with storage.LOCK, storage.connection(g.root) as db:
            row = db.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
            if row is None:
                raise ValueError("문서를 찾을 수 없습니다.")
            if row["status"] == "reading":
                if auto_move:
                    raise ValueError("이 문서를 읽는 중입니다. 완료 후 다시 시도하세요.")
                return jsonify(ok=True)
            if row["status"] == "approved":
                raise ValueError("승인된 문서는 이동 기록과 학습 자료에서 확인하세요.")
            with db:
                db.execute("UPDATE documents SET status='reading' WHERE id=?", (document_id,))
            if auto_move:
                EXECUTOR.submit(read_document, g.root, document_id, app.config["TESSERACT"], auto_move=True)
            else:
                EXECUTOR.submit(read_document, g.root, document_id, app.config["TESSERACT"])
        return jsonify(ok=True)

    @app.get("/api/documents/<int:document_id>")
    def document(document_id):
        with storage.connection(g.root) as db:
            row = db.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
            if row is None:
                raise ValueError("문서를 찾을 수 없습니다.")
            result = dict(row)
            if row["status"] != "approved":
                configured = configured_suggestion(db, row["current_path"], row["text"])
                if configured:
                    result["suggestion_group"], result["reason"] = configured
                    result["suggestion"] = ""
            source = storage.document_path(g.root, db, row["current_path"])
            result["pages"], result["preview_problem"] = storage.pdf_preview(source)
            return jsonify(result)

    @app.get("/api/documents/<int:document_id>/original")
    def original_document(document_id):
        with storage.connection(g.root) as db:
            row = db.execute("SELECT current_path,digest FROM documents WHERE id=?", (document_id,)).fetchone()
            if row is None:
                raise ValueError("문서를 찾을 수 없습니다.")
            source = storage.document_path(g.root, db, row["current_path"])
            if not source.is_file() or storage.digest(source) != row["digest"]:
                raise ValueError("원본이 변경됐습니다. 수신 폴더를 새로고침하세요.")
            response = send_file(source, as_attachment=True, download_name=source.name,
                                 mimetype="application/pdf", max_age=0)
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response

    @app.get("/api/documents/<int:document_id>/page/<int:number>")
    def page(document_id, number):
        with storage.connection(g.root) as db:
            row = db.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
            if row is None:
                raise ValueError("문서를 찾을 수 없습니다.")
            path = storage.document_path(g.root, db, row["current_path"])
            with fitz.open(path) as pdf:
                if number < 1 or number > len(pdf):
                    raise ValueError("PDF의 페이지 범위 안에서 선택하세요.")
                pix = pdf[number - 1].get_pixmap(matrix=fitz.Matrix(1.35, 1.35))
                return app.response_class(pix.tobytes("png"), mimetype="image/png",
                                          headers={"Cache-Control": "no-store"})

    @app.post("/api/documents/<int:document_id>/approve")
    def approve(document_id):
        data = request.get_json()
        return jsonify(storage.transfer(g.root, document_id, data.get("code", ""), int(data["revision"]),group_id=data.get("group_id"),filename=data.get("filename")))

    @app.post("/api/history/<int:event_id>/undo")
    def undo(event_id):
        with storage.connection(g.root) as db:
            row = db.execute("SELECT document_id FROM history WHERE id=?", (event_id,)).fetchone()
            if row is None:
                raise ValueError("기록을 찾을 수 없습니다.")
            doc = db.execute("SELECT revision FROM documents WHERE id=?", (row["document_id"],)).fetchone()
        return jsonify(storage.transfer(g.root, row["document_id"], "", doc["revision"], undo_id=event_id))

    @app.post("/api/recover")
    def recover():
        return jsonify(errors=storage.recover(g.root))

    @app.post("/api/folder")
    def folder():
        data = request.get_json()
        relative = data.get("folder", "").strip()
        if not relative or Path(relative).is_absolute():
            raise ValueError("작업 폴더 안의 상대 경로를 입력하세요.")
        with storage.LOCK, storage.connection(g.root) as db, db:
            path = storage.output_path(g.root, relative, db)
            if not db.execute("SELECT 1 FROM catalog WHERE code=?", (data.get("code"),)).fetchone():
                raise ValueError("분류코드를 선택하세요.")
            path.mkdir(parents=True, exist_ok=True)
            box, manager = str(data.get("box", "")).strip(), str(data.get("manager", "")).strip()
            if len(box) > 120 or len(manager) > 120:
                raise ValueError("보관 BOX와 관리자는 120자 이내로 입력하세요.")
            db.execute("UPDATE catalog SET folder=?,box=?,manager=? WHERE code=?",
                       (relative, box, manager, data["code"]))
        return jsonify(ok=True)

    @app.post("/api/group-folder")
    def group_folder():
        data=request.get_json()
        relative=str(data.get("folder","")).strip()
        if not relative or Path(relative).is_absolute():
            raise ValueError("작업 폴더 안의 상대 경로를 입력하세요.")
        box,manager=str(data.get("box","")).strip(),str(data.get("manager","")).strip()
        if len(box)>120 or len(manager)>120:
            raise ValueError("BOX·관리자는 120자 이내로 입력하세요.")
        with storage.LOCK,storage.connection(g.root) as db,db:
            path = storage.output_path(g.root, relative, db)
            if not db.execute("SELECT 1 FROM management_groups WHERE id=?",(data.get("group_id"),)).fetchone():
                raise ValueError("관리 묶음을 선택하세요.")
            path.mkdir(parents=True,exist_ok=True)
            db.execute("UPDATE management_groups SET folder=?,box=?,manager=? WHERE id=?",
                       (relative,box,manager,data["group_id"]))
        return jsonify(ok=True)

    @app.get("/api/folder-plan")
    def folder_plan():
        with storage.connection(g.root) as db:
            return jsonify(folders=storage.folder_plan(g.root, db),
                           existing=sorted(existing_output_folders(g.root, db)))

    def existing_output_folders(root, db):
        folders = set()
        output = storage.output_path(root, "output", db, allow_base=True)
        for directory, names, _ in os.walk(output):
            parent = Path(directory)
            names[:] = [name for name in names if (parent / name).resolve() == parent / name]
            folders.update((Path("output") / (parent / name).relative_to(output)).as_posix() for name in names)
        return folders

    def save_classification_rules(rows):
        if not isinstance(rows, list) or not rows:
            raise ValueError("저장할 코드 연결을 한 개 이상 지정하세요.")
        with storage.LOCK, storage.connection(g.root) as db, db:
            groups = {}
            for group in db.execute("SELECT id,folder FROM management_groups ORDER BY id"):
                groups.setdefault(Path(group["folder"]), group["id"])
            seen = set()
            for row in rows:
                if not isinstance(row, dict):
                    raise ValueError("코드와 저장 폴더를 확인하세요.")
                code = recognition.normalize_code(str(row.get("code", "")))
                if not code or code in seen:
                    raise ValueError("올바른 분류코드를 중복 없이 입력하세요. 예: [A]{02}(철근), A-1-2, 품질, 1")
                seen.add(code)
                folder = storage.output_path(g.root, str(row.get("folder", "")).strip(), db)
                if folder.exists() and not folder.is_dir():
                    raise ValueError("파일과 이름이 같은 저장 폴더는 지정할 수 없습니다.")
                relative = Path("output") / folder.relative_to(storage.output_base(g.root, db))
                group_id = groups.get(relative)
                if group_id is None:
                    group_id = "custom:" + secrets.token_hex(12)
                    db.execute("INSERT INTO management_groups(id,name,folder) VALUES(?,?,?)",
                               (group_id, folder.name, relative.as_posix()))
                    groups[relative] = group_id
                db.execute("""INSERT INTO classification_rules(code,group_id) VALUES(?,?)
                              ON CONFLICT(code) DO UPDATE SET group_id=excluded.group_id""", (code, group_id))

    @app.post("/api/classification-rule")
    def classification_rule():
        data = request.get_json()
        if data.get("remove") is True:
            code = recognition.normalize_code(str(data.get("code", "")))
            with storage.LOCK, storage.connection(g.root) as db, db:
                db.execute("DELETE FROM classification_rules WHERE code=?", (code,))
        else:
            save_classification_rules([data])
        return jsonify(ok=True)

    @app.post("/api/classification-rule/bulk")
    def save_imported_rules():
        save_classification_rules(request.get_json().get("rows"))
        return jsonify(ok=True)

    @app.post("/api/classification-rule/preview")
    def preview_classification_table():
        upload = request.files.get("table")
        if not upload or not upload.filename:
            raise ValueError("회사 분류표 파일을 선택하세요.")
        with tempfile.TemporaryDirectory(prefix="cm-classification-") as folder:
            local = Path(folder) / ("table" + Path(upload.filename).suffix.lower())
            upload.save(local)
            try:
                rows, notices = classification_import.file_rows(local, app.config["TESSERACT"])
            except subprocess.TimeoutExpired:
                raise ValueError("이미지 판독 시간이 초과됐습니다. 분류표를 나눠서 다시 읽으세요.") from None
            except (BadZipFile, ParseError, KeyError, IndexError, RuntimeError) as error:
                raise ValueError("분류표를 읽을 수 없습니다. 파일 형식과 내용을 확인하세요.") from error
        with storage.connection(g.root) as db:
            folders = existing_output_folders(g.root, db)
            existing = dict(db.execute("""SELECT r.code,g.folder FROM classification_rules r
                                            JOIN management_groups g ON g.id=r.group_id""").fetchall())
            for row in db.execute("SELECT folder FROM management_groups"):
                try:
                    path = storage.output_path(g.root, row["folder"], db)
                    folders.add((Path("output") / path.relative_to(storage.output_base(g.root, db))).as_posix())
                except ValueError:
                    continue
        candidates = classification_import.candidates(rows, folders)
        for candidate in candidates:
            candidate["existing"] = existing.get(candidate["code"], "")
        return jsonify(rows=candidates, notices=notices)

    @app.post("/api/folders/create")
    def create_folders():
        return jsonify(storage.create_classification_folders(g.root))

    @app.get("/api/folders")
    def folders():
        relative = request.args.get("path", "")
        with storage.connection(g.root) as db:
            path, base = browsable_path(relative, db)
        if not path.is_dir():
            raise ValueError("폴더를 찾을 수 없습니다.")
        entries = [dict(name=p.name, path=str(Path(relative) / p.name),
                        document_path=str(storage.inbox_location(g.root, p)), is_dir=p.is_dir())
                   for p in sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name))
                   if p.name != ".cm-master" and p.resolve().is_relative_to(base)]
        return jsonify(path=relative, entries=entries)

    def browsable_path(relative, db):
        parts = Path(relative).parts
        if parts and parts[0] == "output":
            return storage.output_path(g.root, relative, db, allow_base=True), storage.output_base(g.root, db)
        if Path(relative).is_absolute():
            raise ValueError("작업 폴더 안의 상대 경로를 사용하세요.")
        return storage.inside(g.root, relative), g.root

    @app.post("/api/dataset")
    def dataset():
        data = request.get_json()
        if data.get("split") not in ("none", "train", "test"):
            raise ValueError("학습용·평가용 구분을 선택하세요.")
        with storage.LOCK, storage.connection(g.root) as db, db:
            row = db.execute("SELECT * FROM documents WHERE id=?", (data.get("id"),)).fetchone()
            if row is None or row["status"] != "approved" or not row["text"].strip():
                raise ValueError("OCR 내용이 있고 사람이 승인한 문서만 학습 자료로 지정할 수 있습니다.")
            db.execute("UPDATE documents SET dataset=? WHERE id=?", (data["split"], row["id"]))
        return jsonify(ok=True)

    @app.post("/api/dataset/import-folder")
    def import_training_folder():
        data = request.get_json()
        group_id = data.get("group_id")
        split = data.get("split")
        relative = str(data.get("path", "")).strip()
        if not relative or Path(relative).is_absolute() or split not in ("train", "test"):
            raise ValueError("작업 폴더 안의 자료 경로와 자료 용도를 지정하세요.")
        with storage.connection(g.root) as db:
            folder, _ = browsable_path(relative, db)
            source = storage.scan_source(g.root, db)
            if (folder == g.root or folder.is_relative_to(storage.inside(g.root, "input"))
                    or folder.is_relative_to(source) or not folder.is_dir()):
                raise ValueError("작업 폴더 안에서 스캔 수신 폴더와 별도의 기존 자료 폴더를 지정하세요.")
            if not db.execute("SELECT 1 FROM management_groups WHERE id=?", (group_id,)).fetchone():
                raise ValueError("이 자료의 정답 분류를 선택하세요.")
            added, skipped, failures = 0, 0, []
            for path in sorted(folder.iterdir()):
                if path.suffix.lower() != ".pdf" or path.is_symlink() or not path.is_file():
                    continue
                relative_path = str(storage.inbox_location(g.root, path))
                try:
                    file_digest = storage.digest(path)
                    check = "SELECT 1 FROM documents WHERE digest=? OR current_path=?"
                    keys = (file_digest, relative_path)
                    if db.execute(check, keys).fetchone():
                        skipped += 1
                        continue
                    text, notices = read_snapshot(path, file_digest, app.config["TESSERACT"])
                    if not recognition.normalized(text):
                        failures.append(path.name + ": " + (" · ".join(notices) or "읽을 수 있는 글자가 없습니다."))
                        continue
                    with storage.LOCK, db:
                        if db.execute(check, keys).fetchone():
                            skipped += 1
                            continue
                        db.execute("""INSERT INTO documents(digest,original_path,current_path,title,text,
                                      final_group,status,dataset,created_at,error)
                                      VALUES(?,?,?,?,?,?,'approved',?,?,?)""",
                                   (file_digest, relative_path, relative_path, path.stem, text,
                                    group_id, split, storage.now(), " · ".join(notices)))
                    added += 1
                except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
                    failures.append(path.name + ": " + str(error))
        return jsonify(added=added, skipped=skipped, failures=failures)

    @app.post("/api/train")
    def train():
        with storage.LOCK, storage.connection(g.root) as db, db:
            training, testing, metrics = recognition.train(db)
            db.execute("INSERT INTO models(created_at,training,test_snapshot,metrics,label_space) VALUES(?,?,?,?,'group')",
                       (storage.now(), json.dumps(training), json.dumps(testing), json.dumps(metrics)))
        return jsonify(metrics)

    @app.get("/api/backup")
    def backup():
        temporary = tempfile.SpooledTemporaryFile(max_size=10 * 1024 * 1024)
        # SQLite serialize creates a consistent metadata snapshot including OCR and history.
        with storage.LOCK, storage.connection(g.root) as db:
            temporary.write(db.serialize())
        temporary.seek(0)
        return send_file(temporary, as_attachment=True, download_name="CM-Master-문서정보-백업.sqlite3",
                         mimetype="application/octet-stream")

    if simple:
        from simple_workflow import register
        register(app)
    return app
