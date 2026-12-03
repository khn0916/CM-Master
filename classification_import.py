"""Read company classification tables locally and propose folder links."""
import csv
from io import StringIO
from pathlib import Path
import re
import unicodedata
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import fitz

import recognition


def local_name(node):
    return node.tag.rsplit("}", 1)[-1]


def cell_text(node):
    return " ".join(child.text.strip() for child in node.iter()
                    if local_name(child) == "t" and child.text and child.text.strip())


def archive_rows(path):
    with ZipFile(path) as archive:
        entries = archive.namelist()
        if path.suffix == ".xlsx":
            names = [name for name in entries if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name)]
        elif path.suffix == ".hwpx":
            names = [name for name in entries if re.fullmatch(r"Contents/section\d+\.xml", name)]
        else:
            names = ["word/document.xml"]
        def read_xml(name):
            if archive.getinfo(name).file_size > 5 * 1024 * 1024:
                raise ValueError("분류표의 한 부분이 너무 큽니다. 필요한 표만 별도 파일로 저장하세요.")
            return ET.fromstring(archive.read(name))

        if len(names) > 30:
            raise ValueError("필요한 시트나 구역만 포함한 분류표를 사용하세요.")
        shared = []
        if path.suffix == ".xlsx" and "xl/sharedStrings.xml" in entries:
            shared = [cell_text(node) for node in read_xml("xl/sharedStrings.xml")]
        for name in names:
            root = read_xml(name)
            for row in root.iter():
                if local_name(row) not in ("tr", "row"):
                    continue
                cells = []
                for cell in row:
                    kind = local_name(cell)
                    if kind == "tc":
                        cells.append(cell_text(cell))
                    elif kind == "c":
                        value = cell.findtext("{*}v", "")
                        if cell.get("t") == "s":
                            value = shared[int(value)]
                        elif cell.get("t") == "inlineStr":
                            value = cell_text(cell)
                        # Keep empty spreadsheet columns in place.
                        address = re.match(r"([A-Z]{1,3})", cell.get("r", ""))
                        if address:
                            index = 0
                            for char in address[1]:
                                index = index * 26 + ord(char) - ord("A") + 1
                            if index > 200:
                                continue
                            cells.extend([""] * max(0, index - len(cells) - 1))
                        cells.append(value)
                if cells:
                    yield cells


def text_rows(text):
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        columns = re.split(r"\t+| {2,}|\s*\|\s*", line)
        if len(columns) > 1:
            yield columns
        elif match := recognition.HIERARCHY.match(line):
            yield [match[0], line[match.end():].strip(" :-")]
        elif len(parts := line.split(maxsplit=1)) == 2:
            yield parts


def file_rows(path, tesseract):
    suffix = path.suffix
    if suffix in {".xlsx", ".docx", ".hwpx"}:
        return list(archive_rows(path)), []
    if suffix in {".csv", ".txt", ".tsv"}:
        for encoding in ("utf-8-sig", "cp949"):
            try:
                text = path.read_text(encoding=encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ValueError("UTF-8 또는 한글 Windows 형식으로 저장한 파일을 사용하세요.")
        if suffix in {".csv", ".tsv"}:
            return list(csv.reader(StringIO(text), delimiter="," if suffix == ".csv" else "\t")), []
        return list(text_rows(text)), []
    if suffix not in {".pdf", ".png", ".jpg", ".jpeg"}:
        raise ValueError("PDF, PNG, JPG, XLSX, DOCX, HWPX, CSV, TSV 또는 TXT 파일을 선택하세요.")
    notices = []
    rows = []
    used_ocr = False
    with fitz.open(path) as document:
        if document.needs_pass:
            raise ValueError("암호가 걸린 PDF입니다.")
        for page in document:
            native_text = page.get_text(sort=True) if suffix == ".pdf" else ""
            has_images = bool(page.get_images()) if suffix == ".pdf" else True
            if suffix == ".pdf":
                tables = page.find_tables().tables
                page_rows = [row for table in tables for row in table.extract()]
            else:
                page_rows = []
            if page_rows:
                rows.extend(page_rows)
            elif not has_images and recognition.normalized(native_text):
                rows.extend(text_rows(native_text))
            elif not has_images and not page.get_drawings():
                continue
            else:
                text = recognition.read_table_image(page, tesseract)
                rows.extend(text_rows(text or native_text))
                if not recognition.normalized(text):
                    notices.append(f"{page.number + 1}쪽 이미지의 글자를 확인하지 못했습니다.")
                used_ocr = True
    if used_ocr:
        notices.append("이미지에서 읽은 코드에는 오타가 있을 수 있습니다. 원본과 대조한 뒤 저장할 행을 선택하세요.")
    return rows, notices


def candidates(rows, folders):
    """Match a full output path or a unique folder name, never a partial name."""
    def label(value):
        return " ".join(unicodedata.normalize("NFKC", value).split()).casefold()

    by_name = {}
    known_folders = {label(folder): folder for folder in folders}
    for folder in folders:
        by_name.setdefault(label(folder.rsplit("/", 1)[-1]), set()).add(folder)

    matches = {}
    code_column = 0
    headers = {"코드", "code", "분류코드", "문서분류코드", "문서분류번호", "분류번호"}
    for row in rows:
        if len(row) < 2:
            continue
        columns = [(cell or "").strip() for cell in row]
        column_labels = [label(item).replace(" ", "") for item in columns]
        header = next((index for index, item in enumerate(column_labels) if item in headers), None)
        if header is not None:
            code_column = header
            continue
        if code_column >= len(columns):
            continue
        raw_code = columns[code_column]
        code = recognition.normalize_code(raw_code)
        if code.casefold() in {"번호", "분류", "no."}:
            continue
        descriptions = [item for item in columns[code_column + 1:] if item]
        if not descriptions:
            continue
        paths = set()
        for description in descriptions:
            relative = description.replace("\\", "/").rstrip("/")
            if label(relative) in known_folders:
                paths.add(known_folders[label(relative)])
            elif relative.casefold().startswith("output/"):
                paths.add(relative)
            else:
                paths.update(by_name.get(label(description), set()))
        if not code and (not raw_code or not paths):
            continue
        key = (code, "" if code else raw_code)
        entry = matches.setdefault(key, {"labels": set(), "paths": set()})
        entry["labels"].add(" · ".join(descriptions))
        entry["paths"].update(paths)
    return [dict(code=code, folder=next(iter(entry["paths"])) if len(entry["paths"]) == 1 else "",
                 evidence=(("코드 확인: " + raw + " · ") if raw else "") +
                 " / ".join(sorted(entry["labels"]))[:250])
            for (code, raw), entry in matches.items()]
