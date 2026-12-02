"""Management folders shared by related legacy document codes."""
import re

GROUPS = {
    "letter-contractor": ("공문 · 시공사", "공문/시공사"),
    "letter-client": ("공문 · 발주처", "공문/발주처"),
    "construction-details": ("시공 · 상세도", "시공/상세도"),
    "construction-inspection": ("시공 · 검측서", "시공/검측서"),
}
CODE_GROUPS = {
    "C-2-3": "letter-contractor", "C-3-3": "letter-contractor",
    "C-2-2": "letter-client", "C-3-2": "letter-client",
    "E-1-2": "construction-details",
    "E-2-1": "construction-inspection", "E-2-2": "construction-inspection",
}


def default_group(code):
    return CODE_GROUPS.get(code, "legacy:" + code)


def recommend_group(text, suggested_code, categories, client_aliases="", contractor_aliases=""):
    by_code = {row["code"]: row["group_id"] for row in categories}
    mapped = by_code.get(suggested_code, "")
    if mapped:
        return mapped, "기존 문서분류를 관리 묶음으로 연결했습니다."
    # Correspondence must have an explicit receiver or sender field. A name in
    # the body or an approval stamp alone does not determine the counterpart.
    aliases = {
        "letter-client": ["발주처", "발주청", *client_aliases.split(",")],
        "letter-contractor": ["시공사", "시공회사", *contractor_aliases.split(",")],
    }
    lines = text.splitlines()[:35]
    field_texts = []
    for index, line in enumerate(lines):
        field = re.match(r"^\s*(수\s*신|발\s*신|보낸\s*곳|받는\s*곳)(?:\s*[:：]|\s+|$)", line)
        if field:
            value = line[field.end():].strip()
            if not value and index + 1 < len(lines):
                value = lines[index+1]
            field_texts.append(value)
    if not field_texts:
        return "", "공문 상대방을 판독하지 못했습니다. 관리 묶음을 선택하세요."
    evidence = set()
    for group, names in aliases.items():
        for name in names:
            name = re.sub(r"\s+", "", name).casefold()
            if name and any(name in re.sub(r"\s+", "", value).casefold() for value in field_texts):
                evidence.add(group)
    if len(evidence) == 1:
        return next(iter(evidence)), "수신·발신란의 기관명과 일치했습니다."
    return "", "공문 상대방이 겹치거나 일치하지 않습니다. 관리 묶음을 선택하세요."
