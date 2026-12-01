import subprocess
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium

from ..coverage import source_coverage
from ..extraction import extract_source
from ..schema import CoforgeResumeSchema
from ..template_engine import populate_coforge_document
from ..validation import verify
from .config import executable
from .sources import load_source
from .uploads import BatchError


@dataclass
class Result:
    document: Path
    preview: Path
    warnings: int


def render_preview(document, folder):
    office = executable("SOFFICE_BIN", "soffice", "LibreOffice/program/soffice.com")
    result = subprocess.run(
        [
            office,
            "-env:UserInstallation=" + (folder / "office").resolve().as_uri(),
            "--headless",
            "--convert-to",
            "pdf:writer_pdf_Export",
            "--outdir",
            str(folder),
            str(document),
        ],
        capture_output=True,
        timeout=80,
        check=False,
    )
    preview = folder / (document.stem + ".pdf")
    if result.returncode or not preview.is_file():
        raise RuntimeError("PDF rendering failed.")
    with pdfium.PdfDocument(preview) as pdf:
        if not len(pdf):
            raise RuntimeError("PDF rendering produced an empty document.")
    return preview


def render_document(suffix, content, folder, template):
    source = load_source(suffix, content)
    data = CoforgeResumeSchema.model_validate(extract_source(source))
    coverage = source_coverage(data, source, repair=True)
    if coverage:
        raise BatchError(
            "Source content could not be matched to a project. Check the project headings and retry."
        )
    if not data.full_name.strip() or not any(
        (data.profile_summary, data.projects, data.technical_skills, data.certifications)
    ):
        raise BatchError("Insufficient resume content was recognized. Supply a clearer original.")
    warnings = verify(data, source, coverage)
    document = populate_coforge_document(data, template, folder / "coforge.docx")
    return document, len(warnings)


def convert(suffix, content, folder, template):
    document, warnings = render_document(suffix, content, folder, template)
    return Result(document, render_preview(document, folder), warnings)
