"""Optional real Chromium check. Requires Playwright and Chromium on the dev PC."""
from pathlib import Path
import sys
import os
import shutil
import tempfile
import threading

import fitz
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app


def run():
    with tempfile.TemporaryDirectory(prefix="cm-browser-") as folder:
        root=Path(folder)/"현장문서"
        app=create_app(root)
        for number in range(1,4):
            with fitz.open() as pdf:
                for page in range(1,6):
                    p=pdf.new_page()
                    p.insert_text((50,80),f"검측 요청서 {number} - {page}쪽",fontname="korea",fontsize=20)
                    p.insert_text((50,140),"시공 상태와 검사 결과를 확인합니다.",fontname="korea",fontsize=14)
                pdf.save(root/"input"/f"scan00{number}.pdf")
        nested = root/"input"/"현장 A"
        nested.mkdir()
        (root/"input"/"scan003.pdf").rename(nested/"[A]{02}(철근) scan003.pdf")
        server=make_server("127.0.0.1",0,app,threaded=True)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            with sync_playwright() as pw:
                executable=os.environ.get("CM_CHROMIUM_PATH") or shutil.which("chromium") or shutil.which("google-chrome")
                browser=pw.chromium.launch(executable_path=executable,headless=True,args=["--no-sandbox"])
                page=browser.new_page(viewport={"width":1440,"height":1000})
                errors=[]
                page.on("pageerror",lambda error:errors.append(str(error)))
                page.on("dialog",lambda dialog:dialog.accept())
                page.goto(f"http://127.0.0.1:{server.server_port}")
                page.locator("#final-group").wait_for()
                page.set_viewport_size({"width":1153,"height":893})
                divider = page.get_by_role("separator", name="폴더 목록 너비")
                tree = page.locator("#input-tree")
                original_width = tree.bounding_box()["width"]
                grip = divider.bounding_box()
                x, y = grip["x"] + grip["width"] / 2, grip["y"] + 60
                page.mouse.move(x, y)
                assert divider.evaluate("(el) => getComputedStyle(el).cursor") == "col-resize"
                page.mouse.down()
                page.mouse.move(x + 110, y, steps=5)
                page.mouse.up()
                wider = tree.bounding_box()["width"]
                assert wider > original_width + 100
                divider.press("ArrowLeft")
                adjusted_width = tree.bounding_box()["width"]
                assert adjusted_width < wider
                page.locator('details[data-folder="input/현장 A"] summary').click()
                assert page.locator('details[data-folder="input/현장 A"]').get_attribute("open") is None
                empty = root/"input"/"빈 폴더"
                empty.mkdir()
                page.get_by_role("button",name="새로고침").click()
                page.locator('details[data-folder="input/빈 폴더"]').wait_for()
                assert tree.bounding_box()["width"] == adjusted_width
                assert page.locator('details[data-folder="input/현장 A"]').get_attribute("open") is None
                page.locator('details[data-folder="input/현장 A"] summary').click()
                page.get_by_role("button",name="[A]{02}(철근) scan003.pdf").click()
                page.wait_for_function("document.querySelector('.review-top h2')?.textContent.includes('scan003.pdf')")
                assert page.locator("#final-group").input_value()=="", "Must begin with human choice"
                original=page.locator(".review-top h2").inner_text().replace("\\", "/")
                page.locator('nav a[data-tab="folders"]').click()
                page.get_by_role("button",name="분류 폴더 모두 만들기").click()
                page.wait_for_function("document.querySelector('#notice').textContent.includes('새 폴더')")
                assert (root/"output"/"공문"/"시공사").is_dir()
                assert (root/"output"/"시공"/"검측서").is_dir()
                page.get_by_text("생성 전 0개", exact=False).wait_for()
                page.locator('#classification-import-form input[type="file"]').set_input_files({
                    "name": "회사.csv", "mimeType": "text/csv",
                    "buffer": "분류코드,저장 폴더\n[A]{02}(철근),output/시공/검측서\n".encode("utf-8"),
                })
                page.get_by_role("button", name="분류표 읽기").click()
                page.get_by_role("button", name="선택한 연결 저장").click()
                page.get_by_role("button", name="연결 삭제").wait_for()
                page.locator('nav a[data-tab="inbox"]').click()
                page.get_by_role("button", name="추천 폴더 선택").click()
                assert page.locator("#final-group").input_value() == "construction-inspection"
                page.locator("#filename").fill("2026-12-02 1층 검측서")
                page.get_by_role("button",name="다음 쪽",exact=True).click()
                page.wait_for_function("document.querySelector('.page-nav').textContent.includes('2 / 5쪽')")
                assert page.locator("#filename").input_value()=="2026-12-02 1층 검측서", "Page navigation lost name"
                page.locator("#pdf-zoom").select_option("150")
                page.wait_for_function("document.querySelector('#pdf-image').complete && document.querySelector('#pdf-image').naturalWidth > 0")
                assert page.locator("header nav").count() == 1
                assert page.locator(".pane-title button[aria-label='새로고침']").count() == 1
                assert page.locator(".review-top").locator("h2").count() == 1
                assert page.locator(".pdf-scroll").bounding_box()["y"] < page.locator(".page-nav").bounding_box()["y"]
                assert page.locator(".workflow-stage").count() == 3
                left=page.locator(".pdf-view").bounding_box()
                right=page.locator(".inspection").bounding_box()
                assert left["x"]+left["width"]<=right["x"]+1, "Desktop must show PDF left and workflow right"
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "Desktop overflow"
                artifacts=Path(os.environ.get("CM_BROWSER_ARTIFACTS",tempfile.gettempdir()))
                artifacts.mkdir(parents=True,exist_ok=True)
                page.screenshot(path=str(artifacts/"CM-Master-수동분류-화면.png"),full_page=True)
                page.set_viewport_size({"width":390,"height":844})
                assert divider.is_hidden()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "Mobile overflow"
                page.screenshot(path=str(artifacts/"CM-Master-모바일-화면.png"),full_page=True)
                page.set_viewport_size({"width":1440,"height":1000})
                page.locator(".move-summary").wait_for(state="visible")
                assert "2026-12-02 1층 검측서.pdf" in page.locator(".move-summary").inner_text()
                page.get_by_role("button",name="승인하고 이동 · 다음 문서",exact=True).click()
                page.wait_for_function("document.querySelector('#pending-count').textContent === '2'")
                assert (root/"output"/"시공"/"검측서"/"2026-12-02 1층 검측서.pdf").is_file()
                assert not (root/original).exists()
                page.wait_for_function("document.querySelector('.review-top h2')?.textContent.includes('scan001.pdf')")
                page.reload()
                page.locator("#final-group").wait_for()
                assert page.locator("#pending-count").inner_text()=="2"
                page.locator('nav a[data-tab="history"]').click()
                page.get_by_role("button",name="이동 되돌리기",exact=True).click()
                page.wait_for_function("document.querySelector('#pending-count').textContent === '3'")
                assert (root/original).exists()
                scanner_folder = Path(folder) / "복합기 스캔"
                scanner_folder.mkdir()
                with fitz.open() as pdf:
                    pdf.new_page().insert_text((40, 80), "복합기 수신 문서", fontname="korea")
                    pdf.save(scanner_folder / "새 스캔.pdf")
                page.locator('nav a[data-tab="settings"]').click()
                page.get_by_role("heading", name="설정", exact=True).wait_for()
                assert page.locator("h1").evaluate("(node) => getComputedStyle(node).letterSpacing") == "normal"
                output_folder = Path(folder) / "분류 완료"
                output_folder.mkdir()
                page.get_by_label("분류한 PDF를 저장할 폴더").fill(str(output_folder))
                page.get_by_role("button", name="저장 위치 적용").click()
                page.wait_for_function("document.querySelector('#notice').textContent.includes('저장 위치를 적용했습니다')")
                assert (output_folder / "공문" / "시공사").is_dir()
                assert (output_folder / "분류문서" / "A" / "A-2-1 출근부").is_dir()
                page.get_by_label("스캔 PDF가 저장되는 폴더").fill(str(scanner_folder))
                page.get_by_role("button", name="수신 폴더 저장").click()
                page.wait_for_function("document.querySelector('#notice').textContent.includes('저장했습니다')")
                page.locator('nav a[data-tab="inbox"]').click()
                page.get_by_text("복합기 스캔", exact=True).wait_for()
                page.get_by_role("button", name="새 스캔.pdf").click()
                page.get_by_role("heading", name="새 스캔.pdf", exact=False).wait_for()
                (scanner_folder / "깨진 파일.pdf").write_bytes(b"%PDF-1.7\nInvalid PDF")
                page.get_by_role("button", name="새로고침").click()
                unreadable = page.get_by_role("region", name="인식 불가", exact=False)
                unreadable.get_by_role("button", name="깨진 파일.pdf").click()
                page.get_by_role("heading", name="미리보기를 열 수 없습니다").wait_for()
                assert page.get_by_role("link", name="원본 PDF 받기").is_visible()
                assert page.locator(".tree-scroll").get_by_role("button", name="깨진 파일.pdf").count() == 0
                with fitz.open() as pdf:
                    for _ in range(10):
                        pdf.new_page()
                    pdf.new_page().insert_text((40, 80), "분류번호: [A]{02}(철근)", fontname="korea")
                    pdf.save(scanner_folder / "자동 분류.pdf")
                page.get_by_role("button", name="새로고침").click()
                page.get_by_role("button", name="자동 분류.pdf").click()
                page.get_by_role("button", name="전체 읽고 자동 이동").click()
                page.wait_for_function("document.querySelector('#notice').textContent.includes('자동 이동 완료')")
                assert (output_folder / "시공" / "검측서" / "자동 분류.pdf").is_file()
                assert not errors,errors
                browser.close()
                print("PASS: folders, full PDF preview, manual choice, rename, preserved draft, desktop/mobile layout, move, next document, reload, history and undo")
        finally:
            server.shutdown()
            thread.join()


if __name__=="__main__":
    run()
