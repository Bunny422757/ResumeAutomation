"""Read a source file and turn the gateway response into a validated resume."""

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from html import unescape
from pathlib import Path
from threading import Lock

import requests  # noqa: F401 - older integrations patch extraction.requests
from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from pydantic import ValidationError

# Older integrations import the gateway and evidence helpers from this module.
from .gateway import (  # noqa: F401
    API_URL,
    EXTRACTION_INSTRUCTIONS,
    RESUME_RESPONSE_SCHEMA,
    Captions,
    CustomLLM,
    GatewayOutputError,
    call_coforge_ai_studio,
    configured_llm,
    request_captions,
)
from .overviews import NUMBERED_PROJECT, RESPONSIBILITIES, SECTION_END, Section, word_sections
from .project_metadata import (  # noqa: F401
    overview_evidence,
    overview_records,
    project_blocks,
    project_timelines,
    recover_project_metadata,
)
from .schema import CoforgeResumeSchema, ProjectBlock, SkillCategory
from .skill_lists import is_skill_heading, recover_skill_lists

SYSTEM = EXTRACTION_INSTRUCTIONS
schema = RESUME_RESPONSE_SCHEMA


def validation_paths(error):
    known = (
        CoforgeResumeSchema.model_fields.keys()
        | ProjectBlock.model_fields.keys()
        | SkillCategory.model_fields.keys()
    )
    return sorted(
        {
            ".".join(str(part) for part in item["loc"] if isinstance(part, int) or part in known)
            for item in error.errors(include_input=False)
        }
    )


@dataclass
class SourceDocument:
    text: str
    warnings: list[str]
    pdf_text: str = ""
    tables: tuple[Section, ...] = ()


@lru_cache(maxsize=1)
def get_converter():
    from docling.document_converter import DocumentConverter

    return DocumentConverter()


_conversion_lock = Lock()


_PDF_BULLET = re.compile(r"^(?:[\uf076\uf0a7\uf0b7•●▪◦⁃➢]|o(?=\s)|[-*–—−])\s*(.+)$")
_PDF_NUMBER = re.compile(r"^(\d+[.)])(?!\d|[xX]\b)\s*(\S.*)$")
_PDF_HEADINGS = {
    "profilesummary",
    "professionalsummary",
    "careersummary",
    "executivesummary",
    "skill",
    "skills",
    "technicalskills",
    "keyskills",
    "coreskills",
    "professionalexperience",
    "workexperience",
    "employmenthistory",
    "experience",
    "education",
    "certification",
    "certifications",
    "projects",
    "references",
    "projectoverview",
    "projectdescription",
    "overview",
    "description",
    "responsibilities",
    "keyresponsibilities",
    "duties",
    "achievements",
    "tools",
    "technologies",
    "methodology",
    "methodologies",
    "role",
    "client",
    "duration",
    "period",
    "position",
    "environment",
    "majorprojectsummary",
    "rolesresponsibilities",
    "accolades",
}
_PDF_LABEL = re.compile(
    r"^(?:role|client(?: name)?|project(?: name| title)?|description|overview|"
    r"(?:(?:key|project) )?responsibilities|duties|achievements|duration|period|position|"
    r"environment|technical skills|key skills|tools(?:\s*(?:&|and)\s*technologies)?|"
    r"projects? (?:description|overview|summary)|domain|technologies\s*(?:&|and)\s*tools|"
    r"methodologies|education|certifications?)\s*[:|]\s*",
    re.I,
)


def _repair_pdf_bullet_wraps(text: str) -> str:
    lines = []
    current_bullet: int | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            lines.append("")
            current_bullet = None
            continue
        numbered = _PDF_NUMBER.match(line)
        if numbered:
            lines.append(f"{numbered[1]} {numbered[2]}")
            current_bullet = len(lines) - 1
            continue
        bullet = _PDF_BULLET.match(line)
        if bullet:
            lines.append("• " + bullet[1].strip())
            current_bullet = len(lines) - 1
            continue
        heading = re.sub(r"[^a-z]", "", line.casefold())
        if (
            current_bullet is not None
            and heading not in _PDF_HEADINGS
            and not NUMBERED_PROJECT.match(line)
            and not SECTION_END.fullmatch(line)
            and not _PDF_LABEL.match(line)
            and not re.fullmatch(RESPONSIBILITIES, line.rstrip(" :"), re.I)
            and not is_skill_heading(line.rstrip(":"))
            and not re.match(r"^[\w &/()-]{1,40}\s*:|^.{1,100}\bexperience\s*:", line, re.I)
        ):
            lines[current_bullet] += " " + line
            continue
        lines.append(line)
        current_bullet = None
    return "\n".join(lines)


