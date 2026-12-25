"""Strict COCO and Ultralytics-YOLO interchange for detection drafts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import shutil

from project_core import ArtifactStore, canonical_json_bytes
from visual_authoring import GeometryBounds

from .detection_store import (
    AnnotationSourceKind,
    DETECTION_TASK_REF,
    DetectionDraftStore,
    NewDetectionObject,
    SceneDisposition,
)
from .image_draft import ImageClassDefinition


COCO_INTERCHANGE_FORMAT = "screph.coco_detection.v1"
YOLO_INTERCHANGE_FORMAT = "screph.ultralytics_yolo_detection.v1"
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


class DetectionFormatError(ValueError):
    pass


def detection_to_coco(store: DetectionDraftStore) -> dict:
    if not isinstance(store, DetectionDraftStore):
        raise TypeError("store must be DetectionDraftStore")
    classes = store.list_classes()
    samples = _all_samples(store)
    category_id_by_class = {
        item.class_id: index + 1 for index, item in enumerate(classes)
    }
    image_id_by_sample = {
        item.sample_id: index + 1 for index, item in enumerate(samples)
    }
    annotations = []
    annotation_id = 1
    for sample in samples:
        for item in store.list_objects(sample.sample_id):
            bbox = item.bounds.to_bbox_payload()
            annotations.append(
                {
                    "id": annotation_id,
                    "image_id": image_id_by_sample[sample.sample_id],
                    "category_id": category_id_by_class[item.class_id],
                    "bbox": [bbox["x"], bbox["y"], bbox["w"], bbox["h"]],
                    "area": bbox["w"] * bbox["h"],
                    "iscrowd": 0,
                    "screph_object_id": item.object_id,
                    "screph_source_kind": item.source_kind.value,
                    "screph_source_ref": item.source_ref,
                }
            )
            annotation_id += 1
    return {
        "info": {
            "description": store.summary().name,
            "screph_format": COCO_INTERCHANGE_FORMAT,
            "screph_dataset_id": store.draft_id,
            "screph_task_ref": DETECTION_TASK_REF,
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


def write_detection_coco(store: DetectionDraftStore, destination: str | Path) -> Path:
    path = Path(destination).resolve(strict=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(canonical_json_bytes(detection_to_coco(store)))
    return path.resolve(strict=True)


def import_detection_coco(
    store: DetectionDraftStore,
    payload_or_path: Mapping | str | Path,
    *,
    expected_revision: int,
) -> int:
    payload = _load_mapping(payload_or_path)
    categories = _mapping_sequence(payload.get("categories"), "categories")
    images = _mapping_sequence(payload.get("images"), "images")
    annotations = _mapping_sequence(payload.get("annotations"), "annotations")

    class_by_category: dict[object, ImageClassDefinition] = {}
    for index, category in enumerate(categories):
        category_id = _coco_id(category, "id", f"categories[{index}]")
        if category_id in class_by_category:
            raise DetectionFormatError("COCO category IDs must be unique")
        class_id = str(category.get("screph_class_id") or f"class:coco-{category_id}")
        color = str(category.get("screph_color") or _PALETTE[index % len(_PALETTE)])
        try:
            definition = ImageClassDefinition(
                class_id=class_id,
                name=str(category["name"]),
                color=color,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise DetectionFormatError(f"Invalid COCO category {category_id}: {exc}") from exc
        class_by_category[category_id] = definition

    samples = _all_samples(store)
    sample_by_id = {item.sample_id: item for item in samples}
    samples_by_name: dict[str, list[object]] = {}
    for sample in samples:
        samples_by_name.setdefault(sample.original_name, []).append(sample)
    sample_by_image: dict[object, object] = {}
    mapped_sample_ids: set[str] = set()
    disposition_by_sample: dict[str, SceneDisposition] = {}
    for index, image in enumerate(images):
        image_id = _coco_id(image, "id", f"images[{index}]")
        if image_id in sample_by_image:
            raise DetectionFormatError("COCO image IDs must be unique")
        sample_id = str(image.get("screph_sample_id") or "")
        sample = sample_by_id.get(sample_id)
        if sample is None:
            matches = samples_by_name.get(str(image.get("file_name") or ""), ())
            if len(matches) != 1:
                raise DetectionFormatError(
                    f"COCO image {image_id} does not uniquely match an imported sample"
                )
            sample = matches[0]
        if int(image.get("width", -1)) != sample.width or int(
            image.get("height", -1)
        ) != sample.height:
            raise DetectionFormatError(
                f"COCO image {image_id} dimensions do not match {sample.sample_id}"
            )
        if sample.sample_id in mapped_sample_ids:
            raise DetectionFormatError(
                f"COCO sample {sample.sample_id} is mapped by more than one image"
            )
        mapped_sample_ids.add(sample.sample_id)
        sample_by_image[image_id] = sample
        disposition_value = str(
            image.get("screph_scene_disposition") or SceneDisposition.EMPTY.value
        )
        try:
            disposition_by_sample[sample.sample_id] = SceneDisposition(disposition_value)
        except ValueError as exc:
            raise DetectionFormatError(
                f"Unsupported COCO scene disposition: {disposition_value}"
            ) from exc

    objects: list[NewDetectionObject] = []
    seen_object_ids: set[str] = set()
    object_samples: set[str] = set()
    for index, annotation in enumerate(annotations):
        if int(annotation.get("iscrowd", 0)) != 0:
            raise DetectionFormatError("Crowd regions are not axis-aligned object boxes")
        image_id = _coco_id(annotation, "image_id", f"annotations[{index}]")
        category_id = _coco_id(annotation, "category_id", f"annotations[{index}]")
        sample = sample_by_image.get(image_id)
        definition = class_by_category.get(category_id)
        if sample is None or definition is None:
            raise DetectionFormatError(
                f"COCO annotation {index} refers to an unknown image or category"
            )
        bbox = annotation.get("bbox")
        if not isinstance(bbox, Sequence) or isinstance(bbox, (str, bytes)) or len(bbox) != 4:
            raise DetectionFormatError(f"COCO annotation {index} requires bbox[x,y,w,h]")
        try:
            bounds = GeometryBounds.from_xywh(*bbox)
        except (TypeError, ValueError) as exc:
            raise DetectionFormatError(f"Invalid COCO bbox at annotation {index}") from exc
        annotation_id = _coco_id(annotation, "id", f"annotations[{index}]")
        object_id = str(
            annotation.get("screph_object_id") or f"object:coco-{annotation_id}"
        )
        if object_id in seen_object_ids:
            raise DetectionFormatError("COCO object IDs must be unique")
        seen_object_ids.add(object_id)
        source_ref = f"import:coco:{annotation_id}"
        try:
            objects.append(
                NewDetectionObject(
                    object_id=object_id,
                    sample_id=sample.sample_id,
                    class_id=definition.class_id,
                    bounds=bounds,
                    source_kind=AnnotationSourceKind.IMPORT,
                    source_ref=source_ref,
                )
            )
        except (TypeError, ValueError) as exc:
            raise DetectionFormatError(
                f"Invalid COCO annotation {annotation_id}: {exc}"
            ) from exc
        object_samples.add(sample.sample_id)

    image_samples = {sample.sample_id for sample in sample_by_image.values()}
    empty_ids = tuple(
        sorted(
            sample_id
            for sample_id in image_samples - object_samples
            if disposition_by_sample.get(sample_id, SceneDisposition.EMPTY)
            is SceneDisposition.EMPTY
        )
    )
    return store.import_annotations(
        classes=tuple(class_by_category.values()),
        objects=objects,
        empty_sample_ids=empty_ids,
        expected_revision=expected_revision,
    )


@dataclass(frozen=True, slots=True)
class YoloExportResult:
    directory: str
    manifest_path: str
    dataset_yaml_path: str
    image_count: int
    object_count: int


def export_detection_yolo(
    store: DetectionDraftStore,
    artifacts: ArtifactStore,
    destination: str | Path,
) -> YoloExportResult:
    if not isinstance(store, DetectionDraftStore):
        raise TypeError("store must be DetectionDraftStore")
    if not isinstance(artifacts, ArtifactStore):
        raise TypeError("artifacts must be ArtifactStore")
    root = Path(destination).resolve(strict=False)
    if root.exists() and any(root.iterdir()):
        raise FileExistsError(f"YOLO export directory is not empty: {root}")
    images_dir = root / "images"
    labels_dir = root / "labels"
    images_dir.mkdir(parents=True, exist_ok=True)
    labels_dir.mkdir(parents=True, exist_ok=True)

    classes = store.list_classes()
    class_index = {item.class_id: index for index, item in enumerate(classes)}
    samples_manifest = []
    object_count = 0
    for export_index, sample in enumerate(_all_samples(store), start=1):
        suffix = f".{sample.file_ext}" if sample.file_ext else ""
        stem = f"{export_index:06d}_{_portable_stem(sample.original_name)}"
        image_name = f"{stem}{suffix}"
        shutil.copyfile(
            artifacts.resolve_ref(sample.artifact_ref),
            images_dir / image_name,
        )
        objects = store.list_objects(sample.sample_id)
        lines = []
        label_manifest = []
        for item in objects:
            bounds = item.bounds
            center_x, center_y = bounds.center
            lines.append(
                " ".join(
                    (
                        str(class_index[item.class_id]),
                        _float_text(center_x / sample.width),
                        _float_text(center_y / sample.height),
                        _float_text(bounds.width / sample.width),
                        _float_text(bounds.height / sample.height),
                    )
                )
            )
            label_manifest.append(
                {
                    "object_id": item.object_id,
                    "class_id": item.class_id,
                }
            )
        (labels_dir / f"{stem}.txt").write_text(
            "\n".join(lines) + ("\n" if lines else ""),
            encoding="utf-8",
            newline="\n",
        )
        object_count += len(objects)
        samples_manifest.append(
            {
                "sample_id": sample.sample_id,
                "original_name": sample.original_name,
                "image_file": f"images/{image_name}",
                "label_file": f"labels/{stem}.txt",
                "width": sample.width,
                "height": sample.height,
                "scene_disposition": sample.state.disposition.value,
                "labels": label_manifest,
            }
        )

    manifest = {
        "format": YOLO_INTERCHANGE_FORMAT,
        "task_ref": DETECTION_TASK_REF,
        "dataset_id": store.draft_id,
        "classes": [
            {
                "index": class_index[item.class_id],
                "class_id": item.class_id,
                "name": item.name,
                "color": item.color,
            }
            for item in classes
        ],
        "samples": samples_manifest,
    }
    manifest_path = root / "screph-yolo-manifest.json"
    manifest_path.write_bytes(canonical_json_bytes(manifest))
    yaml_path = root / "data.yaml"
    yaml_lines = ["path: .", "train: images", "val: images", "names:"]
    yaml_lines.extend(
        f"  {index}: {json.dumps(item.name, ensure_ascii=False)}"
        for index, item in enumerate(classes)
    )
    yaml_path.write_text("\n".join(yaml_lines) + "\n", encoding="utf-8", newline="\n")
    return YoloExportResult(
        directory=str(root.resolve(strict=True)),
        manifest_path=str(manifest_path.resolve(strict=True)),
        dataset_yaml_path=str(yaml_path.resolve(strict=True)),
        image_count=len(samples_manifest),
        object_count=object_count,
    )


def import_detection_yolo(
    store: DetectionDraftStore,
    export_directory: str | Path,
    *,
    expected_revision: int,
) -> int:
    root = Path(export_directory).resolve(strict=True)
    manifest = _load_mapping(root / "screph-yolo-manifest.json")
    if manifest.get("format") != YOLO_INTERCHANGE_FORMAT:
        raise DetectionFormatError("Unsupported Screph YOLO manifest")
    class_rows = _mapping_sequence(manifest.get("classes"), "classes")
    classes_by_index: dict[int, ImageClassDefinition] = {}
    for row in class_rows:
        index = int(row.get("index", -1))
        if index < 0 or index in classes_by_index:
            raise DetectionFormatError("YOLO class indices must be unique non-negative integers")
        classes_by_index[index] = ImageClassDefinition(
            class_id=str(row["class_id"]),
            name=str(row["name"]),
            color=str(row["color"]),
        )
    if tuple(sorted(classes_by_index)) != tuple(range(len(classes_by_index))):
        raise DetectionFormatError("YOLO class indices must be contiguous from zero")

    samples = _all_samples(store)
    samples_by_id = {item.sample_id: item for item in samples}
    samples_by_name: dict[str, list[object]] = {}
    for sample in samples:
        samples_by_name.setdefault(sample.original_name, []).append(sample)
    mapped_sample_ids: set[str] = set()
    objects: list[NewDetectionObject] = []
    empty_ids: list[str] = []
    for sample_row in _mapping_sequence(manifest.get("samples"), "samples"):
        sample_id = str(sample_row.get("sample_id") or "")
        sample = samples_by_id.get(sample_id)
        if sample is None:
            matches = samples_by_name.get(str(sample_row.get("original_name") or ""), ())
            if len(matches) != 1:
                raise DetectionFormatError(
                    f"YOLO sample does not uniquely match an imported image: {sample_id}"
                )
            sample = matches[0]
        if sample.sample_id in mapped_sample_ids:
            raise DetectionFormatError(
                f"YOLO sample {sample.sample_id} is mapped more than once"
            )
        mapped_sample_ids.add(sample.sample_id)
        sample_id = sample.sample_id
        if int(sample_row.get("width", -1)) != sample.width or int(
            sample_row.get("height", -1)
        ) != sample.height:
            raise DetectionFormatError(f"YOLO dimensions mismatch for {sample_id}")
        label_path = _path_inside(root, str(sample_row.get("label_file") or ""))
        lines = [line.strip() for line in label_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        label_rows = _mapping_sequence(sample_row.get("labels"), "sample.labels")
        if len(lines) != len(label_rows):
            raise DetectionFormatError(f"YOLO label sidecar mismatch for {sample_id}")
        if not lines:
            if str(sample_row.get("scene_disposition")) == SceneDisposition.EMPTY.value:
                empty_ids.append(sample_id)
            continue
        for line_index, (line, label_row) in enumerate(zip(lines, label_rows)):
            parts = line.split()
            if len(parts) != 5:
                raise DetectionFormatError(f"YOLO label requires five columns: {label_path}")
            try:
                index = int(parts[0])
                cx, cy, width, height = (float(value) for value in parts[1:])
            except ValueError as exc:
                raise DetectionFormatError(f"Invalid YOLO label: {label_path}") from exc
            if index not in classes_by_index or not all(
                0.0 <= value <= 1.0 for value in (cx, cy, width, height)
            ) or width <= 0.0 or height <= 0.0:
                raise DetectionFormatError(f"Out-of-range YOLO label: {label_path}")
            bounds = GeometryBounds.from_xywh(
                (cx - width / 2.0) * sample.width,
                (cy - height / 2.0) * sample.height,
                width * sample.width,
                height * sample.height,
            )
            definition = classes_by_index[index]
            if str(label_row.get("class_id")) != definition.class_id:
                raise DetectionFormatError(f"YOLO class sidecar mismatch for {sample_id}")
            object_id = str(label_row.get("object_id") or "")
            source_token = hashlib.sha256(
                f"{sample_id}|{line_index}|{line}".encode("utf-8")
            ).hexdigest()[:24]
            objects.append(
                NewDetectionObject(
                    object_id=object_id or f"object:yolo-{source_token}",
                    sample_id=sample_id,
                    class_id=definition.class_id,
                    bounds=bounds,
                    source_kind=AnnotationSourceKind.IMPORT,
                    source_ref=f"import:yolo:{source_token}",
                )
            )
    return store.import_annotations(
        classes=tuple(classes_by_index[index] for index in sorted(classes_by_index)),
        objects=objects,
        empty_sample_ids=empty_ids,
        expected_revision=expected_revision,
    )


def _all_samples(store: DetectionDraftStore) -> tuple:
    samples = []
    after = -1
    while True:
        page = store.list_samples(after_ordinal=after, limit=500)
        if not page:
            return tuple(samples)
        samples.extend(page)
        after = page[-1].ordinal


def _mapping_sequence(value: object, name: str) -> tuple[Mapping, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise DetectionFormatError(f"{name} must be an array")
    if not all(isinstance(item, Mapping) for item in value):
        raise DetectionFormatError(f"{name} must contain objects")
    return tuple(value)


def _required_scalar(row: Mapping, key: str, path: str) -> object:
    value = row.get(key)
    if value is None or isinstance(value, (Mapping, Sequence)) and not isinstance(value, (str, bytes)):
        raise DetectionFormatError(f"{path}.{key} is required")
    return value


def _coco_id(row: Mapping, key: str, path: str) -> int:
    value = _required_scalar(row, key, path)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise DetectionFormatError(f"{path}.{key} must be a non-negative integer")
    return value


def _load_mapping(payload_or_path: Mapping | str | Path) -> Mapping:
    if isinstance(payload_or_path, Mapping):
        return payload_or_path
    path = Path(payload_or_path).resolve(strict=True)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DetectionFormatError(f"Cannot read annotation JSON: {path}") from exc
    if not isinstance(payload, Mapping):
        raise DetectionFormatError("Annotation document must be a JSON object")
    return payload


def _portable_stem(name: str) -> str:
    stem = Path(name).stem
    value = "".join(character if character.isalnum() or character in "._-" else "_" for character in stem)
    return value[:80] or "image"


def _float_text(value: float) -> str:
    return format(float(value), ".12g")


def _path_inside(root: Path, relative: str) -> Path:
    if not relative:
        raise DetectionFormatError("Manifest path is empty")
    try:
        path = (root / relative).resolve(strict=True)
    except OSError as exc:
        raise DetectionFormatError(
            f"Manifest path does not exist: {relative}"
        ) from exc
    if path != root and root not in path.parents:
        raise DetectionFormatError("Manifest path escapes the export directory")
    return path


__all__ = [
    "COCO_INTERCHANGE_FORMAT",
    "YOLO_INTERCHANGE_FORMAT",
    "DetectionFormatError",
    "YoloExportResult",
    "detection_to_coco",
    "export_detection_yolo",
    "import_detection_coco",
    "import_detection_yolo",
    "write_detection_coco",
]
