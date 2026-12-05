"""Match engagements across readings and recover their dates, organizations, and overviews."""

import re

from .overviews import NUMBERED_PROJECT, RESPONSIBILITIES, SECTION_END, match_sections, sections
from .presentation import DATE_RANGE, display_duration


def project_blocks(projects, text):
    """Locate engagements independently in each reading, even when output is reordered."""
    lines = [line.replace("**", "").strip().strip("#| ") for line in text.splitlines() if line.strip()]
    numbered = {i: match[1] for i, line in enumerate(lines) if (match := NUMBERED_PROJECT.match(line))}
    starts = []
    for project in projects:
        named = [i for i, title in numbered.items() if title.casefold() == project.project_title.casefold()]
        if len(named) == 1:
            starts.append(named[0])
            continue
        hits = []
        for anchor in (project.organization_name, project.project_title):
            if not anchor.strip():
                continue
            pattern = re.compile(r"(?<!\w)" + re.escape(anchor.strip()) + r"(?!\w)", re.I)
            exact = [i for i, line in enumerate(lines) if line.casefold() == anchor.strip().casefold()]
            matches = exact or [i for i, line in enumerate(lines) if pattern.search(line)]
            if len(matches) == 1:
                hits.extend(matches)
        start = min(hits) if hits else None
        if start and project.role and lines[start - 1].casefold().startswith(project.role.casefold()):
            start -= 1
        starts.append(start)
    for start in starts:
        if start is None or starts.count(start) > 1:
            yield ""
            continue
        end = min((n for n in (*starts, *numbered) if n is not None and n > start), default=len(lines))
        block = []
        for line in lines[start:end]:
            if SECTION_END.fullmatch(line):
                break
            block.append(line)
        yield "\n".join(block)


def overview_evidence(block: str) -> str:
    paragraphs = []
    in_responsibilities = False
    for line in block.splitlines():
        content = line.strip("|* ")
        if re.match(r"^(?:project\s+)?(?:overview|summary|description)\b", content, re.I):
            in_responsibilities = False
        elif re.fullmatch(RESPONSIBILITIES, content.partition(":")[0].strip(), re.I) or re.match(
            r"^(?:responsibility|achievements)\b", content, re.I
        ):
            in_responsibilities = True
        if (
            in_responsibilities
            or re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", line)
            or re.match(r"^(?:environment|tools|methods|technologies|tech stack)\s*[:|]", content, re.I)
        ):
            paragraphs.append("\n")
        else:
            paragraphs.append(" ".join(content.casefold().split()))
    return " ".join(paragraphs)


def overview_records(projects, source):
    """Prefer original Word cells, then bounded sections in Markdown and native PDF text."""
    resolved = list(match_sections(projects, source.tables))
    responsibilities = frozenset(" ".join(b.split()).casefold() for p in projects for b in p.responsibilities)
    for text in (source.text, source.pdf_text):
        if not text:
            continue
        records = sections(text, responsibilities)
        global_matches = (
            list(match_sections(projects, records)) if len(records) > 1 else [None] * len(projects)
        )
        for i, block in enumerate(project_blocks(projects, text)):
            if NUMBERED_PROJECT.match(block):
                local = sections(block, responsibilities)
                if len(local) == 1:
                    resolved[i] = local[0]
                    continue
            if resolved[i] and resolved[i].overview:
                continue
            record = global_matches[i]
            if record is None and block:
                local = sections(block, responsibilities)
                if len(local) == 1:
                    record = local[0]
            if record and record.overview:
                resolved[i] = record
    return resolved


_TIMELINE_LABEL = re.compile(
    r"(?:(?:assignment|project)\s+)?(?:period|duration|dates)\s*[:|]", re.I
)
_TIMELINE_BOUNDARY = re.compile(
    r"(?:employer|company|organi[sz]ation)\s*[:|]|(?:education(?:al qualifications)?|certifications?|"
    r"achievements|professional experience|employment history|work experience)\s*:?$",
    re.I,
)