def _is_missing_huggingface_model(error: Exception) -> bool:
    seen = set()
    current = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if (
            type(current).__module__ == "huggingface_hub.errors"
            and type(current).__name__ == "LocalEntryNotFoundError"
        ):
            return True
        current = current.__cause__ or current.__context__
    return False


def join_pdf_pages(pages: list[str]) -> str:
    """Drop repeated running headers and footers between pages before joining bullet text."""
    rows = [page.strip().splitlines() for page in pages]
    for edge in (0, -1):
        seen = set()
        for lines in rows:
            if not lines:
                continue
            value = lines[edge].strip()
            if value in seen and (" | " in value or re.search(r"\bpage\s+\d+\b", value, re.I)):
                lines.pop(edge)
            seen.add(value)
    return "\n\n".join("\n".join(lines) for lines in rows)


def _read_pdf_text(path: Path) -> str:
    import pypdfium2

    with _conversion_lock, pypdfium2.PdfDocument(path) as pdf:
        return join_pdf_pages([page.get_textpage().get_text_bounded() for page in pdf])


def _load_pdf_without_docling(path: Path, model_error: Exception) -> SourceDocument:
    import pypdfium2

    try:
        pdf_text = _repair_pdf_bullet_wraps(_read_pdf_text(path))
    except pypdfium2.PdfiumError as exc:
        message = f"Docling could not download its model and local text extraction failed for {path.name}."
        raise ValueError(message) from exc
    if not pdf_text.strip():
        raise ValueError(
            f"Docling could not download its model and {path.name} has no extractable text. "
            "Scanned PDFs require Docling model access."
        ) from model_error
    warning = (
        "Docling's layout model was unavailable; extracted the PDF text locally. "
        "Review the generated resume for layout-related omissions."
    )
    return SourceDocument("", [warning], pdf_text)


def load_source_with_docling(path: Path) -> SourceDocument:
    from .studio.config import TEXT_FORMATS, WRITER_FORMATS
    from .studio.sources import load_source

    if path.suffix.lower() in TEXT_FORMATS | WRITER_FORMATS:
        return load_source(path.suffix.lower(), path.read_bytes())
    # Share local models across batch workers while gateway requests run concurrently.
    try:
        with _conversion_lock:
            result = get_converter().convert(path, raises_on_error=False)
            status = result.status.value
            if status not in {"success", "partial_success"}:
                raise ValueError(f"Docling conversion failed for {path.name} ({status}).")
            markdown = result.document.export_to_markdown()
    except Exception as exc:
        if isinstance(exc, ModuleNotFoundError) and exc.name == "docling":
            return load_source(path.suffix.lower(), path.read_bytes())
        if path.suffix.lower() != ".pdf" or not _is_missing_huggingface_model(exc):
            raise
        return _load_pdf_without_docling(path, exc)
    if not markdown.strip():
        raise ValueError(f"Docling produced empty Markdown for {path.name}.")
    warnings = [f"Docling: {error.error_message}" for error in result.errors]
    if status == "partial_success":
        warnings.append("Docling converted only part of the document. Inspect the original.")
    tables = ()
    if path.suffix.lower() == ".docx":
        # Docling can log skipped DrawingML without marking the conversion partial.
        doc = Document(path)
        tables = word_sections(doc)
        roots = [doc.element.body] + [
            rel.target_part.element for rel in doc.part.rels.values() if rel.reltype in (RT.HEADER, RT.FOOTER)
        ]
        # Candidate contact information can live exclusively in a Word header or text box.
        paragraphs = [p for root in roots[1:] for p in root.xpath(".//w:p")]
        paragraphs.extend(roots[0].xpath(".//w:txbxContent//w:p"))
        extra = ["".join(p.xpath(".//w:t/text()")).strip() for p in paragraphs]
        missing = dict.fromkeys(line for line in extra if line and line not in markdown)
        if missing:
            markdown = "\n".join(missing) + "\n\n" + markdown
        if any(root.xpath(".//w:drawing | .//w:pict") for root in roots):
            warnings.append("Inspect embedded Word graphics for additional resume content.")
    pdf_text = ""
    if path.suffix.lower() == ".pdf":
        import pypdfium2

        try:
            pdf_text = _repair_pdf_bullet_wraps(_read_pdf_text(path))
        except pypdfium2.PdfiumError:
            warnings.append("Could not read the PDF text layer to cross-check project metadata.")
    return SourceDocument(unescape(markdown), warnings, pdf_text, tables)


