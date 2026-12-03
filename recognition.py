"""Text-only PDF reading and supervised text classification."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata

import fitz
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.pipeline import make_pipeline
from sklearn.svm import LinearSVC
from grouping import recommend_group

ALIASES = {
    "E-1-2": ("시공상세도 검토(승인) 요청서",),
    "D-1-2": ("기술검토의견서",),
    "E-2-2": ("검측 요청서", "검측 결과 통보", "검측결과통보서"),
}

HIERARCHY = re.compile(r"\[([^\[\]{}()\r\n]{1,40})\][ \t]*\{([^\[\]{}()\r\n]{1,40})\}[ \t]*\(([^\[\]{}()\r\n]{1,40})\)")
SIMPLE_CODE = re.compile(r"[가-힣A-Za-z0-9]+(?:[._-][가-힣A-Za-z0-9]+)*")
CODE_LABEL = re.compile(r"^\s*(?:문서\s*)?(?:분류\s*코드|분류\s*번호)\s*:\s*(.+)$", re.MULTILINE)


def hierarchy_code(match):
    parts = [part.strip() for part in match.groups()]
    return "[{}]{{{}}}({})".format(*parts) if all(parts) else ""


def normalize_hierarchy(value):
    match = HIERARCHY.fullmatch(unicodedata.normalize("NFKC", value).strip())
    return hierarchy_code(match) if match else ""


def normalize_code(value):
    value = unicodedata.normalize("NFKC", value).strip()
    return normalize_hierarchy(value) or (value if len(value) <= 40 and SIMPLE_CODE.fullmatch(value) else "")


def configured_suggestion(filename, text, rules):
    filename = unicodedata.normalize("NFKC", filename).lstrip()
    text = unicodedata.normalize("NFKC", text)
    first = HIERARCHY.match(filename)
    matches = list(HIERARCHY.finditer(text))
    if first:
        matches.append(first)
    codes = {code for match in matches if (code := hierarchy_code(match))}
    for label in CODE_LABEL.findall(text):
        if code := normalize_code(label):
            codes.add(code)
    # A bare ordinal in an ordinary filename (e.g. "1. title") is ambiguous.
    # Short codes can be wrapped or placed after an explicit classification label.
    wrapped = re.match(r"^\[([^\[\]]+)\](?=\s|$)", Path(filename).stem)
    if wrapped and (code := normalize_code(wrapped[1])) in rules:
        codes.add(code)
    elif tokens := Path(filename).stem.split(maxsplit=1):
        code = tokens[0]
        if code in rules and SIMPLE_CODE.fullmatch(code) and not code.isdecimal():
            codes.add(code)
    if not codes:
        return None
    if len(codes) > 1:
        return "", "서로 다른 분류코드가 확인됐습니다. 저장 폴더를 직접 선택하세요."
    code = codes.pop()
    if code not in rules:
        return "", code + " 코드가 등록되지 않았습니다. 저장 폴더를 직접 선택하세요."
    return rules[code], "현장 분류코드 " + code + " 일치"


def normalized(text):
    return re.sub(r"[^가-힣a-z0-9]", "", text.casefold())


def read_table_image(page, tesseract):
    executable = tesseract or shutil.which("tesseract")
    if not executable:
        raise ValueError("이미지 분류표를 읽으려면 설정에 로컬 Tesseract와 한국어 언어 데이터를 지정하세요.")
    with tempfile.TemporaryDirectory(prefix="cm-table-") as folder:
        image = Path(folder) / "table.png"
        scale = min(3, 3000 / max(page.rect.width, page.rect.height))
        page.get_pixmap(matrix=fitz.Matrix(scale, scale)).save(image)
        result = subprocess.run(
            [executable, str(image), "stdout", "-l", "kor+eng", "--psm", "6",
             "-c", "preserve_interword_spaces=1"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
    if result.returncode:
        raise ValueError("분류표 문자 인식에 실패했습니다. Tesseract와 kor·eng 언어 데이터를 확인하세요.")
    return result.stdout


def read_text(path, tesseract="", *, full_document=False):
    executable = tesseract or shutil.which("tesseract")
    pages, notices = [], []
    languages_checked = False
    language_error = ""
    with fitz.open(path) as pdf:
        if pdf.needs_pass:
            raise ValueError("암호가 걸린 PDF입니다.")
        for index in range(len(pdf) if full_document else min(3, len(pdf))):
            page = pdf[index]
            text = page.get_text("text")
            text_content = normalized(text)
            has_images = bool(page.get_images())
            if full_document and not text_content and not has_images and not page.get_drawings():
                pages.append(text)
                continue
            needs_ocr = not text_content or (has_images and (full_document or len(text_content) < 100))
            if needs_ocr:
                if executable and not languages_checked:
                    languages = subprocess.run([executable, "--list-langs"], capture_output=True,
                        encoding="utf-8", errors="replace", timeout=15,
                        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
                    installed = {line.strip() for line in languages.stdout.splitlines()}
                    if languages.returncode or not {"kor", "eng"}.issubset(installed):
                        language_error = "한국어 OCR 언어 데이터(kor·eng)를 설치하세요."
                    languages_checked = True
                if language_error:
                    notices.append(language_error)
                elif not executable:
                    notices.append(str(index + 1) + "쪽 OCR 실행기 미설정")
                else:
                    with tempfile.TemporaryDirectory(prefix="cm-text-") as folder:
                        source = Path(folder) / "page.png"
                        page.get_pixmap(matrix=fitz.Matrix(2, 2)).save(source)
                        result = subprocess.run(
                            [executable, str(source), "stdout", "-l", "kor+eng", "--psm", "6"],
                            capture_output=True, encoding="utf-8", errors="replace", timeout=60,
                            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
                        if result.returncode:
                            raise ValueError("한국어 OCR 실패. kor·eng 언어 데이터를 확인하세요. " + result.stderr[:200])
                        if full_document and not normalized(text + result.stdout):
                            notices.append(str(index + 1) + "쪽에서 글자를 확인하지 못했습니다.")
                        text = text + "\n" + result.stdout
            pages.append(text)
    if not pages:
        raise ValueError("페이지가 없는 PDF입니다.")
    return "\n\n".join(pages), notices


def suggest(text, categories, model_row=None, client_aliases="", contractor_aliases=""):
    content = normalized(text)
    lines = {normalized(re.sub(r"^\s*제\s*목\s*[:：]\s*", "", line))
             for line in text.splitlines()[:15]}
    matches = {}
    for row in categories:
        found = [row["name"]] if ((len(normalized(row["name"])) >= 4 and normalized(row["name"]) in content) or normalized(row["name"]) in lines) else []
        found.extend(word for word in ALIASES.get(row["code"], ()) if normalized(word) in lines)
        if found:
            matches[row["code"]] = (row["group_id"],found)
    title_groups = {group for title, group in {
        "상세도": "construction-details", "시공상세도": "construction-details",
        "검측서": "construction-inspection"}.items() if normalized(title) in lines}
    groups = {group_id for group_id, words in matches.values()} | title_groups
    if len(groups) == 1:
        code = next(iter(matches)) if len(matches) == 1 else ""
        evidence = ", ".join(word for _, words in matches.values() for word in words)
        return code, next(iter(groups)), "문서명·제목 일치 · " + (evidence or "관리 묶음 제목")
    if groups:
        return "", "", "여러 관리 묶음이 일치합니다. 직접 확인하세요."
    group_id, reason = recommend_group(text,"",categories,client_aliases,contractor_aliases)
    if group_id:
        return "", group_id, reason
    if model_row and content:
        examples = json.loads(model_row["training"])
        model = fit_model(examples)
        return "", str(model.predict([text])[0]), "승인 자료로 학습한 관리 묶음 모델 v" + str(model_row["id"]) + " 추천"
    return "", "", reason



def fit_model(examples):
    model = make_pipeline(
        TfidfVectorizer(analyzer="char", ngram_range=(2, 4), max_features=30000, sublinear_tf=True),
        LinearSVC(random_state=42))
    model.fit([row["text"] for row in examples], [row["code"] for row in examples])
    return model


def train(db):
    rows = db.execute("""SELECT id,digest,text,final_group,dataset FROM documents
                         WHERE status='approved' AND dataset<>'none' AND text<>''""").fetchall()
    training = [dict(id=r["id"], digest=r["digest"], text=r["text"], code=r["final_group"])
                for r in rows if r["dataset"] == "train"]
    testing = [dict(id=r["id"], digest=r["digest"], text=r["text"], code=r["final_group"])
               for r in rows if r["dataset"] == "test"]
    counts = {}
    for row in training:
        counts[row["code"]] = counts.get(row["code"], 0) + 1
    if len(counts) < 2 or min(counts.values()) < 2:
        raise ValueError("최소 2개 분류에 각각 학습 문서 2건 이상이 필요합니다.")
    model = fit_model(training)
    correct = None
    results = []
    if testing:
        predictions = model.predict([row["text"] for row in testing])
        for row, prediction in zip(testing, predictions):
            results.append(dict(id=row["id"], expected=row["code"], prediction=str(prediction),
                                correct=row["code"] == prediction))
        correct = sum(row["correct"] for row in results)
    metrics = dict(train_count=len(training), test_count=len(testing),
                   correct=correct, accuracy=correct / len(testing) if testing else None,
                   results=results, classes=counts)
    return training, testing, metrics
