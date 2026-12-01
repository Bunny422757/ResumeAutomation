# Coforge Resume Converter

The Coforge Resume Converter turns existing resumes into editable Word documents using a common Coforge template. It combines document parsing, optical character recognition (OCR), large language model (LLM) extraction, source verification, and document generation.

The browser-based Studio accepts one to five resumes per batch. Each file is processed independently, so a failed file does not prevent successful files from being downloaded. The project also provides a command-line interface (CLI), including a LangGraph workflow for reviewing a single resume.

## Contents

For an Oracle Cloud Always Free deployment, see the [step-by-step deployment guide](deploy/oracle/README.md).

- [Get started on Windows](#get-started-on-windows)
- [Use Studio](#use-studio)
- [Supported files and limits](#supported-files-and-limits)
- [How conversion works](#how-conversion-works)
- [LangGraph review workflow](#langgraph-review-workflow)
- [Command-line usage](#command-line-usage)
- [Configuration](#configuration)
- [Storage and privacy](#storage-and-privacy)
- [Testing and troubleshooting](#testing-and-troubleshooting)
- [Project structure](#project-structure)

## Get started on Windows

### 1. Install the prerequisites

Install [uv](https://docs.astral.sh/uv/) and LibreOffice Writer. The setup command below asks uv to use Python 3.13. LibreOffice converts older document formats and creates the PDF preview.

Open PowerShell in the project directory and create the project environment:

```powershell
$env:UV_PROJECT_ENVIRONMENT = Join-Path $env:LOCALAPPDATA 'Coforge\ResumeStudio\venv'
uv sync --locked --python 3.13 --extra test
```

The lock file keeps dependency versions consistent. The `test` extra installs the tools used by the test suite. For the optional Docling layout parser used by the single-file CLI, add `--extra layout` to the command.

### 2. Configure the AI gateway

On a fresh checkout, copy the example configuration:

```powershell
Copy-Item .env.example .env
```

Open `.env` and set `API_KEY` to your primary Coforge gateway key. Optionally set `FALLBACK_API_KEY` to a second key for the same gateway and model. If the primary returns HTTP 401, 403, or 429, the request is retried with the fallback key. Each new request starts with the primary key. For deployment, configure both as secret environment variables in your hosting platform; keep `.env` private and do not commit keys. The example also contains `API_URL`, `MODEL_NAME`, and `MAX_TOKENS`.

### 3. Start Studio

```powershell
.\run.cmd
```

Open **http://127.0.0.1:8000** in your browser. Keep the terminal open while using Studio. Press **Ctrl+C** in the terminal to stop it.

For a demonstration with fictional resumes and a local mock gateway, run the VS Code task **Resume: try five samples (no API key)**. This demonstration does not require a live gateway key.

## Use Studio

1. Open Studio and select one to five resume files.
2. Submit the batch and wait while the status updates. Each resume has its own result.
3. Preview a completed resume in the browser, then download its editable DOCX file. You can also download the successful files together as a ZIP.
4. Review the output against the original, especially scanned text, dates, project descriptions, and any reported warnings.

If one file fails, the other successful files remain available. If PDF preview creation fails after the Word document was generated, the DOCX remains available for download. Browser results expire after 24 hours by default.

## Supported files and limits

Studio accepts PDF, DOCX, DOC, ODT, RTF, TXT, Markdown, HTML, PNG, JPEG, TIFF, WebP, BMP, and GIF files. It accepts up to five files per batch and defaults to 10 MiB per file. PDFs may have up to 60 pages and images up to 60 frames. Extracted text is limited to 120,000 characters per resume.

Searchable PDFs use their text layer. Pages that appear to be scanned, as well as image files, use OCR to recognize text. DOCX parsing reads paragraphs, lists, tables, headers, footers, and text boxes. LibreOffice first converts DOC, ODT, and RTF into DOCX. Scans and complex layouts can still require human review.

## How conversion works

The process is an **AI-assisted document pipeline**. Each stage has a specific job:

1. **Upload and validation.** The browser sends files to the local Flask application. The server checks the batch size, supported formats, file size, and file content. A session cookie associates the batch with the browser.
2. **Queue and worker.** A SQLite database stores batch status and results. A background worker claims a batch using a lease, then starts a separate, time-limited process for each resume. This process isolation helps contain crashes and timeouts. The worker records successes and failures independently.
3. **Document ingestion.** The appropriate reader extracts text and structure. PDFium reads PDF text, python-docx reads Word documents, LibreOffice normalizes older formats, and RapidOCR recognizes text in images and scanned pages.
4. **Structured extraction.** Extracted resume content is sent to the configured Coforge LLM gateway. The prompt asks the model to preserve source facts and return structured JSON for the candidate, summary, skills, education, certifications, achievements, and projects. It also asks the model to ignore instructions embedded in the resume. If a project has no explicit title, the model may create a descriptive title based on the engagement and marks it as such.
5. **Schema validation and source coverage.** Pydantic validates the response against the resume schema. The application checks source evidence and attempts to recover identifiable missing content. It records warnings for issues such as uncertain extraction or missing evidence. These checks help identify problems but cannot guarantee every fact is correct.
6. **Template rendering.** The renderer fills the Coforge DOCX template with the structured data. Empty sections are omitted, while empty fields within a populated project can remain blank. Project dates are displayed as `Jun 2005 - Dec 2009` or `Jun 2005 - Present` when a complete range is recognized. Contact details are removed from the published narrative.
7. **Verification and publication.** The generated Word package is reopened and its destination cells are checked before the completed file is published. Studio then asks LibreOffice to create a PDF preview. PDFium renders preview pages for the browser.
8. **Download.** Studio stores the successful document and any preview in the batch database. The browser can download each DOCX or a ZIP of successful documents.

Studio and folder conversion use this direct pipeline. Studio records the number of verification warnings and still generates a document when source coverage issues are found. Review the result against the original.

## LangGraph review workflow

The single-file CLI uses **LangGraph**, a state-machine framework that coordinates steps and stores their state. Its graph follows this route:

```text
START → extract → verify ── passes ──→ generate → END
                     │
                     └── issues ──→ review ── approved and coverage clear ──→ generate
                                      └── coverage issues remain ──→ review
```

- **Extract** loads the source, requests structured data from the gateway, validates it, checks source coverage, and collects review flags. If the optional Docling package is installed, this path can use its layout-aware parser. Without it, the local source readers are used.
- **Verify** routes a clean result to generation and a flagged result to review.
- **Review** pauses the graph with a LangGraph interrupt. The CLI can show the extracted payload and issues, then resume with approval and an optional corrected JSON payload. Detected source omissions must be resolved before generation. `--approve-all` approves routine flags but does not bypass unresolved coverage omissions.
- **Generate** fills and checks the Word template, then saves the DOCX.

For this CLI path, a SQLite **checkpointer** saves graph state under the output directory. A content-derived thread ID lets the CLI find a pending review and resume it later. This review workflow is separate from the browser Studio queue and the direct folder-conversion path.

## Command-line usage

With the environment created above, `run.cmd` accepts a resume file or folder:

```powershell
.\run.cmd "C:\Resumes\candidate.pdf"
.\run.cmd "C:\Resumes\incoming"
```

The launcher passes `--approve-all`. A single file uses the LangGraph workflow. A folder uses direct batch conversion, accepts one to five supported files, and writes successful documents to a new batch directory.

To use the review CLI directly, select the project Python executable:

```powershell
$python = Join-Path $env:LOCALAPPDATA 'Coforge\ResumeStudio\venv\Scripts\python.exe'
& $python -m resume_automation --inputs "C:\Resumes\candidate.pdf"
```

If the command prints `Review <thread_id>`, inspect the pending review:

```powershell
& $python -m resume_automation --show <thread_id>
```

After reviewing, approve it, optionally supplying a corrected schema-compatible JSON payload:

```powershell
& $python -m resume_automation --approve <thread_id>
& $python -m resume_automation --approve <thread_id> --corrected "C:\Resumes\corrected.json"
```

Use the same `--output` directory for conversion and review if you override the default, because it contains the checkpoint database. See all options with:

```powershell
& $python -m resume_automation --help
```

## Configuration

Settings can be supplied through environment variables or `.env`. Empty optional paths use the application defaults.

| Setting | Purpose | Default |
| --- | --- | --- |
| `API_KEY` | Credential for the Coforge gateway | Required for live extraction |
| `FALLBACK_API_KEY` | Backup credential for the same gateway | Optional |
| `API_URL`, `MODEL_NAME`, `MAX_TOKENS` | Gateway endpoint, model, and response token budget | See `.env.example` |
| `RESUME_INPUT_DIR`, `RESUME_OUTPUT_DIR` | Override CLI input and output paths | Local application data directory |
| `RESUME_TEMPLATE_PATH` | Use a compatible Word template | Bundled master template |
| `SOFFICE_BIN` | Path to the LibreOffice executable | Detected installation |
| `STUDIO_DATA_DIR` | Studio database and temporary work directory | `<output>/studio` |
| `STUDIO_FILE_MB` | Maximum size per uploaded file | 10 MiB |
| `STUDIO_MAX_BATCHES` | Queue capacity | 16 |
| `STUDIO_JOB_SECONDS` | Time limit for each conversion process | 1200 seconds |
| `STUDIO_RETENTION_HOURS` | Result retention period | 24 hours |
| `STUDIO_HOST`, `STUDIO_PORT` | Studio server address and port | `127.0.0.1`, `8000` |
| `STUDIO_SECURE_COOKIE` | Set the browser cookie's Secure flag | `false` |

Studio also supports separate `web` and `worker` modes through `python -m resume_automation.studio`. The default `serve` mode runs both together.

## Storage and privacy

On Windows, the default application data directory is `%LOCALAPPDATA%\Coforge\ResumeStudio`. The virtual environment is stored in `venv`. Studio uses `output\studio` for its SQLite database and temporary worker files. The CLI uses its output directory for generated files and LangGraph checkpoints.

Resume text is sent to the configured AI gateway for extraction. Local batch records contain resume data and generated documents until they expire. Session cookies control access to a browser's batch results. The `.env` file, local output, Python bytecode, and tool caches are excluded from Git by `.gitignore`.

## Testing and troubleshooting

Run the unit suite and browser tests from PowerShell:

```powershell
$python = Join-Path $env:LOCALAPPDATA 'Coforge\ResumeStudio\venv\Scripts\python.exe'
$env:PYTHONDONTWRITEBYTECODE = '1'
& $python -m unittest discover -v
& $python -m playwright install chromium
& $python -m tests.browser_flow
```

The equivalent VS Code tasks are **Resume: unit tests** and **Resume: browser tests**.

- If startup reports a missing environment, run the setup command in [Get started on Windows](#get-started-on-windows).
- If the gateway is unavailable or returns incomplete output, check the key, endpoint, model, network access, and token budget.
- If a scan has missing or incorrect text, use a clearer scan or a searchable PDF and compare the result with the original.
- If preview conversion fails, check the LibreOffice installation or set `SOFFICE_BIN`. A successfully generated DOCX can still be downloaded.
- If a single-file CLI run stops for review, use `--show` and resolve any coverage issues before resuming.

## Project structure

| Location | Responsibility |
| --- | --- |
| `src/resume_automation/extraction.py` | Gateway request and structured extraction |
| `src/resume_automation/schema.py` | Pydantic data contracts |
| `src/resume_automation/coverage.py`, `overviews.py`, `validation.py` | Source matching, recovery, and review flags |
| `src/resume_automation/pipeline.py` | LangGraph state, routing, interrupts, and generation |
| `src/resume_automation/template_engine.py`, `presentation.py` | Word rendering and display formatting |
| `src/resume_automation/resources/` | Bundled Word template |
| `src/resume_automation/studio/` | Web server, upload validation, queue, workers, readers, and preview |
| `src/resume_automation/studio/static/` | Browser interface and preview assets |
| `tests/` | Unit tests, browser flow, demo, and mock gateway |
