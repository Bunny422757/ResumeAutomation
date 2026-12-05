"""Prepare source-backed data for unattended conversion with either Word master."""

import logging
import re

from requests import RequestException

from .coverage import source_coverage
from .extraction import extract_source
from .overviews import NUMBERED_PROJECT, RESPONSIBILITIES
from .presentation import DATE_RANGE
from .schema import CoforgeResumeSchema, ProjectBlock
from .skill_lists import recover_skill_lists
from .studio.uploads import BatchError
from .template2.mapping import (
    ALIASES,
    AWARDS,
    CERTS,
    EDUCATION,
    JOBS,
    LABELS,
    MARK,
    META,
    PROJECT,
    PROJECTS,
    ROLE,
    SKILLS,
    SUMMARY,
    mask,
    title_role,
    valid_name,
)
from .validation import verify

log = logging.getLogger(__name__)

_NAME_FIELD = re.compile(r"^(?:(?:full|consultant|candidate)\s+)?name\s*[:|]\s*([^|]+)", re.I)
_PRIVATE_SECTION = re.compile(r"personal (?:details|information)|visa details|references?|declaration", re.I)
_SECTION_SPELLINGS = {
    "employement history": JOBS, "previous experience": JOBS,
    "academic qualification": EDUCATION, "educational qualification": EDUCATION,
    "certfications": CERTS, "certifications and professional awards": CERTS,
}


def section_heading(label):
    label = label.strip()
    if heading := _SECTION_SPELLINGS.get(label.casefold()):
        return heading
    return next((name for name, pattern in ALIASES.items() if re.fullmatch(pattern, label, re.I)), "")


def source_line(raw):
    line = MARK.sub("", raw.strip("#").strip()).strip()
    if "\t" in line and DATE_RANGE.search(line) and ROLE.search(line):
        line = re.sub(r"\t+", " | ", line)
    line = re.split(r"\b(?:e-?mail|phone|mobile|telephone)\s*:", line, maxsplit=1, flags=re.I)[0]
    return mask(line).strip(" \uf0b7•|")


def dated_role(line):
    cells = [part.strip() for part in line.split("|")]
    if len(cells) < 2:
        return None
    period = next((part for part in cells if DATE_RANGE.fullmatch(part)), "")
    role_cell = next((part for part in cells if title_role(part)), "")
    if not period or not role_cell:
        return None
    role, _, employer = role_cell.partition(", ")
    other = [part for part in cells if part and part not in (role_cell, period)]
    organization = employer or (other[0] if other else "")
    return dict(role=role, duration=period, employer=organization, organization_name=organization)