def project_timelines(projects, text):
    """Bind dated headings to their client entries before matching extracted projects."""
    lines = [line.replace("**", "").strip(" #*|\t") for line in text.splitlines() if line.strip()]
    headings = {}
    periods = {}
    for line_index, line in enumerate(lines):
        heading = re.sub(r"^(?:[-*•\uf000-\uf8ff]|o\s|\d+[.)])\s*", "", line, flags=re.I)
        heading = re.sub(
            r"^(?:client|customer|project)(?: name| title)?\s*[:|–—-]\s*", "", heading, flags=re.I
        )
        matches = []
        for project_index, project in enumerate(projects):
            names = (project.organization_name, project.project_title)
            if any(
                name and re.match(re.escape(name) + r"(?:$|\s*[(|:]|\s+[-–—])", heading, re.I)
                for name in names
            ):
                matches.append(project_index)
        if matches:
            headings[line_index] = matches
        date_match = DATE_RANGE.search(line)
        if date_match and (
            _TIMELINE_LABEL.match(line)
            or DATE_RANGE.fullmatch(line)
            or (
                not line[date_match.end() :].strip(" )|")
                and len(line[: date_match.start()].split()) <= 10
                and not re.match(r"^[-•\uf000-\uf8ff]", line)
            )
        ):
            periods[line_index] = date_match[0]
        elif _TIMELINE_LABEL.fullmatch(line) and line_index + 1 < len(lines):
            if date_match := DATE_RANGE.match(lines[line_index + 1]):
                periods[line_index] = date_match[0]

    # A date on or immediately below a client heading belongs to that client.
    # Other dated headings end the current context.
    project_periods = {}
    boundaries = {line_index for line_index, line in enumerate(lines) if _TIMELINE_BOUNDARY.match(line)}
    for line_index, period in periods.items():
        if line_index and line_index - 1 in periods and _TIMELINE_LABEL.fullmatch(lines[line_index - 1]):
            continue
        heading_index = next(
            (candidate_line for candidate_line in range(line_index, -1, -1) if candidate_line in headings),
            None,
        )
        # Role and title metadata can sit between a client heading and its dates.
        # An intervening employer name or responsibility starts a different context.
        date_in_header = False
        if heading_index is not None and (
            _TIMELINE_LABEL.match(lines[line_index]) or DATE_RANGE.fullmatch(lines[line_index])
        ):
            roles = {projects[project_index].role.casefold() for project_index in headings[heading_index]}
            date_in_header = all(
                row.casefold() in roles
                or re.match(r"(?:project(?: name| title)?|title|role|position)\s*[:|]", row, re.I)
                for row in lines[heading_index + 1 : line_index]
            )
        if line_index == heading_index or date_in_header:
            project_periods[heading_index] = period
        else:
            boundaries.add(line_index)

    period_candidates = [[] for _ in projects]
    for line_index in range(len(lines)):
        if line_index not in headings:
            continue
        end = next(
            (
                candidate_line
                for candidate_line in range(line_index + 1, len(lines))
                if candidate_line in headings or candidate_line in boundaries
            ),
            len(lines),
        )
        evidence = " ".join(" ".join(lines[line_index:end]).casefold().split())
        for project_index in headings[line_index]:
            project = projects[project_index]
            score = sum(
                " ".join(duty.casefold().split()) in evidence for duty in project.responsibilities if duty
            )
            period_candidates[project_index].append(
                (score, project_periods.get(line_index))
            )
    for options in period_candidates:
        best = max((score for score, _ in options), default=0)
        best_periods = {period for score, period in options if score == best}
        yield best_periods.pop() if len(best_periods) == 1 else None


