"""Publish a CLI folder batch only after all five editable resumes are ready."""

from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .config import BATCH_SIZE, Settings
from .conversion import render_document
from .uploads import BatchError, output_name, read_upload, require_five


def _convert_file(upload, slot, root, template):
    folder = root / str(slot)
    folder.mkdir()
    document, _ = render_document(upload.suffix, upload.content, folder, template)
    document.replace(root / "documents" / output_name(slot, upload.name))


def convert_directory(files, output, template, workers):
    require_five(files)
    uploads = []
    file_mb = Settings.load().file_mb
    for path in files:
        with path.open("rb") as stream:
            uploads.append(read_upload(path.name, stream, file_mb))
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output, prefix=".pending-") as scratch:
        root = Path(scratch)
        documents = root / "documents"
        documents.mkdir()
        with ProcessPoolExecutor(max_workers=min(workers, BATCH_SIZE)) as pool:
            futures = [
                pool.submit(_convert_file, upload, i, root, template) for i, upload in enumerate(uploads, 1)
            ]
            for i, future in enumerate(futures, 1):
                try:
                    future.result()
                except Exception as exc:
                    raise BatchError(f"Resume {i} could not be converted ({type(exc).__name__}).") from exc
        destination = output / f"batch-{uuid4().hex}"
        documents.rename(destination)
        return destination
