# Resume conversion architecture

The repository has two orchestration paths. The single-resume CLI runs a checkpointed LangGraph with human review. The web Studio and folder CLI run independent slot conversions and can return partial batches. Both publish Word documents through the template registry. Studio also exports a PDF preview from the finished Word file.

## Template 1 entry points and data flow

```mermaid
flowchart TD
    A[Single-file CLI] --> B[Docling or local source reader]
    B --> C[LangGraph extract and verify]
    C -->|issues| D[Interrupted review]
    D -->|coverage issues| D
    D -->|approved and covered| G[Generate]
    C -->|valid| G
    F[Folder CLI] --> H[Per-file subprocess]
    W[Browser] --> Q[Flask upload and SQLite batch]
    Q --> S[Leased worker and slot subprocess]
    S --> L[Local reader, extract, repair and verify]
    H --> L
    L --> R[Registry and selected Word renderer]
    G --> R
    R --> X[Verified DOCX]
    X -->|Studio| P[Writer PDF preview and PDFium pages]
```

| Path | Reading, mapping and review | Publication |
|---|---|---|
| `python -m resume_automation --inputs FILE` | `cli.discover` and `process` identify a file and resume the SQLite-backed graph. `build_graph` also works with an in-memory checkpointer. | One DOCX under a directory derived from the thread ID. Completed checkpoints reuse the output; a deleted output can be rendered again from approved data. |
| Folder CLI, including `batch_run.py` | `studio/directory.py` validates the file count, reads uploads in isolated subprocesses and uses `studio.conversion.render_document`. Worker count is bounded. | Successful DOCX files move from a temporary staging directory into a batch directory. Failures are reported per slot. No PDF conversion in this path. |
| `resume-studio` | Waitress serves Flask. The default mode also starts the worker; `web` and `worker` can run separately. SQLite leases fence stale workers. Each pending slot runs in a timed subprocess. | The store saves the Word bytes, output name, warning count and available PDF. A preview failure still permits the Word download. A timeout after atomic Word publication can also recover that document. |

### Single-file LangGraph

| Node | Operation and transition |
|---|---|
| `START → extract` | Read `file_path` into a `SourceDocument`, apply the extractor, validate `CoforgeResumeSchema`, repair source coverage and collect verification issues. State includes the extracted payload, issues, coverage and overview-check status. Template selection is validated before extraction. |
| `verify` | Set `validation_passed` from the issue list. Route to `generate` or `review`. |
| `review` | LangGraph interrupts with the file, payload and issues. The CLI can show, approve or supply corrected JSON. Approval must be explicit. Revalidate the correction and recheck coverage. Unresolved omissions loop back to review. Bulk approval only handles routine flags. |
| `generate → END` | Guard against unresolved coverage, validate the approved payload, resolve the selected layout and write to the thread's output directory. Store the published DOCX path in the checkpoint. |

The graph lives in [pipeline.py](../src/resume_automation/pipeline.py). SQLite thread management, legacy checkpoint repair, locking, review and file/folder dispatch live in [cli.py](../src/resume_automation/cli.py).

### Extraction and mapping

1. **Read source evidence.** The single-file path uses optional Docling Markdown, augmented with Word headers, footers, text boxes and structured table evidence or a second reading of the PDF text layer. A missing Docling installation uses the local reader. There is a separate native-text fallback for missing PDF model assets. The Studio reader uses structured Word paragraphs/cells and stories, native PDF text with local OCR for sparse/scanned pages, Writer normalization for DOC/ODT/RTF, local image OCR, or decoded text/HTML. Scanned and graphics-heavy documents can carry warnings. Canva-made resumes enter as their exported file type. [extraction.py](../src/resume_automation/extraction.py), [sources.py](../src/resume_automation/studio/sources.py)
2. **Map evidence to the Template 1 contract.** The Coforge AI Studio router receives resume evidence with a strict JSON schema. It returns name, contacts, summary, grouped skills, education, achievements, total experience, certifications, projects and quality metadata. Each project carries organization, title, role, period, overview and responsibilities. Parsing converts the router's skill category array to the internal dictionary, retries malformed structured responses, recovers metadata from source blocks, and can request descriptive captions when a title is missing. School qualifications and certain soft skills are filtered by this contract. [schema.py](../src/resume_automation/schema.py), [overviews.py](../src/resume_automation/overviews.py)
3. **Check the mapping.** Coverage compares lists, duties and overviews against source evidence and can restore missing material. Verification flags unsupported fields, missing sections, weak confidence and ambiguous associations. Studio rejects insufficient content, counts warnings, uses its existing fallback for a missing name and can render unassigned passages as Additional Project Details. The graph follows its separate review loop. [coverage.py](../src/resume_automation/coverage.py), [validation.py](../src/resume_automation/validation.py), [conversion.py](../src/resume_automation/studio/conversion.py)
4. **Map to the Template 1 layout.** The existing renderer makes a display copy, strips emails and the extracted phone from visible text, filters empty records, sorts projects and formats supported date ranges with a hyphen. The filename helper selects a role and sanitizes the name. Its legacy role-shortening and fallback behavior remain part of Template 1. [presentation.py](../src/resume_automation/presentation.py)

