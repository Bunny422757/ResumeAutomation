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

from resume_automation.extraction import SourceDocument, extract_source
from resume_automation.pipeline import build_graph
from resume_automation.schema import CoforgeResumeSchema
from resume_automation.studio.app import create_app
from resume_automation.studio.config import Settings
from resume_automation.studio.conversion import render_document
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

from .test_pipeline import payload, router_json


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
        self.assertEqual(data.sections["Presentations"][0].rows[1], ["Sampling", "", "2021"])


class PublicationTests(unittest.TestCase):
    @patch("resume_automation.extraction.call_coforge_ai_studio")
    def test_corrected_structured_response_is_checked_against_original_evidence(self, gateway):
        source = b"Test Candidate\nProfessional Summary\nBuilds tools.\n"
        data = dict(payload(), email=None, phone=None, certifications=[], technical_skills={}, projects=[])
        gateway.side_effect = [router_json(dict(data, profile_summary=["Invented claim."])), router_json(data)]
        with TemporaryDirectory() as tmp:
            path, _ = render_document(".txt", source, Path(tmp), template_id="template2")
            self.assertIn("Builds tools.", [p.text for p in Document(path).paragraphs])
        self.assertEqual(gateway.call_count, 2)
        self.assertIn("Inspect profile_summary", gateway.call_args.args[0])

    @patch("resume_automation.extraction.call_coforge_ai_studio")
    def test_combined_domain_never_blocks_or_contaminates_either_master(self, gateway):
        description = "Bank Data Services exchanged Anti Money Laundering (AML) reports."
        duty = "Checked AML/CTF obligations and AUSTRAC/Regulatory requirements."
        composite = "Bank Data Services; Anti Money Laundering (AML); AML/CTF; AUSTRAC/Regulatory"
        source = (f"Test Candidate\nProject 1: Bank Reports\nRole: Analyst\n"
                  f"Projects Description: {description}\nResponsibilities:\n- {duty}\n"
                  "Project 2: Claims Review\nRole: Engineer\nDomain: Insurance")
        projects = [
            dict(project_title="Bank Reports", organization_name="", role="Analyst", description="",
                 duration="", descriptive_title=False, domain=composite, responsibilities=[duty]),
            dict(project_title="Claims Review", organization_name="", role="Engineer", description="",
                 duration="", descriptive_title=False, domain="Insurance", responsibilities=[]),
        ]
        gateway.return_value = router_json(dict(payload(), projects=projects, email=None, phone=None,
                                               profile_summary=[], certifications=[], technical_skills={}))
        with TemporaryDirectory() as tmp:
            for template in ("template1", "template2"):
                with self.subTest(template=template):
                    path, _ = render_document(".txt", source.encode(), Path(tmp) / template, template_id=template)
                    text = "\n".join(Document(path).element.body.xpath(".//w:t/text()"))
                    self.assertIn(description, text)
                    self.assertIn(duty, text)
                    self.assertNotIn(composite, text)
                    if template == "template2":
                        self.assertIn("Insurance", text)
        self.assertEqual(gateway.call_count, 2)

    @patch("resume_automation.extraction.call_coforge_ai_studio")
    def test_dated_roles_share_the_employer_header_and_keep_separate_duties(self, gateway):
        doc = Document()
        for line in ("Taylor Example", "Load, performance, and scalability testing.", "REST and SOAP API testing.",
                     "Functional, system, integration, regression, sanity, and UAT testing.",
                     "Experience", "Example Company | Kochi", "Promoted to Principal Engineer.",
                     "Principal Engineer | Mar 2026 – Sep 2026", "Led quality engineering.",
                     "Senior Engineer | May 2023 – Feb 2026", "Reviewed automation",
                     "code with the team."):
            doc.add_paragraph(line, style="List Bullet" if line.startswith(("Led ", "Reviewed ", "code ")) else None)
        source = BytesIO()
        doc.save(source)
        projects = [dict(organization_name="Example Company", employer="Example Company", location="Kochi",
                         project_title="", role=role, duration="", description="", descriptive_title=False,
                         responsibilities=[duty]) for role, duty in (
                             ("Senior Engineer", "Reviewed automation code with the team."),
                             ("Principal Engineer", "Led quality engineering."),
                         )]
        data = dict(payload(), full_name="Taylor Example", projects=projects, email=None, phone=None,
                    profile_summary=[], certifications=[], technical_skills={
                        "QA": ["Load testing", "system testing", "sanity testing", "REST API testing", "InventedTool"]})
        with TemporaryDirectory() as tmp:
            gateway.return_value = router_json(data)
            path, _ = render_document(".docx", source.getvalue(), Path(tmp), template_id="template2")
            paragraphs = [p.text for p in Document(path).paragraphs]
            self.assertEqual([p for p in paragraphs if p.startswith("Duration: ")],
                             ["Duration: Mar 2026 – Sep 2026", "Duration: May 2023 – Feb 2026"])
            self.assertEqual(paragraphs.count("Organization: Example Company"), 2)
            self.assertIn("QA: Load testing, system testing, sanity testing, REST API testing", paragraphs)
            self.assertLess(paragraphs.index("Led quality engineering."),
                            paragraphs.index("Reviewed automation code with the team."))
            projects[0]["responsibilities"] = ["Led quality engineering."]
            gateway.return_value = router_json(data)
            path, _ = render_document(".docx", source.getvalue(), Path(tmp), template_id="template2")
            paragraphs = [p.text for p in Document(path).paragraphs]
            self.assertEqual(paragraphs.count("Led quality engineering."), 1)
            self.assertGreater(paragraphs.index("Led quality engineering."), paragraphs.index("Role: Principal Engineer"))
            self.assertLess(paragraphs.index("Led quality engineering."), paragraphs.index("Role: Senior Engineer"))

    @patch("resume_automation.extraction.call_coforge_ai_studio")
    def test_project_list_under_role_preserves_titles_without_copying_the_employment_dates(self, gateway):
        source = ("Taylor Example\nEngineer | Provider | Jan 2020 – Dec 2022\n- Client: Shop Ltd\n"
                  "Projects:\n- Billing – Replace the ledger\n- Claims – Migrate old records\n"
                  "Responsibilities:\n- Tested billing and claims.\nAnalyst | Provider | Jan 2019 – Dec 2019\n"
                  "- Client: Shop Ltd\nProjects:\n- Retail – Analyse invoices\nResponsibilities:\n"
                  "- Analysed retail invoices.")
        projects = [dict(organization_name="Shop Ltd", client="Shop Ltd", employer="Provider",
                         project_title=name, role=role, duration="Jan 2020 – Dec 2022", description="",
                         descriptive_title=False, responsibilities=[])
                    for name, role in (("Billing", "Engineer"), ("Claims", "Engineer"), ("Retail", "Analyst"))]
        gateway.return_value = router_json(dict(payload(), full_name="Taylor Example", projects=projects,
                                                email=None, phone=None, certifications=[], profile_summary=[],
                                                technical_skills={}))
        with TemporaryDirectory() as tmp:
            path, _ = render_document(".txt", source.encode(), Path(tmp), template_id="template2")
            paragraphs = [p.text for p in Document(path).paragraphs]
        self.assertEqual(paragraphs.count("Duration: "), 3)
        self.assertIn("Project 2: Claims – Migrate old records", paragraphs)
        self.assertEqual(paragraphs.count("Analysed retail invoices."), 1)
        self.assertLess(paragraphs.index("Project 3: Retail – Analyse invoices"),
                        paragraphs.index("Analysed retail invoices."))

    @patch("resume_automation.extraction.call_coforge_ai_studio")
    def test_client_above_repeated_project_headers_and_year_only_dates(self, gateway):
        source = ("Taylor Example\nExample Bank\nProject: First | Role: Test Lead\nDuration: Year 2019-2020\n"
                  "Project Responsibilities:\n- Built the first suite.\nExample Bank\n"
                  "Project: Second | Role: Test Lead\nDuration: Year 2023- 2026\n"
                  "Project Responsibilities:\n- Built the second suite.")
        projects = [dict(organization_name="Example Bank", client="Example Bank", project_title=name,
                         role="Test Lead", duration="", description="", descriptive_title=False,
                         responsibilities=[]) for name in ("First", "Second")]
        gateway.return_value = router_json(dict(payload(), full_name="Taylor Example", projects=projects,
                                                email=None, phone=None, certifications=[], profile_summary=[],
                                                technical_skills={}))
        with TemporaryDirectory() as tmp:
            path, _ = render_document(".txt", source.encode(), Path(tmp), template_id="template2")
            paragraphs = [p.text for p in Document(path).paragraphs]
        self.assertEqual(paragraphs.count("Client: Example Bank"), 2)
        self.assertIn("Project 1: Second", paragraphs)
        self.assertIn("Duration: Year 2023- 2026", paragraphs)
        self.assertLess(paragraphs.index("Built the second suite."), paragraphs.index("Built the first suite."))

    @patch("resume_automation.extraction.call_coforge_ai_studio")
    def test_numbered_project_boundaries_dates_and_contributions(self, gateway):
        from resume_automation.extraction import _repair_pdf_bullet_wraps

        raw = ("Taylor Example\nEmployment History\nProvider | Jan 2020 - Present\n"
               "PROJECT 1 – Older\nOrganization: Provider\nRole: Engineer\nDuration: Jan 2021 - Dec 2021\n"
               "Roles & Responsibilities\n• Tested older releases.\n"
               "PROJECT 2 – Newer\nOrganization: Provider\nRole: Engineer\nDuration: Mar 2024 - Present\n"
               "Roles & Responsibilities\n• Checked current\nreleases.\n"
               "PROJECT 3 – Parallel\nOrganization: Provider\nDuration: Mar 2024 - Present\n"
               "PROJECT 4 – Undated\nOrganization: Provider\n"
               "ADDITIONAL AUTOMATION EXPERIENCE\n• Mentored trainees.")
        projects = [dict(organization_name="Provider", role="", project_title=f"PROJECT {n} – {title}",
                         duration="Jan 2021 - Dec 2021", responsibilities=[], descriptive_title=False,
                         description="Provider", client="Provider")
                    for n, title in [(3, "Parallel"), (1, "Older"), (4, "Undated"), (2, "Newer")]]
        projects[1]["responsibilities"] = ["Tested older releases. PROJECT 2 – Newer", "Mentored trainees."]
        data = dict(payload(), full_name="Taylor Example", projects=projects, technical_skills={},
                    email=None, phone=None, certifications=[], profile_summary=[])
        gateway.return_value = router_json(data)
        source = _repair_pdf_bullet_wraps(raw)
        with TemporaryDirectory() as tmp:
            word, _ = render_document(".txt", source.encode(), Path(tmp), template_id="template2")
            paragraphs = [p.text for p in Document(word).paragraphs]
        self.assertEqual([p for p in paragraphs if p.startswith("Project ") and p[8:9].isdigit()],
                         ["Project 1: Newer", "Project 2: Parallel", "Project 3: Older", "Project 4: Undated"])
        self.assertEqual([p for p in paragraphs if p.startswith("Duration:")],
                         ["Duration: Mar 2024 – Present"] * 2 + ["Duration: Jan 2021 – Dec 2021", "Duration: "])
        self.assertEqual(paragraphs.count("Checked current releases."), 1)
        self.assertEqual(paragraphs.count("Tested older releases."), 1)
        self.assertEqual(paragraphs.count("Key Contributions:"), 2)
        self.assertFalse(any("Mentored trainees" in p or p == "Client: Provider" for p in paragraphs))

    def test_unsupported_facts_are_excluded_from_studio_and_still_flagged_for_manual_review(self):
        source = "Test Candidate\nProject 1: Migration\nRole: Engineer\nDuration: Jan 2021 - Dec 2021"
        project = dict(project_title="Migration", organization_name="", role="Engineer",
                       duration="Jan 2021 - Dec 2021", responsibilities=["Invented achievement."])
        data = dict(payload(), email=None, phone=None, profile_summary=[], certifications=[],
                    technical_skills={}, projects=[project])
        with TemporaryDirectory() as tmp, patch("resume_automation.studio.conversion.extract_source",
                                                return_value=data):
            root = Path(tmp)
            document, _ = render_document(".txt", source.encode(), root, template_id="template2")
            paragraphs = [p.text for p in Document(document).paragraphs]
            self.assertIn("Project 1: Migration", paragraphs)
            self.assertIn("Role: Engineer", paragraphs)
            self.assertNotIn("Invented achievement.", paragraphs)
            path = root / "source.txt"
            path.write_text(source, encoding="utf8")
            graph = build_graph(output_dir=root, extractor=lambda _: data)
            config = {"configurable": {"thread_id": "unsupported"}}
            self.assertTrue(graph.invoke({"file_path": str(path)}, config)["__interrupt__"])
            self.assertTrue(graph.invoke(Command(resume={"approved": True}), config)["__interrupt__"])
            self.assertEqual(list(root.glob("**/*.docx")), [document])

    def test_only_sections_with_displayable_details_are_rendered(self):
        data = payload()
        data.update(profile_summary=["https://example.com"], certifications=[" "],
                    technical_skills={}, education=["Bachelor of Science"], achievements=[],
                    projects=[dict(project_title="", organization_name="", role="", location="Pune",
                                   responsibilities=[])])
        with TemporaryDirectory() as tmp:
            layout = get_template("template2")
            resume = CoforgeResumeSchema.model_validate(data)
            doc = Document(layout.write(resume, Path(tmp)))
            self.assertEqual([p.text for p in doc.paragraphs], ["Education:", "Bachelor of Science"])
            doc = Document(layout.write(resume, Path(tmp), additional_details=["Reviewed the migration."]))
            self.assertEqual([p.text for p in doc.paragraphs],
                             ["Projects Details:", "Reviewed the migration.", "Education:", "Bachelor of Science"])

    def test_review_resume_and_multi_page_artifacts(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "resume.txt"
            data = payload()
            project = data["projects"][0]
            project.update(role="Senior Analyst", project_title="Migration", employer="Example Ltd",
                           client="Retail Client", domain="Retail", location="Pune", environment="Python",
                           responsibilities=[f"Verified the source reconciliation for delivery number {i}."
                                             for i in range(150)])
            project["contribution_groups"] = [{"heading": "Quality Checks", "items": project["responsibilities"][-2:]}]
            data.update(full_name="Morgan Example", projects=[project])
            data["confidence_score"] = 0.85
            path.write_text("Morgan Example\ncandidate@example.org\n555-0102\nBuilds tools.\nPython\nCertificate A\n"
                            "Project: Migration\nOrg 3\nEmployer: Example Ltd\nClient: Retail Client\n"
                            "Senior Analyst\nRetail\nPune\nPython\nJanuary 2023 to March 2023\nReviewed data.\nQuality Checks\n" +
                            "\n".join("- " + text for text in project["responsibilities"]), encoding="utf8")
            graph = build_graph(output_dir=root, extractor=lambda _: data)
            config = {"configurable": {"thread_id": "review-test"}}
            result = graph.invoke({"file_path": str(path), "template_id": "template2"}, config)
            self.assertTrue(result["__interrupt__"])
            self.assertFalse(list(root.rglob("*.docx")))
            done = graph.invoke(Command(resume={"approved": True, "corrected_payload": data}), config)
            word = Path(done["output_docx_path"])
            self.assertEqual(word.name, "Morgan Example - Senior Analyst.docx")
            self.assertEqual(word.with_suffix(".pdf"), Path(done["output_pdf_path"]))
            doc = Document(word)
            self.assertEqual(sum(p.text == "Projects Details:" for p in doc.paragraphs), 1)
            self.assertEqual(sum(p.text == "Key Contributions:" for p in doc.paragraphs), 1)
            self.assertTrue(any(p.text.endswith("number 149.") for p in doc.paragraphs))
            self.assertEqual([p.text for p in doc.paragraphs if p.style.name == "Coforge Section"],
                             ["Professional Summary:", "CERTIFICATIONS", "TECHNICAL SKILLS", "Projects Details:"])
            self.assertEqual([p.text for p in doc.paragraphs if p.style.name == "Coforge Metadata"],
                             ["Client: Retail Client", "Organization: Example Ltd", "Role: Senior Analyst",
                              "Duration: Jan 2023 – Mar 2023", "Domain: Retail", "Environment: Python"])
            self.assertEqual(sum(p.text == project["responsibilities"][-1] for p in doc.paragraphs), 1)
            self.assertNotIn("Quality Checks", [p.text for p in doc.paragraphs])
            self.assertFalse(doc.tables)
            starts = doc.element.xpath(".//w:bookmarkStart/@w:id")
            self.assertEqual(len(starts), len(set(starts)))
            self.assertEqual(starts, doc.element.xpath(".//w:bookmarkEnd/@w:id"))
            with ZipFile(word) as z, ZipFile(get_template("template2").master) as reference:
                for part in ("word/styles.xml", "word/numbering.xml", "word/footer1.xml", "word/media/image1.png"):
                    self.assertEqual(z.read(part), reference.read(part))
                self.assertNotIn(b"[Client Name]", z.read("word/document.xml"))
            with pdfium.PdfDocument(word.with_suffix(".pdf")) as pdf:
                pages = [p.get_textpage().get_text_bounded() for p in pdf]
                self.assertGreater(len(pages), 1)
                self.assertIn("Morgan Example", pages[0])
                self.assertTrue(all("Morgan Example" not in p for p in pages[1:]))
                self.assertTrue(all("2024 Coforge" in p and "Location:" not in p for p in pages))
                self.assertEqual(sum("Key Contributions:" in p for p in pages), 1)
                self.assertTrue(all(len(p.split()) > 20 for p in pages))

    def test_each_project_has_one_ordered_list_when_it_has_contributions(self):
        data = payload()
        first, second, third = data["projects"]
        first.update(responsibilities=["Roles & Responsibilities:", "Reviewed releases.", "Ran tests."],
                     contribution_groups=[
                         {"heading": "Automation", "items": ["• ran   tests", "Built a test suite."]},
                         {"heading": "Project Responsibilities", "items": ["Reviewed releases.", "Tracked defects."]},
                     ])
        second.update(responsibilities=[], contribution_groups=[
            {"heading": "Release duties", "items": ["Reviewed releases."]}])
        third.update(responsibilities=["Key Contributions:"], contribution_groups=[])
        with TemporaryDirectory() as tmp:
            path = get_template("template2").write(CoforgeResumeSchema.model_validate(data), Path(tmp))
            actual = [(p.style.name, p.text) for p in Document(path).paragraphs
                      if p.style.name in ("Coforge Project", "Coforge Subheading", "Coforge Bullet")]
        projects = actual[next(i for i, (style, _) in enumerate(actual) if style == "Coforge Project"):]
        self.assertEqual(projects, [
            ("Coforge Project", "Project 1: Project 3"), ("Coforge Subheading", "Key Contributions:"),
            ("Coforge Bullet", "Reviewed releases."), ("Coforge Bullet", "Ran tests."),
            ("Coforge Bullet", "Built a test suite."), ("Coforge Bullet", "Tracked defects."),
            ("Coforge Project", "Project 2: Project 2"), ("Coforge Subheading", "Key Contributions:"),
            ("Coforge Bullet", "Reviewed releases."), ("Coforge Project", "Project 3: Project 1"),
        ])

    def test_recover_work_items_from_separate_source_headings(self):
        data = payload()
        project = data["projects"][0]
        project.update(project_title="Warehouse Migration", responsibilities=["Built the staging tables."])
        data["projects"] = [project]
        source = ("Test Candidate\ncandidate@example.org\n555-0102\nBuilds tools.\nPython\nCertificate A\n"
                  "Project: Warehouse Migration\nClient: Org 3\nEngineer\nJanuary 2023 to March 2023\nReviewed data.\n"
                  "Roles & Responsibilities:\n- Built the staging tables.\n"
                  "Project Deliverables:\n- Delivered the release checklist.\n"
                  "Key Contributions:\n- Validated the migration.")
        with TemporaryDirectory() as tmp, patch("resume_automation.studio.conversion.extract_source",
                                                return_value=data):
            path, _ = render_document(".txt", source.encode(), Path(tmp), template_id="template2")
            paragraphs = [p.text for p in Document(path).paragraphs]
        start = paragraphs.index("Key Contributions:")
        self.assertEqual(paragraphs[start:], ["Key Contributions:", "Built the staging tables.",
                                             "Delivered the release checklist.", "Validated the migration."])

    def test_one_through_five_deliver_word_files_even_without_pdf(self):
        with TemporaryDirectory() as tmp, patch("resume_automation.studio.conversion.extract_source",
                                               return_value=dict(payload(), projects=[], email=None, phone=None, profile_summary=[], certifications=[])), patch(
                "resume_automation.studio.conversion.render_preview", side_effect=RuntimeError):
            app = create_app(replace(Settings.load(), directory=Path(tmp)))
            client = app.test_client()
            card = next(t for t in client.get("/api/session").json["templates"] if t["id"] == "template2")
            self.assertEqual((card["minBatchSize"], card["maxBatchSize"]), (1, 5))
            store = app.extensions["batch_store"]
            for count in range(1, 6):
                with self.subTest(count=count):
                    response = client.post("/api/batches", headers={"Idempotency-Key": str(uuid4())},
                                           data={"template_id": "template2", "files": [
                                               (BytesIO(b"Test Candidate\nPython"), "resume.txt") for _ in range(count)]})
                    self.assertEqual(response.status_code, 202)
                    batch, lease = store.claim()
                    for slot in store.pending(batch):
                        store.renew(batch, lease, slot)
                        process_slot(store, batch, lease, slot, Path(tmp) / batch)
                    status = client.get(response.headers["Location"]).json
                    self.assertEqual(status["completed"], count)
                    for item in status["files"]:
                        word = Document(BytesIO(client.get(item["download_url"]).data))
                        self.assertIn("TECHNICAL SKILLS", [p.text for p in word.paragraphs])

    @patch("resume_automation.extraction.call_coforge_ai_studio")
    def test_distributed_skills_and_project_metadata(self, gateway):
        data = payload()
        data["projects"] = [dict(data["projects"][0], project_title="Warehouse Migration")]
        data["technical_skills"] = {"Streaming": ["Kafka"]}
        gateway.return_value = router_json(data)
        source = SourceDocument("Built event streams with Kafka.\nCore Competencies\n"
                                "| Category | Tools |\n| Programming Languages | Python, SQL |\n"
                                "Education\nBachelor of Science\nProject: Warehouse Migration\n"
                                "Client: Shop Ltd\nOrganization: Delivery Ltd\nLocation: Pune\n"
                                "Environment: AWS (EC2, S3), python\nDatabaseS\nSnowflake\n"
                                "KEY ACHIEVEMENTS\nWon a prize.", [],
                                "Testing tools: Playwright, SQL | Tech Stack: Redis\n"
                                "Key Skills & Tools\nDocker\nInterpersonal Skills\nPublic speaking")
        result = extract_source(source)
        skills = [x for values in result["technical_skills"].values() for x in values]
        self.assertCountEqual(skills, ["Kafka", "Python", "SQL", "AWS (EC2, S3)", "Snowflake",
                                       "Playwright", "Redis", "Docker"])
        project = result["projects"][0]
        self.assertEqual((project["client"], project["employer"], project["location"]),
                         ("Shop Ltd", "Delivery Ltd", "Pune"))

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
                with patch("resume_automation.studio.conversion.extract_source", return_value=dict(
                        payload(), full_name="Example Candidate", projects=[], certifications=[], profile_summary=[],
                        technical_skills={}, education=["Bachelor of Science"], email=None, phone=None)):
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

            self.assertEqual(submit("template2", 6).status_code, 422)
            self.assertEqual(submit("unknown").status_code, 422)
            response = submit("template2")
            self.assertEqual(response.status_code, 202)
            batch = response.json["id"]
            self.assertEqual(submit("template_2").json["id"], batch)
            self.assertEqual(submit("template1").status_code, 409)
            _, lease = store.claim()

            def finish(suffix, content, target, master, *, template_id, source_only=False):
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
