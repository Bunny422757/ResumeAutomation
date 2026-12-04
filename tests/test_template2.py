import os
import unittest
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

import pypdfium2 as pdfium
from docx import Document
from langgraph.types import Command
from PIL import Image

from resume_automation.pipeline import build_graph
from resume_automation.studio.app import create_app
from resume_automation.studio.config import Settings
from resume_automation.studio.worker import process_slot
from resume_automation.template2.mapping import (
    AWARDS,
    CERTS,
    EDUCATION,
    JOBS,
    PROJECTS,
    SKILLS,
    SUMMARY,
    filename,
    map_resume,
    mask,
)
from resume_automation.template2.source import read_evidence
from resume_automation.template_registry import TEMPLATE_REGISTRY, get_template


def mapped(text):
    return map_resume(read_evidence(".txt", text.encode()))


class MappingTests(unittest.TestCase):
    def test_fresher_optional_sections_extras_privacy_and_grades(self):
        data = mapped(
            "Morgan Example\nSoftware Engineer\nPersonal email: me@example.org | +91 98765 43210\n"
            "Professional Summary\nCompleted a degree with distinction.\n"
            "Certifications\nTechnical Skills\nTools: Python, GitHub Actions\n"
            "Projects\nProject: Student Survey\nRole:\nCollected 10000000 records.\n"
            "Awards\nDean's List\nPublications\nArticle on sampling.\n"
            "Education\nBSc, 2020-2023, 9.1/10\nHigh school, 2019\nContact Information\n"
            "https://linkedin.com/in/private"
        )
        self.assertFalse(data.issues)
        self.assertEqual(list(data.sections), [SUMMARY, SKILLS, PROJECTS, AWARDS, "Publications", EDUCATION])
        self.assertEqual(filename(data), "Morgan Example - Software Engineer.docx")
        text = " ".join(i.text for items in data.sections.values() for i in items)
        for s in ("BSc", "High school", "10000000", "9.1/10", "GitHub Actions", "Student Survey"):
            self.assertIn(s, text)
        for s in ("98765", "example.org", "linkedin", "Role:"):
            self.assertNotIn(s, text)

    def test_independent_jobs_projects_chronology_and_partial_dates(self):
        data = mapped(
            "Jamie Smith\nEmployment\nAnalyst | Systems Ltd | May 2020 - Jun 2021\n"
            "Senior Analyst | Cloud Ltd | April 2022 - current\nProjects\n"
            "Project: Retail migration\nDuration: 5 years\n- Tested source counts.\n"
            "Project: Separate migration\nDuration: 2014–2017\n- Verified source counts.\n"
            "Project: Current migration\nDuration: 03/2025 - 03/2026\n- Audited load counts."
        )
        self.assertFalse(data.issues)
        self.assertEqual(
            [i.text for i in data.sections[JOBS] if i.kind == "title"], ["Senior Analyst", "Analyst"]
        )
        self.assertEqual(
            [i.text for i in data.sections[PROJECTS] if i.kind == "title"],
            ["Current migration", "Retail migration", "Separate migration"],
        )
        self.assertEqual(
            [(i.label, i.text) for i in data.sections[PROJECTS] if i.kind == "field"],
            [
                ("Duration", "Mar 2025 to Mar 2026"),
                ("Duration as supplied", "5 years"),
                ("Period as supplied", "2014 to 2017"),
            ],
        )
        self.assertEqual(filename(data), "Jamie Smith - Senior Analyst.docx")

    def test_review_ambiguous_dates_conflicting_periods_and_missing_identity(self):
        for raw in (
            "03/04/2020 - 05/06/2021",
            "Mar 2026 to Mar 2025",
            "2025-2019",
            "Jan 2020 to Mar 2021\nDuration: Jan 2020 to Apr 2021",
        ):
            with self.subTest(raw=raw):
                self.assertTrue(
                    mapped("Morgan Example\nProjects\nProject: Migration\nDuration: " + raw).issues
                )
        self.assertTrue(mapped("Education\nUniversity of Anywhere").issues)
        good = mapped("Morgan Example\nProjects\nProject: Migration\nDuration: 12/31/2020 to 15/04/2021")
        self.assertEqual(good.sections[PROJECTS][-1].text, "Dec 2020 to Apr 2021")

    def test_study_status_and_numbered_role(self):
        data = mapped(
            "Morgan Example\nL2 Support Engineer\nCertifications\n"
            "Cloud Fundamentals\nPursuing Cloud Professional\nEducation\nBSc"
        )
        self.assertEqual(data.sections[CERTS][0].text, "Cloud Fundamentals")
        self.assertEqual(data.sections["Training"][0].text, "Pursuing Cloud Professional")
        self.assertEqual(filename(data), "Morgan Example.docx")
        self.assertEqual(mask("T-MOBILE"), "T-MOBILE")
        self.assertEqual(mask("SQL, GitHub Actions"), "SQL, GitHub Actions")

    def test_scan_routes_ocr_through_mapper(self):
        scan = BytesIO()
        sheet = Image.new("RGB", (100, 100), "white")
        sheet.save(scan, format="PDF", save_all=True, append_images=[sheet])
        with patch("resume_automation.studio.sources.ocr", side_effect=[
            "Morgan Example\nProjects\nProject: One\n- Tested releases.",
            "Project: Two\n- Tested releases.",
        ]):
            scanned = map_resume(read_evidence(".pdf", scan.getvalue()))
        self.assertFalse(scanned.issues)
        self.assertEqual(sum(i.text == "Tested releases." for i in scanned.sections[PROJECTS]), 2)
        image = BytesIO()
        Image.new("RGB", (100, 100), "white").save(image, format="PNG")
        with patch("resume_automation.studio.sources.ocr", return_value="Morgan Example\nEducation\nBSc"):
            data = map_resume(read_evidence(".png", image.getvalue()))
        self.assertEqual(list(data.sections), [EDUCATION])
        self.assertEqual(filename(data), "Morgan Example.docx")

    def test_word_tables_cells_and_source_provenance(self):
        doc = Document()
        doc.sections[0].header.paragraphs[0].text = "Morgan Example"
        doc.add_heading("Experience", level=1)
        table = doc.add_table(rows=0, cols=3)
        for row in [
            ("Role", "Company", "Period"),
            ("Analyst", "First Ltd", "Jan 2020 – Feb 2021"),
            ("Senior Analyst", "Second Ltd", "Mar 2021 - Present"),
        ]:
            for cell, text in zip(table.add_row().cells, row):
                cell.text = text
        doc.add_heading("Presentations", level=1)
        table = doc.add_table(rows=0, cols=3)
        for row in [("Talk", "Venue", "Year"), ("Sampling", "", "2021")]:
            for cell, text in zip(table.add_row().cells, row):
                cell.text = text
        payload = BytesIO()
        doc.save(payload)
        records = read_evidence(".docx", payload.getvalue())
        data = map_resume(records)
        self.assertFalse(data.issues)
        self.assertEqual(set(data.ledger), {r.ref for r in records})
        self.assertEqual(
            [i.text for i in data.sections[JOBS] if i.kind == "title"], ["Senior Analyst", "Analyst"]
        )
        with TemporaryDirectory() as tmp:
            doc = Document(get_template("template2").write(data, Path(tmp)))
            self.assertEqual(doc.tables[0].rows[1].cells[1].text, "")
            self.assertFalse(doc.element.xpath(".//w:tblHeader | .//w:cantSplit | .//w:trHeight"))


