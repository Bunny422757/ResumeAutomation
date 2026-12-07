"""Check structured extraction against identifiable source evidence."""

import re

from .coverage import source_coverage
from .overviews import NUMBERED_PROJECT
from .presentation import DATE_RANGE, display_duration
from .project_metadata import overview_records, project_blocks, structured_header
from .schema import CoforgeResumeSchema
from .skill_lists import source_skill


def verify(data: CoforgeResumeSchema, source, coverage=None, *, unsupported=None, repair_metadata=False):
    issues = list(source.warnings) + (source_coverage(data, source) if coverage is None else coverage)
    if data.confidence_score < 0.90:
        issues.append(f"Low extraction confidence ({data.confidence_score}).")
    issues.extend(f"Reported missing: {item}" for item in data.missing_sections)

    def quote_text(value):
        # Docling and the native text layer may encode the same date separator differently.
        value = re.sub(r"(?<=[\w,)])[^\S\n]*\n\s*[-•]\s+(?=[a-z])", " ", value)
        return " ".join(value.replace("–", "-").replace("—", "-").split())

    text = quote_text(source.text) + "\n" + quote_text(source.pdf_text)

    def matches(value, evidence, flags=re.I):
        quote = quote_text(value)
        return bool(quote and re.search(r"(?<!\w)" + re.escape(quote) + r"(?!\w)", evidence, flags))

    def check(label, values, evidence=text, *, flags=re.I):
        if not values:
            issues.append(f"Missing {label}.")
        for value in values:
            if not matches(value, evidence, flags):
                issue = f"Inspect {label}: {value!r}."
                issues.append(issue)
                if unsupported is not None and value.strip():
                    unsupported.append(issue)

    check("candidate name", [data.full_name])
    for field in ("email", "phone"):
        value = getattr(data, field)
        check(field, [value] if value else [])
    for field in ("profile_summary", "certifications"):
        check(field, getattr(data, field))
    if data.achievements:
        check("professional achievement", data.achievements)
    if data.total_experience:
        check("total experience", [data.total_experience])
    if data.education:
        check("education", data.education)
    if not data.technical_skills:
        issues.append("Missing technical skills.")
    for category, items in data.technical_skills.items():
        for item in items:
            if source_skill(item, text) != item:
                check(f"skills in {category}", [item], flags=re.I)
    if not data.projects:
        issues.append("Zero project history detected.")
    records = overview_records(data.projects, source)
    for i, (project, markdown, native, record) in enumerate(
        zip(
            data.projects,
            project_blocks(data.projects, source.text),
            project_blocks(data.projects, source.pdf_text),
            records,
        )
    ):
        label = f"project {i + 1}"
        if project.duration and not DATE_RANGE.search(project.duration):
            issues.append(f"Check {label} duration: a start and end month/year or Present is required.")
        if project.descriptive_title:
            issues.append(f"Confirm descriptive title for {label}: {project.project_title!r}.")
        named = [block for block in (markdown, native) if NUMBERED_PROJECT.match(block)]
        evidence = "\n".join(quote_text(block) for block in named or [markdown, native])
        if named:
            periods = {
                display_duration(value) or quote_text(value).casefold()
                for block in named
                for value in re.findall(r"(?im)^(?:project )?(?:duration|period|dates)[ \t]*[:|][ \t]*([^|\n]+)", block)
                if value.strip()
            }
            duration = display_duration(project.duration) or quote_text(project.duration).casefold()
            if periods and periods != {duration}:
                issue = f"Resolve the source duration for {label}."
                issues.append(issue)
                if unsupported is not None:
                    unsupported.append(issue)
        if record and not named and (record in source.tables or not any(map(structured_header, (native, markdown)))):
            evidence += "\n" + quote_text(record.text)
            if record.overview and not project.description:
                issues.append(f"Explicit overview missing from {label}.")
        if not evidence.strip():
            issues.append(f"Verify which source block belongs to {label}.")
        for field in ("organization_name", "project_title", "role", "duration", "description"):
            if field == "description" and not project.description:
                continue
            check(f"{label} {field}", [getattr(project, field)], evidence)
        check(f"{label} responsibilities", project.responsibilities, evidence)
        for field in ("client", "employer", "location", "domain", "environment"):
            if value := getattr(project, field):
                if repair_metadata and not matches(value, evidence):
                    # Explicit source labels were recovered during extraction. An optional
                    # assertion still lacking evidence can be left empty in either master.
                    setattr(project, field, "")
                    issues.append(f"Omitted unverified {label} {field}.")
                    continue
                check(f"{label} {field}", [value], evidence)
        for group in project.contribution_groups:
            check(f"{label} contribution group", [group.heading, *group.items], evidence)
    return issues
