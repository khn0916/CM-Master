"""Browser checks for the small workflow. Uses only disposable sample PDFs."""
from pathlib import Path
import os
import sys
import tempfile
import threading

import fitz
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app
import storage


def run():
    with tempfile.TemporaryDirectory(prefix="cm-simple-browser-") as folder:
        root = Path(folder) / "현장"
        app = create_app(root, simple=True)
        for number in range(1, 4):
            with fitz.open() as pdf:
                for page in range(1, 4):
                    p = pdf.new_page()
                    p.insert_text((50,80), f"시험용 검측 요청서 {number} · {page}쪽", fontname="korea",fontsize=22)
                    p.insert_text((50,140), "철근 배근 상태 및 현장 검사 결과를 확인합니다.",fontname="korea",fontsize=16)
                pdf.save(root / "input" / f"스캔{number}.pdf")
        original = root / "input" / "스캔1.pdf"
        original_digest = storage.digest(original)
        server = make_server("127.0.0.1", 0, app, threaded=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as pw:
                try:
                    browser = pw.chromium.launch(headless=True)
                except Exception:
                    browser = pw.chromium.launch(channel="msedge", headless=True)
                page = browser.new_page(viewport={"width":1440,"height":1000})
                errors = []
                page.on("pageerror", lambda error:errors.append(str(error)))
                page.goto(f"http://127.0.0.1:{server.server_port}")
                page.locator("#setup-dialog").wait_for(state="visible")
                page.locator("#client-name").fill("한빛건설")
                # Dispatch the same clipboard event the browser receives from Excel.
                page.locator('#sheet-body input[data-row="0"][data-col="0"]').evaluate("""element => {
                    const clipboard = new DataTransfer();
                    clipboard.setData('text/plain', '시공\\t검측\\t철근\\n공문\\t발주처\\t\\n');
                    element.dispatchEvent(new ClipboardEvent('paste', {clipboardData:clipboard,bubbles:true,cancelable:true}));
                }""")
                assert page.get_by_role("textbox",name="1행 소분류",exact=True).input_value() == "철근"
                page.get_by_role("button",name="폴더 만들고 작업 시작 →").click()
                page.locator("#setup-dialog").wait_for(state="hidden")
                page.wait_for_function("document.querySelector('#pdf-image')?.naturalWidth > 0")
                assert page.locator("#queue-count").inner_text() == "3개 대기"
                page.get_by_role("radio", name="시공 / 검측 / 철근",exact=True).check()
                page.locator("#filename").fill("12월 검측 확인서")
                page.get_by_role("button",name="다음 쪽",exact=True).click()
                page.wait_for_function("document.querySelector('#pdf-image')?.naturalWidth > 0")
                assert page.locator("#page-label").inner_text() == "2 / 3 쪽"
                assert page.locator("#filename").input_value() == "12월 검측 확인서"
                page.locator("#zoom").select_option("150")
                assert page.locator("#filename").input_value() == "12월 검측 확인서"
                assert page.locator("#destination").inner_text().endswith("/시공/검측/철근/12월 검측 확인서.pdf")
                assert page.evaluate("getComputedStyle(document.body).fontSize") == "18px"
                assert page.locator("#file-save").bounding_box()["height"] >= 48
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "Desktop overflow"
                artifacts = Path(os.environ.get("CM_BROWSER_ARTIFACTS", str(Path(__file__).resolve().parents[1] / "artifacts")))
                artifacts.mkdir(parents=True,exist_ok=True)
                page.screenshot(path=str(artifacts / "simple-desktop.png"),full_page=True)
                page.locator("#file-save").click()
                page.wait_for_function("document.querySelector('#queue-count').textContent === '2개 대기'")
                assert not original.exists()
                target = next((root / "output").rglob("12월 검측 확인서.pdf"))
                assert storage.digest(target) == original_digest
                page.locator("#history-open").click()
                page.get_by_role("button",name="되돌리기",exact=True).click()
                page.wait_for_function("document.querySelector('#queue-count').textContent === '3개 대기'")
                assert storage.digest(original) == original_digest
                assert not target.exists()
                page.get_by_role("button",name="닫기 ✕",exact=True).last.click()
                page.locator("#edit-template").click()
                assert page.locator("#client-name").input_value() == "한빛건설"
                assert page.get_by_role("textbox",name="1행 소분류",exact=True).input_value() == "철근"
                page.locator("#client-name").fill("두번째 거래처")
                page.get_by_role("textbox",name="1행 소분류",exact=True).fill("콘크리트")
                page.locator("#create-run").click()
                page.locator("#setup-dialog").wait_for(state="hidden")
                page.get_by_role("radio",name="시공 / 검측 / 콘크리트",exact=True).wait_for()
                assert len(list((root / "output").iterdir())) == 2
                page.locator("#run-select").select_option(index=1)
                page.get_by_role("radio",name="시공 / 검측 / 철근",exact=True).wait_for()
                page.set_viewport_size({"width":1280,"height":800})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "Laptop overflow"
                page.set_viewport_size({"width":390,"height":844})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "Mobile overflow"
                page.screenshot(path=str(artifacts / "simple-mobile.png"),full_page=True)
                assert not errors, errors
                browser.close()
                print("PASS: Excel paste, PDF pages/zoom, filename draft, move/undo, client isolation, desktop/mobile layout.")
                print("Screenshots: " + str(artifacts))
        finally:
            server.shutdown()
            thread.join(timeout=5)


if __name__ == "__main__":
    run()