### Word and PDF rendering

`paths.MASTER_TEMPLATE` resolves the bundled Word master or the configured override, including legacy path handling. `populate_coforge_document` uses python-docx and WordprocessingML to fill the profile, skills and certifications tables, clone one project table per engagement and add/remove supported optional sections. It preserves template styling and uses native list definitions, clears pagination controls and sets Template 1's own section gaps. It normalizes package timestamps, reopens a staged Word file to check the actual destination cells and atomically replaces the output after validation. [paths.py](../src/resume_automation/paths.py), [template_engine.py](../src/resume_automation/template_engine.py)

Studio's `render_preview` runs headless LibreOffice Writer with an isolated profile and the PDF export filter. PDFium checks that the PDF has pages and later rasterizes requested pages for the browser. The browser can open that same PDF. Word is the downloadable resume format in the existing batch archive. [office.py](../src/resume_automation/studio/office.py), [app.py](../src/resume_automation/studio/app.py)

### Studio API and frontend

| Existing endpoint | Contract |
|---|---|
| `GET /`, `/assets/…`, `GET /health` | Static frontend and SQLite health check. |
| `GET /api/session` | Establish a same-site, HTTP-only ownership cookie. Return file types, file size, retention and batch-size limits. |
| `POST /api/batches` | Accept multipart `files`, an optional `template_id` and a UUID `Idempotency-Key`. Template 1 accepts 1–5 files. Template 2 requires exactly five. Validate per upload, persist the batch and return 202 with its ID. |
| `GET /api/batches/<id>` | Return owner-scoped progress and terminal file results, warnings and errors. During processing, `progress` lists each slot and its state. The worker sets its active slot when renewing the lease and clears it when reclaiming a batch. Successful slots in a partial batch remain available. |
| `GET /api/batches/<id>/files/<slot>/download` or `…/preview` | Serve one DOCX attachment or the available PDF inline. |
| `GET /api/batches/<id>/files/<slot>/pages/<n>` | Return a rasterized preview page and page count. |
| `GET /api/batches/<id>/archive` | Return successful Word documents in a ZIP. Duplicate names use different member directories. |

The frontend is plain HTML, CSS and JavaScript in `studio/static`. The upload view supports file selection and drag-and-drop, obtains limits from the session endpoint, submits one batch, remembers its ID in session storage and polls for completion. Result rows expose previews, warnings/errors, individual Word downloads and the archive. The template preview on the landing page uses static assets. The layout cards, file-count rule, preview and applied-template label use the catalog returned by the session API. [index.html](../src/resume_automation/studio/static/index.html), [studio.js](../src/resume_automation/studio/static/studio.js), [preview.js](../src/resume_automation/studio/static/preview.js)

## Template registry

