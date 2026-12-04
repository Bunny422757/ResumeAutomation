"""Trusted layout definitions used by both document generation paths."""

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Generic, Protocol, Sequence, TypeVar

from .paths import MASTER_TEMPLATE
from .presentation import resume_filename
from .template2.mapping import filename as template2_filename
from .template2.mapping import map_resume
from .template2.render import write_document
from .template2.source import Evidence
from .template_engine import populate_coforge_document

DEFAULT_TEMPLATE_ID = "template_1"
TEMPLATE2_ID = "template_2"


def canonical_id(value):
    return {"template1": DEFAULT_TEMPLATE_ID, "template2": TEMPLATE2_ID}.get(value, value)


Resume = TypeVar("Resume")
RendererInput = TypeVar("RendererInput", contravariant=True)


class DocumentRenderer(Protocol[RendererInput]):
    def __call__(self, data: RendererInput, template_path: Path, output_path: Path,
                 *, additional_details: Sequence[str]) -> Path: ...


@dataclass(frozen=True)
class ResumeTemplate(Generic[Resume]):
    master: Path
    filename: Callable[[Resume], str]
    renderer: DocumentRenderer[Resume]
    evidence_mapper: Callable[[list[Evidence]], Resume] | None = None

    def write(self, data, folder, *, master=None, additional_details=()):
        destination = Path(folder) / self.filename(data)
        return self.renderer(data, self.master if master is None else master, destination,
                             additional_details=additional_details)


TEMPLATE_REGISTRY = {
    DEFAULT_TEMPLATE_ID: ResumeTemplate(MASTER_TEMPLATE, resume_filename, populate_coforge_document),
    TEMPLATE2_ID: ResumeTemplate(Path(__file__).with_name("resources") / "template2.docx",
                                 template2_filename, write_document, map_resume),
}


def get_template(template_id: str) -> ResumeTemplate:
    try:
        return TEMPLATE_REGISTRY[canonical_id(template_id)]
    except KeyError as exc:
        raise ValueError(f"Unknown resume template: {template_id!r}") from exc
