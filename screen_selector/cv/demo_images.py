"""Offline, immutable teaching-image catalog owned by the CV subsystem.

The packaged resources use the same app-root resolver as other application
assets. This module neither downloads nor modifies files. Callers must freeze
selected pixels and :meth:`CVDemoImage.provenance` in their project artifacts.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import re
from typing import TYPE_CHECKING, Any

from utils.app_paths import get_resource_file

if TYPE_CHECKING:
    import numpy as np


CATALOG_SCHEMA = "screph.cv.demo-images/1"
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_PACK_BYTES = 20 * 1024 * 1024
MAX_IMAGE_PIXELS = 4_000_000
_MANIFEST_LIMIT = 256 * 1024
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_ID = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")


class CVDemoImageError(ValueError):
    """Missing, corrupt, or unsupported bundled teaching-image material."""


@dataclass(frozen=True)
class CVDemoImage:
    image_id: str
    title: str
    description: str
    tasks: tuple[str, ...]
    relative_path: str
    sha256: str
    size_bytes: int
    width: int
    height: int
    color_mode: str
    image_format: str
    license_id: str
    author: str
    source_url: str
    download_url: str
    source_revision: str
    license_evidence_url: str
    license_statement: str
    upstream_processing: str
    pack_id: str
    pack_version: str

    def provenance(self) -> dict[str, Any]:
        """Portable provenance and notices, without an installation-local ref.

        Preserve this with the frozen pixels, including when copying a study to
        another project. ``sha256`` identifies the original encoded asset; the
        frozen-input owner separately hashes the decoded BGR pixel artifact.
        """
        catalog = _read_catalog()
        if self not in catalog.images:
            raise CVDemoImageError("The selected demo image is no longer in this catalog")
        licenses = {
            record["license_id"]: _verified_bytes(catalog.root, record).decode("utf-8")
            for record in catalog.licenses
        }
        return {
            "kind": "cv_demo_image",
            "pack_id": self.pack_id,
            "pack_version": self.pack_version,
            "image_id": self.image_id,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "width": self.width,
            "height": self.height,
            "source_color_mode": self.color_mode,
            "source_url": self.source_url,
            "download_url": self.download_url,
            "source_revision": self.source_revision,
            "license_id": self.license_id,
            "author": self.author,
            "license_evidence_url": self.license_evidence_url,
            "license_statement": self.license_statement,
            "upstream_processing": self.upstream_processing,
            "pixel_conversion": "Pillow RGB; alpha composited over white; contiguous BGR uint8",
            "notice": f"{self.title}: {self.author}. {self.license_statement}",
            "license_text": (self.license_statement if self.license_id == "LicenseRef-Public-Domain"
                             else licenses[self.license_id]),
            "upstream_notice": licenses["BSD-3-Clause"],
        }


@dataclass(frozen=True)
class _Catalog:
    root: Path
    images: tuple[CVDemoImage, ...]
    default_image_ids: tuple[str, ...]
    licenses: tuple[dict[str, Any], ...]


def _asset_path(root: Path, relative_path: str) -> Path:
    if not isinstance(relative_path, str) or not relative_path or "\\" in relative_path:
        raise CVDemoImageError("Invalid demo asset relative path")
    relative = PurePosixPath(relative_path)
    if relative.is_absolute() or any(p in (".", "..") or ":" in p for p in relative.parts):
        raise CVDemoImageError("Demo asset path must stay inside the bundled catalog")
    if relative.as_posix() != relative_path:
        raise CVDemoImageError("Demo asset path must be normalized")
    resolved = root.joinpath(*relative.parts).resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise CVDemoImageError("Demo asset path escapes the bundled catalog")
    return resolved


def _verified_bytes(root: Path, record: dict[str, Any]) -> bytes:
    path = _asset_path(root, record["relative_path"])
    expected_size = record["size_bytes"]
    if type(expected_size) is not int or not 0 < expected_size <= MAX_IMAGE_BYTES:
        raise CVDemoImageError("Invalid demo asset size")
    try:
        with path.open("rb") as stream:
            data = stream.read(expected_size + 1)
    except OSError as exc:
        raise CVDemoImageError(f"Bundled CV example is unavailable: {path.name}") from exc
    if len(data) != expected_size or hashlib.sha256(data).hexdigest() != record["sha256"]:
        raise CVDemoImageError(f"Bundled CV example failed its integrity check: {path.name}")
    return data


def _read_catalog() -> _Catalog:
    root = get_resource_file("screen_selector", "cv", "demo_assets").resolve()
    try:
        with _asset_path(root, "manifest.json").open("rb") as stream:
            raw = stream.read(_MANIFEST_LIMIT + 1)
        if len(raw) > _MANIFEST_LIMIT:
            raise CVDemoImageError("CV demo catalog exceeds its size limit")
        manifest = json.loads(raw)
        if manifest["schema"] != CATALOG_SCHEMA:
            raise CVDemoImageError("Unsupported CV demo catalog schema")
        pack_id, version = manifest["pack_id"], manifest["pack_version"]
        if not _ID.fullmatch(pack_id) or not isinstance(version, str) or not version:
            raise CVDemoImageError("Invalid CV demo catalog identity")
        records = manifest["images"]
        if not isinstance(records, list) or not 1 <= len(records) <= 20:
            raise CVDemoImageError("Invalid number of CV demo images")
        images = []
        for record in records:
            image = CVDemoImage(**{**record, "tasks": tuple(record["tasks"]),
                                  "pack_id": pack_id, "pack_version": version})
            if not _ID.fullmatch(image.image_id) or not _DIGEST.fullmatch(image.sha256):
                raise CVDemoImageError("Invalid CV demo image identity or digest")
            if (type(image.width) is not int or type(image.height) is not int
                    or min(image.width, image.height) < 1
                    or image.width * image.height > MAX_IMAGE_PIXELS):
                raise CVDemoImageError("Invalid CV demo image dimensions")
            if type(image.size_bytes) is not int or not 0 < image.size_bytes <= MAX_IMAGE_BYTES:
                raise CVDemoImageError("Invalid CV demo image size")
            if image.color_mode not in ("L", "RGB", "RGBA") or image.image_format not in ("PNG", "JPEG"):
                raise CVDemoImageError("Unsupported CV demo image encoding")
            if image.license_id not in ("CC0-1.0", "LicenseRef-Public-Domain"):
                raise CVDemoImageError("Unsupported CV demo image license")
            if (not isinstance(record["tasks"], list) or not image.tasks
                    or any(not isinstance(task, str) or not task for task in image.tasks)):
                raise CVDemoImageError("Missing CV demo task descriptions")
            for name in ("title", "description", "author", "source_url", "download_url",
                         "source_revision", "license_evidence_url", "license_statement",
                         "upstream_processing"):
                if not isinstance(getattr(image, name), str) or not getattr(image, name):
                    raise CVDemoImageError(f"Missing CV demo provenance: {name}")
            _asset_path(root, image.relative_path)
            images.append(image)
        ids = {image.image_id for image in images}
        if len(ids) != len(images) or len({image.relative_path for image in images}) != len(images):
            raise CVDemoImageError("Duplicate CV demo image identity or path")
        if sum(image.size_bytes for image in images) > MAX_PACK_BYTES:
            raise CVDemoImageError("CV demo pack exceeds its size budget")
        default_ids = tuple(manifest["default_image_ids"])
        if not 1 <= len(default_ids) <= 6 or len(set(default_ids)) != len(default_ids) or not set(default_ids) <= ids:
            raise CVDemoImageError("Invalid CV demo starter selection")
        licenses = tuple(manifest["licenses"])
        if {entry["license_id"] for entry in licenses} != {"CC0-1.0", "BSD-3-Clause"}:
            raise CVDemoImageError("CV demo catalog is missing its license notices")
        for entry in licenses:
            _verified_bytes(root, entry).decode("utf-8")
        if not _asset_path(root, "NOTICE.md").is_file():
            raise CVDemoImageError("CV demo catalog is missing NOTICE.md")
        return _Catalog(root, tuple(images), default_ids, licenses)
    except CVDemoImageError:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise CVDemoImageError("Bundled CV demo catalog is missing or invalid") from exc


def list_demo_images() -> tuple[CVDemoImage, ...]:
    """List available metadata without decoding full-size images or using a network."""
    return _read_catalog().images


def get_default_demo_image_ids() -> tuple[str, ...]:
    """Suggested six inputs; listing them never starts a run or loads pixels."""
    return _read_catalog().default_image_ids


def get_demo_image(image_id: str) -> CVDemoImage:
    for image in list_demo_images():
        if image.image_id == image_id:
            return image
    raise CVDemoImageError(f"Unknown CV demo image: {image_id}")


def resolve_demo_image(image_id: str) -> Path:
    """Resolve one original asset and verify its encoded bytes; never substitute it."""
    catalog = _read_catalog()
    for image in catalog.images:
        if image.image_id == image_id:
            _verified_bytes(catalog.root, {"relative_path": image.relative_path,
                                          "size_bytes": image.size_bytes, "sha256": image.sha256})
            return _asset_path(catalog.root, image.relative_path)
    raise CVDemoImageError(f"Unknown CV demo image: {image_id}")


def load_demo_image_bgr(image_id: str) -> np.ndarray:
    """Return an independent contiguous uint8 H×W×3 array for OpenCV.

    Grayscale is expanded to three equal channels; transparency is composited
    over white. Dimensions are unchanged. The bytes verified are the same bytes
    decoded, so a replaced file cannot enter through a second unverified read.
    """
    import numpy as np
    from PIL import Image

    catalog = _read_catalog()
    image = next((item for item in catalog.images if item.image_id == image_id), None)
    if image is None:
        raise CVDemoImageError(f"Unknown CV demo image: {image_id}")
    data = _verified_bytes(catalog.root, {"relative_path": image.relative_path,
                                        "size_bytes": image.size_bytes, "sha256": image.sha256})
    try:
        with Image.open(BytesIO(data)) as decoded:
            if (decoded.size != (image.width, image.height) or decoded.mode != image.color_mode
                    or decoded.format != image.image_format):
                raise CVDemoImageError(f"CV example encoding disagrees with its manifest: {image_id}")
            if decoded.mode == "RGBA":
                background = Image.new("RGBA", decoded.size, (255, 255, 255, 255))
                rgb = Image.alpha_composite(background, decoded).convert("RGB")
            else:
                rgb = decoded.convert("RGB")
            return np.ascontiguousarray(np.asarray(rgb, dtype=np.uint8)[:, :, ::-1])
    except CVDemoImageError:
        raise
    except (OSError, ValueError) as exc:
        raise CVDemoImageError(f"Cannot decode bundled CV example: {image_id}") from exc
