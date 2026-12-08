"""Compare identifiable source content with the fields destined for the resume."""
import re
from collections import Counter

from .mapping import EDUCATION, SUMMARY
from .overviews import NUMBERED_PROJECT, PROJECT_LABEL, RESPONSIBILITIES, sections
from .presentation import DATE_RANGE, display_duration, project_date_key
from .project_metadata import listed_project, overview_records, project_blocks
from .schema import CoforgeResumeSchema, school_qualification
from .section_evidence import employment_periods, explicit_sections
from .skill_lists import recover_skill_lists, source_skill
from .summary import summary_items


def normalized(value):
    return " ".join(value.replace("**", "").split()).casefold()


def compact(value: str) -> str:
    return "".join(char for char in normalized(value) if char.isalnum())


def regroup_wrapped_items(items: list[str], expected: list[str]) -> list[str]:
    """Rejoin model fragments at explicit source-bullet boundaries."""
    if not expected or len(items) <= len(expected):
        return items
    grouped = []
    index = 0
    for source_item in expected:
        target = compact(source_item)
        pieces = []
        while index < len(items):
            pieces.append(items[index].strip())
            candidate = compact(" ".join(pieces))
            if candidate == target:
                grouped.append(" ".join(pieces).strip())
                index += 1
                break
            if not target.startswith(candidate) or len(candidate) >= len(target):
                return items
            index += 1
        else:
            return items
    return grouped if index == len(items) else items


def listed_items(text, heading):
    """Read explicit list items under a heading, stopping at the next section."""
    active = False
    item = ""
    for line in text.splitlines():
        content = line.strip().strip("|#* ").rstrip(":").strip()
        if re.fullmatch(heading, content, re.I):
            active = True
        elif active:
            bullet = re.match(r"^\s*(?:[-*•▪●]|\d+[.)])\s+(.+)", line)
            if bullet:
                if item:
                    yield item
                item = bullet[1].strip()
            elif item and line.startswith(("  ", "\t")) and content and not content.endswith(":"):
                item += " " + content
            elif content:
                active = False
        if not active and item:
            yield item
            item = ""
    if item:
        yield item


