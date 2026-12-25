"""Verified encoded source bytes and the pixel identity of a Canvas image.

No Canvas, application or Qt imports are needed to verify file bytes. Image
operations load Qt on demand and use the same normalization as Capture preview.

The image identity (ADR-050) is SHA-256 of the normalized RGBA8888 pixels and
their size. PNG metadata, density, colour profile and DPR are not part of it,
so the same pixels in any file or encoding have one identity.
"""

import hashlib
from pathlib import Path
import re

# Written into the canonical project; a project without it stores PNG identities
# and is migrated once by scripts/dev/migrate_project_image_identity.py.
IMAGE_IDENTITY_SCHEME = "rgba8888-sha256.v1"
_IDENTITY_HEADER = b"screph-image-rgba8888.v1\0"


class SourceMaterialIdentityError(ValueError):
    pass


def read_verified_source_material(path, *, file_sha256: str) -> bytes:
    digest = str(file_sha256).removeprefix("sha256:")
    if re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise SourceMaterialIdentityError("Source material requires an exact file SHA-256")
    encoded = Path(path).read_bytes()
    if hashlib.sha256(encoded).hexdigest() != digest:
        raise SourceMaterialIdentityError("Source material bytes changed")
    return encoded


def normalize_source_preview_image(image):
    """Use one pixel format for Capture publication and durable image identity."""
    from PySide6.QtGui import QImage

    normalized = image.convertToFormat(QImage.Format.Format_RGBA8888)
    if normalized.isNull():
        raise SourceMaterialIdentityError("Source material cannot be decoded")
    normalized.setDevicePixelRatio(1.0)
    return normalized


def image_identity(image) -> str:
    """SHA-256 of the normalized pixels and size: tens of milliseconds, no encoding."""
    from PySide6.QtGui import QImage

    if image is None or image.isNull():
        raise SourceMaterialIdentityError("Image identity requires pixels")
    if image.format() != QImage.Format.Format_RGBA8888:
        image = normalize_source_preview_image(image)
    width, height = image.width(), image.height()
    hasher = hashlib.sha256(_IDENTITY_HEADER)
    hasher.update(width.to_bytes(4, "little") + height.to_bytes(4, "little"))
    row = width * 4
    if image.bytesPerLine() == row:
        hasher.update(image.constBits())
    else:  # never padded for RGBA8888 today, but rows are what identify the image
        bits = memoryview(image.constBits())
        stride = image.bytesPerLine()
        for y in range(height):
            hasher.update(bits[y * stride:y * stride + row])
    return hasher.hexdigest()


def decode_source_material(encoded: bytes, *, image_identity_sha256: str = ""):
    """Decode saved bytes as Capture publishes them; verify a declared identity."""
    from PySide6.QtGui import QImage

    image = normalize_source_preview_image(QImage.fromData(encoded))
    if image_identity_sha256:
        expected = str(image_identity_sha256).removeprefix("sha256:")
        if image_identity(image) != expected:
            raise SourceMaterialIdentityError("Source material image identity changed")
    return image


def source_material_matches_image(encoded: bytes, image) -> bool:
    from PySide6.QtGui import QImage

    decoded = decode_source_material(encoded)
    return (not image.isNull()
            and decoded == image.convertToFormat(QImage.Format.Format_RGBA8888))
