from hashlib import sha256
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import resume_automation_template1
from resume_automation.template2 import extraction as universal_extraction
from resume_automation.template2.gateway import configured_llm as universal_llm
from resume_automation_template1 import extraction as original_extraction
from resume_automation_template1.extraction import configured_llm as original_llm

from .test_pipeline import payload, router_json


class TemplateIsolationTests(TestCase):
    def test_template_one_snapshot_matches_9172635(self):
        # Digest of relative filenames and original Git blobs from commit
        # 9172635058d5bddeac66fbb8093c12ef8c077e09; works in shallow checkouts.
        expected = "533650ac955a9ee7bf62977ae98345c09d98b6f26568e6e0d1e7a692518a26f0"
        root = Path(resume_automation_template1.__file__).parent
        files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*")
                       if p.is_file() and "__pycache__" not in p.parts)
        digest = sha256()
        for name in files:
            content = (root / name).read_bytes()
            if name.endswith(".py"):
                content = content.replace(b"\r\n", b"\n")
            digest.update(name.encode() + b"\0" + sha256(content).digest())
        self.assertEqual(digest.hexdigest(), expected)

    @patch.dict("os.environ", {"API_KEY": "fixture", "MODEL_NAME": "original", "TEMPLATE2_MODEL_NAME": "universal"})
    def test_template_two_settings_are_private(self):
        self.assertEqual(original_llm().model, "original")
        self.assertEqual(universal_llm().model, "universal")

    def test_identical_ai_response_uses_each_templates_own_project_title_rules(self):
        data = payload()
        for project in data["projects"]:
            project.update(project_title="Customer Billing Platform", descriptive_title=True)
        evidence = "Org 3\nProject: ePay 2.0\nOrg 2\nOrg 1"
        for engine, expected in (
                (original_extraction, ["ePay 2.0", "Customer Billing Platform", "Customer Billing Platform"]),
                (universal_extraction, ["ePay 2.0", "", ""])):
            with self.subTest(engine=engine.__name__), patch.object(
                engine, "call_coforge_ai_studio", return_value=router_json(data)
            ):
                resume = engine.extract_source(engine.SourceDocument(evidence, []))
                self.assertEqual([project["project_title"] for project in resume["projects"]], expected)
