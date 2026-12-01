# Coforge resume converter

Convert a batch of **exactly five resumes** into five editable Coforge Word documents. The browser supports drag-and-drop, live progress, inline page previews, individual downloads and a ZIP containing the five DOCX files. Preview pages come from the same Word files delivered to the user.

## Run locally

Install Python 3.13, [uv](https://docs.astral.sh/uv/) and [LibreOffice Writer](https://www.libreoffice.org/download/download-libreoffice/). The application includes the Word template, font, and an illustrative template preview. The OCR dependency includes its CPU models.

From the repository root in PowerShell:

```powershell
$env:UV_PROJECT_ENVIRONMENT = '.studio-venv'
uv sync --locked --python 3.13 --extra test
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

Set `API_KEY` in `.env` to your Coforge AI Studio gateway key. Existing environment variables take precedence. Start the HTTP server and a conversion worker together:

```powershell
.\.studio-venv\Scripts\python.exe -m resume_automation.studio
```

Open **http://127.0.0.1:8000**. Linux and macOS can use `uv sync --locked --extra test --python 3.13` followed by `.venv/bin/python -m resume_automation.studio`. On macOS set `SOFFICE_BIN` to the installed LibreOffice executable.

## Batch behavior

- Upload five PDF, DOCX, PNG, JPG/JPEG, BMP, WEBP or TIF/TIFF files. Defaults allow 10 MiB per file, 60 PDF pages or image frames, 25 megapixels per scan and 120,000 extracted characters per resume.
- Duplicate filenames and identical uploads occupy independent slots. Output names include the slot number, original filename stem and Coforge suffix.
- A submission with the same idempotency key and identical files returns its original batch. A new submission gets a separate batch. The current tab restores an accepted batch after refresh.
- Conversion reads Word paragraphs, table cells and headers, embedded PDF text, and scanned pages using local OCR. The configured gateway receives extracted resume text. The service validates the structured response and checks the generated Word cells.
- A completed batch always contains five DOCX files. A failed batch identifies the affected slot and publishes zero files. Results that need human verification carry a review indicator. Image quality, mixed layouts, handwriting and ambiguous project histories can affect extraction accuracy.
- Each browser session can retrieve its own results. By default results expire 24 hours after completion. Source bytes are discarded as slots finish or the batch fails.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `API_KEY` | required | Coforge AI Studio credential |
| `API_URL`, `MODEL_NAME` | Coforge router, `gpt-5-2` | Structured extraction endpoint and model |
| `MAX_TOKENS` | 4000 | Gateway output budget per extraction |
| `RESUME_TEMPLATE_PATH` | packaged master | Optional compatible Word template |
| `SOFFICE_BIN` | auto-detected | Absolute path to LibreOffice |
| `STUDIO_DATA_DIR` | `artifacts/studio` | Private SQLite database and conversion scratch space |
| `STUDIO_FILE_MB`, `STUDIO_MAX_BATCHES` | 10, 16 | Per-file MiB and queued plus processing batch limit |
| `STUDIO_JOB_SECONDS` | 1200 | Worker deadline per batch attempt |
| `STUDIO_RETENTION_HOURS` | 24 | Availability of completed results and queued submissions |
| `STUDIO_HOST`, `STUDIO_PORT` | 127.0.0.1, 8000 | HTTP listener |
| `STUDIO_SECURE_COOKIE` | false | Set to true behind HTTPS |

## Deployment

Run the app behind your organization's HTTPS and authentication gateway. Set `STUDIO_SECURE_COOKIE=true` for HTTPS. Use an access-controlled local volume for candidate data and keep credentials outside the image. Size it for the upload limit, queued batches, retained results and SQLite journal. The application uses SQLite WAL for a **single-host deployment**. Additional web processes and workers can share that host's local data directory.

```sh
docker build -t resume-studio .
docker run --rm --init -p 127.0.0.1:8000:8000 --env-file .env \
  -v resume-studio-data:/data resume-studio
```

The image binds to port 8000 and runs as UID 10001. Persistent named volumes retain jobs across restarts. With a process manager, run `python -m resume_automation.studio web` for HTTP and one or more `python -m resume_automation.studio worker` processes for conversion. Each worker owns one batch at a time. A replacement worker resumes unfinished slots after the original lease expires. `GET /health` checks that HTTP and the queue database are responding. Worker logs identify batch, slot and exception type on failures.

## Command line and operator review

`run.cmd` still accepts a file or folder. A folder must contain exactly five supported resumes. Its final `artifacts/batch-<id>/` directory appears after all five documents succeed. `--workers` controls local directory conversion concurrency. A single file opens the existing checkpoint-based operator workflow:

```powershell
.\run.cmd ".\local_data\incoming"
.\.studio-venv\Scripts\python.exe -m resume_automation --inputs ".\local_data\incoming\resume.pdf"
.\.studio-venv\Scripts\python.exe -m resume_automation --show THREAD_ID
.\.studio-venv\Scripts\python.exe -m resume_automation --approve THREAD_ID --corrected corrected.json
```

Pass the same `--output` directory for review and approval. Install the optional `layout` extra for Docling in the single-file review workflow. The default installation provides native readers and OCR. Existing legacy `Inputs/` folders, saved review checkpoints and prior template-path defaults are supported.

## Verification

```powershell
.\.studio-venv\Scripts\python.exe -m unittest discover -v
.\.studio-venv\Scripts\python.exe -m playwright install chromium
.\.studio-venv\Scripts\python.exe -m tests.browser_flow
```

The browser suite starts an isolated server and worker, submits repeated mixed-format batches, reloads during processing, and checks candidate identities in the five previews, individual Word downloads and ZIP. Its default extraction endpoint is a local HTTP fixture. Add `--live` to exercise the configured Coforge gateway with synthetic candidates. CI also builds and starts the production container.

See [architecture and API](docs/project-overview.md) and [template behavior](docs/implementation-requirements.md).