class PublicationTests(unittest.TestCase):
    def test_review_resume_and_multi_page_artifacts(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "resume.txt"
            duties = "\n".join(
                f"- Verified the complete source reconciliation for distinct delivery number {i}."
                for i in range(150)
            )
            path.write_text(
                "Morgan Example\nSenior Analyst\nProjects\nProject: Migration\n"
                "Duration: Mar 2026 to Mar 2025\n" + duties,
                encoding="utf8",
            )
            graph = build_graph(output_dir=root)
            config = {"configurable": {"thread_id": "review-test"}}
            result = graph.invoke({"file_path": str(path), "template_id": "template2"}, config)
            self.assertTrue(result["__interrupt__"])
            self.assertFalse(list(root.rglob("*.docx")))
            self.assertTrue(graph.invoke(Command(resume={"approved": True}), config)["__interrupt__"])
            correction = {"line 5": "Duration: Mar 2025 to Mar 2026"}
            done = graph.invoke(Command(resume={"approved": True, "corrected_payload": correction}), config)
            word = Path(done["output_docx_path"])
            self.assertEqual(word.name, "Morgan Example - Senior Analyst.docx")
            self.assertEqual(word.with_suffix(".pdf"), Path(done["output_pdf_path"]))
            doc = Document(word)
            self.assertEqual(sum(p.text == "Project Details:" for p in doc.paragraphs), 1)
            self.assertEqual(sum(p.text == "Key Contributions:" for p in doc.paragraphs), 1)
            self.assertTrue(any(p.text.endswith("number 149.") for p in doc.paragraphs))
            with ZipFile(word) as z:
                self.assertFalse(
                    any(b'TargetMode="External"' in z.read(n) for n in z.namelist() if n.endswith(".rels"))
                )
            with pdfium.PdfDocument(word.with_suffix(".pdf")) as pdf:
                pages = [p.get_textpage().get_text_bounded() for p in pdf]
                self.assertGreater(len(pages), 1)
                self.assertTrue(all("Morgan Example" in p and "2024 Coforge" in p for p in pages))
                self.assertEqual(sum("Key Contributions:" in p for p in pages), 1)
                self.assertTrue(all(len(p.split()) > 20 for p in pages))

    def test_registry_exposes_another_layout_and_worker_progress(self):
        with TemporaryDirectory() as tmp:
            settings = replace(Settings.load(), directory=Path(tmp))
            layout = get_template("template2")
            card = replace(layout.studio, public_id="template3", title="Template 3", min_files=2)
            with patch.dict(TEMPLATE_REGISTRY, template_3=replace(layout, studio=card)):
                app = create_app(settings)
                client = app.test_client()
                catalog = client.get("/api/session").json
                self.assertEqual(catalog["defaultTemplateId"], "template1")
                self.assertEqual(catalog["templates"][-1]["id"], "template3")
                self.assertEqual(catalog["templates"][-1]["minBatchSize"], 2)
                with client.get(catalog["templates"][-1]["thumbnail"]) as image:
                    self.assertEqual(image.status_code, 200)
                data = b"Example Candidate\nEducation\nBachelor of Science"
                batch = client.post("/api/batches", data={
                    "template_id": "template3",
                    "files": [(BytesIO(data), "one.txt"), (BytesIO(data), "two.txt")]
                }, headers={"Idempotency-Key": str(uuid4())}).json["id"]
                url = "/api/batches/" + batch
                store = app.extensions["batch_store"]
                self.assertEqual([r["status"] for r in client.get(url).json["progress"]], ["queued", "queued"])
                _, lease = store.claim()
                self.assertTrue(store.renew(batch, lease, 1))
                self.assertEqual(client.get(url).json["progress"][0]["status"], "processing")
                store.fail_slot(batch, lease, 1, "Could not read the source")
                store.renew(batch, lease, 2)
                self.assertEqual([r["status"] for r in client.get(url).json["progress"]],
                                 ["failed", "processing"])
                process_slot(store, batch, lease, 2, Path(tmp))
                result = client.get(url).json
                self.assertEqual((result["state"], result["template_id"]), ("partial", "template3"))
                self.assertTrue(result["files"][1]["preview_url"])

    def test_batch_selection_replay_isolation_and_links(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"STUDIO_REQUIRE_AUTH": "false"}):
            settings = replace(Settings.load(), directory=Path(tmp))
            app = create_app(settings)
            client = app.test_client()
            client.get("/api/session")
            store = app.extensions["batch_store"]
            key = str(uuid4())

            def submit(selection, count=5):
                files = [(BytesIO(b"broken"), "bad.docx")] + [
                    (BytesIO(b"Morgan Example\nEducation\nBSc"), "cv.txt") for _ in range(count - 1)
                ]
                return client.post(
                    "/api/batches",
                    headers={"Idempotency-Key": key},
                    data={"template_id": selection, "files": files},
                )

            self.assertEqual(submit("template2", 4).status_code, 422)
            self.assertEqual(submit("unknown").status_code, 422)
            response = submit("template2")
            self.assertEqual(response.status_code, 202)
            batch = response.json["id"]
            self.assertEqual(submit("template_2").json["id"], batch)
            self.assertEqual(submit("template1").status_code, 409)
            _, lease = store.claim()

            def finish(suffix, content, target, master, *, template_id):
                from resume_automation.studio.conversion import Result

                self.assertEqual(template_id, "template_2")
                w = target / "Morgan Example.docx"
                w.write_bytes(b"doc")
                p = w.with_suffix(".pdf")
                p.write_bytes(b"pdf")
                return Result(w, p, 0)

            with patch("resume_automation.studio.worker.convert", side_effect=finish):
                for slot in store.pending(batch):
                    process_slot(store, batch, lease, slot, Path(tmp) / "run")
            status = client.get(response.headers["Location"]).json
            self.assertEqual(
                (status["template_id"], status["state"], status["completed"]), ("template2", "partial", 4)
            )
            self.assertEqual(status["files"][0]["status"], "failed")
            for f in status["files"][1:]:
                self.assertEqual(client.get(f["preview_url"]).data, b"pdf")
                self.assertEqual(client.get(f["download_url"]).data, b"doc")
            self.assertEqual(
                len(ZipFile(BytesIO(client.get(response.headers["Location"] + "/archive").data)).namelist()),
                4,
            )
