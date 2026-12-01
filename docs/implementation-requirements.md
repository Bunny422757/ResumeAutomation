# Coforge template behavior

The master lives at `src/resume_automation/resources/master_template.docx`. The renderer preserves the template's Word styles, numbering, section order and branded graphics. It removes empty header/footer layout tables and clones the project table once per engagement.

| Section | Implemented behavior |
| --- | --- |
| Profile | Candidate name in the first header, then summary bullets in source order |
| Technical skills | Merge skills sections, split lists while preserving parenthesized qualifiers, deduplicate case-insensitively and display Cambria category headings and skill bullets |
| Certifications | Preserve certifications in their source order |
| Education | Retain education in the structured payload. Display it when the selected template has an education table |
| Project header | Use the organization or project organization label. Keep the candidate role in its own row |
| Project description | Use an identifiable source overview. Leave the cell empty when evidence is absent |
| Project title | Prefer an explicit title. Flag a descriptive caption based on the engagement when an explicit title is unavailable |
| Duration | Preserve date precision and normalize recognizable ranges |
| Responsibilities | Preserve source content, bullet boundaries and grammar |

The gateway receives a closed JSON schema. Source recovery checks identifiable headings, tables, overviews and bullet lists. The web batch stops on unresolved source omissions. Routine confidence or evidence flags carry through to the review indicator on the result. The operator CLI additionally supports corrected structured payloads.

The renderer writes a staged Word package, reopens it, checks the populated cells, then replaces the output file. PDF generation reads that verified document. The default template and the example resume in the web interface use the same layout.

## Interface assets

The wordmark is sourced from [Coforge](https://www.coforge.com/hubfs/coforge_logo/coforge-logo.svg). The template preview depicts a fictional candidate. DM Sans is self-hosted with its [SIL Open Font License](../src/resume_automation/studio/static/FONT-LICENSE.txt). The upload flow draws on [iLovePDF](https://www.ilovepdf.com/word_to_pdf) and the layout references [Pentagram's portfolio](https://www.pentagram.com/).
