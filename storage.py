"""Workspace-scoped SQLite storage and verified, journalled file operations."""
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
import csv
import hashlib
import json
import os
import re
import sqlite3
import threading

import fitz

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


def output_base(root, db):
    row = db.execute("SELECT value FROM settings WHERE key='output_base'").fetchone()
    return Path(row[0]) if row else inside(root, "output")


def output_path(root, relative, db, *, allow_base=False):
    """Resolve the logical output path under the workspace's chosen destination."""
    key = Path(relative)
    if key.anchor or not key.parts or Path(key.parts[0]) != Path("output") or ".." in key.parts:
        raise ValueError("분류 저장 위치는 output 폴더 안에 지정하세요.")
    if len(key.parts) == 1 and not allow_base:
        raise ValueError("분류 저장 위치는 output 폴더 안에 지정하세요.")
    base = output_base(root, db)
    if not base.is_dir() or base != base.resolve():
        raise ValueError("저장 위치에 접근할 수 없습니다. 설정에서 확인하세요.")
    path = base.joinpath(*key.parts[1:])
    if path != path.resolve():
        raise ValueError("저장 위치에는 연결 폴더를 사용할 수 없습니다.")
    return path


def set_output_base(root, db, value):
    default = inside(root, "output")
    path = Path(value).expanduser() if value else default
    if not path.is_absolute() or not path.is_dir():
        raise ValueError("이미 있는 저장 폴더의 전체 경로를 선택하세요.")
    base = path.resolve()
    scan_folders = [Path(row[0]) for row in db.execute("SELECT path FROM scan_sources")]
    for reserved in [inside(root, "input"), Path(root) / ".cm-master", *scan_folders]:
        if base.is_relative_to(reserved) or reserved.is_relative_to(base):
            raise ValueError("스캔 수신 폴더와 문서정보 저장 공간에 겹치지 않는 위치를 고르세요.")
    if base == default:
        db.execute("DELETE FROM settings WHERE key='output_base'")
    else:
        db.execute("INSERT OR IGNORE INTO output_locations(path) VALUES(?)", (str(base),))
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('output_base',?)", (str(base),))
    return base


def scan_source(root, db):
    row = db.execute("SELECT value FROM settings WHERE key='scan_source'").fetchone()
    return Path(row[0]) if row else Path(root) / "input"


def set_scan_source(root, db, value):
    default = inside(root, "input")
    if not value:
        db.execute("DELETE FROM settings WHERE key='scan_source'")
        return default
    requested = Path(value).expanduser()
    if not requested.is_absolute():
        raise ValueError("스캔 PDF가 저장되는 폴더의 전체 경로를 입력하세요.")
    source = requested.resolve()
    if not source.is_dir():
        raise ValueError("스캔 수신 폴더가 없거나 접근할 수 없습니다.")
    if source == default:
        db.execute("DELETE FROM settings WHERE key='scan_source'")
        return default
    stored_outputs = [Path(row[0]) for row in db.execute("SELECT path FROM output_locations")]
    for reserved in (inside(root, "output"), Path(root) / ".cm-master", *stored_outputs):
        if source.is_relative_to(reserved) or reserved.is_relative_to(source):
            raise ValueError("output과 문서정보 저장 공간에 겹치지 않는 폴더를 선택하세요.")
    db.execute("INSERT OR IGNORE INTO scan_sources(path) VALUES(?)", (str(source),))
    db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('scan_source',?)", (str(source),))
    return source


def document_path(root, db, location):
    path = Path(location)
    if not path.is_absolute():
        return inside(root, path)
    resolved = path.resolve()
    if resolved == path:
        for row in db.execute("SELECT path FROM scan_sources UNION SELECT path FROM output_locations"):
            source = Path(row[0])
            if resolved != source and resolved.is_relative_to(source) and source.is_dir():
                return resolved
    raise ValueError("등록된 수신 또는 저장 폴더 안의 문서에만 접근할 수 있습니다.")


def inbox_location(root, path):
    return path.relative_to(root) if path.is_relative_to(root) else path


def inbox_entries(source):
    if not source.is_dir() or source != source.resolve():
        raise ValueError("스캔 수신 폴더에 접근할 수 없습니다. 설정에서 확인하세요.")
    def walk_error(error):
        raise error
    for directory, folders, files in os.walk(source, onerror=walk_error):
        parent = Path(directory)
        folders[:] = sorted(name for name in folders if (parent / name).resolve() == parent / name)
        for name in folders:
            yield parent / name, True
        for name in sorted(files):
            file = parent / name
            if file.suffix.lower() == ".pdf" and file.resolve() == file and file.is_file():
                yield file, False