| Component | Responsibility |
|---|---|
| `TEMPLATE_REGISTRY` | Trusted backend mapping keyed by stable ID. The `template_1` entry binds the existing configured master, filename function and renderer. The `template_2` entry binds its own evidence mapper, filename function, master and renderer. The public IDs are `template1` and `template2`. `get_template` rejects unknown IDs. |
| `ResumeTemplate.write` | Given validated data and an output folder, select the registered filename and master and invoke the renderer. A supplied legacy master path overrides the registered master for that call. The renderer owns display mapping and layout-specific verification. Template 1's mapper stays inside its established presentation/rendering functions. |
| CLI graph | `process(..., template_id=...)` stores the selection in initial graph state. Old states without the key resolve to `template_1`. The default retains the exact v7 source digest, output directory and SQLite thread identity. Other registered IDs have separate digest namespaces so identical source bytes cannot reuse another layout's approved document. Direct graph callers supply the ID in initial state and own the matching thread ID. |
| Studio conversion | `render_document` and `convert` accept an optional keyword `template_id`. The Studio worker reads the persisted batch selection. The directory CLI passes its selection to each slot. Existing Template 1 callers retain their positional master path override. Additional Project Details pass through the registry. The preview exporter consumes the published DOCX independently of layout. |

For example, a backend caller may use `render_document(".pdf", content, folder, template_id="template_1")`. The ID is distinct from a Word master path. Registration and routing are in [template_registry.py](../src/resume_automation/template_registry.py).

### Regression evidence

Before changing the generation paths, the existing direct renderer produced a baseline using the bundled master and the synthetic `tests.test_pipeline.payload()` fixture. It exercises a header, summary, grouped skills, credential and three project tables. The regression test runs both the default graph path and the explicitly selected Studio path, verifies the legacy filename and compares a SHA-256 digest covering **every uncompressed package part**, including XML, layout properties, relationships, styles and media. The expected baseline digest is `4f3d7165b6a0b448c95f606c150e14cca096a3f916328a3dc87eb3e9acaa852d`. Ignoring the ZIP envelope makes the check independent of compressor differences.

As a second, local check on this fixture, the pre-refactor and registry DOCX files were byte-identical. Both were exported through the Studio PDF path in separate Writer profiles. The two previews had identical page dimensions and identical pixels on both pages at 144 dpi. The automated package digest is the portable regression gate; the PDF comparison records the result on this installation.

A separate test registers a temporary alternate layout and verifies dispatch, separate output/cache identity, checkpoint reuse and rejection after deregistration. Existing tests cover format overrides, optional sections, coverage repair, SQLite review/resume, repeat output, API and partial batch behavior. Run `python -m unittest discover -v` in the project environment. [test_pipeline.py](../tests/test_pipeline.py), [test_studio.py](../tests/test_studio.py)

## Template 2 backend

The single-file CLI, folder CLI and Studio slot use the same graph branch. Template 2 enters at `map_template2`, uses the shared verification and review transitions, then stages its DOCX and PDF together for publication. Its mapping branch runs locally. A source location identifies the evidence behind each mapped item and review correction. [Graph](../src/resume_automation/pipeline.py) · [Template 2 nodes](../src/resume_automation/template2/flow.py)

| Stage | Behavior |
|---|---|
| Read | The Studio reader supplies native PDF pages, OCR results, Word stories or converted text. The evidence reader adds PDF layout and source spans and preserves Word paragraph and table associations. |
| Map and verify | The registry's mapper builds ordered, populated sections, removes contact details and normalizes supported dates. Coverage and factual issues interrupt the graph. A single-file CLI correction updates the referenced source record and repeats mapping and verification. Studio reports an unresolved issue on the individual slot. |
| Publish | A clean master supplies the running Coforge artwork, footer, page geometry and styles. The renderer reopens the DOCX and verifies the body, name and tables. Headless Writer produces the matching PDF in an isolated profile. Both files must be available for a successful Template 2 slot. |
| Batch and API | The public API and folder CLI accept five files for Template 2. The batch stores the selection in SQLite, includes it in idempotency checks and passes it to every retry. Existing database rows default to Template 1. Status rows expose per-file errors, Word downloads and PDF previews. Folder runs produce one directory per batch and use slot directories for duplicate names. |
| Frontend | Radio cards are built from the session catalog. Studio submits the selected public ID, restores the applied layout on refresh and shows individual queued, converting, completed and failed slots. The results use per-file download and preview links and the existing batch ZIP. |

The detailed reference specification and validation report are retained locally with the candidate materials. Portable unit and browser tests use synthetic resumes.
