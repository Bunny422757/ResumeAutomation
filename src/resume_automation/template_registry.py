"""Trusted layout definitions used by both document generation paths."""

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Generic, Protocol, Sequence, TypeVar

from .paths import MASTER_TEMPLATE
from .presentation import resume_filename
from .template2.render import write_document
from .template2.source import Evidence
from .template_engine import populate_coforge_document

DEFAULT_TEMPLATE_ID = "template_1"
TEMPLATE2_ID = "template_2"


@dataclass(frozen=True)
class StudioLayout:
    public_id: str
    title: str
    description: str
    thumbnail: str
    min_files: int = 1
    preview_pdf: str | None = None


def canonical_id(value):
    """Accept either the Studio identifier or the internal checkpoint identifier."""
    for template_id, template in TEMPLATE_REGISTRY.items():
        if template.studio and template.studio.public_id == value:
            return template_id
    return value


Resume = TypeVar("Resume")
RendererInput = TypeVar("RendererInput", contravariant=True)


class DocumentRenderer(Protocol[RendererInput]):
    def __call__(
        self,
        data: RendererInput,
        template_path: Path,
        output_path: Path,
        *,
        additional_details: Sequence[str],
    ) -> Path: ...


@dataclass(frozen=True)
class ResumeTemplate(Generic[Resume]):
    master: Path
    filename: Callable[[Resume], str]
    renderer: DocumentRenderer[Resume]
    evidence_mapper: Callable[[list[Evidence]], Resume] | None = None
    studio: StudioLayout | None = None
    export_cli_pdf: bool = False

    def write(self, data, folder, *, master=None, additional_details=()):
        destination = Path(folder) / self.filename(data)
        return self.renderer(
            data,
            self.master if master is None else master,
            destination,
            additional_details=additional_details,
        )


TEMPLATE_REGISTRY = {
    DEFAULT_TEMPLATE_ID: ResumeTemplate(
        master=MASTER_TEMPLATE,
        filename=resume_filename,
        renderer=populate_coforge_document,
        studio=StudioLayout(
            "template1",
            "Template 1",
            "Profile and project tables",
            "template-page.webp",
            preview_pdf="template-preview.pdf",
        ),
    ),
    TEMPLATE2_ID: ResumeTemplate(
        master=Path(__file__).with_name("resources") / "template2.docx",
        filename=resume_filename,
        renderer=write_document,
        studio=StudioLayout(
            "template2",
            "Template 2",
            "Coforge universal resume",
            "template2-page.webp",
            preview_pdf="template2-preview.pdf",
        ),
        export_cli_pdf=True,
    ),
}


def get_template(template_id: str) -> ResumeTemplate:
    try:
        return TEMPLATE_REGISTRY[canonical_id(template_id)]
    except KeyError as exc:
        raise ValueError(f"Unknown resume template: {template_id!r}") from exc
