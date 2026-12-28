# Pystern Blot
# SPDX-License-Identifier: GPL-3.0-only
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.

"""Lab-book attachment files, Qt-free: what a file is (from its first
bytes, never its extension), whether it may be attached, and what to warn
about before it is.

Accepted: JPEG, PNG, TIFF (JPEG-compressed TIFFs included) and PDF. HEIC and
HEIF are refused with a remedy; anything else is refused. A file above
WARN_BYTES gets a warning; above MAX_BYTES (an archive's per-file limit, so
the project can always travel in a .pbarchive) it is refused. Files are
stored byte for byte: EXIF data, GPS position included, is kept, and the
Add dialog says so (has_gps).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .image_utils import detect_lossy_jpeg

JPEG = "image/jpeg"
PNG = "image/png"
TIFF = "image/tiff"
PDF = "application/pdf"
MEDIA_TYPES = (JPEG, PNG, TIFF, PDF)
IMAGE_TYPES = (JPEG, PNG, TIFF)

WARN_BYTES = 50 * 1000 * 1000
MAX_BYTES = 512 * 1024 * 1024        # storage.MAX_MEMBER_UNCOMPRESSED_BYTES

HEIC_REFUSAL = "HEIC is not supported; export the photo as JPEG or PNG."
OTHER_REFUSAL = "Only JPEG, PNG, TIFF and PDF files can be attached."
GPS_WARNING = ("This photo records where it was taken (GPS position). The file is kept as "
               "it is, so the position stays in it and travels with archives and lab book "
               "file exports.")

_HEIF_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"hevm", b"hevs",
                b"mif1", b"msf1", b"heif"}
_GPS_IFD = 0x8825


class AttachmentRefused(ValueError):
    """The file cannot be attached; the message says why."""


def sniff_media_type(head: bytes) -> str | None:
    """The media type from a file's first bytes; "heic" for HEIC/HEIF;
    None when it is none of the accepted types."""
    if head.startswith(b"\xff\xd8\xff"):
        return JPEG
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return PNG
    if head[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
        return TIFF
    if head.startswith(b"%PDF-"):
        return PDF
    if head[4:8] == b"ftyp":
        brands = {head[8:12]} | {head[i:i + 4] for i in range(16, min(len(head), 64), 4)}
        if brands & _HEIF_BRANDS:
            return "heic"
    return None


def has_gps(path: str | Path) -> bool:
    """Whether an image carries EXIF GPS tags (JPEG, PNG eXIf, TIFF). Never
    raises: an unreadable file is reported as without."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            return bool(im.getexif().get_ifd(_GPS_IFD))
    except Exception:  # noqa: BLE001 - only a warning depends on it
        return False


def extension(media_type: str, name: str = "") -> str:
    """The file extension a copy of the attachment gets (notebook export):
    the original's when it fits the type, else the type's own."""
    suffix = Path(name).suffix.lower()
    allowed = {JPEG: (".jpg", ".jpeg"), PNG: (".png",), TIFF: (".tif", ".tiff"),
               PDF: (".pdf",)}.get(media_type, ())
    if suffix in allowed:
        return suffix
    return allowed[0] if allowed else ".bin"


@dataclass(frozen=True)
class Candidate:
    """A file checked for attaching."""
    path: Path
    name: str
    size: int
    media_type: str
    lossy_jpeg: str | None     # what image_utils.detect_lossy_jpeg found
    gps: bool

    @property
    def large(self) -> bool:
        return self.size > WARN_BYTES


def inspect(path: str | Path) -> Candidate:
    """Check a file; AttachmentRefused (with the reason) if it cannot be
    attached; OSError if it cannot be read."""
    path = Path(path)
    size = path.stat().st_size
    with open(path, "rb") as f:
        head = f.read(64)
    media_type = sniff_media_type(head)
    if media_type == "heic":
        raise AttachmentRefused(HEIC_REFUSAL)
    if media_type is None:
        raise AttachmentRefused(OTHER_REFUSAL)
    if size > MAX_BYTES:
        raise AttachmentRefused(
            f"{path.name} is {size / 1e6:.0f} MB: attachments are limited to "
            f"{MAX_BYTES // (1024 * 1024)} MiB, the largest file a project archive can carry.")
    lossy = detect_lossy_jpeg(path) if media_type in (JPEG, TIFF) else None
    gps = has_gps(path) if media_type in IMAGE_TYPES else False
    return Candidate(path=path, name=path.name, size=size, media_type=media_type,
                     lossy_jpeg=lossy, gps=gps)
