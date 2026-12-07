# Template ownership

Template 1 is pinned to commit `9172635058d5bddeac66fbb8093c12ef8c077e09`. Its original implementation, configuration, Word master and preview assets live in `src/resume_automation_template1/`. Preserve that package and its reference tests when working on Template 2.

Make Template 2 changes in `src/resume_automation/template2/`. Keep its extraction schema, prompts, recovery rules, rendering, document styles and settings there. Shared Studio code may select a template, queue the original upload and deliver the finished documents. Each template prepares and renders its own input.
