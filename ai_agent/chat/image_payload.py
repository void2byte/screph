"""Prepare approved image references for the runtime's single-image contract.

Pillow owns decoding and file orientation. A single source retains its pixels;
multiple sources use a bounded contact sheet. The frozen PNG is turn-local.
"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from hashlib import sha256
from io import BytesIO
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageOps

from .tool_session import ToolCallCancelled
from .transient_images import AgentImageError, approved_image_refs

MAX_IMAGE_BYTES = 16 * 1024 * 1024
MAX_IMAGE_PIXELS = 24_000_000
MAX_IMAGE_COUNT = 10
SHEET_EDGE = 2048


@contextmanager
def prepare_image_payload(request, *, should_stop=None):
    refs = approved_image_refs(request.as_dict()["attachment_context"])
    if not refs or request.invocation_context.get("competence") == "model_training":
        yield None, {}
        return
    if len(refs) > MAX_IMAGE_COUNT:
        raise AgentImageError("agent.image_count_limit")
    transient = {item.image_id: item for item in request.transient_images}
    if len(transient) != len(request.transient_images):
        raise AgentImageError("agent.image_duplicate_id")
    if sum(item.width * item.height for item in transient.values()) > MAX_IMAGE_PIXELS:
        raise AgentImageError("agent.image_pixel_limit")
    with ExitStack() as resources:
        image, manifest = _prepare_pixels(refs, transient, resources, should_stop)
        with TemporaryDirectory(prefix="screph-agent-images-") as directory:
            target = Path(directory) / "images.png"
            image.save(target, format="PNG")
            if len(refs) == 1 and target.stat().st_size > MAX_IMAGE_BYTES:
                raise AgentImageError("agent.image_byte_limit")
            _check_cancelled(should_stop)
            yield str(target), manifest


def _check_cancelled(should_stop):
    if should_stop and should_stop():
        raise ToolCallCancelled("Agent cancelled while preparing images.")


def _prepare_pixels(refs, transient, resources, should_stop):
    single = len(refs) == 1
    columns = math.ceil(math.sqrt(len(refs)))
    rows = math.ceil(len(refs) / columns)
    cell_width, cell_height = SHEET_EDGE // columns, SHEET_EDGE // rows
    sheet = None
    if not single:
        sheet = Image.new("RGB", (columns * cell_width, rows * cell_height), "white")
        resources.callback(sheet.close)
    manifest = []
    total_bytes = 0
    for index, ref in enumerate(refs):
        _check_cancelled(should_stop)
        try:
            if ref.get("storage") == "memory":
                frame = transient.get(str(ref.get("id") or ""))
                if frame is None:
                    raise AgentImageError("agent.image_memory_source_missing")
                digest = frame.reference()["sha256"]
                if ref.get("sha256") != digest or ref.get("source") != frame.reference()["source"]:
                    raise AgentImageError("agent.image_changed")
                source_image = Image.frombytes("RGBA", (frame.width, frame.height), frame.rgba)
            else:
                raw_path = str(ref.get("path") or "")
                path = Path(raw_path)
                if not path.is_absolute() or raw_path.startswith(("\\\\", "//")):
                    raise AgentImageError("agent.image_local_path_required")
                # Read one handle so that verification and decoding use the same bytes.
                with path.open("rb") as stream:
                    raw = stream.read(MAX_IMAGE_BYTES + 1)
                total_bytes += len(raw)
                if len(raw) > MAX_IMAGE_BYTES or total_bytes > 40 * 1024 * 1024:
                    raise AgentImageError("agent.image_byte_limit")
                digest = sha256(raw).hexdigest()
                source_image = Image.open(BytesIO(raw))
            if ref.get("expected_sha256") and digest != ref["expected_sha256"]:
                source_image.close()
                raise AgentImageError("agent.image_changed")
            with source_image as source:
                if source.width * source.height > MAX_IMAGE_PIXELS:
                    raise AgentImageError("agent.image_pixel_limit")
                if getattr(source, "n_frames", 1) != 1:
                    raise AgentImageError("agent.image_sequence_requires_frame")
                original_size = source.size
                if single and ref.get("storage") == "memory":
                    # Frozen memory pixels already belong to owner geometry;
                    # no EXIF, RGB conversion, thumbnail or label may alter them.
                    pixels = source.copy()
                else:
                    with ImageOps.exif_transpose(source) as oriented:
                        pixels = oriented.convert("RGB")
                resources.callback(pixels.close)
                item_geometry = {}
                if single:
                    coordinate_rule = (
                        "Delivered pixels equal source RGBA pixels; coordinates are source pixels with no scale or offset."
                        if ref.get("storage") == "memory" else
                        "Delivered pixels use EXIF-oriented source geometry with no scale or offset; original_size is before EXIF orientation."
                    )
                    item_geometry = {"delivered_size": list(pixels.size), "coordinate_rule": coordinate_rule}
                else:
                    pixels.thumbnail(
                        (cell_width, cell_height - 24), Image.Resampling.LANCZOS
                    )
                    x, y = (index % columns) * cell_width, (index // columns) * cell_height
                    sheet.paste(pixels, (x, y + 24))
                    ImageDraw.Draw(sheet).text((x + 4, y + 4), str(index + 1), fill="black")
                    item_geometry = {"sheet_rect": [x, y + 24, pixels.width, pixels.height]}
                manifest.append(
                    {
                        "index": index + 1,
                        "id": str(ref.get("id") or ""),
                        "label": str(ref.get("label") or ""),
                        "sha256": digest,
                        "original_size": list(original_size),
                        **item_geometry,
                        **({"source": frame.reference()["source"], "sha256_kind": "rgba_pixels"}
                           if ref.get("storage") == "memory" else {}),
                    }
                )
        except AgentImageError:
            raise
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            raise AgentImageError("agent.image_unreadable") from exc
    _check_cancelled(should_stop)
    delivered = pixels if single else sheet
    return delivered, {
        "format": "single_source_image" if single else "numbered_contact_sheet",
        "size": list(delivered.size),
        "coordinate_rule": manifest[0]["coordinate_rule"] if single else
            "sheet_rect contains resized pixels; original_size is before EXIF orientation. Read owner geometry before preparing changes.",
        "items": manifest,
    }
