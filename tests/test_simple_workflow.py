"""Exercise the manual workflow on disposable files, never the user's workspace."""
from pathlib import Path
import tempfile
import unittest

import fitz

from app import create_app
import storage


class SimpleWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "현장"
        self.app = create_app(self.root, simple=True)
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()
        self.client.get("/")
        with self.client.session_transaction() as session:
            self.headers = {"X-CSRF-Token": session["token"]}

    def tearDown(self):
        self.temp.cleanup()

    def post(self, path, data=None):
        return self.client.post(path, json=data or {}, headers=self.headers)

    def create_run(self, client="한빛건설", rows=None):
        response = self.post("/api/simple/runs", {"client":client,"rows":rows or [
            {"major":"01 시공","middle":"검측","minor":"철근"},
            {"major":"02 공문","middle":"발주처","minor":""}]})
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def pdf(self, name, text):
        path = self.root / "input" / name
        with fitz.open() as pdf:
            pdf.new_page().insert_text((50,80), text, fontname="korea")
            pdf.save(path)
        self.post("/api/scan")
        docs = self.client.get("/api/simple/state").json["documents"]
        return path, next(doc for doc in docs if doc["current_path"] == str(path.relative_to(self.root)))

    def test_create_runs_persist_and_keep_client_classifications_separate(self):
        first = self.create_run()
        second = self.create_run("다른거래처", [{"major":"품질관리","middle":"시험","minor":""}])
        self.assertRegex(Path(first["folder"]).name, r"^한빛건설_\d{8}_\d{6}(_[0-9a-f]{6})?$")
        self.assertTrue((self.root / first["folder"] / "01 시공" / "검측" / "철근").is_dir())
        self.assertTrue((self.root / second["folder"] / "품질관리" / "시험").is_dir())
        restarted = create_app(self.root, simple=True).test_client()
        runs = restarted.get("/api/simple/state").json["runs"]
        self.assertEqual(len(runs), 2)
        self.assertEqual({r["client"] for r in runs}, {"한빛건설","다른거래처"})
        self.assertFalse((self.root / "output" / "공문").exists())

    def test_move_rename_collision_and_undo_preserve_bytes(self):
        run = self.create_run()
        source, doc = self.pdf("스캔1.pdf", "원본 첫 번째")
        digest = storage.digest(source)
        payload = {"run_id":run["id"],"position":0,"filename":"검측 확인서","revision":doc["revision"]}
        moved = self.post(f"/api/simple/documents/{doc['id']}/file", payload)
        self.assertEqual(moved.status_code, 200, moved.json)
        target = self.root / moved.json["path"]
        self.assertEqual(storage.digest(target), digest)
        self.assertFalse(source.exists())
        source2, doc2 = self.pdf("스캔2.pdf", "다른 내용 두 번째")
        moved2 = self.post(f"/api/simple/documents/{doc2['id']}/file", {**payload,"revision":doc2["revision"]})
        self.assertEqual(moved2.status_code, 200, moved2.json)
        self.assertEqual(moved2.json["filename"], "검측 확인서_2.pdf")
        self.assertEqual(storage.digest(target), digest)
        event = self.client.get("/api/simple/state").json["history"][0]
        undo = self.post(f"/api/history/{event['id']}/undo")
        self.assertEqual(undo.status_code, 200, undo.json)
        self.assertTrue(source2.exists())
        self.assertTrue(target.exists())
        self.assertFalse((self.root / moved2.json["path"]).exists())

    def test_invalid_classification_never_creates_partial_run(self):
        bad_rows = [
            [{"major":"../escape","middle":"","minor":""}],
            [{"major":"CON","middle":"","minor":""}],
            [{"major":"시공","middle":"","minor":"철근"}],
            [{"major":"공문","middle":"","minor":""}] * 2,
            [{"major":"시공","middle":"정상","minor":""},{"major":"다른분류","middle":"..","minor":""}],
        ]
        for rows in bad_rows:
            with self.subTest(rows=rows):
                response = self.post("/api/simple/runs", {"client":"거래처","rows":rows})
                self.assertEqual(response.status_code, 400, response.json)
                self.assertEqual(list((self.root / "output").iterdir()), [])
        self.assertEqual(self.client.get("/api/simple/state").json["runs"], [])

    def test_stale_revision_and_invalid_name_preserve_input(self):
        run = self.create_run()
        source, doc = self.pdf("스캔.pdf", "이동 금지 검사")
        for filename, revision in [("../escape",doc["revision"]),("정상",doc["revision"] + 1)]:
            response = self.post(f"/api/simple/documents/{doc['id']}/file", {
                "run_id":run["id"],"position":0,"filename":filename,"revision":revision})
            self.assertEqual(response.status_code, 400, response.json)
            self.assertTrue(source.exists())
        self.assertEqual(self.client.get("/api/simple/state").json["history"], [])

    def test_fixed_folders_and_auto_filing_cannot_be_changed(self):
        for route in ("/api/workspace","/api/scan-source","/api/output-base","/api/documents/1/auto-file"):
            self.assertEqual(self.post(route, {"path":self.temp.name}).status_code, 400)
        self.assertEqual(Path(self.client.get("/api/state").json["scan_source"]), self.root / "input")
        self.assertEqual(Path(self.client.get("/api/state").json["output_base"]), self.root / "output")
        self.assertEqual(self.client.post("/api/simple/runs",json={}).status_code, 403)

    def test_import_existing_structure_and_reject_deep_tree(self):
        old = self.root / "output" / "기존거래처" / "대분류" / "중분류" / "소분류"
        old.mkdir(parents=True)
        result = self.client.get("/api/simple/templates",query_string={"folder":"기존거래처"})
        self.assertEqual(result.json["rows"], [{"major":"대분류","middle":"중분류","minor":"소분류"}])
        (old / "4단계").mkdir()
        self.assertEqual(self.client.get("/api/simple/templates",query_string={"folder":"기존거래처"}).status_code, 400)
        self.assertEqual(self.client.get("/api/simple/templates",query_string={"folder":".."}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
