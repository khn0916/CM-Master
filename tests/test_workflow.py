from contextlib import closing
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

import fitz

from app import create_app
import storage
import recognition


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "현장"
        self.app = create_app(self.root)
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()
        self.client.get("/")
        with self.client.session_transaction() as session:
            self.headers = {"X-CSRF-Token": session["token"]}

    def tearDown(self):
        self.temp.cleanup()

    def post(self, url, data=None):
        return self.client.post(url, json=data or {}, headers=self.headers)

    def new_pdf(self, filename="검토.pdf", text="착수신고서 검토 요청"):
        path = self.root / "input" / filename
        document = fitz.open()
        page = document.new_page()
        page.insert_text((40, 80), text, fontname="korea")
        document.save(path)
        document.close()
        self.post("/api/scan")
        docs = self.client.get("/api/state").json["documents"]
        row = next(d for d in docs if d["current_path"] == str(path.relative_to(self.root)))
        return path, row

    def test_approval_and_undo_keep_verified_files_and_history(self):
        path, doc = self.new_pdf()
        self.assertTrue(path.exists())
        self.assertFalse((self.root / "분류문서").exists())
        response = self.post(f"/api/documents/{doc['id']}/approve",
                             {"code": "A-1-1", "revision": doc["revision"]})
        self.assertEqual(response.status_code, 200, response.json)
        target = self.root / response.json["path"]
        self.assertFalse(path.exists())
        self.assertEqual(storage.digest(target), doc["digest"])
        state = self.client.get("/api/state").json
        self.assertEqual(state["documents"][0]["final_code"], "A-1-1")
        undo = self.post(f"/api/history/{state['history'][0]['id']}/undo")
        self.assertEqual(undo.status_code, 200, undo.json)
        self.assertTrue(path.exists())
        self.assertFalse(target.exists())
        self.assertEqual(len(self.client.get("/api/state").json["history"]), 2)

    def test_external_scan_folder_persists_and_undo_uses_original_folder(self):
        incoming = Path(self.temp.name) / "복합기 PDF"
        nested = incoming / "12월"
        nested.mkdir(parents=True)
        source = nested / "스캔.pdf"
        with fitz.open() as pdf:
            pdf.new_page().insert_text((40, 80), "품질관리", fontname="korea")
            pdf.save(source)
        self.assertEqual(self.post("/api/scan-source", {"path": str(self.root / "output")}).status_code, 400)
        self.assertEqual(self.post("/api/scan-source", {"path": self.temp.name}).status_code, 400)
        self.assertEqual(self.post("/api/scan-source", {"path": str(incoming)}).status_code, 200)
        self.assertEqual(Path(create_app(self.root).test_client().get("/api/state").json["scan_source"]), incoming)
        self.assertEqual(self.post("/api/scan").json["added"], 1)
        self.assertEqual(Path(self.client.get("/api/inbox").json["root"]), incoming)
        doc, = self.client.get("/api/state").json["documents"]
        url = f"/api/documents/{doc['id']}"
        self.assertEqual(self.client.get(url + "/page/1").status_code, 200)
        moved = self.post(url + "/approve", {"group_id": "construction-inspection", "revision": 0})
        self.assertEqual(moved.status_code, 200, moved.json)
        output = self.root / moved.json["path"]
        self.assertTrue(output.is_file())
        self.assertFalse(source.exists())
        self.assertEqual(self.post("/api/scan-source", {"path": ""}).status_code, 200)
        self.assertEqual(self.client.get("/api/inbox").json["root"], "input")
        event = self.client.get("/api/state").json["history"][0]["id"]
        self.assertEqual(self.post(f"/api/history/{event}/undo").status_code, 200)
        self.assertTrue(source.is_file())
        self.assertFalse(output.exists())

    def test_folder_picker_returns_selection_without_saving_it(self):
        with patch("app.subprocess.run") as dialog:
            dialog.return_value.returncode = 0
            dialog.return_value.stdout = str(Path(self.temp.name))
            self.assertEqual(self.post("/api/scan-source/pick").json["path"], str(Path(self.temp.name)))
        self.assertEqual(Path(self.client.get("/api/state").json["scan_source"]), self.root / "input")

    def test_separate_output_base_applies_only_to_future_moves_and_preserves_undo(self):
        destination = Path(self.temp.name) / "2026"
        destination.mkdir()
        blocked = Path(self.temp.name) / "준비안됨"
        blocked.mkdir()
        (blocked / "시공").write_text("기존 파일", encoding="utf-8")
        self.assertEqual(self.post("/api/output-base", {"path": str(blocked)}).status_code, 400)
        self.assertEqual(Path(self.client.get("/api/state").json["output_base"]), self.root / "output")
        self.assertFalse((blocked / "공문").exists())
        self.assertEqual(self.post("/api/output-base", {"path": str(self.root / "input")}).status_code, 400)
        response = self.post("/api/output-base", {"path": str(destination)})
        self.assertEqual(response.status_code, 200, response.json)
        self.assertGreater(response.json["created"], 0)
        for relative in ("공문/시공사", "시공/검측서", "분류문서/A/A-2-1 출근부"):
            self.assertTrue((destination / relative).is_dir(), relative)
        self.assertEqual(self.post("/api/output-base", {"path": str(destination)}).json["created"], 0)
        self.assertEqual(Path(create_app(self.root).test_client().get("/api/state").json["output_base"]), destination)
        source, doc = self.new_pdf("저장경로.pdf")
        url = f"/api/documents/{doc['id']}"
        moved = self.post(url + "/approve", {"group_id": "construction-inspection", "revision": 0})
        self.assertEqual(moved.status_code, 200, moved.json)
        target = destination / "시공/검측서" / source.name
        self.assertEqual(Path(moved.json["path"]), target)
        self.assertTrue(target.is_file())
        self.assertEqual(self.client.get(url + "/page/1").status_code, 200)
        view = self.client.get("/api/folders", query_string={"path": "output/시공/검측서"})
        self.assertEqual(Path(view.json["entries"][0]["document_path"]), target)
        self.assertEqual(self.post("/api/output-base", {"path": ""}).status_code, 200)
        self.assertTrue(target.is_file())
        self.assertFalse((self.root / "output/시공/검측서" / source.name).exists())
        self.assertEqual(self.client.get(url + "/page/1").status_code, 200)
        event = self.client.get("/api/state").json["history"][0]["id"]
        self.assertEqual(self.post(f"/api/history/{event}/undo").status_code, 200)
        self.assertTrue(source.is_file())
        self.assertFalse(target.exists())

    def test_unreadable_pdf_is_listed_and_original_can_be_downloaded(self):
        source = self.root / "input" / "깨진.pdf"
        content = b"%PDF-1.7\nInvalid PDF"
        source.write_bytes(content)
        self.assertEqual(self.post("/api/scan").json["added"], 1)
        doc, = self.client.get("/api/state").json["documents"]
        self.assertIn("열 수 없습니다", doc["read_problem"])
        url = f"/api/documents/{doc['id']}"
        self.assertEqual(self.client.get(url).json["pages"], 0)
        original = self.client.get(url + "/original")
        self.assertEqual(original.status_code, 200)
        self.assertTrue(original.headers["Content-Disposition"].startswith("attachment"))
        self.assertEqual(original.data, content)
        original.close()
        source.write_bytes(content + b" changed")
        self.assertEqual(self.client.get(url + "/original").status_code, 400)

    def test_text_recognition_failure_is_reported_without_blocking_pdf_preview(self):
        _, doc = self.new_pdf()
        url = f"/api/documents/{doc['id']}"

        def read_and_wait(text, notices):
            with patch("recognition.read_text", return_value=(text, notices)):
                self.assertEqual(self.post(url + "/read").status_code, 200)
                for _ in range(150):
                    state = self.client.get(url).json
                    if state["status"] == "pending":
                        return state
                    time.sleep(.02)
                self.fail("PDF recognition did not finish")

        failed = read_and_wait("", ["OCR 실패"])
        self.assertEqual(failed["read_problem"], "OCR 실패")
        self.assertEqual(failed["pages"], 1)
        self.assertEqual(self.client.get(url + "/page/1").status_code, 200)
        self.assertEqual(read_and_wait("판독 성공", [])["read_problem"], "")

    def test_company_code_maps_exact_filename_and_body_to_output_folder(self):
        route = "/api/classification-rule"
        rule = {"code": "［A］ {02}（철근）", "folder": "output/품질/자재승인"}
        self.assertEqual(self.post(route, rule).status_code, 200)
        self.assertEqual(self.post(route, {"code": "[A]{02}(철근)", "folder": "../escape"}).status_code, 400)
        self.assertEqual(self.post(route, {"code": "A [", "folder": rule["folder"]}).status_code, 400)
        path, doc = self.new_pdf("[A]{02}(철근) 검토.pdf")
        url = f"/api/documents/{doc['id']}"
        suggestion = self.client.get(url).json
        group = suggestion["suggestion_group"]
        self.assertIn("[A]{02}(철근)", suggestion["reason"])
        self.assertTrue(path.exists())
        self.assertEqual(recognition.configured_suggestion("스캔.pdf", "[A]{02}(철근)", {"[A]{02}(철근)": group})[0], group)
        self.assertEqual(recognition.configured_suggestion(path.name, "[B]{02}(철근)", {"[A]{02}(철근)": group})[0], "")
        self.assertEqual(recognition.configured_suggestion("[A]{02}(콘크리트) 제목.pdf", "", {"[A]{02}(철근)": group})[0], "")
        moved = self.post(url + "/approve", {"group_id": group, "revision": 0})
        self.assertEqual(moved.status_code, 200, moved.json)
        self.assertTrue((self.root / rule["folder"] / path.name).is_file())

    def test_company_table_preview_resolves_folders_and_bulk_save_is_atomic(self):
        folder = self.root / "output" / "품질"
        folder.mkdir()
        for branch in ("공사1", "공사2"):
            (self.root / "output" / branch / "안전").mkdir(parents=True)
        table = "순번,분류 코드,분류명\n1,A-1,품질\n2,2,안전\n3,시공,output/회사/시공\n"
        response = self.client.post("/api/classification-rule/preview",
            data={"table": (BytesIO(table.encode("utf-8")), "회사.csv")}, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        rows = response.json["rows"]
        self.assertEqual([(row["code"], row["folder"]) for row in rows],
                         [("A-1", "output/품질"), ("2", ""), ("시공", "output/회사/시공")])
        self.assertEqual(self.client.get("/api/state").json["rules"], [])
        self.assertEqual(self.post("/api/classification-rule/bulk", {"rows": rows}).status_code, 400)
        self.assertEqual(self.client.get("/api/state").json["rules"], [])
        rows[1]["folder"] = "output/공사1/안전"
        self.assertEqual(self.post("/api/classification-rule/bulk", {"rows": rows}).status_code, 200)
        rules = {row["code"]: row["group_id"] for row in self.client.get("/api/state").json["rules"]}
        self.assertEqual(recognition.configured_suggestion("A-1 서류.pdf", "", rules)[0], rules["A-1"])
        self.assertEqual(recognition.configured_suggestion("서류.pdf", "분류번호: 2", rules)[0], rules["2"])
        self.assertIsNone(recognition.configured_suggestion("2. 안전 서류.pdf", "일반 숫자 2", rules))

    def test_classification_pdf_preview_reads_local_native_text_and_image_ocr_rows(self):
        with fitz.open() as pdf:
            page = pdf.new_page()
            page.insert_text((50, 80), "G08   Details")
            page.insert_text((50, 120), "G09   Review")
            body = pdf.tobytes()
            image = page.get_pixmap().tobytes("png")
        route = "/api/classification-rule/preview"
        result = self.client.post(route, data={"table": (BytesIO(body), "table.pdf")}, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.json)
        self.assertEqual([row["code"] for row in result.json["rows"]], ["G08", "G09"])
        with patch("recognition.read_table_image", return_value="G08   output/시공/상세도") as ocr:
            result = self.client.post(route, data={"table": (BytesIO(image), "table.png")}, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.json)
        ocr.assert_called_once()
        self.assertEqual(result.json["rows"][0]["folder"], "output/시공/상세도")

    def test_classification_import_reads_all_pdf_pages_and_keeps_all_mappings(self):
        with fitz.open() as pdf:
            for _ in range(11):
                pdf.new_page()
            pdf.new_page().insert_text((50, 80), "G12   output/Final")
            body = pdf.tobytes()
        route = "/api/classification-rule/preview"
        result = self.client.post(route, data={"table": (BytesIO(body), "table.pdf")}, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.json)
        self.assertEqual([(row["code"], row["folder"]) for row in result.json["rows"]],
                         [("G12", "output/Final")])
        table = "code,folder\n" + "".join(f"G{index},output/Company\n" for index in range(205))
        result = self.client.post(route, data={"table": (BytesIO(table.encode()), "table.csv")}, headers=self.headers)
        self.assertEqual(len(result.json["rows"]), 205)
        self.assertEqual(self.post("/api/classification-rule/bulk", {"rows": result.json["rows"]}).status_code, 200)

    def test_auto_filing_reads_late_codes_and_leaves_conflicts_in_inbox(self):
        for code, folder in (("G12", "output/Late"), ("G01", "output/Early")):
            rule = self.post("/api/classification-rule", {"code": code, "folder": folder})
            self.assertEqual(rule.status_code, 200, rule.json)

        for conflict in (False, True):
            source = self.root / "input" / ("두 코드.pdf" if conflict else "한 코드.pdf")
            with fitz.open() as pdf:
                first = pdf.new_page()
                first.insert_text((40, 80), "분류번호: G01" if conflict else "표지", fontname="korea")
                for _ in range(10):
                    pdf.new_page()
                pdf.new_page().insert_text((40, 80), "분류번호: G12", fontname="korea")
                pdf.save(source)
            self.assertEqual(self.post("/api/scan").status_code, 200)
            row = next(row for row in self.client.get("/api/state").json["documents"]
                       if Path(row["current_path"]).name == source.name)
            url = f"/api/documents/{row['id']}"
            self.assertEqual(self.post(url + "/auto-file").status_code, 200)
            for _ in range(150):
                result = self.client.get(url).json
                if result["status"] != "reading":
                    break
                time.sleep(.02)
            self.assertIn("G12", result["text"])
            self.assertEqual(result["status"], "pending" if conflict else "approved", result)
            self.assertEqual(source.exists(), conflict)
            if conflict:
                self.assertIn("서로 다른", result["reason"])
            else:
                self.assertTrue((self.root / "output/Late" / source.name).exists())
                event = self.client.get("/api/state").json["history"][0]["id"]
                self.assertEqual(self.post(f"/api/history/{event}/undo").status_code, 200)
                self.assertEqual(self.client.get(url).json["status"], "pending")
                self.assertTrue(source.exists())

    def test_existing_folder_supplies_local_training_examples_without_moving_pdfs(self):
        texts = {
            "construction-inspection": ("철근 배근 확인", "철근 간격 확인"),
            "construction-details": ("슬리브 배관 도면", "슬리브 배관 위치"),
        }
        for group, examples in texts.items():
            folder = self.root / group
            folder.mkdir()
            originals = {}
            for index, sentence in enumerate(examples):
                sample = folder / f"{index}.pdf"
                with fitz.open() as document:
                    document.new_page().insert_text((50, 80), sentence, fontname="korea")
                    document.save(sample)
                originals[sample] = storage.digest(sample)
            data = {"group_id": group, "path": group, "split": "train"}
            result = self.post("/api/dataset/import-folder", data)
            self.assertEqual(result.json, {"added": 2, "skipped": 0, "failures": []})
            self.assertEqual(self.post("/api/dataset/import-folder", data).json["skipped"], 2)
            self.assertEqual({path: storage.digest(path) for path in originals}, originals)
        model = self.post("/api/train")
        self.assertEqual(model.status_code, 200, model.json)
        self.assertEqual(model.json["train_count"], 4)
        self.assertEqual(self.client.get("/api/state").json["history"], [])
        _, unseen = self.new_pdf("코드 없는 스캔.pdf", "철근 배근 간격")
        url = f"/api/documents/{unseen['id']}"
        self.assertEqual(self.post(url + "/read").status_code, 200)
        for _ in range(150):
            suggestion = self.client.get(url).json
            if suggestion["status"] == "pending":
                break
            time.sleep(.02)
        self.assertEqual(suggestion["suggestion_group"], "construction-inspection", suggestion)
        self.assertIn("모델", suggestion["reason"])

    def test_no_move_before_approval_and_stale_approval_rejected(self):
        path, doc = self.new_pdf()
        first = self.post(f"/api/documents/{doc['id']}/approve", {"code":"A-1-1","revision":0})
        self.assertEqual(first.status_code, 200)
        duplicate = self.post(f"/api/documents/{doc['id']}/approve", {"code":"I-2-5","revision":0})
        self.assertEqual(duplicate.status_code, 400)
        self.assertEqual(len(self.client.get("/api/state").json["history"]), 1)

    def test_cleanup_retry_and_existing_file_preservation(self):
        path, doc = self.new_pdf()
        original_unlink = Path.unlink
        def locked(original, *args, **kwargs):
            if original == path:
                raise PermissionError("scanner keeps file open")
            return original_unlink(original, *args, **kwargs)
        with patch.object(Path, "unlink", locked):
            response = self.post(f"/api/documents/{doc['id']}/approve", {"code":"A-1-1","revision":0})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json["warning"])
        self.assertTrue(path.exists())
        self.assertEqual(self.post("/api/recover").json["errors"], [])
        self.assertFalse(path.exists())
        self.assertEqual(len(self.client.get("/api/state").json["history"]), 1)

    def test_undo_never_overwrites_a_new_original(self):
        path, doc = self.new_pdf()
        response = self.post(f"/api/documents/{doc['id']}/approve", {"code":"A-1-1","revision":0})
        path.write_bytes(b"new scanner output")
        history = self.client.get("/api/state").json["history"][0]
        self.assertEqual(self.post(f"/api/history/{history['id']}/undo").status_code, 400)
        self.assertEqual(path.read_bytes(), b"new scanner output")
        self.assertTrue((self.root / response.json["path"]).exists())

    def test_modified_source_and_cross_workspace_path_blocked(self):
        path, doc = self.new_pdf()
        path.write_bytes(b"changed")
        self.assertEqual(self.post(f"/api/documents/{doc['id']}/approve", {"code":"A-1-1","revision":0}).status_code, 400)
        self.assertEqual(self.post("/api/folder", {"code":"A-1-1","folder":"../outside"}).status_code, 400)
        self.assertEqual(self.client.get("/api/folders?path=.cm-master").status_code, 400)
        self.assertEqual(self.client.get("/api/folders?path=../").status_code, 400)
        self.assertEqual(self.post("/api/folder", {"code":"A-1-1","folder":"input/inside"}).status_code, 400)

    def test_csrf_and_local_host_validation(self):
        self.assertEqual(self.client.post("/api/scan", json={}).status_code, 403)
        self.assertEqual(self.client.get("/api/state", headers={"Host":"external.example"}).status_code, 403)

    def test_real_pdf_read_only_first_three_pages(self):
        path, doc = self.new_pdf()
        document = fitz.open()
        for text in ("착수신고서", "사업관리", "서류", "정기교육"):
            page = document.new_page()
            page.insert_text((40,80), text, fontname="korea")
        document.save(self.root / "four.pdf")
        document.close()
        text, notices = recognition.read_text(self.root / "four.pdf")
        self.assertIn("착수신고서", text)
        self.assertNotIn("정기교육", text)
        self.post(f"/api/documents/{doc['id']}/read")
        for _ in range(100):
            item = self.client.get(f"/api/documents/{doc['id']}").json
            if item["status"] != "reading":
                break
            time.sleep(.02)
        self.assertIn("착수신고서", item["text"])
        self.assertTrue(path.exists())

    def test_learning_separates_gold_test_documents_and_snapshots_model(self):
        for index, code in enumerate(("A-1-1", "I-2-5")):
            for number in range(3):
                label = "착수신고서 사업 착수" if index == 0 else "정기교육 안전 교육"
                path, doc = self.new_pdf(f"{code}-{number}.pdf", label + str(number))
                self.post(f"/api/documents/{doc['id']}/approve", {"code":code,"revision":0})
                with storage.connection(self.root) as db, db:
                    db.execute("UPDATE documents SET text=? WHERE id=?", (label+str(number), doc["id"]))
                split = "test" if number == 2 else "train"
                self.assertEqual(self.post("/api/dataset", {"id":doc["id"],"split":split}).status_code, 200)
        response = self.post("/api/train")
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json["train_count"], 4)
        self.assertEqual(response.json["test_count"], 2)
        with storage.connection(self.root) as db:
            model = db.execute("SELECT * FROM models").fetchone()
            training = json.loads(model["training"])
            testing = json.loads(model["test_snapshot"])
        self.assertFalse({r["digest"] for r in training} & {r["digest"] for r in testing})

    def test_backup_can_be_reopened_and_duplicate_scan_is_not_training_duplicate(self):
        path, doc = self.new_pdf()
        copy = path.with_name("복사본.pdf")
        copy.write_bytes(path.read_bytes())
        self.assertEqual(self.post("/api/scan").json["added"], 0)
        data = self.client.get("/api/backup")
        self.assertEqual(data.status_code, 200)
        snapshot = self.root / "backup.sqlite3"
        snapshot.write_bytes(data.data)
        data.close()
        with closing(sqlite3.connect(snapshot)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM documents").fetchone()[0], 1)

    def test_approve_management_group_without_detailed_code(self):
        path, doc = self.new_pdf()
        response = self.post(f"/api/documents/{doc['id']}/approve",
                             {"code":"","group_id":"construction-inspection","revision":0})
        self.assertEqual(response.status_code,200,response.json)
        self.assertTrue(Path(response.json["path"]).as_posix().startswith("output/시공/검측서/"))
        row = self.client.get(f"/api/documents/{doc['id']}").json
        self.assertEqual(row["final_group"],"construction-inspection")
        self.assertEqual(row["final_code"],"")
        history=self.client.get("/api/state").json["history"][0]
        self.assertEqual(history["group_id"],"construction-inspection")
        self.assertEqual(self.post(f"/api/history/{history['id']}/undo").status_code,200)
        self.assertTrue(path.exists())
        self.assertEqual(self.client.get(f"/api/documents/{doc['id']}").json["final_group"],"")

    def test_detailed_inspection_codes_share_one_group_and_validate_mismatch(self):
        categories=self.client.get("/api/state").json["catalog"]
        detail, group, reason=recognition.suggest("검측대장\n검측 요청서",categories)
        self.assertEqual(detail,"")
        self.assertEqual(group,"construction-inspection")
        self.assertEqual(recognition.suggest("제목: 검측서",categories)[1],"construction-inspection")
        self.assertEqual(recognition.suggest("제목: 시공상세도",categories)[1],"construction-details")
        _, doc=self.new_pdf()
        response=self.post(f"/api/documents/{doc['id']}/approve",
                           {"code":"A-1-1","group_id":"construction-inspection","revision":0})
        self.assertEqual(response.status_code,400)

    def test_letter_counterpart_uses_header_not_body_mentions(self):
        categories=self.client.get("/api/state").json["catalog"]
        _, group, _=recognition.suggest("수신 : 현장시공회사\n본문 발주처 협의",categories,
                                       client_aliases="시설사업부",contractor_aliases="현장시공회사")
        self.assertEqual(group,"letter-contractor")
        _, group, _=recognition.suggest("수 신 : 시설사업부\n제목: 협의",categories,client_aliases="시설사업부",contractor_aliases="현장시공회사")
        self.assertEqual(group,"letter-client")
        _, group, _=recognition.suggest("수신 : 발주처 시공사\n제목: 협의",categories)
        self.assertEqual(group,"")
        _, group, _=recognition.suggest("제목: 현황보고\n본문에는 시공사와 발주처가 언급됨",categories)
        self.assertEqual(group,"")

    def test_group_folder_changes_next_approval_and_is_preserved_on_restart(self):
        response=self.post("/api/group-folder",{"group_id":"letter-client","folder":"output/현장공문/발주처","box":"10","manager":"담당"})
        self.assertEqual(response.status_code,200)
        storage.initialize(self.root,Path(__file__).resolve().parents[1]/"reference"/"catalog.csv")
        group=next(g for g in self.client.get("/api/state").json["groups"] if g["id"]=="letter-client")
        self.assertEqual(group["folder"],"output/현장공문/발주처")
        _, doc=self.new_pdf()
        moved=self.post(f"/api/documents/{doc['id']}/approve",{"group_id":"letter-client","revision":0})
        self.assertEqual(moved.status_code,200,moved.json)
        self.assertTrue(Path(moved.json["path"]).as_posix().startswith("output/현장공문/발주처/"))
        self.assertEqual(self.post("/api/group-folder",{"group_id":"letter-client","folder":"../outside"}).status_code,400)

    def test_manual_rename_move_history_undo_without_ocr(self):
        source, doc = self.new_pdf("scan001.pdf")
        moved = self.post(f"/api/documents/{doc['id']}/approve", {
            "group_id":"construction-inspection", "filename":"2026-12-02 검측 요청서", "revision":0})
        self.assertEqual(moved.status_code,200,moved.json)
        target=self.root/moved.json["path"]
        self.assertEqual(target.name,"2026-12-02 검측 요청서.pdf")
        self.assertFalse(source.exists())
        state=self.client.get("/api/state").json
        self.assertEqual(state["documents"][0]["title"],target.stem)
        self.assertEqual(Path(state["history"][0]["source"]).as_posix(),"input/scan001.pdf")
        self.assertEqual(state["history"][0]["target"],moved.json["path"])
        # The workflow needs no OCR or model and survives reopening the DB.
        self.assertEqual(self.client.get(f"/api/documents/{doc['id']}").json["text"],"")
        reopened=create_app(self.root).test_client().get("/api/state").json
        self.assertEqual(reopened["documents"][0]["current_path"],moved.json["path"])
        undo=self.post(f"/api/history/{state['history'][0]['id']}/undo")
        self.assertEqual(undo.status_code,200,undo.json)
        self.assertTrue(source.exists())
        self.assertFalse(target.exists())
        self.assertEqual(self.client.get(f"/api/documents/{doc['id']}").json["title"],"scan001")

    def test_renamed_file_collision_preserves_both_files(self):
        source, doc=self.new_pdf("scanner.pdf")
        target_dir=self.root/"output"/"시공"/"상세도"
        target_dir.mkdir(parents=True)
        existing=target_dir/"상세도.pdf"
        existing.write_bytes(b"previous file")
        moved=self.post(f"/api/documents/{doc['id']}/approve",{
            "group_id":"construction-details","filename":"상세도.pdf","revision":0})
        self.assertEqual(moved.status_code,200,moved.json)
        self.assertEqual(moved.json["filename"],"상세도_2.pdf")
        self.assertTrue(moved.json["renamed_for_collision"])
        self.assertEqual(existing.read_bytes(),b"previous file")
        self.assertEqual(storage.digest(self.root/moved.json["path"]),doc["digest"])

    def test_invalid_windows_filename_never_changes_source_or_history(self):
        source, doc=self.new_pdf()
        for name in ("", "../escape.pdf", "dir/escape.pdf", "a\\b.pdf", "CON.pdf", "LPT1.pdf",
                     "bad:name.pdf", "name. ", ".pdf", " x.pdf", "a\n.pdf", "가"*100):
            with self.subTest(name=name):
                result=self.post(f"/api/documents/{doc['id']}/approve",{
                    "group_id":"construction-details","filename":name,"revision":0})
                self.assertEqual(result.status_code,400,result.json)
                self.assertTrue(source.exists())
        self.assertEqual(self.client.get("/api/state").json["history"],[])

    def test_create_all_configured_folders_is_repeatable_and_preserves_files(self):
        keep=self.root/"output"/"시공"/"검측서"/"기존.txt"
        keep.parent.mkdir(parents=True)
        keep.write_text("기존 자료")
        plan=self.client.get("/api/folder-plan").json["folders"]
        result=self.post("/api/folders/create")
        self.assertEqual(result.status_code,200,result.json)
        self.assertEqual(result.json["errors"],[])
        self.assertGreater(len(result.json["created"]),4)
        for row in plan:
            self.assertTrue((self.root/row["folder"]).is_dir())
        again=self.post("/api/folders/create")
        self.assertEqual(again.json["created"],[])
        self.assertEqual(keep.read_text(),"기존 자료")

    def test_folder_creation_preflight_rejects_unsafe_configuration(self):
        with storage.connection(self.root) as db,db:
            db.execute("UPDATE management_groups SET folder='../escape' WHERE id='letter-client'")
        result=self.post("/api/folders/create")
        self.assertEqual(result.status_code,400,result.json)
        self.assertFalse((self.root/"output"/"시공").exists())

    def test_manual_pdf_preview_includes_pages_after_three(self):
        path, doc=self.new_pdf()
        pdf=fitz.open()
        for i in range(5):
            pdf.new_page().insert_text((40,80),f"Page {i+1}")
        pdf.save(path)
        pdf.close()
        self.post("/api/scan")
        self.assertEqual(self.client.get(f"/api/documents/{doc['id']}").json["pages"],5)
        page=self.client.get(f"/api/documents/{doc['id']}/page/5")
        self.assertEqual(page.status_code,200)
        self.assertEqual(page.mimetype,"image/png")
        self.assertEqual(self.client.get(f"/api/documents/{doc['id']}/page/6").status_code,400)

    def test_input_output_layout_excludes_code_and_blocks_other_destinations(self):
        source, doc=self.new_pdf("입력.pdf")
        ignored=self.root/"소스옆.pdf"
        ignored.write_bytes(source.read_bytes())
        self.assertEqual(self.post("/api/scan").json["added"],0)
        for folder in ("static/results","input/sorted","output/../static","."):
            response=self.post("/api/group-folder",{"group_id":"letter-client","folder":folder})
            self.assertEqual(response.status_code,400,response.json)
        self.assertEqual(self.post("/api/folders/create").status_code,200)
        for group in self.client.get("/api/state").json["groups"]:
            self.assertTrue(group["folder"].startswith("output/"))
        self.assertTrue((self.root/"output"/"공문"/"발주처").is_dir())
        self.assertTrue(source.exists())

    def test_v2_layout_upgrade_preserves_existing_document_and_backup(self):
        source, doc=self.new_pdf("기존.pdf")
        old=self.root/"scan"/"기존.pdf"
        old.parent.mkdir()
        source.rename(old)
        with storage.connection(self.root) as db,db:
            db.execute("UPDATE documents SET original_path='scan/기존.pdf',current_path='scan/기존.pdf' WHERE id=?",(doc["id"],))
            db.execute("UPDATE management_groups SET folder='현장공문/발주처' WHERE id='letter-client'")
            db.execute("PRAGMA user_version=2")
        storage.initialize(self.root,Path(__file__).resolve().parents[1]/"reference"/"catalog.csv")
        with storage.connection(self.root) as db:
            self.assertEqual(db.execute("SELECT current_path FROM documents WHERE id=?",(doc["id"],)).fetchone()[0],"scan/기존.pdf")
            self.assertEqual(db.execute("SELECT folder FROM management_groups WHERE id='letter-client'").fetchone()[0],"output/현장공문/발주처")
        self.assertTrue(old.exists())
        backup=self.root/".cm-master"/"before-input-output.sqlite3"
        with closing(sqlite3.connect(backup)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],2)

    def test_v1_upgrade_preserves_file_locations_and_history(self):
        # The release v1 schema is kept here to verify real database migration.
        old_root=Path(self.temp.name)/"old"
        (old_root/".cm-master").mkdir(parents=True)
        (old_root/"scan").mkdir()
        with closing(sqlite3.connect(old_root/".cm-master"/"data.sqlite3")) as db, db:
            db.executescript("""
            CREATE TABLE catalog(code TEXT PRIMARY KEY,name TEXT,major TEXT,middle TEXT,box TEXT,manager TEXT,folder TEXT);
            CREATE TABLE documents(id INTEGER PRIMARY KEY,digest TEXT UNIQUE,original_path TEXT,current_path TEXT,
                title TEXT,text TEXT DEFAULT '',suggestion TEXT DEFAULT '',reason TEXT DEFAULT '',
                final_code TEXT DEFAULT '',status TEXT DEFAULT 'pending',dataset TEXT DEFAULT 'none',
                revision INTEGER DEFAULT 0,created_at TEXT,error TEXT DEFAULT '');
            CREATE TABLE history(id INTEGER PRIMARY KEY,document_id INTEGER,action TEXT,source TEXT,target TEXT,
                previous_code TEXT,code TEXT,previous_status TEXT,created_at TEXT,cleanup_pending INTEGER DEFAULT 0,
                reversed INTEGER DEFAULT 0,detail TEXT DEFAULT '');
            CREATE TABLE models(id INTEGER PRIMARY KEY,created_at TEXT,training TEXT,test_snapshot TEXT,metrics TEXT);
            INSERT INTO catalog VALUES('E-2-2','검측요청 및 결과통보서','시공관리','시공성과관리','25','담당','old/inspection');
            INSERT INTO documents(id,digest,original_path,current_path,title,final_code,status,created_at)
                VALUES(1,'hash','scan/a.pdf','old/inspection/a.pdf','검측','E-2-2','approved','2026-12-01');
            INSERT INTO history(id,document_id,action,source,target,previous_code,code,previous_status,created_at)
                VALUES(1,1,'move','scan/a.pdf','old/inspection/a.pdf','','E-2-2','pending','2026-12-01');
            PRAGMA user_version=1;
            """)
        storage.initialize(old_root,Path(__file__).resolve().parents[1]/"reference"/"catalog.csv")
        with storage.connection(old_root) as db:
            doc=dict(db.execute("SELECT * FROM documents").fetchone())
            event=dict(db.execute("SELECT * FROM history").fetchone())
            self.assertEqual(doc["current_path"],"old/inspection/a.pdf")
            self.assertEqual(doc["final_group"],"construction-inspection")
            self.assertEqual(event["group_id"],"construction-inspection")
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],3)
        self.assertTrue((old_root/".cm-master"/"before-grouping.sqlite3").exists())


if __name__ == "__main__":
    unittest.main()
