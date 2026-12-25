"""Content-addressed publication and portable dependency closure for image views."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

from project_core.serialization import canonical_json_bytes, parse_canonical_json_bytes
from project_core.storage import ArtifactRecord, ArtifactStore
from .contracts import (
    ImageDependency,
    ImageView,
    MAX_DEPTH,
    MAX_DESCRIPTOR_BYTES,
    MAX_ENCODED_BYTES,
    MIME,
    OBJECTS_DIR,
    SUFFIX,
)
from .reader import (
    decode_image,
    image_reader,
    is_image_view,
    render_view,
    rgba_digest,
    sha256,
    to_rgba,
)


def encode_png(image: np.ndarray) -> bytes:
    """Encode RGBA or grayscale pixels without altering hidden RGB/soft alpha."""
    pixels = cv2.cvtColor(image, cv2.COLOR_RGBA2BGRA) if image.ndim == 3 else image
    ok, encoded = cv2.imencode(".png", pixels)
    if not ok:
        raise ValueError("Could not encode image artifact")
    return encoded.tobytes()


def _publish_object(
    store: ArtifactStore,
    ref: str,
    data: bytes,
    *,
    media_type: str,
    producer: str,
    metadata: dict | None = None,
) -> ArtifactRecord:
    """Reuse an exact immutable object; the general storage API stays create-only."""
    extension = "json" if is_image_view(ref) else "png"
    try:
        return store.write_bytes(
            ref,
            data,
            media_type=media_type,
            file_ext=extension,
            producer=producer,
            metadata=metadata,
        )
    except FileExistsError:
        existing = store.read_bytes(ref, max_bytes=MAX_ENCODED_BYTES)
        if existing != data:
            raise ValueError(
                f"Immutable image object conflicts with its SHA-256: {ref}"
            )
        return ArtifactRecord(
            artifact_ref=ref,
            content_sha256=sha256(existing),
            size_bytes=len(existing),
            media_type=media_type,
            file_ext=extension,
            created_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            producer=producer,
            metadata=metadata or {},
        )


class ImageArtifactWriter:
    def __init__(self, store: ArtifactStore, *, producer: str) -> None:
        self.store = store
        self.producer = producer

    def raster(
        self, png_bytes: bytes, *, metadata: dict | None = None
    ) -> ArtifactRecord:
        if not png_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("A raster image object must contain lossless PNG bytes")
        decode_image(png_bytes)
        ref = f"{OBJECTS_DIR}/{sha256(png_bytes).removeprefix('sha256:')}.png"
        return _publish_object(
            self.store,
            ref,
            png_bytes,
            media_type="image/png",
            producer=self.producer,
            metadata=metadata,
        )

    def derived(
        self,
        png_bytes: bytes,
        *,
        source: ArtifactRecord,
        window_px: tuple[int, int, int, int],
        color_mode: str = "rgba",
        replace_alpha: bool = False,
        metadata: dict | None = None,
    ) -> ArtifactRecord:
        """Use a view only if it reproduces every pixel and saves actual bytes.

        A transformed presentation or a processed output that differs from the
        source is persisted as its exact raster. No geometry approximation or
        pipeline replay is permitted here.
        """
        existing_raster_ref = (
            f"{OBJECTS_DIR}/{sha256(png_bytes).removeprefix('sha256:')}.png"
        )
        if self.store.has_artifact(existing_raster_ref):
            return self.raster(png_bytes, metadata=metadata)
        source_path = self.store.resolve_ref(source.artifact_ref)
        if source_path.parent != self.store.resolve_ref(OBJECTS_DIR):
            raise ValueError(
                "Image views require a source owned by the image object store"
            )
        if (
            is_image_view(source_path)
            and len(image_dependency_closure(source_path)) >= MAX_DEPTH - 1
        ):
            return self.raster(png_bytes, metadata=metadata)
        source_native = image_reader.read(
            source_path, expected_sha256=source.content_sha256
        )
        target_native = decode_image(png_bytes)
        if source_native.dtype != np.uint8 or target_native.dtype != np.uint8:
            return self.raster(png_bytes, metadata=metadata)
        source_pixels = to_rgba(source_native)
        target = to_rgba(target_native)
        x, y, w, h = window_px
        if replace_alpha and np.array_equal(
            source_pixels[y : y + h, x : x + w, 3], target[:, :, 3]
        ):
            replace_alpha = False
        alpha_bytes = encode_png(target[:, :, 3]) if replace_alpha else None
        alpha_dependency = (
            ImageDependency(
                sha256(alpha_bytes).removeprefix("sha256:") + ".png",
                sha256(alpha_bytes),
            )
            if alpha_bytes is not None
            else None
        )
        view = ImageView(
            source=ImageDependency(source_path.name, source.content_sha256),
            window_px=window_px,
            color_mode=color_mode,
            alpha=alpha_dependency,
            rgba_sha256=rgba_digest(target),
        )
        alpha_pixels = to_rgba(decode_image(alpha_bytes)) if alpha_bytes else None
        if x + w > source_pixels.shape[1] or y + h > source_pixels.shape[0]:
            return self.raster(png_bytes, metadata=metadata)
        candidate = render_view(view, source_pixels, alpha_pixels)
        if not np.array_equal(candidate, target):
            return self.raster(png_bytes, metadata=metadata)
        data = canonical_json_bytes(view.to_dict())
        alpha_cost = 0
        if alpha_dependency and not self.store.has_artifact(
            f"{OBJECTS_DIR}/{alpha_dependency.file}"
        ):
            alpha_cost = len(alpha_bytes)
        if len(data) + alpha_cost >= len(png_bytes):
            return self.raster(png_bytes, metadata=metadata)
        if alpha_bytes is not None:
            self.raster(alpha_bytes, metadata={"role": "image_view_alpha"})
        ref = f"{OBJECTS_DIR}/{sha256(data).removeprefix('sha256:')}{SUFFIX}"
        return _publish_object(
            self.store,
            ref,
            data,
            media_type=MIME,
            producer=self.producer,
            metadata=metadata,
        )


def image_dependency_closure(
    path: str | Path, *, expected_sha256: str = ""
) -> dict[Path, str]:
    """Validate the complete closure before a copy or deletion decision."""
    closure: dict[Path, str] = {}

    def visit(candidate: Path, expected: str, stack: tuple[Path, ...]) -> None:
        store = ArtifactStore(candidate.absolute().parent)
        candidate = store.resolve_ref(candidate.name)
        if candidate in stack or len(stack) >= MAX_DEPTH:
            raise ValueError("Cyclic or excessively deep image view")
        if candidate in closure:
            if expected and closure[candidate] != expected:
                raise ValueError("Conflicting image dependency hashes")
            return
        data = store.read_bytes(
            candidate.name,
            max_bytes=(
                MAX_DESCRIPTOR_BYTES if is_image_view(candidate) else MAX_ENCODED_BYTES
            ),
        )
        actual = sha256(data)
        if expected and actual != expected:
            raise ValueError(f"Image dependency SHA-256 mismatch: {candidate.name}")
        if is_image_view(candidate):
            if candidate.name != actual.removeprefix("sha256:") + SUFFIX:
                raise ValueError("Image-view filename does not match its content")
            view = ImageView.from_dict(
                parse_canonical_json_bytes(data, max_bytes=MAX_DESCRIPTOR_BYTES)
            )
            for dependency in (view.source, view.alpha):
                if dependency is not None:
                    visit(
                        candidate.parent / dependency.file,
                        dependency.sha256,
                        (*stack, candidate),
                    )
        closure[candidate] = actual

    visit(Path(path), expected_sha256, ())
    return closure


def copy_image_artifact(
    source: str | Path,
    target_store: ArtifactStore,
    *,
    producer: str,
    expected_sha256: str = "",
    metadata: dict | None = None,
) -> ArtifactRecord:
    """Copy owned image objects as a closed, independently readable package."""
    source = Path(source).absolute()
    closure = image_dependency_closure(source, expected_sha256=expected_sha256)
    # Also prove dimensions, mask semantics and the reconstructed pixel digest.
    image_reader.read(source, expected_sha256=closure[source], verify=True)
    result = None
    for path, digest in closure.items():
        suffix = SUFFIX if is_image_view(path) else ".png"
        ref = f"{OBJECTS_DIR}/{digest.removeprefix('sha256:')}{suffix}"
        data = ArtifactStore(path.parent).read_bytes(
            path.name, max_bytes=MAX_ENCODED_BYTES
        )
        if sha256(data) != digest:
            raise ValueError("Image dependency changed while copying")
        if not is_image_view(path) and not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("An image-object dependency must be a lossless PNG")
        record = _publish_object(
            target_store,
            ref,
            data,
            media_type=MIME if is_image_view(path) else "image/png",
            producer=producer,
            metadata=metadata if path == source else None,
        )
        if path == source:
            result = record
    assert result is not None
    return result


def expand_image_refs(store: ArtifactStore, refs: set[str]) -> set[str]:
    result = set(refs)
    for ref in refs:
        if is_image_view(ref):
            for path in image_dependency_closure(store.resolve_ref(ref)):
                result.add(path.relative_to(store.root_dir).as_posix())
    return result


def materialize_png(source: str | Path, target_dir: str | Path) -> Path:
    """Explicit export boundary for programs that require a standalone PNG."""
    pixels = image_reader.rgba(source, verify=True)
    data = encode_png(pixels)
    store = ArtifactStore(Path(target_dir).absolute())
    record = _publish_object(
        store,
        sha256(data).removeprefix("sha256:") + ".png",
        data,
        media_type="image/png",
        producer="image_materialization",
    )
    return store.resolve_ref(record.artifact_ref)
