"""Convert folder inputs independently and publish the successful Word documents."""

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..template_registry import DEFAULT_TEMPLATE_ID, canonical_id, get_template
from .config import Settings
from .conversion import optional_preview, render_document
from .uploads import BatchError, batch_member_name, read_upload, require_batch_size


def _convert_file(path, slot, root, template, template_id=DEFAULT_TEMPLATE_ID):
    with path.open("rb") as stream:
        upload = read_upload(path.name, stream, Settings.load().file_mb)
    folder = root / str(slot)
    folder.mkdir()
    document, _ = render_document(upload.suffix, upload.content, folder, template, template_id=template_id)
    if get_template(template_id).export_cli_pdf:
        optional_preview(document, folder)


def convert_directory(files, output, template, workers, template_id=DEFAULT_TEMPLATE_ID):
    template_id = canonical_id(template_id)
    get_template(template_id)
    require_batch_size(files, template_id)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output, prefix=".pending-") as scratch:
        root = Path(scratch)
        documents = root / "documents"
        documents.mkdir()
        timeout = Settings.load().timeout

        def run(item):
            slot, path = item
            try:
                result = subprocess.run(
                    [sys.executable, "-m", "resume_automation.studio.directory",
                     str(path), str(slot), str(root), str(template), template_id],
                    capture_output=True, timeout=timeout, check=False,
                )
            except subprocess.TimeoutExpired:
                return f"Resume {slot} ({path.name}) exceeded the time limit."
            except OSError:
                return f"Could not start conversion for resume {slot} ({path.name})."
            if result.returncode:
                detail = result.stdout.decode("utf-8", errors="replace").strip().splitlines()
                return f"Resume {slot} ({path.name}): {detail[-1] if detail else 'The conversion worker stopped.'}"
            return None

        used = set()
        with ThreadPoolExecutor(max_workers=min(workers, len(files))) as pool:
            for slot, error in enumerate(pool.map(run, enumerate(files, 1)), 1):
                if error:
                    print(error, file=sys.stderr)
                    continue
                document, = (root / str(slot)).glob("*.docx")
                target = documents / batch_member_name(slot, document.name, used)
                target.parent.mkdir(exist_ok=True)
                document.rename(target)
                if document.with_suffix(".pdf").is_file():
                    document.with_suffix(".pdf").rename(target.with_suffix(".pdf"))
        if not any(documents.iterdir()):
            raise BatchError("No resumes were converted.")
        destination = output / f"batch-{uuid4().hex}"
        documents.rename(destination)
        return destination


if __name__ == "__main__":
    path, slot, root, template, *selection = sys.argv[1:]
    try:
        _convert_file(Path(path), int(slot), Path(root), Path(template), *selection)
    except Exception as exc:
        reason = str(exc) if isinstance(exc, BatchError) else f"Conversion failed ({type(exc).__name__})."
        sys.stdout.buffer.write(reason.encode("utf-8"))
        sys.exit(1)
