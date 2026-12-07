"""Word master, document styling and catalog configuration for Template 2."""

import os
import shutil
from pathlib import Path

from ..layouts import ResumeTemplate, StudioLayout

RESOURCES = Path(__file__).with_name("resources")


TEXT_FORMATS = {".txt", ".md", ".html", ".htm"}
WRITER_FORMATS = {".doc", ".odt", ".rtf"}


def setting(name, default=None):
    """Template-specific overrides take precedence over existing installation settings."""
    return os.getenv("TEMPLATE2_" + name, os.getenv(name, default))


def executable(setting, name, windows_path):
    value = os.getenv("TEMPLATE2_" + setting, os.getenv(setting)) or shutil.which(name)
    if not value and os.name == "nt":
        value = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / windows_path
    if not value or not Path(value).is_file():
        raise RuntimeError(f"Install {name} or set {setting} to its executable.")
    return str(value)


def filename(data):
    from .presentation import resume_filename

    return resume_filename(data)


def render(data, template_path, output_path, *, additional_details=()):
    from .render import write_document

    return write_document(data, template_path, output_path, additional_details=additional_details)


LAYOUT = ResumeTemplate(
    master=RESOURCES / "template2.docx",
    filename=filename,
    renderer=render,
    studio=StudioLayout(
        "template2",
        "Template 2",
        "Coforge universal resume",
        "template2-page.webp",
        preview_pdf="template2-preview.pdf",
        asset_directory=RESOURCES,
    ),
    export_cli_pdf=True,
)
