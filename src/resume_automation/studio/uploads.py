"""Bounded upload validation. Client names are labels and never filesystem paths."""

import re
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from PIL import Image, UnidentifiedImageError

from .config import BATCH_SIZE, FORMATS, MIB


class BatchError(Exception):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Upload:
    name: str
    suffix: str
    content: bytes


def output_name(slot, name):
    stem = re.sub(r'[<>:"/\\|?*]', "_", Path(name).stem)[:80].rstrip(" .")
    return f"{slot:02} - {stem} - Coforge.docx"


def read_upload(name, stream, file_mb):
    label = re.sub(
        r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", "", (name or "").replace("\\", "/").split("/")[-1]
    ).strip()
    suffix = Path(label).suffix.lower()
    if len(label) > 200 or suffix not in FORMATS or label.startswith("~$"):
        raise BatchError("Choose a PDF, DOCX or supported image with a filename under 201 characters.")
    content = stream.read(file_mb * MIB + 1)
    if not content:
        raise BatchError(f"{label} is empty.")
    if len(content) > file_mb * MIB:
        raise BatchError(f"{label} exceeds {file_mb} MB.", 413)
    try:
        if suffix == ".docx":
            with ZipFile(BytesIO(content)) as archive:
                members = archive.infolist()
                if (
                    len(members) > 2500
                    or sum(m.file_size for m in members) > 64 * MIB
                    or any(m.flag_bits & 1 for m in members)
                    or not {"word/document.xml", "[Content_Types].xml"}.issubset(archive.namelist())
                ):
                    raise ValueError
        elif suffix == ".pdf":
            if b"%PDF-" not in content[:1024]:
                raise ValueError
        else:
            expected = {".jpg": "JPEG", ".jpeg": "JPEG", ".tif": "TIFF", ".tiff": "TIFF"}
            with Image.open(BytesIO(content)) as image:
                if (
                    image.format != expected.get(suffix, suffix[1:].upper())
                    or image.width * image.height > 25_000_000
                ):
                    raise ValueError
                image.verify()
    except (
        BadZipFile,
        ValueError,
        OSError,
        SyntaxError,
        UnidentifiedImageError,
        Image.DecompressionBombError,
    ) as exc:
        raise BatchError(f"{label} is damaged, too complex, or does not match its file type.") from exc
    return Upload(label, suffix, content)


def require_five(items):
    if len(items) != BATCH_SIZE:
        raise BatchError("Select exactly five resumes for each batch.")


def fingerprint(uploads):
    digest = sha256()
    for upload in uploads:
        digest.update(sha256(upload.name.encode()).digest())
        digest.update(sha256(upload.content).digest())
    return digest.hexdigest()
