"""Typeset verified source fields into the clean Template 2 Word master."""

from pathlib import Path

from docx import Document
from docx.shared import Pt

from .mapping import MappedResume


def write_document(data: MappedResume, template_path, output_path, *, additional_details=()):
    if data.issues:
        raise ValueError("Resolve the Template 2 review issues before publication.")
    doc = Document(template_path)
    header = doc.sections[0].header.paragraphs[0]
    name = header.add_run(data.name)
    name.bold = True
    name.font.name = "Calibri"
    name.font.size = Pt(15)
    doc.core_properties.title = data.name
    expected = []
    for title, items in data.sections.items():
        doc.add_paragraph(title, style="Resume Section")
        expected.append(title)
        for index, item in enumerate(items):
            if item.kind == "table":
                ncols = max(map(len, item.rows))
                table = doc.add_table(rows=0, cols=ncols)
                table.autofit = False
                widths = item.widths if len(item.widths) == ncols and all(item.widths) else [1] * ncols
                section = doc.sections[0]
                space = section.page_width - section.left_margin - section.right_margin
                for col, width in zip(table.columns, widths):
                    col.width = round(space * width / sum(widths))
                for row_idx, values in enumerate(item.rows):
                    cells = table.add_row().cells
                    for col_idx, value in enumerate(values):
                        p = cells[col_idx].paragraphs[0]
                        p.style = "Resume Field"
                        p.add_run(value).bold = row_idx == 0
                continue
            style = {
                "title": "Resume Entry",
                "bullet": "Resume Bullet",
                "field": "Resume Field",
                "duties": "Resume Field",
                "text": "Normal",
            }[item.kind]
            p = doc.add_paragraph(style=style)
            if index == 0 and item.kind == "title":
                p.paragraph_format.space_before = Pt(0)
            if item.label:
                p.add_run(item.label + ": ").bold = True
            run = p.add_run(item.text)
            if item.kind == "duties":
                run.bold = True
                p.paragraph_format.keep_with_next = True
            expected.append(p.text)
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    doc.save(target)
    check = Document(target)
    if [p.text for p in check.paragraphs] != expected or check.sections[0].header.paragraphs[
        0
    ].text.strip() != data.name:
        raise ValueError("Template 2 document text failed verification.")
    matrices = [i.rows for items in data.sections.values() for i in items if i.kind == "table"]
    actual = [[[c.text for c in row.cells] for row in table.rows] for table in check.tables]
    if actual != [[r + [""] * (max(map(len, rows)) - len(r)) for r in rows] for rows in matrices]:
        raise ValueError("Template 2 table content failed verification.")
    return target