def recover_project_metadata(resume, source):
    readings = [list(project_blocks(resume.projects, text)) for text in (source.pdf_text, source.text)]
    records = overview_records(resume.projects, source)
    # A transposed Word table can retain explicit project names even when the
    # Markdown reading loses every column. Use only uniquely matched records.
    if source.tables:
        readings.append([record.text if record in source.tables else "" for record in records])
    # A title or responsibility can identify an engagement even when the
    # router replaced its organization with a generic description.
    matched_readings = [
        list(match_sections(resume.projects, reading))
        for reading in (source.tables, sections(source.text), sections(source.pdf_text))
    ]
    for project, matches in zip(resume.projects, zip(*matched_readings)):
        for label in (r"(?:client|customer)", r"organi[sz]ation"):
            names = {
                value.strip()
                for record in matches
                if record
                for value in re.findall(
                    rf"(?im)^\s*[#| ]*(?:{label})(?: name)?\s*[:|]\s*([^|\n]+)", record.text
                )
                if value.strip()
            }
            if names:
                if len(names) == 1:
                    project.organization_name = names.pop()
                break
    timelines = list(
        zip(*(project_timelines(resume.projects, text) for text in (source.pdf_text, source.text)))
    )
    for index, project in enumerate(resume.projects):
        titles, durations = set(), {}
        named_blocks = [r[index] for r in readings if NUMBERED_PROJECT.match(r[index])]
        blocks = named_blocks or [r[index] for r in readings]
        # Read each field only from a block matched to this engagement.
        for field, label in (
            ("client", r"(?:client|customer)(?: name)?"),
            ("employer", r"(?:employer|company|organi[sz]ation)(?: name)?"),
            ("role", r"(?:candidate |project )?role|position|designation"),
            ("location", r"(?:project )?location"),
            ("domain", r"(?:business )?domain|industry"),
            ("environment", r"(?:project )?environment|tech(?:nology)? stack|testing approach"),
        ):
            values = {
                value.strip()
                for block in blocks
                for value in re.findall(
                    rf"(?:^|\|)[ \t]*(?:{label})[ \t]*[:|][ \t]*([^|\n]+)", block, re.M | re.I
                )
                if value.strip()
            }
            if len(values) == 1:
                setattr(project, field, values.pop())
            elif named_blocks and field == "client":
                # An organization named in a project need not be its client.
                project.client = ""
        for block in blocks:
            # Recover only header metadata. Later dates can describe another assignment.
            lines = block.splitlines()
            for offset, line in enumerate(lines):
                if offset + 1 < len(lines) and re.fullmatch(r"[|:\s-]+", lines[offset + 1]):
                    continue  # Adjacent cells in a Markdown header are other labels.
                if offset and not named_blocks and re.match(r"(?:client|organization)\s*[:|]", line, re.I):
                    if not any(
                        a and a.casefold() in line.casefold()
                        for a in (project.organization_name, project.project_title)
                    ):
                        break
                if (offset and not re.search(r"[:|]", line) and not DATE_RANGE.fullmatch(line)
                        and line.casefold() not in {v.casefold() for v in
                            (project.organization_name, project.project_title, project.role)}):
                    break
                cells = [v.strip(" *") for v in line.strip("|").split("|")]
                for j, cell in enumerate(cells):
                    label, _, value = cell.partition(":")
                    value = value.strip() or (cells[j + 1] if j + 1 < len(cells) else "")
                    if (
                        offset < 8
                        and re.fullmatch(r"(?:project(?: name| title)?|title)", label.strip(), re.I)
                        and value
                        and value.casefold()
                        not in (project.role.casefold(), project.organization_name.casefold())
                    ):
                        cleaned_title = re.sub(
                            r"(?:\s*[,|–—-]?\s*Client(?: Name)?\s*[:|].*)$", "", value, flags=re.I
                        ).strip()
                        if cleaned_title and cleaned_title.casefold() not in (
                            project.role.casefold(),
                            project.organization_name.casefold(),
                        ):
                            titles.add(cleaned_title)
                    if re.fullmatch(
                        r"(?:(?:project|assignment) )?(?:duration|period|dates)", label.strip(), re.I
                    ):
                        value = value or (lines[offset + 1] if offset + 1 < len(lines) else "")
                        matches = DATE_RANGE.finditer(value)
                        if re.fullmatch(r"(?:19|20)\d{2}(?:\s*(?:[-–—]|to)\s*(?:(?:19|20)\d{2}|present))?"
                                        r"|(?:\d+(?:\.\d+)?\s*(?:years?|months?)\s*)+", value, re.I):
                            durations.setdefault(value.casefold(), value)
                    elif offset < 8 and (
                        DATE_RANGE.fullmatch(cell)
                        or any(
                            anchor and anchor.casefold() in cell.casefold()
                            for anchor in (project.organization_name, project.project_title, project.role)
                        )
                    ):
                        matches = DATE_RANGE.finditer(cell)
                    else:
                        continue
                    for match in matches:
                        candidate = match[0]
                        durations.setdefault(display_duration(candidate), candidate)
        description = " ".join(project.description.split())
        if records[index] and records[index].overview:
            project.description = records[index].overview
        elif named_blocks:
            project.description = ""
        elif description:
            # A layout error can turn a responsibility or an environment cell into prose.
            quote = description.casefold()
            in_block = any(quote in overview_evidence(block) for block in blocks)
            in_bullet = any(
                quote in " ".join(bullet.casefold().split()) for bullet in project.responsibilities
            )
            if not in_block or in_bullet:
                project.description = ""
        if len(titles) == 1:
            project.project_title = titles.pop()
            project.descriptive_title = False
        # Explicit project metadata takes precedence over dates from matching headings.
        if len(durations) == 1:
            project.duration = next(iter(durations.values()))
        elif durations or named_blocks:
            project.duration = ""
        else:
            periods = {period for period in timelines[index] if period}
            project.duration = periods.pop() if len(periods) == 1 else ""
