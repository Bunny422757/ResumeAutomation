import logging
from dataclasses import dataclass
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

import pypdfium2 as pdfium

from ..extraction import extract_source
from ..preparation import prepare_resume
from ..template_registry import DEFAULT_TEMPLATE_ID, canonical_id, get_template
from .office import writer_export
from .sources import load_source
from .uploads import BatchError


@dataclass
class Result:
    document: Path
    preview: Path | None
    warnings: int


def published_document(folder):
    documents = [p for p in folder.glob("*.docx") if not p.name.startswith(("~$", ".~lock."))]
    return documents[0] if len(documents) == 1 else None


def render_preview(document, folder):
    preview = writer_export(document, folder, "pdf:writer_pdf_Export")
    with pdfium.PdfDocument(preview) as pdf:
        if not len(pdf):
            raise RuntimeError("PDF rendering produced an empty document.")
    return preview


def optional_preview(document, folder):
    try:
        # A short Writer profile path also works in deeply nested Windows batch slots.
        with TemporaryDirectory() as tmp:
            rendered = render_preview(document, Path(tmp))
            preview = Path(folder) / rendered.name
            copyfile(rendered, preview)
            return preview
    except Exception as exc:
        logging.getLogger(__name__).warning("Preview unavailable error_type=%s", type(exc).__name__)
        return None


def _render_evidence_document(suffix, content, folder, template_id):
    from ..pipeline import build_graph

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder) as tmp:
        source_file = Path(tmp) / ("source" + suffix)
        source_file.write_bytes(content)
        result = build_graph(output_dir=tmp).invoke(
            {"file_path": str(source_file), "template_id": canonical_id(template_id)},
            {"configurable": {"thread_id": "slot"}},
        )
        if result.get("__interrupt__"):
            raise BatchError("Review required. " + " ".join(result["flagged_issues"]))
        generated_pdf = Path(result["output_pdf_path"])
        generated_docx = Path(result["output_docx_path"])
        generated_pdf.replace(folder / generated_pdf.name)
        return generated_docx.replace(folder / generated_docx.name), 0


def render_document(suffix, content, folder, template=None, *, template_id=DEFAULT_TEMPLATE_ID, source_only=False):
    """Extract one upload and publish its Word document, returning the review warning count."""
    layout = get_template(template_id)
    if layout.evidence_mapper:
        return _render_evidence_document(suffix, content, folder, template_id)

    source = load_source(suffix, content)
    resume, additional_details, warnings = prepare_resume(source, None if source_only else extract_source)
    document = layout.write(
        resume,
        folder,
        master=template if canonical_id(template_id) == DEFAULT_TEMPLATE_ID else None,
        additional_details=additional_details,
    )
    return document, len(warnings)


def convert(suffix, content, folder, template=None, *, template_id=DEFAULT_TEMPLATE_ID, source_only=False):
    layout = get_template(template_id)
    document, warnings = render_document(suffix, content, folder, template, template_id=template_id,
                                         source_only=source_only)
    if layout.evidence_mapper:
        return Result(document, document.with_suffix(".pdf"), warnings)
    return Result(document, optional_preview(document, folder), warnings)
