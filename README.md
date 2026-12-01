# Coforge resume converter

Studio converts one to five resumes into editable Coforge Word documents. Open **http://127.0.0.1:8000** to upload files, preview results, and download individual documents or a ZIP. If a resume fails, Studio reports its error and returns the successful documents.

## Run on Windows

Install uv and LibreOffice Writer. From PowerShell in the project root, set up the Python environment once:

```powershell
$env:UV_PROJECT_ENVIRONMENT = Join-Path $env:LOCALAPPDATA 'Coforge\ResumeStudio\venv'
uv sync --locked --python 3.13 --extra test
```

On a fresh checkout, copy `.env.example` to `.env` and enter your Coforge `API_KEY`. Start Studio with:

```powershell
.\run.cmd
```

Studio serves the website on localhost. Conversion sends extracted resume text to the configured Coforge gateway. To test with fictional resumes and a local gateway, use the VS Code task **Resume: try five samples (no API key)**.

## Project layout

| Location | Purpose |
| --- | --- |
| `src/resume_automation/` | Source readers, extraction, validation, Word rendering, and CLI |
| `src/resume_automation/resources/` | Coforge master Word template |
| `src/resume_automation/studio/` | Local server, batch queue, and conversion worker |
| `src/resume_automation/studio/static/` | Website markup, styles, scripts, and preview assets |
| `tests/` | Unit tests, browser checks, and local test gateway |

## Local files and settings

On Windows, Studio keeps runtime files under `%LOCALAPPDATA%\Coforge\ResumeStudio`. The `venv` folder contains the Python environment. The `output\studio` folder contains the SQLite batch database and temporary conversion work. Browser results expire after 24 hours by default.

Studio accepts PDF, DOCX, DOC, ODT, RTF, plain text, Markdown, HTML, and supported image formats. The default limit is 10 MiB per file. PDF and image inputs allow up to 60 pages or frames. A generated Word file remains available if its preview fails.

| Setting | Purpose |
| --- | --- |
| `API_KEY`, `API_URL`, `MODEL_NAME`, `MAX_TOKENS` | Gateway credentials, endpoint, model, and output budget |
| `STUDIO_DATA_DIR` | Override the batch database and work directory |
| `STUDIO_FILE_MB`, `STUDIO_MAX_BATCHES`, `STUDIO_JOB_SECONDS`, `STUDIO_RETENTION_HOURS` | File size, queue capacity, per-file timeout, and retention |
| `RESUME_INPUT_DIR`, `RESUME_OUTPUT_DIR` | Override CLI input and output locations |
| `RESUME_TEMPLATE_PATH`, `SOFFICE_BIN` | Use a compatible Word template or specify the LibreOffice executable |

## CLI and tests

Pass a file or folder to the same launcher, for example `.\run.cmd "C:\Resumes\candidate.pdf"`. Folder conversion accepts one to five supported files. The review CLI is available through `python -m resume_automation --help` in the project environment.

Run **Resume: unit tests** and **Resume: browser tests** from VS Code, or use PowerShell:

```powershell
$python = Join-Path $env:LOCALAPPDATA 'Coforge\ResumeStudio\venv\Scripts\python.exe'
$env:PYTHONDONTWRITEBYTECODE = '1'
& $python -m unittest discover -v
& $python -m playwright install chromium
& $python -m tests.browser_flow
```
