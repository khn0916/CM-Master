"""Create three small demo PDFs outside the real input/output folders."""
from pathlib import Path

import fitz


def main():
    root = Path(__file__).resolve().parents[1] / "demo-work"
    incoming = root / "input"
    incoming.mkdir(parents=True, exist_ok=True)
    for number, title in enumerate(("철근 검측 요청서", "콘크리트 검사 결과", "발주처 협조 공문"), 1):
        target = incoming / f"샘플{number:02d}.pdf"
        if target.exists():
            print("기존 파일 유지: " + str(target))
            continue
        with fitz.open() as pdf:
            for page_number in range(1, 4):
                page = pdf.new_page()
                page.insert_text((55,85), title, fontname="korea",fontsize=25)
                page.insert_text((55,140), f"시험용 문서 {number} / {page_number}쪽",fontname="korea",fontsize=17)
                page.insert_text((55,195), "이 문서는 분류와 이름 변경을 연습하기 위한 샘플입니다.",fontname="korea",fontsize=15)
                page.insert_text((55,235), "왼쪽에서 PDF를 고르고 오른쪽에서 분류와 파일 이름을 정하세요.",fontname="korea",fontsize=14)
                page.insert_text((55,285), "저장 후 이동 기록에서 되돌리기도 시험해 보세요.",fontname="korea",fontsize=15)
            with target.open("xb") as handle:
                handle.write(pdf.tobytes())
        print("샘플 생성: " + str(target))
    print("실행: .venv\\Scripts\\python.exe server.py --work-dir .\\demo-work --port 8766 --open-browser")


if __name__ == "__main__":
    main()
