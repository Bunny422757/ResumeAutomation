# Architecture and API

The browser and API share one origin. Waitress serves Flask. Accepted submissions are durable before the HTTP response is sent. Conversion runs outside the request process.

| Component | Responsibility |
| --- | --- |
| `studio/static/` | Upload, file selection, status polling, refresh recovery, page navigation and downloads |
| `studio/app.py` | Session isolation, request validation, API status codes and artifact delivery |
| `studio/config.py`, `paths.py` | Environment configuration, packaged resources and runtime paths |
| `studio/uploads.py` | Bounded reads, file signatures, Word archive checks and request fingerprinting |
| `studio/store.py` | Transactions, queue capacity, leases, ordered slots, retention and publication |
| `studio/worker.py` | Isolated batch process, deadlines, interruption recovery and scratch cleanup |
| `studio/sources.py`, `studio/ocr.py` | Native document text, scanned-page OCR and image-based word boundary checks |
| `studio/conversion.py` | Structured extraction, source verification, template rendering and PDF export |
| `schema.py`, `extraction.py`, `coverage.py`, `overviews.py` | Structured data, Coforge gateway contract and source evidence |
| `presentation.py`, `template_engine.py` | Dates, role display, template table filling and serialized content checks |
| `cli.py`, `pipeline.py`, `studio/directory.py` | Local folder batches and checkpointed single-document review |
| `resources/master_template.docx` | Master Word package |

## Batch lifecycle

One SQLite transaction stores the batch and all five ordered inputs. The owner is the digest of a random HttpOnly, SameSite session cookie. The submission key is unique within that owner. The fingerprint covers the names, bytes and order of all five inputs.

A worker atomically claims the oldest available batch with a unique lease. It stores a Word file and PDF preview for each completed slot and drops the slot's source. Readers can access artifacts only after the fifth slot commits. Leases prevent old processes from publishing after reassignment. Following an unexpected host or supervisor interruption, a replacement worker claims the expired lease and skips completed slots. Repeated interruptions and conversion failures produce a terminal error. An expired or foreign batch returns HTTP 404.

Worker and request maintenance delete expired rows. SQLite reuses released pages. Protect storage, filesystem snapshots and backups according to your company's candidate-data policy. Keep workers running for background expiry and scratch cleanup.

## HTTP contract

| Request | Response |
| --- | --- |
| `GET /api/session` | Session cookie, accepted extensions, upload and retention limits |
| `POST /api/batches` | Multipart field `files` repeated five times and a UUID `Idempotency-Key` header. Returns HTTP 202, an `id` and a status `Location` |
| `GET /api/batches/{id}` | `state` of queued, processing, complete or failed, plus completed count. Complete batches include five file records. Failed batches include a user-facing error |
| `GET /api/batches/{id}/files/{slot}/download` | Editable DOCX attachment, slots numbered 1 through 5 |
| `GET /api/batches/{id}/files/{slot}/preview` | PDF exported by LibreOffice from that DOCX |
| `GET /api/batches/{id}/files/{slot}/pages/{page}` | PNG of a PDF page and total page count in `X-Page-Count` |
| `GET /api/batches/{id}/archive` | ZIP of all five Word documents |
| `GET /health` | HTTP and SQLite liveness |

Clients must retain the session cookie. Validation errors return JSON with an `error` field. A changed payload with a reused submission key returns 409. Oversized requests return 413. Invalid files or counts return 422. A full queue returns 503 with `Retry-After`.

The service is designed for a trusted company deployment. The browser cookie scopes artifacts to a session. Company identity, SSO, TLS termination, ingress rate limits and shared-drive retention belong to the deployment environment.