def invalid_title(title: str, project: ProjectBlock, skills: set[str]) -> bool:
    key = title.strip().casefold()
    # Geographic qualifications often appear on the same line as the client.
    unqualified = re.sub(r"\s*\([^()]*\)\s*$", "", key)
    organization = project.organization_name.strip().casefold()
    return (
        not key
        or key in skills
        or key in {project.role.strip().casefold(), organization}
        or (bool(organization) and unqualified == organization)
        or all(item.strip() in skills for item in re.split(r"[,;/|]", key))
    )


def repair_titles(resume: CoforgeResumeSchema, source: SourceDocument) -> None:
    skills = {item.casefold() for items in resume.technical_skills.values() for item in items}
    for project, block, native in zip(
        resume.projects,
        project_blocks(resume.projects, source.text),
        project_blocks(resume.projects, source.pdf_text),
    ):
        title = project.project_title
        explicit = any(NUMBERED_PROJECT.match(line) or re.match(
            r"^(?:name of the project|project(?: name| title)?|title)\s*[:|]", line, re.I
        ) for line in (block + "\n" + native).splitlines() if title and title.casefold() in line.casefold())
        if not explicit and (project.descriptive_title or invalid_title(title, project, skills)):
            project.project_title = ""
        project.descriptive_title = False


def parse_gateway_resume(content: str, source: SourceDocument) -> CoforgeResumeSchema:
    try:
        raw = json.loads(content)
    except json.JSONDecodeError as exc:
        raise GatewayOutputError("Router response did not contain the requested bare JSON object.") from exc
    if not isinstance(raw, dict) or set(schema["required"]) - raw.keys():
        raise GatewayOutputError("Incomplete resume JSON from Coforge AI Studio.")
    if not isinstance(raw["technical_skills"], list):
        raise GatewayOutputError("Expected an array of skill categories.")
    skills = {}
    for entry in raw["technical_skills"]:
        group = SkillCategory.model_validate(entry)
        skills.setdefault(group.category, []).extend(group.items)
    recover_skill_lists(skills, source.text)
    recover_skill_lists(skills, source.pdf_text)
    raw["technical_skills"] = skills
    # Some gateway models encode an absent or single experience phrase as a list.
    # Multiple distinct claims still require validation and structured re-extraction.
    experience = raw["total_experience"]
    if experience is None or experience == []:
        raw["total_experience"] = ""
    elif isinstance(experience, list) and len(experience) == 1 and isinstance(experience[0], str):
        raw["total_experience"] = experience[0]
    resume = CoforgeResumeSchema.model_validate(raw)
    # Older gateway responses used the original seven project fields.
    required_project = {
        "organization_name",
        "project_title",
        "descriptive_title",
        "role",
        "duration",
        "description",
        "responsibilities",
    }
    if any(required_project - project.model_fields_set for project in resume.projects):
        raise GatewayOutputError("Incomplete project JSON from Coforge AI Studio.")
    return resume


def extract_source(source: SourceDocument, *, corrections=()) -> dict:
    evidence = source.text
    if source.pdf_text.strip():
        evidence += "\n\nPDF text layer (same resume):\n" + source.pdf_text
    prompt = evidence
    if corrections:
        findings = "\n".join(corrections)[:3000]
        prompt = ("Re-extract the complete resume. The previous extraction had these validation findings. "
                  "Use the original evidence below to correct the affected fields. Keep a field empty when "
                  "the evidence is insufficient. Findings are diagnostics, never source evidence.\n"
                  + findings + "\n\nOriginal resume evidence:\n" + evidence)
    raw = call_coforge_ai_studio(prompt)
    try:
        resume = parse_gateway_resume(raw, source)
    except (GatewayOutputError, ValidationError) as exc:
        hint = "Return a complete bare JSON object with every required field and the specified types."
        if isinstance(exc, ValidationError):
            # Include schema fields only, never log candidate values or repeat unknown response keys.
            fields = validation_paths(exc)
            if fields:
                hint += " Check the types of these fields: " + ", ".join(fields) + "."
        raw = call_coforge_ai_studio(hint + "\n\nResume evidence:\n" + evidence)
        resume = parse_gateway_resume(raw, source)
    recover_project_metadata(resume, source)
    repair_titles(resume, source)
    return resume.model_dump()
