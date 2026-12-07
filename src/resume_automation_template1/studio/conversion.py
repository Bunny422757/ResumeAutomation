import logging
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium

from ..coverage import source_coverage
from ..extraction import extract_source
from ..presentation import resume_filename
from ..schema import CoforgeResumeSchema
from ..template_engine import populate_coforge_document
from ..validation import verify
from .office import writer_export
from .sources import load_source
from .uploads import BatchError


@dataclass
class Result:
    document: Path
    preview: Path | None
    warnings: int


def render_preview(document, folder):
    preview = writer_export(document, folder, "pdf:writer_pdf_Export")
    with pdfium.PdfDocument(preview) as pdf:
        if not len(pdf):
            raise RuntimeError("PDF rendering produced an empty document.")
    return preview


def render_document(suffix, content, folder, template):
    source = load_source(suffix, content)
    data = CoforgeResumeSchema.model_validate(extract_source(source))
    additional_details = []
    coverage = source_coverage(data, source, repair=True, additional_details=additional_details)
    if not any(
        (data.profile_summary, data.projects, data.technical_skills, data.certifications, data.education,
         data.achievements, additional_details)
    ):
        raise BatchError("Insufficient resume content was recognized. Supply a clearer original.")
    warnings = verify(data, source, coverage)
    if not data.full_name.strip():
        data.full_name = "Candidate Profile"
    document = populate_coforge_document(data, template, folder / resume_filename(data), additional_details=additional_details)
    return document, len(warnings)


def convert(suffix, content, folder, template):
    document, warnings = render_document(suffix, content, folder, template)
    try:
        preview = render_preview(document, folder)
    except Exception as exc:
        logging.getLogger(__name__).warning("Preview unavailable error_type=%s", type(exc).__name__)
        preview = None
    return Result(document, preview, warnings)