def source_coverage(data, source, *, repair=False, additional_details=None, unresolved=None):
    """Repair attributable omissions and optionally retain unassigned evidence for Studio."""
    issues = []
    def report(issue, *, retained=False):
        issues.append(issue)
        if unresolved is not None and not retained:
            unresolved.append(issue)

    def compare_items(label, items, expected):
        expected = list(expected)
        if repair:
            items[:] = regroup_wrapped_items(items, expected)
        combined = " ".join(items)
        for index, value in enumerate(expected):
            if normalized(value) in normalized(combined) or compact(value) in compact(combined):
                continue
            if repair:
                # Insert before the next retained source bullet, preserving the
                # source ordering even when extraction dropped a middle item.
                later = {normalized(v) for v in expected[index + 1:]}
                position = next((i for i, v in enumerate(items) if normalized(v) in later), len(items))
                items.insert(position, value)
                combined = " ".join(items)
            else:
                report(f"Missing {label} from source: {value!r}.")

    readings = [explicit_sections(text) for text in (source.text, source.pdf_text)]
    degrees_in_source = readings[0].get(EDUCATION) or readings[1].get(EDUCATION, [])
    entries = [v for v in degrees_in_source if not school_qualification(v)]
    section_text = compact(" ".join(entries))
    if repair and entries and all(compact(item) in section_text for item in data.education):
        data.education = entries
    else:
        compare_items("degree", data.education, entries)
    degrees = {normalized(v).rstrip(".") for v in data.education}
    summary = next((reading[SUMMARY] for reading in readings if reading.get(SUMMARY)), [])
    summary = [item for item in summary if normalized(item).rstrip(".") not in degrees]
    if repair:
        data.profile_summary = summary_items(data.profile_summary)
        evidence = compact(" ".join(summary))
        if summary and all(compact(item) in evidence for item in data.profile_summary):
            data.profile_summary = summary
    compare_items("profile summary item", data.profile_summary, summary)
    for label, items, heading in [
        ("professional achievement", data.achievements, r"(?:professional )?(?:achievements?|awards?)(?:\s*(?:[/&]|and)\s*(?:awards?|achievements?))?"),
        ("certification", data.certifications, r"(?:professional |technical )?certifications?"),
    ]:
        entries = list(listed_items(source.text, heading)) or listed_items(source.pdf_text, heading)
        compare_items(label, items, (v for v in entries if normalized(v).rstrip(".") not in degrees))

    skills = {category: items.copy() for category, items in data.technical_skills.items()}
    recover_skill_lists(skills, source.text)
    recover_skill_lists(skills, source.pdf_text)
    skill_text = " ".join((source.text + "\n" + source.pdf_text).replace("**", "").split())
    evidence = skill_text.casefold()
    for project in data.projects:
        if project.environment and normalized(project.environment) in evidence:
            recover_skill_lists(skills, "Environment: " + project.environment)
    cleaned = CoforgeResumeSchema.clean_skills(skills)
    if repair:
        grounded = {}
        for category, items in cleaned.items():
            for item in items:
                if value := source_skill(item, skill_text):
                    grounded.setdefault(category, []).append(value)
                else:
                    warning = f"Omitted unverified skill: {item!r}."
                    if warning not in source.warnings:
                        source.warnings.append(warning)
        data.technical_skills = CoforgeResumeSchema.clean_skills(grounded)
    else:
        present = {normalized(v) for items in data.technical_skills.values() for v in items}
        issues.extend(f"Missing technical skill from source: {v!r}." for items in cleaned.values()
                      for v in items if normalized(v) not in present)

    records = overview_records(data.projects, source)
    text_blocks = list(project_blocks(data.projects, source.text))
    pdf_blocks = list(project_blocks(data.projects, source.pdf_text))
    expected_titles = Counter()
    for reading in (source.text, source.pdf_text):
        for pattern in (NUMBERED_PROJECT, PROJECT_LABEL):
            for_title = (line.replace("**", "").strip("#| ") for line in reading.splitlines())
            # A pipe after "Project" can introduce adjacent column headings.
            expected_titles |= Counter(normalized(m[1]) for line in for_title if (m := pattern.match(line))
                                       and (pattern is NUMBERED_PROJECT or ":" in line[:m.start(1)]))
    titles = Counter(normalized(p.project_title) for p in data.projects)
    employment = Counter(employment_periods(source.text or source.pdf_text))
    if repair:
        data.employment_history = bool(employment)
    if employment and not any(p.project_title for p in data.projects):
        extracted = Counter((p.role.casefold(), display_duration(p.duration)) for p in data.projects)
        for role, period in employment - extracted:
            report(f"Match the source employment entry for {role!r}, {period}.")
    for title, count in expected_titles.items():
        if titles[title] != count:
            report(f"Match the {count} source project heading(s) named {title!r}.")
    for i, (project, record, text_block, pdf_block) in enumerate(
            zip(data.projects, records, text_blocks, pdf_blocks), 1):
        block = text_block or pdf_block
        if record and record.overview and normalized(project.description) != normalized(record.overview):
            if repair:
                project.description = record.overview
            else:
                issues.append(f"Project {i} needs the full source overview: {record.overview!r}.")
        if record:
            for field, label in (("role", r"(?:candidate |project )?role"),
                                 ("duration", r"(?:project )?duration|period"),
                                 ("organization_name", r"(?:client|organisation|organization)(?: name)?"),
                                 ("project_title", r"project (?:title|name)|name of the project")):
                if getattr(project, field).strip():
                    continue
                values = {m.strip() for m in re.findall(
                    rf"(?:^|\|)\s*(?:{label})\s*[:|]\s*([^|\n]+)", record.text, re.I | re.M) if m.strip()}
                if len(values) == 1 and repair:
                    setattr(project, field, values.pop())
                    if field == "project_title":
                        project.descriptive_title = False
                elif values:
                    report(f"Project {i} missing source {field}: {sorted(values)!r}.",
                           retained=additional_details is not None)
                    if additional_details is not None:
                        additional_details.extend(f"{field.replace('_', ' ').capitalize()}: {v}" for v in sorted(values))
        named_block = next((b for b in (pdf_block, text_block)
                            if NUMBERED_PROJECT.match(b) or listed_project(b, project.project_title)
                            or (source.tables and PROJECT_LABEL.match(b))), "")
        duties = list(listed_items(named_block or (record.text if record else ""), RESPONSIBILITIES))
        if repair and named_block and duties:
            project.responsibilities[:] = duties
            project.contribution_groups.clear()
        if not duties and not project.project_title:
            rows = block.splitlines()
            for index, row in enumerate(rows):
                if "|" in row and DATE_RANGE.search(row) and project.role and normalized(project.role) in normalized(row):
                    body = rows[index + 1:]
                    if body and all(re.match(r"^[-•*]\s+", entry) for entry in body):
                        duties = [entry[2:].strip() for entry in body]
                    break
        compare_items(f"project {i} responsibility", project.responsibilities,
                      duties or listed_items(block, RESPONSIBILITIES))

    project_duties = [normalized(d) for p in data.projects for d in p.responsibilities]
    for record in source.tables:
        duties = list(listed_items(record.text, RESPONSIBILITIES))
        if duties and record not in records and not any(
                all(normalized(d) in normalized(" ".join(p.responsibilities)) for d in duties)
                for p in data.projects):
            report(f"Match source responsibilities to a project: {duties[0]!r}.",
                   retained=additional_details is not None)
            if additional_details is not None:
                additional_details.extend(d for d in duties if not any(
                    f" {normalized(d)} " in f" {existing} " for existing in project_duties))

    # Count occurrences separately in each reading. A second reading of a PDF
    # and two distinct engagements using the same overview have different meanings.
    required = Counter()
    originals = {}
    duties = frozenset(normalized(b) for p in data.projects for b in p.responsibilities)
    for reading, native_table in ((source.tables, True), (sections(source.text, duties), False),
                                  (sections(source.pdf_text, duties), False)):
        counts = Counter()
        for record in reading:
            if record.overview and (native_table or re.search(
                r"(?im)^#*\s*(?:projects?\s+(?:description|overview|summary)|overview|description)\s*[:|\n]?",
                record.text
            )):
                key = normalized(record.overview)
                originals.setdefault(key, record.overview)
                counts[key] += 1
        required |= counts
    descriptions = [normalized(p.description) for p in data.projects if p.description]
    for value, count in required.items():
        missing = count - sum(f" {value} " in f" {description} " for description in descriptions)
        if missing > 0:
            report(f"Match source overview to a project: {value!r} ({missing} missing).",
                   retained=additional_details is not None and missing == count and count == 1)
            if additional_details is not None and missing == count:
                additional_details.append(originals[value])
    if additional_details is not None:
        unique = {}
        for detail in additional_details:
            unique.setdefault(normalized(detail), detail)
        additional_details[:] = unique.values()
    if repair and not issues:
        if expected_titles and titles == expected_titles:
            positions = {title: i for i, title in enumerate(expected_titles)}
            data.projects.sort(key=lambda project: positions[normalized(project.project_title)])
        data.projects.sort(key=lambda project: project_date_key(project.duration), reverse=True)
    return issues