def source_resume(source):
    """Read explicit sections, fields and dated role headers when AI extraction needs recovery."""
    resume = CoforgeResumeSchema(full_name="", projects=[], technical_skills={}, certifications=[], profile_summary=[])
    sections = {SUMMARY: resume.profile_summary, AWARDS: resume.achievements,
                CERTS: resume.certifications, EDUCATION: resume.education}
    section = SUMMARY
    project = None
    description = False
    skills = {}
    in_header = True

    def engagement(**values):
        item = ProjectBlock(**{"organization_name": "", "role": "", "project_title": "",
                               "responsibilities": [], **values})
        resume.projects.append(item)
        return item

    lines = [raw.strip() for raw in (source.text.strip() or source.pdf_text).splitlines() if raw.strip()]
    for raw in lines[:24]:
        match = _NAME_FIELD.match(raw)
        if match and valid_name(match[1].strip()):
            resume.full_name = match[1].strip()
            break
    if any(line.casefold() == "candidate report summary" for line in lines):
        start = next((i for i, line in enumerate(lines) if line.casefold() == "resume"), 0)
        lines = lines[start:]
    parent_employer = ""
    lines = [clean for raw in lines if (clean := source_line(raw))]
    for index, line in enumerate(lines):
        if (_NAME_FIELD.match(line) or line.casefold() == resume.full_name.casefold()
                or re.fullmatch(r"resume|cv|curriculum vitae|page \d+ of \d+|\d+\s*\|\s*page", line, re.I)):
            continue
        label, _, rest = line.partition(":")
        heading = section_heading(label)
        if _PRIVATE_SECTION.fullmatch(label.strip()):
            section, project, in_header = "private", None, False
            continue
        if section == "private" and not heading:
            continue
        if PROJECT.match(line) and rest.strip():
            heading = ""
        if heading:
            if project and heading == PROJECTS and label.strip().casefold() == "projects":
                description = True
                if rest.strip():
                    project.description = rest.strip()
                continue
            section, project, description, in_header = heading, None, False, False
            parent_employer = ""
            if not rest.strip():
                continue
            line = rest.strip()
        if in_header and not resume.full_name:
            first, separator, title = line.partition("|")
            if valid_name(first.strip()):
                resume.full_name = first.strip()
                if not separator:
                    continue
                line = title.strip()
        header = dated_role(line)
        if header:
            if not header["employer"]:
                header["organization_name"] = header["employer"] = parent_employer
            else:
                parent_employer = ""
            project = engagement(**header)
            section, description, in_header = JOBS, False, False
            continue
        next_line = lines[index + 1] if index + 1 < len(lines) else ""
        if section == JOBS and line.count("|") == 1 and dated_role(next_line):
            parent_employer = line.partition("|")[0].strip()
            continue
        if section in (JOBS, PROJECTS) and title_role(line) and PROJECT.match(next_line):
            project = engagement(role=line)
            description = False
            continue
        title = NUMBERED_PROJECT.match(line) or PROJECT.match(line)
        if title:
            if project and project.role and not (project.project_title or project.duration or project.responsibilities):
                project.project_title = title[1].strip()
            else:
                project = engagement(project_title=title[1].strip())
            section, description, in_header = PROJECTS, False, False
            continue
        metadata = META.match(line)
        overview = re.match(r"^(?:projects?\s+)?(?:description|overview)\s*:\s*(.*)$", line, re.I)
        duties = re.fullmatch(RESPONSIBILITIES, line.rstrip(" :"), re.I)
        if (section in (JOBS, PROJECTS) or metadata or overview or duties) and project is None:
            project = engagement()
            section = PROJECTS
        if project is not None:
            if metadata:
                field = LABELS.get(metadata[1].lower(), metadata[1].capitalize()).lower()
                if field in {"employer", "client", "role", "duration", "domain", "environment", "location"}:
                    value = metadata[2].strip()
                    if getattr(project, field) and getattr(project, field) != value:
                        if field in ("client", "employer"):
                            project = engagement()
                        else:
                            project.responsibilities.append(line)
                            continue
                    setattr(project, field, value)
                    project.organization_name = project.client or project.employer or project.organization_name
                    description = False
                    continue
            if overview or duties:
                description = bool(overview)
                if overview and overview[1]:
                    project.description = " ".join(filter(None, (project.description, overview[1])))
            elif description:
                project.description = " ".join(filter(None, (project.description, line)))
            else:
                project.responsibilities.append(line)
        elif section == SKILLS:
            category, sep, entries = line.replace("|", ":", 1).partition(":")
            if not sep:
                category, entries = "", line
            if not sep and (len(entries.split()) > 12 or entries.endswith(".")):
                resume.profile_summary.append(line)
            elif entries.strip():
                skills.setdefault(category.strip() or "Technical Skills", []).append(entries.strip())
        else:
            sections.get(section, resume.profile_summary).append(line)

    recover_skill_lists(skills, source.text or source.pdf_text)
    resume.technical_skills = skills
    if not any((resume.full_name, resume.profile_summary, resume.certifications, resume.education,
                resume.achievements, skills, resume.projects)):
        raise BatchError("The file contains no identifiable resume content to place in the template.")
    resume.full_name = resume.full_name or "Candidate Profile"
    return CoforgeResumeSchema.model_validate(resume.model_dump())


def prepare_resume(source, extractor):
    """Check structured extraction, retry substantive discrepancies, then use original text."""
    corrections = []
    attempts = 2 if extractor is extract_source else 1
    for _ in range(attempts if extractor is not None else 0):
        try:
            raw = extractor(source, corrections=corrections) if corrections else extractor(source)
            resume = CoforgeResumeSchema.model_validate(raw)
        except (RequestException, ValueError) as exc:
            log.warning("Using source extraction after %s", type(exc).__name__)
            break
        details = []
        corrections = []
        coverage = source_coverage(resume, source, repair=True, additional_details=details, unresolved=corrections)
        warnings = verify(resume, source, coverage, unsupported=corrections, repair_metadata=True)
        has_content = any((resume.profile_summary, resume.projects, resume.technical_skills,
                           resume.certifications, resume.education, resume.achievements, details))
        if not has_content:
            corrections.append("No resume sections were extracted.")
        elif not resume.projects and any(
            NUMBERED_PROJECT.match(line.strip()) or dated_role(line.replace("\t", "|"))
            for line in (source.text or source.pdf_text).splitlines()
        ):
            corrections.append("Extract the engagements shown in the project and dated role headings.")
        if not corrections:
            resume.full_name = resume.full_name.strip() or "Candidate Profile"
            return resume, details, warnings
    return source_resume(source), [], [*source.warnings, "Used source-based extraction."]
