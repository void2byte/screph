"""Validate model suggestions independently of the transport and presentation."""

from dataclasses import dataclass
import json

from jsonschema import Draft202012Validator
from visual_authoring import GeometryBounds

OBJECT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["class_id", "shape", "box", "points"],
    "properties": {
        "class_id": {"type": "string", "minLength": 1, "maxLength": 160},
        "shape": {"enum": ["rect", "ellipse", "polygon"]},
        "box": {
            "type": "array",
            "items": {"type": "number"},
            "minItems": 4,
            "maxItems": 4,
        },
        "points": {
            "type": "array",
            "maxItems": 256,
            "items": {
                "type": "array",
                "items": {"type": "number"},
                "minItems": 2,
                "maxItems": 2,
            },
        },
    },
}
ANNOTATION_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["sample_id", "objects", "label_id"],
    "properties": {
        "sample_id": {"type": "string"},
        "objects": {"type": "array", "maxItems": 200, "items": OBJECT_SCHEMA},
        "label_id": {"type": ["string", "null"]},
    },
}


@dataclass(frozen=True)
class Region:
    class_id: str
    shape: str
    box: tuple[float, ...]
    points: tuple[tuple[float, float], ...]

    def as_dict(self):
        return {
            "class_id": self.class_id,
            "shape": self.shape,
            "box": list(self.box),
            "points": [list(p) for p in self.points],
        }

    @property
    def bounds(self):
        if self.shape == "polygon":
            return GeometryBounds.from_points(self.points)
        return GeometryBounds.from_xywh(*self.box)

    def mask(self, width, height):
        from ..mask_authoring import rasterize_simple_polygon

        if self.shape == "polygon":
            return rasterize_simple_polygon(
                width=width, height=height, points=self.points
            )
        from ..instance_mask import BinaryInstanceMask
        import numpy as np

        bounds = self.bounds
        y, x = np.ogrid[:height, :width]
        if self.shape == "ellipse":
            pixels = (
                ((x + 0.5 - (bounds.left + bounds.right) / 2) / (bounds.width / 2)) ** 2
                + ((y + 0.5 - (bounds.top + bounds.bottom) / 2) / (bounds.height / 2))
                ** 2
            ) <= 1
        else:
            pixels = (
                (x + 0.5 >= bounds.left)
                & (x + 0.5 < bounds.right)
                & (y + 0.5 >= bounds.top)
                & (y + 0.5 < bounds.bottom)
            )
        return BinaryInstanceMask(
            width, height, np.packbits(pixels, bitorder="little").tobytes()
        )


@dataclass(frozen=True)
class AnnotationProposal:
    sample_id: str
    regions: tuple[Region, ...]
    label_id: str | None

    def as_dict(self):
        return {
            "sample_id": self.sample_id,
            "label_id": self.label_id,
            "objects": [r.as_dict() for r in self.regions],
        }


def parse_proposal(text, *, sample, plan, shape) -> AnnotationProposal:
    if not isinstance(text, str) or len(text) > 200000:
        raise ValueError("Annotation response exceeds its limit")
    payload = json.loads(text)
    json.dumps(payload, allow_nan=False)
    Draft202012Validator(ANNOTATION_SCHEMA).validate(payload)
    if payload["sample_id"] != sample.sample_id:
        raise ValueError("Annotation belongs to another image")
    allowed = {item.class_id for item in plan.classes}
    regions = tuple(
        Region(
            row["class_id"],
            row["shape"],
            tuple(row["box"]),
            tuple(tuple(p) for p in row["points"]),
        )
        for row in payload["objects"]
    )
    label = payload["label_id"]
    if plan.task_ref.startswith("classification."):
        if regions or label is not None and label not in allowed:
            raise ValueError("Invalid classification proposal")
    elif label is not None:
        raise ValueError("A spatial dataset requires regions, not a whole-image class")
    for region in regions:
        if region.class_id not in allowed or region.shape != shape:
            raise ValueError("Unexpected class or region shape")
        if region.shape != "polygon" and region.points:
            raise ValueError("Non-polygon regions cannot carry points")
        bounds = region.bounds
        if (
            bounds.width < 1
            or bounds.height < 1
            or bounds.left < 0
            or bounds.top < 0
            or bounds.right > sample.width
            or bounds.bottom > sample.height
        ):
            raise ValueError("Region is outside the source image")
        if region.shape == "polygon":
            from ..mask_authoring import rasterize_simple_polygon

            rasterize_simple_polygon(
                width=sample.width, height=sample.height, points=region.points
            )
    return AnnotationProposal(sample.sample_id, regions, label)
