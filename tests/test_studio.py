import os
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from http.server import ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from docx import Document
from PIL import Image

from resume_automation.studio.app import create_app
from resume_automation.studio.config import MIB, Settings
from resume_automation.studio.directory import convert_directory
from resume_automation.studio.sources import load_source
from resume_automation.studio.store import Store
from resume_automation.studio.uploads import BatchError, Upload, read_upload
from resume_automation.studio.worker import process_batch


class BatchTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.settings = replace(Settings.load(), directory=self.root, file_mb=1, capacity=2)
        self.app = create_app(self.settings)
        self.client = self.app.test_client()
        self.client.get("/api/session")
        self.store = self.app.extensions["batch_store"]
        self.uploads = [Upload("same.pdf", ".pdf", b"%PDF-") for _ in range(5)]

    def post(self, names, key=None):
        return self.client.post(
            "/api/batches",
            headers={"Idempotency-Key": str(key or uuid4())},
            data={"files": [(BytesIO(b"%PDF-1.4"), name) for name in names]},
        )

    def test_exact_count_at_api_and_cli(self):
        for number in (0, 1, 4, 6):
            with self.subTest(number=number):
                self.assertEqual(self.post(["resume.pdf"] * number).status_code, 422)
                with self.assertRaises(BatchError):
                    convert_directory([Path("unused")] * number, self.root, self.settings.template, 1)
        self.assertEqual(self.post(["resume.PDF"] * 5).status_code, 202)

    def test_idempotent_replay_and_queue_bounds(self):
        key = uuid4()
        first = self.post(["one.pdf"] * 5, key).json
        self.assertEqual(self.post(["one.pdf"] * 5, key).json, first)
        self.assertEqual(self.post(["two.pdf"] * 5, key).status_code, 409)
        second = self.post(["one.pdf"] * 5)
        self.assertNotEqual(second.json, first)
        self.assertEqual(self.post(["third.pdf"] * 5).status_code, 503)

    def test_concurrent_submissions_and_claims(self):
        with ThreadPoolExecutor(max_workers=5) as pool:
            ids = list(pool.map(lambda _: self.store.submit("owner", "key", self.uploads), range(5)))
            self.assertEqual(len(set(ids)), 1)
            claims = list(pool.map(lambda _: self.store.claim(), range(5)))
        self.assertEqual(sum(claim is not None for claim in claims), 1)

    def test_atomic_publication_access_control_and_expiry(self):
        batch = self.post(["resume.pdf"] * 5).json["id"]
        url = f"/api/batches/{batch}"
        _, lease = self.store.claim()
        for slot in range(1, 6):
            self.assertEqual(self.client.get(url + "/files/1/download").status_code, 404)
            self.assertNotIn("files", self.client.get(url).json)
            self.store.save(batch, lease, slot, f"resume-{slot}.docx", b"document", b"%PDF-preview", 0)
        self.assertEqual(len(self.client.get(url).json["files"]), 5)
        other = self.app.test_client()
        other.get("/api/session")
        for path in ("", "/archive", "/files/1/preview", "/files/1/download"):
            self.assertEqual(other.get(url + path).status_code, 404)
        self.assertEqual(self.client.get(url + "/files/1/preview").headers["Cache-Control"], "no-store")
        self.assertIn("attachment", self.client.get(url + "/files/2/download").headers["Content-Disposition"])
        with ZipFile(BytesIO(self.client.get(url + "/archive").data)) as archive:
            self.assertEqual(len(set(archive.namelist())), 5)
        with self.store.connection(write=True) as db:
            db.execute("UPDATE batches SET expires=0")
        self.assertEqual(self.client.get(url + "/files/1/download").status_code, 404)
        self.store.claim()
        with self.store.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM files").fetchone()[0], 0)

    def test_recovery_keeps_progress_and_fences_old_worker(self):
        batch = self.store.submit("a", "b", self.uploads)
        _, old = self.store.claim()
        self.store.save(batch, old, 1, "one.docx", b"x", b"y", 0)
        restarted = Store(self.settings)
        self.assertIsNone(restarted.claim())
        with restarted.connection(write=True) as db:
            db.execute("UPDATE batches SET lease_until=?", (time.time() - 1,))
        _, new = restarted.claim()
        self.assertEqual(restarted.pending(batch), [2, 3, 4, 5])
        with self.assertRaises(RuntimeError):
            self.store.save(batch, old, 2, "stale.docx", b"x", b"y", 0)
        self.store.fail(batch, old, "old worker")
        self.assertEqual(restarted.status(batch, "a")["state"], "processing")
        restarted.fail(batch, new, "interrupted")
        self.assertEqual(restarted.status(batch, "a")["state"], "failed")

    def test_failure_discards_all_inputs_and_partial_results(self):
        batch = self.store.submit("a", "b", self.uploads)
        _, lease = self.store.claim()
        self.store.save(batch, lease, 1, "one.docx", b"x", b"y", 0)
        with patch("resume_automation.studio.worker.convert", side_effect=BatchError("Unreadable scan.")):
            process_batch(self.store, batch, lease, self.root)
        result = self.store.status(batch, "a")
        self.assertEqual(result["error"], "Resume 2: Unreadable scan.")
        self.assertNotIn("files", result)
        with self.store.connection() as db:
            self.assertEqual(
                tuple(
                    db.execute("SELECT count(source),count(document),count(preview) FROM files").fetchone()
                ),
                (0, 0, 0),
            )

    def test_repeated_worker_crashes_terminate_the_batch(self):
        batch = self.store.submit("a", "b", self.uploads)
        for _ in range(3):
            _, lease = self.store.claim()
            self.store.interrupted(batch, lease)
        self.assertIsNone(self.store.claim())
        self.assertEqual(self.store.status(batch, "a")["state"], "failed")

    def test_multipart_validation_and_cookie_requirement(self):
        self.assertEqual(self.client.post("/api/batches").status_code, 400)
        self.assertEqual(self.app.test_client().post("/api/batches").status_code, 401)
        self.assertEqual(
            self.client.post(
                "/api/batches",
                headers={"Idempotency-Key": str(uuid4())},
                data={"wrong": (BytesIO(b"%PDF-"), "f.pdf")},
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/api/batches",
                data=b"x" * (self.settings.body_limit + 1),
                headers={"Idempotency-Key": str(uuid4())},
                content_type="multipart/form-data; boundary=test",
            ).status_code,
            413,
        )

    def test_invalid_files_and_size_limits(self):
        for name, data in [
            ("a.pdf", b""),
            ("a.doc", b"data"),
            ("a.docx", b"broken"),
            ("a.jpg", b"%PDF-"),
            ("a.pdf", b"fake"),
            ("a.pdf", b"x" * (MIB + 1)),
            ("~$temp.docx", b"x"),
        ]:
            with self.subTest(name=name), self.assertRaises(BatchError):
                read_upload(name, BytesIO(data), 1)
        self.assertEqual(read_upload("../folder\\resume.PDF", BytesIO(b"%PDF-1.4"), 1).name, "resume.PDF")
        with self.assertRaises(BatchError):
            load_source(".pdf", b"%PDF-invalid")

    def test_supported_images_and_multiframe_ocr(self):
        for ext, fmt in [
            ("png", "PNG"),
            ("jpeg", "JPEG"),
            ("jpg", "JPEG"),
            ("tif", "TIFF"),
            ("bmp", "BMP"),
            ("webp", "WEBP"),
        ]:
            stream = BytesIO()
            Image.new("RGB", (15, 20)).save(stream, format=fmt)
            upload = read_upload("sample." + ext, BytesIO(stream.getvalue()), 1)
            self.assertEqual(upload.suffix, "." + ext)
            with patch("resume_automation.studio.sources.ocr", return_value="Readable image"):
                self.assertEqual(load_source(upload.suffix, upload.content).text, "Readable image")
        stream = BytesIO()
        image = Image.new("RGB", (20, 30))
        image.save(stream, format="TIFF", save_all=True, append_images=[image.copy()])
        with patch("resume_automation.studio.sources.ocr", side_effect=["First", "Second"]):
            self.assertEqual(load_source(".tiff", stream.getvalue()).text, "First\n\nSecond")

    def test_word_source_preserves_lists_tables_and_headers(self):
        stream = BytesIO()
        doc = Document()
        doc.sections[0].header.paragraphs[0].text = "Candidate Header"
        doc.add_paragraph("Wrote services.", style="List Bullet")
        table = doc.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Client"
        table.cell(0, 1).text = "Example"
        table.cell(0, 1).add_table(rows=1, cols=1).cell(0, 0).text = "Nested project"
        doc.save(stream)
        source = load_source(".docx", stream.getvalue())
        for expected in ("Candidate Header", "- Wrote services.", "Client | Example", "Nested project"):
            self.assertIn(expected, source.text)

    def test_cli_publishes_five_or_leaves_previous_batch_intact(self):
        from tests.gateway import NAMES, SUMMARY, Gateway

        gateway = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
        self.addCleanup(gateway.server_close)
        Thread(target=gateway.serve_forever, daemon=True).start()
        self.addCleanup(gateway.shutdown)
        inbox, output = self.root / "incoming", self.root / "finished"
        inbox.mkdir()
        for index, name in enumerate(NAMES):
            doc = Document()
            doc.add_paragraph(name)
            doc.add_paragraph(SUMMARY)
            doc.save(inbox / f"{index}.docx")
        env = {
            **os.environ,
            "API_URL": f"http://127.0.0.1:{gateway.server_port}/extract",
            "API_KEY": "fixture",
        }
        command = [
            sys.executable,
            "-m",
            "resume_automation",
            "--inputs",
            str(inbox),
            "--output",
            str(output),
            "--workers",
            "2",
        ]
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=150)
        self.assertEqual(result.returncode, 0, result.stderr)
        (batch,) = output.iterdir()
        documents = sorted(batch.glob("*.docx"))
        self.assertEqual([Document(p).tables[0].cell(0, 0).text.strip() for p in documents], NAMES)
        (inbox / "0.docx").write_bytes(b"broken")
        result = subprocess.run(command, env=env, capture_output=True, timeout=60)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(output.iterdir()), [batch])
