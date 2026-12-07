"""Recover named skill categories and tool lists from paragraphs and table rows."""

import re

from .schema import split_skills

_SKILL_SECTION = re.compile(
    r"(?:(?:technical|technology|key|core|primary|secondary|professional|relevant|IT)\s+)*"
    r"(?:skills?(?: sets?)?|competenc(?:y|ies)|expertise|proficienc(?:y|ies)|toolkit|toolbox)"
    r"(?:\s+(?:and|&)\s+(?:tools|technologies))?"
    r"|areas? of expertise|(?:tech(?:nology)?|technical) stacks?|technical proficiencies"
    r"|(?:tools|methods|methodologies|technologies)\s*(?:&|and|/)\s*(?:tools|technologies|methods)",
    re.I,
)
_SKILL_CATEGORY = re.compile(
    r"(?:(?:programming|query|scripting) languages?|(?:cloud|data|cloud & data) platforms?|"
    r"databases?(?: & storage)?|frameworks?(?: & libraries)?|libraries|operating systems?|"
    r"(?:developer |development |testing |automation |devops |build )?tools(?: used)?|"
    r"cloud(?: & devops)?|devops|ci/cd|data integration|etl(?: & data integration)?|"
    r"testing & quality|methodologies(?: & frameworks)?|methods|technologies|(?:project )?environment)",
    re.I,
)
_SKILL_BOUNDARY = re.compile(
    r"(?:.*\b(?:experience|projects?|education|qualifications?|certifications?|employment|"
    r"responsibilities|summary|achievements?|awards?|interests|hobbies|publications)|"
    r"project(?:\s*#?\d+| (?:details|name|title|description|overview|duration))?|"
    r"role|client|organi[sz]ation|company|employer|duration|location|domain|languages known|"
    r"spoken languages|soft skills|interpersonal skills|contact(?: details)?)",
    re.I,
)


def recover_skill_lists(skills: dict[str, list[str]], markdown: str) -> None:
    """Recover explicit lists across sections and table cells, preserving model categories."""
    seen_skills = {
        item.casefold() for items in skills.values() for value in items for item in split_skills(value)
    }
    category_names = {key.casefold(): key for key in skills}
    active_category = ""
    in_skills_section = False
    table_categories = []

    def add_skills(category, content):
        items = list(split_skills(content))
        if not items or any(len(value.split()) > 6 or value.endswith((".", ":")) for value in items):
            return
        category = category_names.setdefault(category.casefold(), category)
        for item in items:
            if item.casefold() not in seen_skills:
                skills.setdefault(category, []).append(item)
                seen_skills.add(item.casefold())

    for raw in re.split(r"\n|[;|]\s*(?=[\w &/+-]{2,40}:)", markdown):
        line = raw.strip().strip("| ").replace("**", "").strip("# ").strip()
        line = re.sub(r"^(?:[-*•▪●]\s+)", "", line)
        if not line or re.fullmatch(r"[ |:-]+", line):
            continue
        cells = [value.strip() for value in line.split("|")]
        if len(cells) > 1 and cells[0].casefold() in {"category", "skill category", "skill area"}:
            active_category = "Technical Skills"
            in_skills_section = True
            table_categories = []
            continue
        if len(cells) > 1 and all(_SKILL_CATEGORY.fullmatch(value) for value in cells):
            table_categories = cells
            continue
        if (
            table_categories
            and len(cells) == len(table_categories)
            and not _SKILL_CATEGORY.fullmatch(cells[0])
        ):
            for category, value in zip(table_categories, cells):
                add_skills(category, value)
            continue
        table_categories = []
        parts = re.split(r"\s*(?::|\||\s[-–—]\s)\s*", line, maxsplit=1)
        label = parts[0].strip()
        value = parts[1].strip() if len(parts) == 2 else ""
        if _SKILL_SECTION.fullmatch(label):
            active_category = "Technical Skills"
            in_skills_section = not value
        elif _SKILL_CATEGORY.fullmatch(label):
            active_category = {
                "methods": "Methodologies & Frameworks",
                "methodologies": "Methodologies & Frameworks",
                "tools": "Tools & Technologies",
                "environment": "Tools & Technologies",
                "project environment": "Tools & Technologies",
            }.get(label.casefold(), label)
        elif _SKILL_BOUNDARY.fullmatch(label):
            active_category = ""
            in_skills_section = False
            continue
        elif in_skills_section and len(parts) == 2 and re.fullmatch(r"[\w &/+-]{1,45}", label):
            active_category = label
        elif active_category and len(parts) == 1:
            # Accept a single technology under a heading, including a one-item column.
            if (
                len(line.split()) <= 3
                or any(c in line for c in ",;")
                or raw.lstrip().startswith(("-", "*", "•"))
            ):
                add_skills(active_category, line)
                continue
            active_category = ""
            in_skills_section = False
            continue
        else:
            active_category = ""
            in_skills_section = False
            continue
        if value:
            add_skills(active_category, value.replace("|", ","))
            # An inline field outside a block does not introduce subsequent prose.
            if not in_skills_section:
                active_category = ""


def is_skill_heading(text: str) -> bool:
    return bool(_SKILL_SECTION.fullmatch(text) or _SKILL_CATEGORY.fullmatch(text))


def source_skill(skill: str, evidence: str) -> str:
    """Resolve an extracted skill using literal text or a shared noun in a source list."""
    def find(pattern):
        return re.search(r"(?<!\w)" + pattern + r"(?!\w)", evidence, re.I)

    if find(re.escape(skill)):
        return skill
    # "Load, performance, and scalability testing" supplies "Load testing".
    first, _, rest = skill.partition(" ")
    if rest and re.fullmatch(r"(?:[\w-]+ )?(?:testing|tests|automation)", rest, re.I):
        separator = r"(?:,\s*(?:and )?| (?:and|or) |/)"
        if find(re.escape(first) + r"(?:" + separator + r"[\w-]+){1,8} " + re.escape(rest)):
            return skill
    # Prefer the author's phrasing for a parenthesized tool or coordinated action.
    tool = re.fullmatch(r"(.+) \(([^()]+)\)", skill)
    if tool and (match := find(re.escape(tool[1]) + r" (?:using|with) " + re.escape(tool[2]))):
        return match[0]
    if rest and (match := find(re.escape(first) + r" [\w-]+ and " + re.escape(rest))):
        return match[0]
    if skill.casefold().endswith(" testing") and (match := find(re.escape(skill[:-8]))):
        return match[0]
    return ""
