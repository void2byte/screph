"""Bounded views of an already approved Canvas frame, in source pixels."""

from __future__ import annotations

from uuid import uuid4

from PySide6.QtCore import QCoreApplication

from ..chat.transient_images import AgentTransientImage
from ..contracts import ActionResult, ActionSpec, ActionStatus


MAX_CROP_EDGE = 2048
MAX_CROPS_PER_TURN = 6
MAX_CROP_PIXELS_PER_TURN = 16_000_000


def canvas_crop_specs():
    return (ActionSpec(
        kind="canvas.inspect_crop", competence="canvas", adapter_key="canvas_crops",
        title=QCoreApplication.translate("AgentCanvasCrops", "Рассмотреть фрагмент изображения"),
        summary="View original pixels from a frame explicitly attached to this turn. "
                "box is [x,y,width,height] in ORIGINAL source-image pixels, with no resizing. "
                "Use crops for small text and visual details; at most 6 crops per turn, "
                "2048 pixels per side. Results include pixels and their source coordinate mapping. "
                "For markup use the original image_id and add the crop origin to local coordinates.",
        input_schema={"type": "object", "additionalProperties": False,
                      "required": ["image_id", "box"], "properties": {
                          "image_id": {"type": "string", "pattern": "^canvas-frame-[a-f0-9]{32}$"},
                          "box": {"type": "array", "minItems": 4, "maxItems": 4,
                                  "items": {"type": "integer", "minimum": 0}},
                      }},
    ),)


class CanvasCropsAgentAdapter:
    key = "canvas_crops"

    def __init__(self, *, frames, check_policy):
        self.frames, self.check_policy = frames, check_policy

    def apply(self, request, spec):
        try:
            self.check_policy()
            reference = self.frames.reference(request.input_payload["image_id"])
            box = request.input_payload["box"]
            validate_crop_box(box, reference["width"], reference["height"])
            # Binary delivery belongs to the turn that holds the approved bytes.
            return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence="canvas",
                                output_payload={"image_id": reference["id"], "source_box": list(box)})
        except (ValueError, RuntimeError) as exc:
            return ActionResult.blocked(kind=spec.kind, competence="canvas", code="agent.canvas.crop_unavailable",
                message=QCoreApplication.translate("AgentCanvasCrops", "Фрагмент недоступен. Проверьте границы и исходный кадр."),
                details={"reason": str(exc)})

    preview = apply


def validate_crop_box(box, width, height):
    if not isinstance(box, (list, tuple)) or len(box) != 4 or any(type(v) is not int for v in box):
        raise ValueError("Crop box requires four integer pixel coordinates")
    x, y, w, h = box
    if min(x, y) < 0 or not 1 <= w <= MAX_CROP_EDGE or not 1 <= h <= MAX_CROP_EDGE:
        raise ValueError("Crop exceeds the allowed dimensions")
    if x + w > width or y + h > height:
        raise ValueError("Crop lies outside the attached image")


def crop_attached_frame(frame: AgentTransientImage, box) -> AgentTransientImage:
    validate_crop_box(box, frame.width, frame.height)
    x, y, w, h = box
    stride = frame.width * 4
    pixels = b"".join(frame.rgba[row * stride + x * 4:row * stride + (x + w) * 4]
                      for row in range(y, y + h))
    return AgentTransientImage(
        image_id="canvas-crop-" + uuid4().hex, width=w, height=h, rgba=pixels,
        source={"kind": "canvas_crop", "parent_image_id": frame.image_id,
                "parent_sha256": frame.reference()["sha256"], "source_box": list(box),
                "source_revision": frame.source.get("revision", "")},
        label=QCoreApplication.translate("AgentCanvasCrops", "Фрагмент изображения"),
    )


def crop_manifest(image):
    return {"format": "source_crop", "size": [image.width, image.height],
            "coordinate_rule": "Original coordinates = crop coordinates + source_box[:2]. "
                               "Use parent_image_id for markup; crop IDs cannot authorize image actions.",
            "items": [image.reference()]}
