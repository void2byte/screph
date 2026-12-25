"""Strict, loss-aware COCO interchange for instance-segmentation drafts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from hashlib import sha256
import json
from pathlib import Path

from project_core import canonical_json_bytes

from .coco_mask import (
    CocoMaskError,
    binary_mask_from_coco_rle,
    binary_mask_to_coco_rle,
)
from .image_draft import ImageClassDefinition
from .instance_mask import BinaryInstanceMask, require_mask_dimensions
from .mask_authoring import rasterize_simple_polygon
from .segmentation_store import (
    INSTANCE_SEGMENTATION_TASK_REF,
    NewSegmentationInstance,
    SegmentationDraftStore,
    SegmentationSceneDisposition,
    SegmentationSourceKind,
)


COCO_SEGMENTATION_INTERCHANGE_FORMAT = "screph.coco_instance_segmentation.v1"
_POLYGON_POLICIES = frozenset(("reject", "rasterize"))
_PALETTE = (
    "#ef4444",
    "#3b82f6",
    "#22c55e",
    "#f59e0b",
    "#a855f7",
    "#06b6d4",
    "#ec4899",
    "#84cc16",
)


class SegmentationFormatError(ValueError):
    pass


def segmentation_to_coco(store: SegmentationDraftStore) -> dict[str, object]:
    """Export exact canonical masks as compressed COCO RLE."""

    if not isinstance(store, SegmentationDraftStore):
        raise TypeError("store must be SegmentationDraftStore")
    classes = store.list_classes()
    samples = _all_samples(store)
    category_id_by_class = {
        item.class_id: index + 1 for index, item in enumerate(classes)
    }
    image_id_by_sample = {
        item.sample_id: index + 1 for index, item in enumerate(samples)
    }
    annotations: list[dict[str, object]] = []
    annotation_id = 1
    for sample in samples:
        for instance in store.list_instances(sample.sample_id):
            bounds = instance.mask.bounds.to_bbox_payload()
            annotations.append(
                {
                    "id": annotation_id,
                    "image_id": image_id_by_sample[sample.sample_id],
                    "category_id": category_id_by_class[instance.class_id],
                    "segmentation": binary_mask_to_coco_rle(instance.mask),
                    "bbox": [
                        bounds["x"],
                        bounds["y"],
                        bounds["w"],
                        bounds["h"],
                    ],
                    "area": instance.mask.area,
                    "iscrowd": 0,
                    "screph_instance_id": instance.instance_id,
                    "screph_mask_sha256": instance.mask_sha256,
                    "screph_source_kind": instance.source_kind.value,
                    "screph_source_ref": instance.source_ref,
                }
            )
            annotation_id += 1
    return {
        "info": {
            "description": store.summary().name,
            "screph_format": COCO_SEGMENTATION_INTERCHANGE_FORMAT,
            "screph_dataset_id": store.draft_id,
            "screph_task_ref": INSTANCE_SEGMENTATION_TASK_REF,
            "screph_mask_policy": "exact-compressed-rle",
        },
        "licenses": [],
        "categories": [
            {
                "id": category_id_by_class[item.class_id],
                "name": item.name,
                "supercategory": "",
                "screph_class_id": item.class_id,
                "screph_color": item.color,
            }
            for item in classes
        ],
        "images": [
            {
                "id": image_id_by_sample[item.sample_id],
                "file_name": item.original_name,
                "width": item.width,
                "height": item.height,
                "screph_sample_id": item.sample_id,
                "screph_artifact_ref": item.artifact_ref,
                "screph_content_sha256": item.content_sha256,
                "screph_scene_disposition": item.state.disposition.value,
            }
            for item in samples
        ],
        "annotations": annotations,
    }


def write_segmentation_coco(
    store: SegmentationDraftStore,
    destination: str | Path,
) -> Path:
    path = Path(destination).resolve(strict=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(canonical_json_bytes(segmentation_to_coco(store)))
    return path.resolve(strict=True)


def import_segmentation_coco(
    store: SegmentationDraftStore,
    payload_or_path: Mapping[str, object] | str | Path,
    *,
    expected_revision: int,
    polygon_policy: str = "reject",
) -> int:
    """Import COCO masks atomically.

    RLE is lossless.  Polygon annotations are rejected by default; callers may
    explicitly choose ``rasterize`` to convert them to source-pixel masks.
    Standard COCO images without annotations are treated as reviewed empty
    scenes.  Screph exports preserve their explicit scene disposition.
    """

    if not isinstance(store, SegmentationDraftStore):
        raise TypeError("store must be SegmentationDraftStore")
    if polygon_policy not in _POLYGON_POLICIES:
        raise ValueError("polygon_policy must be 'reject' or 'rasterize'")
    payload = _load_mapping(payload_or_path)
    categories = _mapping_sequence(payload.get("categories"), "categories")
    images = _mapping_sequence(payload.get("images"), "images")
    annotations = _mapping_sequence(payload.get("annotations"), "annotations")

    class_by_category: dict[int, ImageClassDefinition] = {}
    for index, category in enumerate(categories):
        category_id = _coco_id(category, "id", f"categories[{index}]")
        if category_id in class_by_category:
            raise SegmentationFormatError("COCO category IDs must be unique")
        try:
            definition = ImageClassDefinition(
                class_id=str(
                    category.get("screph_class_id")
                    or f"class:coco-{category_id}"
                ),
                name=str(category["name"]),
                color=str(
                    category.get("screph_color")
                    or _PALETTE[index % len(_PALETTE)]
                ),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise SegmentationFormatError(
                f"Invalid COCO category {category_id}: {exc}"
            ) from exc
        class_by_category[category_id] = definition

    samples = _all_samples(store)
    samples_by_id = {item.sample_id: item for item in samples}
    samples_by_name: dict[str, list[object]] = {}
    for sample in samples:
        samples_by_name.setdefault(sample.original_name, []).append(sample)
    sample_by_image: dict[int, object] = {}
    explicit_dispositions: dict[str, SegmentationSceneDisposition] = {}
    mapped_sample_ids: set[str] = set()
    for index, image in enumerate(images):
        image_id = _coco_id(image, "id", f"images[{index}]")
        if image_id in sample_by_image:
            raise SegmentationFormatError("COCO image IDs must be unique")
        screph_sample_id = image.get("screph_sample_id")
        if screph_sample_id is not None:
            sample = samples_by_id.get(str(screph_sample_id))
            if sample is None:
                raise SegmentationFormatError(
                    f"COCO image {image_id} refers to an unknown Screph sample"
                )
        else:
            matches = samples_by_name.get(str(image.get("file_name") or ""), ())
            if len(matches) != 1:
                raise SegmentationFormatError(
                    f"COCO image {image_id} does not uniquely match an imported sample"
                )
            sample = matches[0]
        if int(image.get("width", -1)) != sample.width or int(
            image.get("height", -1)
        ) != sample.height:
            raise SegmentationFormatError(
                f"COCO image {image_id} dimensions do not match {sample.sample_id}"
            )
        if sample.sample_id in mapped_sample_ids:
            raise SegmentationFormatError(
                f"COCO sample {sample.sample_id} is mapped by more than one image"
            )
        mapped_sample_ids.add(sample.sample_id)
        sample_by_image[image_id] = sample
        raw_disposition = image.get("screph_scene_disposition")
        if raw_disposition is not None:
            try:
                explicit_dispositions[sample.sample_id] = (
                    SegmentationSceneDisposition(str(raw_disposition))
                )
            except ValueError as exc:
                raise SegmentationFormatError(
                    f"Unsupported scene disposition: {raw_disposition}"
                ) from exc

    instances: list[NewSegmentationInstance] = []
    instance_samples: set[str] = set()
    seen_instance_ids: set[str] = set()
    for index, annotation in enumerate(annotations):
        annotation_id = _coco_id(annotation, "id", f"annotations[{index}]")
        if int(annotation.get("iscrowd", 0)) != 0:
            raise SegmentationFormatError(
                "COCO crowd regions cannot be imported without losing crowd semantics"
            )
        image_id = _coco_id(annotation, "image_id", f"annotations[{index}]")
        category_id = _coco_id(
            annotation, "category_id", f"annotations[{index}]"
        )
        sample = sample_by_image.get(image_id)
        definition = class_by_category.get(category_id)
        if sample is None or definition is None:
            raise SegmentationFormatError(
                f"COCO annotation {annotation_id} refers to an unknown image or category"
            )
        mask = _annotation_mask(
            annotation.get("segmentation"),
            width=sample.width,
            height=sample.height,
            annotation_id=annotation_id,
            polygon_policy=polygon_policy,
        )
        instance_id = str(
            annotation.get("screph_instance_id")
            or f"instance:coco-{annotation_id}"
        )
        if instance_id in seen_instance_ids:
            raise SegmentationFormatError("COCO instance IDs must be unique")
        seen_instance_ids.add(instance_id)
        source_kind, source_ref = _annotation_source(annotation, annotation_id)
        try:
            instance = NewSegmentationInstance(
                instance_id=instance_id,
                sample_id=sample.sample_id,
                class_id=definition.class_id,
                mask=mask,
                source_kind=source_kind,
                source_ref=source_ref,
            )
        except (TypeError, ValueError) as exc:
            raise SegmentationFormatError(
                f"Invalid COCO annotation {annotation_id}: {exc}"
            ) from exc
        expected_digest = annotation.get("screph_mask_sha256")
        if expected_digest is not None and str(expected_digest) != _mask_sha256(mask):
            raise SegmentationFormatError(
                f"COCO annotation {annotation_id} mask digest does not match its pixels"
            )
        instances.append(instance)
        instance_samples.add(sample.sample_id)

    dispositions: dict[str, SegmentationSceneDisposition] = {}
    for sample_id in mapped_sample_ids:
        explicit = explicit_dispositions.get(sample_id)
        if sample_id in instance_samples:
            if explicit is not None and explicit is not SegmentationSceneDisposition.ANNOTATED:
                raise SegmentationFormatError(
                    f"COCO sample {sample_id} has masks but is marked {explicit.value}"
                )
            dispositions[sample_id] = SegmentationSceneDisposition.ANNOTATED
        else:
            dispositions[sample_id] = (
                explicit
                if explicit is not None
                else SegmentationSceneDisposition.EMPTY
            )
    return store.import_annotations(
        classes=tuple(class_by_category.values()),
        instances=instances,
        sample_dispositions=dispositions,
        expected_revision=expected_revision,
    )


def _annotation_mask(
    segmentation: object,
    *,
    width: int,
    height: int,
    annotation_id: int,
    polygon_policy: str,
) -> BinaryInstanceMask:
    if isinstance(segmentation, Mapping):
        try:
            mask = binary_mask_from_coco_rle(segmentation)
        except (CocoMaskError, TypeError, ValueError) as exc:
            raise SegmentationFormatError(
                f"Invalid COCO RLE at annotation {annotation_id}: {exc}"
            ) from exc
        if mask.width != width or mask.height != height:
            raise SegmentationFormatError(
                f"COCO mask dimensions mismatch at annotation {annotation_id}"
            )
        return mask
    if polygon_policy == "reject":
        raise SegmentationFormatError(
            "COCO polygon segmentation is lossy; choose polygon rasterization explicitly"
        )
    polygons = _polygon_sequence(segmentation, annotation_id)
    require_mask_dimensions(width, height)
    packed = bytearray((width * height + 7) // 8)
    for polygon_index, coordinates in enumerate(polygons):
        if len(coordinates) < 6 or len(coordinates) % 2:
            raise SegmentationFormatError(
                f"COCO polygon {polygon_index} at annotation {annotation_id} is invalid"
            )
        points = tuple(
            (coordinates[offset], coordinates[offset + 1])
            for offset in range(0, len(coordinates), 2)
        )
        try:
            polygon_mask = rasterize_simple_polygon(
                width=width,
                height=height,
                points=points,
            )
        except (TypeError, ValueError) as exc:
            raise SegmentationFormatError(
                f"Cannot rasterize COCO polygon at annotation {annotation_id}: {exc}"
            ) from exc
        for offset, value in enumerate(polygon_mask.packed_bits):
            packed[offset] |= value
    return BinaryInstanceMask(width=width, height=height, packed_bits=bytes(packed))


def _annotation_source(
    annotation: Mapping[str, object],
    annotation_id: int,
) -> tuple[SegmentationSourceKind, str | None]:
    raw_kind = annotation.get("screph_source_kind")
    if raw_kind is None:
        return SegmentationSourceKind.IMPORT, f"import:coco-seg:{annotation_id}"
    try:
        source_kind = SegmentationSourceKind(str(raw_kind))
    except ValueError as exc:
        raise SegmentationFormatError(
            f"Unsupported Screph source kind at annotation {annotation_id}"
        ) from exc
    raw_ref = annotation.get("screph_source_ref")
    if source_kind is SegmentationSourceKind.HUMAN:
        if raw_ref is not None:
            raise SegmentationFormatError("Human source cannot have an external reference")
        return source_kind, None
    if raw_ref is None:
        raise SegmentationFormatError(
            f"COCO annotation {annotation_id} lacks its Screph source reference"
        )
    return source_kind, str(raw_ref)


def _all_samples(store: SegmentationDraftStore) -> tuple:
    samples = []
    after = -1
    while True:
        page = store.list_samples(after_ordinal=after, limit=500)
        if not page:
            return tuple(samples)
        samples.extend(page)
        after = page[-1].ordinal


def _mapping_sequence(value: object, name: str) -> tuple[Mapping[str, object], ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise SegmentationFormatError(f"{name} must be an array")
    if not all(isinstance(item, Mapping) for item in value):
        raise SegmentationFormatError(f"{name} must contain objects")
    return tuple(value)


def _polygon_sequence(value: object, annotation_id: int) -> tuple[Sequence, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise SegmentationFormatError(
            f"Annotation {annotation_id} segmentation must be RLE or polygons"
        )
    if not value or not all(
        isinstance(item, Sequence) and not isinstance(item, (str, bytes))
        for item in value
    ):
        raise SegmentationFormatError(
            f"Annotation {annotation_id} polygon segmentation is invalid"
        )
    return tuple(value)


def _coco_id(row: Mapping[str, object], key: str, path: str) -> int:
    value = row.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise SegmentationFormatError(
            f"{path}.{key} must be a non-negative integer"
        )
    return value


def _load_mapping(
    payload_or_path: Mapping[str, object] | str | Path,
) -> Mapping[str, object]:
    if isinstance(payload_or_path, Mapping):
        return payload_or_path
    path = Path(payload_or_path).resolve(strict=True)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SegmentationFormatError(
            f"Cannot read annotation JSON: {path}"
        ) from exc
    if not isinstance(payload, Mapping):
        raise SegmentationFormatError("Annotation document must be a JSON object")
    return payload


def _mask_sha256(mask: BinaryInstanceMask) -> str:
    return f"sha256:{sha256(mask.to_bytes()).hexdigest()}"


__all__ = [
    "COCO_SEGMENTATION_INTERCHANGE_FORMAT",
    "SegmentationFormatError",
    "import_segmentation_coco",
    "segmentation_to_coco",
    "write_segmentation_coco",
]