def initialize(root, catalog_path, reset_reads=False):
    root = Path(root).expanduser().resolve()
    (root / ".cm-master").mkdir(parents=True, exist_ok=True)
    inside(root, "input").mkdir(exist_ok=True)
    inside(root, "output").mkdir(exist_ok=True)
    with connection(root) as db:
        db.execute("PRAGMA journal_mode=WAL")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version in (1, 2):
            backup_path = root / ".cm-master" / ("before-grouping.sqlite3" if version == 1 else "before-input-output.sqlite3")
            if not backup_path.exists():
                with closing(sqlite3.connect(backup_path)) as backup_db:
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
        CREATE TABLE IF NOT EXISTS scan_sources(path TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS output_locations(path TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS classification_rules(
            code TEXT PRIMARY KEY, group_id TEXT NOT NULL REFERENCES management_groups(id));
        """)
        if not db.execute("SELECT 1 FROM catalog").fetchone():
            with open(catalog_path, encoding="utf-8-sig") as handle:
                for row in csv.DictReader(handle):
                    code = row["문서코드"]
                    db.execute("INSERT INTO catalog(code,name,major,middle,box,manager,folder) VALUES(?,?,?,?,?,?,?)", (
                        code, row["문서명"], row["대분류"], row["중분류"], row["보관BOX"], row["관리자"],
                        "분류문서/" + code.split("-")[0] + "/" + code + " " + row["문서명"]))
        additions = {
            "catalog": [("group_id", "TEXT NOT NULL DEFAULT ''")],
            "documents": [("suggestion_group", "TEXT NOT NULL DEFAULT ''"), ("final_group", "TEXT NOT NULL DEFAULT ''"),
                          ("read_problem", "TEXT")],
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
        if version < 3:
            # Change future destinations only; existing document/history paths stay intact.
            for table, key in (("catalog", "code"), ("management_groups", "id")):
                for row in db.execute("SELECT " + key + ",folder FROM " + table).fetchall():
                    old = row["folder"].replace("\\", "/")
                    relative = old if old.startswith("output/") else "output/" + old
                    output_path(root, relative, db)
                    db.execute("UPDATE " + table + " SET folder=? WHERE " + key + "=?", (relative, row[key]))
        db.execute("PRAGMA user_version=3")
        if reset_reads:
            db.execute("UPDATE documents SET status='pending', error='이전 판독이 중단되었습니다. 다시 읽기를 누르세요.' WHERE status='reading'")
        db.commit()
    return root


def catalog(db):
    return [dict(row) for row in db.execute("SELECT * FROM catalog ORDER BY code")]


def pdf_preview(path):
    try:
        with fitz.open(path) as pdf:
            if not pdf.is_pdf:
                return 0, "PDF 형식이 아닙니다."
            if pdf.needs_pass:
                return 0, "암호가 걸린 PDF입니다."
            if not len(pdf):
                return 0, "페이지가 없는 PDF입니다."
            pdf.load_page(0)
            return len(pdf), ""
    except (OSError, RuntimeError, ValueError):
        return 0, "PDF를 열 수 없습니다. 원본 파일을 확인하세요."


def discover(root):
    added, duplicates = 0, 0
    with LOCK, connection(root) as db:
        source = scan_source(root, db)
        for path, is_folder in inbox_entries(source):
            if is_folder:
                continue
            relative = str(inbox_location(root, path))
            path = document_path(root, db, relative)
            try:
                before = path.stat()
                file_digest = digest(path)
                after = path.stat()
            except FileNotFoundError:
                continue
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                continue
            existing = db.execute("""SELECT id,current_path,status,read_problem,
                                      CASE WHEN text='' THEN error ELSE '' END AS previous_read_error
                                      FROM documents WHERE digest=?""", (file_digest,)).fetchone()
            if existing:
                if Path(existing["current_path"]) != Path(relative):
                    duplicates += 1
                elif existing["status"] == "pending" and existing["read_problem"] is None:
                    _, problem = pdf_preview(path)
                    db.execute("UPDATE documents SET read_problem=? WHERE id=?",
                               (problem or existing["previous_read_error"], existing["id"]))
                continue
            previous = db.execute("SELECT id,status FROM documents WHERE current_path=? ORDER BY id DESC LIMIT 1", (relative,)).fetchone()
            if previous and previous["status"] == "reading":
                continue
            _, problem = pdf_preview(path)
            if previous and previous["status"] == "pending":
                db.execute("""UPDATE documents SET digest=?,title=?,text='',suggestion='',suggestion_group='',reason='',error='',
                              read_problem=?,dataset='none',revision=revision+1 WHERE id=?""",
                           (file_digest, path.stem, problem, previous["id"]))
            else:
                db.execute("""INSERT INTO documents(digest,original_path,current_path,title,created_at,read_problem)
                              VALUES(?,?,?,?,?,?)""", (file_digest, relative, relative, path.stem, now(), problem))
            added += 1
        db.commit()
    return {"added": added, "duplicates": duplicates}


def finish_cleanup(root, db, history):
    source = document_path(root, db, history["source"])
    target = document_path(root, db, history["target"])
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


def pdf_filename(value):
    """Validate a single portable Windows filename before touching files."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("저장할 파일 이름을 입력하세요.")
    if value != value.strip() or value.endswith("."):
        raise ValueError("파일 이름 앞뒤 공백과 끝의 마침표를 제거하세요.")
    if re.search(r'[<>:"/\\|?*\x00-\x1f\x7f]', value):
        raise ValueError(r'파일 이름에 \/ : * ? " < > | 또는 제어문자를 사용할 수 없습니다.')
    if not value.lower().endswith(".pdf"):
        value += ".pdf"
    stem = value[:-4]
    if not stem.strip(" .") or stem.endswith((" ", ".")):
        raise ValueError("PDF 확장자 앞에 올바른 파일 이름을 입력하세요.")
    reserved = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    reserved.update(prefix + number for prefix in ("COM", "LPT") for number in "123456789¹²³")
    if stem.split(".")[0].rstrip(" .").upper() in reserved:
        raise ValueError("Windows 예약 이름은 파일 이름으로 사용할 수 없습니다.")
    if len(value.encode("utf-8")) > 240:
        raise ValueError("파일 이름이 너무 깁니다. 한글 기준 약 78자 이내로 줄이세요.")
    return value


def folder_plan(root, db):
    result = []
    base = output_base(root, db)
    for row in db.execute("SELECT * FROM management_groups ORDER BY name"):
        path = output_path(root, row["folder"], db)
        for part in (path, *path.parents):
            if part == base:
                break
            if part.exists() and not part.is_dir():
                raise ValueError("분류 폴더를 만들 위치에 파일이 있습니다: " + str(part))
        result.append(dict(id=row["id"], name=row["name"], folder=row["folder"], exists=path.is_dir()))
    return result


def prepare_classification_folders(root, db):
    plan = folder_plan(root, db)
    created, errors = [], []
    for relative in dict.fromkeys(row["folder"] for row in plan):
        try:
            path = output_path(root, relative, db)
            if not path.is_dir():
                path.mkdir(parents=True, exist_ok=True)
                created.append(relative)
        except OSError:
            errors.append("폴더를 만들지 못했습니다: " + relative)
    return dict(created=created, existing=sum(row["exists"] for row in plan), errors=errors)


def create_classification_folders(root):
    with LOCK, connection(root) as db:
        return prepare_classification_folders(root, db)


def transfer(root, document_id, code, revision, undo_id=None, group_id=None, filename=None, *, automatic_read=False):
    with LOCK, connection(root) as db:
        row = db.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
        if row is None:
            raise ValueError("문서를 찾을 수 없습니다.")
        if row["revision"] != revision:
            raise ValueError("다른 화면에서 문서가 변경됐습니다. 다시 선택하세요.")
        if row["status"] == "reading" and not automatic_read:
            raise ValueError("판독 완료 후 승인하세요.")
        if automatic_read and row["status"] != "reading":
            raise ValueError("자동 분류 작업이 이미 종료되었습니다.")
        if db.execute("SELECT 1 FROM history WHERE document_id=? AND cleanup_pending=1", (document_id,)).fetchone():
            raise ValueError("이전 이동의 원본 정리가 남아 있습니다. 이동 기록에서 복구를 눌러주세요.")
        source = document_path(root, db, row["current_path"])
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
            target = document_path(root, db, prior["source"])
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
            name = pdf_filename(filename) if filename is not None else source.name
            directory = output_path(root, group["folder"], db)
            if directory == source.parent:
                raise ValueError("이미 해당 폴더에 있습니다.")
            directory.mkdir(parents=True, exist_ok=True)
            target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        requested_target = target
        suffix = 1
        while True:
            try:
                output = target.open("xb")
                break
            except FileExistsError:
                if prior:
                    raise ValueError("이전 위치에 파일이 생성돼 되돌리기를 중단했습니다.")
                suffix += 1
                target = requested_target.with_name(requested_target.stem + "_" + str(suffix) + requested_target.suffix)
        try:
            with output, source.open("rb") as incoming:
                for block in iter(lambda: incoming.read(1024 * 1024), b""):
                    output.write(block)
                output.flush()
                os.fsync(output.fileno())
            if digest(target) != row["digest"] or digest(source) != row["digest"]:
                raise ValueError("복사 검증에 실패했습니다. 원본을 보존합니다.")
            target_relative = prior["source"] if prior else str(inbox_location(root, target))
            with db:
                db.execute("""UPDATE documents SET current_path=?, final_code=?, final_group=?, status=?, dataset='none',
                              title=?,revision=revision+1 WHERE id=?""",
                           (target_relative, code, group_id, prior["previous_status"] if prior else "approved", target.stem, document_id))
                event = db.execute("""INSERT INTO history(document_id,action,source,target,previous_code,
                                      code,previous_status,created_at,previous_group,group_id) VALUES(?,?,?,?,?,?,?,?,?,?)""", (
                    document_id, "undo" if prior else "move", row["current_path"], target_relative,
                    row["final_code"], code, "pending" if automatic_read else row["status"],
                    now(), row["final_group"], group_id))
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
        return {"path": target_relative, "filename": target.name,
                "renamed_for_collision": target.name != requested_target.name, "warning": warning}
