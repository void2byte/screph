"""Import a Canvas source plus finished markup into a Learning draft."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
import hashlib
import math
import re
from uuid import uuid4

import cv2
import numpy as np
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage, QPainter

from learning_data import (
    AnnotationSourceKind,
    BinaryInstanceMask,
    CLASSIFICATION_TASK_REF,
    ClassificationDraftStore,
    DetectionDraftStore,
    DetectionReviewState,
    ImageSampleImport,
    MediaSourceKind,
    NewDetectionObject,
    NewSegmentationInstance,
    ReviewState,
    SegmentationDraftStore,
    SegmentationReviewState,
    SegmentationSourceKind,
    encode_source_evidence_link,
)
from project_core import ArtifactRecord, ArtifactStore
from learning_data.image_draft import require_stable_id
from learning_data.split_groups import (
    source_split_group_id,
    stable_source_split_group_id,
)
from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.selector.domain.geometry import GeometryV1
from screen_selector.selector.domain.image_source import CanvasImageSource
from visual_authoring import GeometryBounds


SELECTOR_DATASET_IMPORT_FORMAT = "screph.selector-dataset-import.v1"
_CV_OUTPUT_MAPPING_FORMAT = "screph.cv-output-mapping.v1"
_BARE_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class SelectorDatasetImportError(RuntimeError):
    pass


class CvResultDatasetRepresentation(StrEnum):
    DERIVED_OUTPUT = "derived_output"
    CANONICAL_SOURCE_WITH_MASK = "canonical_source_with_result_mask"
    DERIVED_OUTPUT_WITH_MASK = "derived_output_with_result_mask"


@dataclass(frozen=True, slots=True)
class SelectorImportPlan:
    import_id: str
    dataset_id: str
    png_bytes: bytes
    content_sha256: str
    width: int
    height: int
    original_name: str
    source_image_ref: str
    source_image_sha256: str
    source_window_px: dict[str, int]
    output_to_source_transform: dict[str, object]
    geometry_snapshot: dict[str, object] | None
    split_group_id: str
    initial_class_id: str | None = None
    annotation_mask_rows: tuple[tuple[bool, ...], ...] | None = None
    annotation_bounds: dict[str, float] | None = None
    review_state: str = "unreviewed"
    representation: str = "canonical_source_with_markup"
    provenance: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class MaterializedSelectorImport:
    sample: ImageSampleImport
    evidence_ref: str
    evidence_digest: str
    reused_artifact: bool
    reused_sample: bool
    annotation_id: str | None


def prepare_selector_import(
    source: CanvasImageSource,
    *,
    dataset_id: str,
    geometry: GeometryV1 | None = None,
    split_group_id: str = "",
    initial_class_id: str | None = None,
    task_ref: str = "",
) -> SelectorImportPlan:
    if not isinstance(source, CanvasImageSource):
        raise TypeError("source must be CanvasImageSource")
    if not dataset_id:
        raise ValueError("dataset_id is required")
    source_width = source.width
    source_height = source.height
    geometry_snapshot = None
    if geometry is not None:
        if not isinstance(geometry, GeometryV1):
            raise TypeError("geometry must be GeometryV1")
        bounds = geometry.bounds
        if (
            bounds.right <= 0
            or bounds.bottom <= 0
            or bounds.left >= source_width
            or bounds.top >= source_height
        ):
            raise SelectorDatasetImportError(
                "Selected markup does not overlap the Canvas source"
            )
        geometry_snapshot = geometry.to_payload()

    normalized_task_ref = str(task_ref or "").strip()
    crop_classification = bool(
        geometry is not None and normalized_task_ref == CLASSIFICATION_TASK_REF
    )
    if crop_classification:
        bounds = geometry.bounds
        left = max(0, math.floor(bounds.left))
        top = max(0, math.floor(bounds.top))
        right = min(source_width, math.ceil(bounds.right))
        bottom = min(source_height, math.ceil(bounds.bottom))
        if right <= left or bottom <= top:
            raise SelectorDatasetImportError(
                "Selected classification region has no source pixels"
            )
        image = source.image.copy(left, top, right - left, bottom - top)
        source_window = {
            "x": left,
            "y": top,
            "w": image.width(),
            "h": image.height(),
        }
        transform_matrix = (
            (1.0, 0.0, float(left)),
            (0.0, 1.0, float(top)),
            (0.0, 0.0, 1.0),
        )
        representation = "derived_selection_crop"
        original_name = "selector-region.png"
        transform_operation = "selector_classification_crop"
    else:
        # Detection and segmentation keep their spatial annotation in canonical
        # source coordinates. A plain image import also keeps the complete source.
        image = source.image.copy()
        source_window = {
            "x": 0,
            "y": 0,
            "w": image.width(),
            "h": image.height(),
        }
        transform_matrix = (
            (1.0, 0.0, 0.0),
            (0.0, 1.0, 0.0),
            (0.0, 0.0, 1.0),
        )
        representation = "canonical_source_with_markup"
        original_name = "selector-image.png"
        transform_operation = "selector_source_with_markup"
    png_bytes = _encode_png(image)
    digest = "sha256:" + hashlib.sha256(png_bytes).hexdigest()
    context = source.context
    source_ref = str(context.source_image_ref or source.source_ref or "").strip()
    source_digest = str(context.source_image_sha256 or "").strip()
    stable_source = source_digest or source_ref
    if not stable_source:
        raise SelectorDatasetImportError(
            "Canvas source has no stable SHA-256 or artifact reference"
        )
    import_id = f"selector-import:{uuid4().hex}"
    requested_split_group = str(split_group_id or "").strip()
    inherited_split_group = str(
        dict(context.metadata or {}).get("source_split_group_id") or ""
    ).strip()
    try:
        if requested_split_group:
            require_stable_id(requested_split_group, "split_group_id")
        if inherited_split_group:
            require_stable_id(inherited_split_group, "source_split_group_id")
    except ValueError as error:
        raise SelectorDatasetImportError(str(error)) from error
    if (
        requested_split_group
        and inherited_split_group
        and requested_split_group != inherited_split_group
    ):
        raise SelectorDatasetImportError(
            "Requested split group conflicts with the Canvas source lineage"
        )
    resolved_split_group = requested_split_group or inherited_split_group
    if not resolved_split_group:
        resolved_split_group = stable_source_split_group_id(
            source_sha256=source_digest,
            source_ref=source_ref,
        )
    output_ref = f"selector-output:{import_id.split(':', 1)[-1]}"
    transform = FrameTransform2D(
        matrix=transform_matrix,
        model="translation",
        direction="source_to_target",
        source_space="selector_output_px",
        target_space="canonical_source_px",
        source_frame_ref=output_ref,
        target_frame_ref=source_ref or source_digest,
        source_size=(image.width(), image.height()),
        target_size=(source_width, source_height),
        valid=True,
        provenance={"operation": transform_operation},
    )
    return SelectorImportPlan(
        import_id=import_id,
        dataset_id=dataset_id,
        png_bytes=png_bytes,
        content_sha256=digest,
        width=image.width(),
        height=image.height(),
        original_name=original_name,
        source_image_ref=source_ref,
        source_image_sha256=source_digest,
        source_window_px=source_window,
        output_to_source_transform=transform.to_data(),
        geometry_snapshot=geometry_snapshot,
        split_group_id=resolved_split_group,
        initial_class_id=(
            str(initial_class_id).strip() or None
            if initial_class_id is not None
            else None
        ),
        representation=representation,
        provenance={
            "route": "canvas_source",
            "content": (
                "classification_selection_crop"
                if crop_classification
                else "source_with_finished_markup"
                if geometry is not None
                else "source_image"
            ),
            "task_ref": normalized_task_ref,
        },
    )


def _required_bare_sha256(value: object, *, label: str) -> str:
    digest = str(value or "").strip()
    if _BARE_SHA256_RE.fullmatch(digest) is None:
        raise SelectorDatasetImportError(
            f"{label} must contain the CV manifest's 64-character lowercase SHA-256"
        )
    return digest


def _verified_cv_image_asset(
    artifacts: ArtifactStore,
    asset: dict[str, object],
    *,
    label: str,
) -> tuple[str, str, bytes, QImage]:
    artifact_ref = str(asset.get("artifact_ref") or asset.get("ref") or "").strip()
    if not artifact_ref:
        raise SelectorDatasetImportError(f"{label} has no artifact reference")
    expected_bare = _required_bare_sha256(asset.get("sha256"), label=label)
    actual = artifacts.current_digest(artifact_ref)
    if actual is None or actual.removeprefix("sha256:") != expected_bare:
        raise SelectorDatasetImportError(
            f"{label} is missing or no longer matches its saved SHA-256"
        )
    from screen_selector.cv.image_artifacts.qt import load_qimage

    encoded = artifacts.read_bytes(artifact_ref, max_bytes=256 * 1024 * 1024)
    try:
        image = load_qimage(
            artifacts.resolve_ref(artifact_ref),
            expected_sha256="sha256:" + expected_bare, verify=True,
        )
    except (ValueError, OSError) as exc:
        raise SelectorDatasetImportError(f"{label}: {exc}") from exc
    if image.isNull():
        raise SelectorDatasetImportError(f"{label} is not a readable image")
    declared_size = dict(asset.get("size_px") or {})
    if declared_size and declared_size != {
        "w": image.width(),
        "h": image.height(),
    }:
        raise SelectorDatasetImportError(f"{label} image size does not match its manifest")
    return artifact_ref, expected_bare, encoded, image


def _asset_for_ref(
    assets: tuple[dict[str, object], ...],
    artifact_ref: str,
    output_kind: str,
) -> dict[str, object]:
    matches = tuple(
        item
        for item in assets
        if str(item.get("artifact_ref") or item.get("ref") or "").strip()
        == artifact_ref
        and str(item.get("kind") or item.get("role") or "") == output_kind
    )
    if len(matches) != 1:
        raise SelectorDatasetImportError(
            "ROI result must identify exactly one primary output asset"
        )
    return matches[0]


def _asset_for_kind(
    assets: tuple[dict[str, object], ...],
    kind: str,
) -> dict[str, object]:
    matches = tuple(
        item
        for item in assets
        if str(item.get("kind") or item.get("role") or "").strip().lower()
        == kind
    )
    if len(matches) != 1:
        raise SelectorDatasetImportError(
            f"ROI result must contain exactly one verified {kind} asset"
        )
    return matches[0]


def _verified_output_transform(
    asset: dict[str, object],
    *,
    image: QImage,
    canonical_ref: str,
    canonical_digest_bare: str,
    canonical_size: tuple[int, int],
    roi_source_ref: str,
    roi_source_size: tuple[int, int],
    label: str,
) -> tuple[FrameTransform2D, dict[str, int]]:
    contract = dict(asset.get("coordinate_contract") or {})
    if contract.get("mapping_format") != _CV_OUTPUT_MAPPING_FORMAT:
        raise SelectorDatasetImportError(f"{label} has no exact CV-to-source mapping")
    if str(contract.get("canonical_source_ref") or "") != canonical_ref:
        raise SelectorDatasetImportError(f"{label} points to another canonical source")
    if str(contract.get("canonical_source_sha256") or "") != (
        "sha256:" + canonical_digest_bare
    ):
        raise SelectorDatasetImportError(f"{label} canonical source digest changed")
    if dict(contract.get("canonical_source_size_px") or {}) != {
        "w": canonical_size[0],
        "h": canonical_size[1],
    }:
        raise SelectorDatasetImportError(f"{label} canonical source size changed")
    if str(contract.get("source_image_artifact_ref") or "") != roi_source_ref:
        raise SelectorDatasetImportError(f"{label} points to another ROI input asset")
    asset_kind = str(asset.get("kind") or asset.get("role") or "").strip().lower()
    if str(contract.get("output_kind") or "").strip().lower() != asset_kind:
        raise SelectorDatasetImportError(f"{label} output kind is inconsistent")
    if dict(contract.get("image_size_px") or {}) != {
        "w": image.width(),
        "h": image.height(),
    }:
        raise SelectorDatasetImportError(f"{label} output size is inconsistent")
    try:
        transform = FrameTransform2D.from_data(
            contract.get("output_to_source_transform")
        )
    except (TypeError, ValueError) as error:
        raise SelectorDatasetImportError(
            f"{label} has an invalid output-to-source transform"
        ) from error
    asset_ref = str(asset.get("artifact_ref") or asset.get("ref") or "")
    if (
        not transform.valid
        or transform.direction != "source_to_target"
        or transform.source_frame_ref != asset_ref
        or transform.target_frame_ref != canonical_ref
        or transform.source_space != "cv_output_px"
        or transform.target_space != "canonical_source_px"
        or transform.source_size != (image.width(), image.height())
        or transform.target_size != canonical_size
    ):
        raise SelectorDatasetImportError(f"{label} transform identity is inconsistent")
    source_window = {
        key: int(dict(contract.get("source_window_px") or {}).get(key, 0) or 0)
        for key in ("x", "y", "w", "h")
    }
    if (
        source_window["x"] < 0
        or source_window["y"] < 0
        or source_window["w"] <= 0
        or source_window["h"] <= 0
    ):
        raise SelectorDatasetImportError(f"{label} source window is invalid")
    corners = np.asarray(
        (
            (0.0, 0.0),
            (float(image.width()), 0.0),
            (float(image.width()), float(image.height())),
            (0.0, float(image.height())),
        ),
        dtype=np.float64,
    )
    homogeneous = np.concatenate(
        (corners, np.ones((4, 1), dtype=np.float64)),
        axis=1,
    )
    mapped = (transform.normalized_matrix() @ homogeneous.T).T
    mapped = mapped[:, :2] / mapped[:, 2:3]
    expected_window = {
        "x": int(math.floor(float(mapped[:, 0].min()))),
        "y": int(math.floor(float(mapped[:, 1].min()))),
        "w": int(
            math.ceil(float(mapped[:, 0].max()))
            - math.floor(float(mapped[:, 0].min()))
        ),
        "h": int(
            math.ceil(float(mapped[:, 1].max()))
            - math.floor(float(mapped[:, 1].min()))
        ),
    }
    if source_window != expected_window:
        raise SelectorDatasetImportError(
            f"{label} source window does not match its transform"
        )
    if (
        source_window["x"] + source_window["w"] > canonical_size[0]
        or source_window["y"] + source_window["h"] > canonical_size[1]
    ):
        raise SelectorDatasetImportError(f"{label} maps outside the canonical source")
    roi_window = {
        key: int(dict(contract.get("roi_window_px") or {}).get(key, 0) or 0)
        for key in ("x", "y", "w", "h")
    }
    if (
        roi_window["w"] != roi_source_size[0]
        or roi_window["h"] != roi_source_size[1]
        or roi_window["x"] < 0
        or roi_window["y"] < 0
        or roi_window["x"] + roi_window["w"] > canonical_size[0]
        or roi_window["y"] + roi_window["h"] > canonical_size[1]
    ):
        raise SelectorDatasetImportError(f"{label} ROI window is inconsistent")
    return transform, source_window


def _qimage_binary_mask(image: QImage) -> np.ndarray:
    grayscale = image.convertToFormat(QImage.Format.Format_Grayscale8)
    width, height = grayscale.width(), grayscale.height()
    bytes_per_line = grayscale.bytesPerLine()
    array = np.frombuffer(
        grayscale.bits(),
        dtype=np.uint8,
        count=bytes_per_line * height,
    ).reshape(height, bytes_per_line)[:, :width]
    return np.where(array > 127, 255, 0).astype(np.uint8)


def _composite_image(image: QImage, background: str) -> QImage:
    color = QColor(str(background or ""))
    if not color.isValid():
        raise ValueError("alpha_background must be a valid Qt color")
    target = QImage(image.width(), image.height(), QImage.Format.Format_RGB888)
    target.fill(color)
    painter = QPainter(target)
    painter.drawImage(0, 0, image)
    painter.end()
    return target


def _map_mask_between_outputs(
    mask: np.ndarray,
    *,
    mask_to_canonical: FrameTransform2D,
    target_to_canonical: FrameTransform2D,
    target_size: tuple[int, int],
) -> np.ndarray:
    mask_to_target = (
        np.linalg.inv(target_to_canonical.normalized_matrix())
        @ mask_to_canonical.normalized_matrix()
    )
    mapped = cv2.warpPerspective(
        mask,
        mask_to_target,
        target_size,
        flags=cv2.INTER_NEAREST,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    mapped = np.where(mapped > 0, 255, 0).astype(np.uint8)
    if not np.any(mapped):
        raise SelectorDatasetImportError(
            "ROI result mask does not overlap the selected dataset representation"
        )
    return mapped


def prepare_cv_result_import(
    metadata: dict[str, object],
    *,
    dataset_id: str,
    initial_class_id: str | None = None,
    representation: CvResultDatasetRepresentation | str = (
        CvResultDatasetRepresentation.DERIVED_OUTPUT
    ),
    alpha_background: str = "#000000",
) -> SelectorImportPlan:
    """Prepare a dataset sample from a verified, spatially mapped CV bundle."""

    payload = dict(metadata or {})
    artifact_root = str(payload.get("artifact_root") or "").strip()
    primary_ref = str(payload.get("primary_output_artifact_ref") or "").strip()
    output_kind = str(payload.get("primary_output_kind") or "").strip()
    run_id = str(payload.get("run_id") or "").strip()
    selection_id = str(payload.get("selection_id") or "").strip()
    if not dataset_id:
        raise ValueError("dataset_id is required")
    if not all((artifact_root, primary_ref, output_kind, run_id, selection_id)):
        raise SelectorDatasetImportError(
            "ROI result has no complete canonical artifact provenance"
        )
    try:
        resolved_representation = CvResultDatasetRepresentation(representation)
    except ValueError as error:
        raise SelectorDatasetImportError("Unsupported ROI dataset representation") from error

    assets = tuple(
        dict(item)
        for item in payload.get("assets", ())
        if isinstance(item, dict)
    )
    primary_asset = _asset_for_ref(assets, primary_ref, output_kind)
    canonical_asset = dict(payload.get("canonical_source_asset") or {})
    roi_source_asset = dict(payload.get("roi_source_asset") or {})
    if not canonical_asset or not roi_source_asset:
        raise SelectorDatasetImportError(
            "ROI result has no portable canonical source and ROI input assets"
        )
    cv_artifacts = ArtifactStore(artifact_root)
    (
        canonical_ref,
        canonical_digest_bare,
        _canonical_encoded,
        canonical_image,
    ) = _verified_cv_image_asset(
        cv_artifacts,
        canonical_asset,
        label="Canonical source asset",
    )
    canonical_size = (canonical_image.width(), canonical_image.height())
    roi_source_ref, _roi_digest_bare, _roi_encoded, roi_source_image = (
        _verified_cv_image_asset(
            cv_artifacts,
            roi_source_asset,
            label="ROI input asset",
        )
    )
    roi_source_size = (roi_source_image.width(), roi_source_image.height())
    primary_ref, primary_digest_bare, _primary_encoded, primary_image = (
        _verified_cv_image_asset(
            cv_artifacts,
            primary_asset,
            label="Primary ROI output",
        )
    )
    primary_transform, primary_window = _verified_output_transform(
        primary_asset,
        image=primary_image,
        canonical_ref=canonical_ref,
        canonical_digest_bare=canonical_digest_bare,
        canonical_size=canonical_size,
        roi_source_ref=roi_source_ref,
        roi_source_size=roi_source_size,
        label="Primary ROI output",
    )

    if resolved_representation is CvResultDatasetRepresentation.CANONICAL_SOURCE_WITH_MASK:
        target_image = canonical_image
        target_ref = canonical_ref
        target_digest_bare = canonical_digest_bare
        target_window = {
            "x": 0,
            "y": 0,
            "w": canonical_size[0],
            "h": canonical_size[1],
        }
        target_transform = FrameTransform2D(
            matrix=((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
            model="translation",
            direction="source_to_target",
            source_space="canonical_source_px",
            target_space="canonical_source_px",
            source_frame_ref=canonical_ref,
            target_frame_ref=canonical_ref,
            source_size=canonical_size,
            target_size=canonical_size,
            valid=True,
            provenance={"operation": "canonical_source_identity"},
        )
        composite_policy = "preserve_canonical_source"
    else:
        target_image = _composite_image(primary_image, alpha_background)
        target_ref = primary_ref
        target_digest_bare = primary_digest_bare
        target_window = primary_window
        target_transform = primary_transform
        composite_policy = f"flatten_alpha:{QColor(alpha_background).name()}"

    annotation_mask_rows = None
    annotation_bounds = None
    mask_provenance: dict[str, object] = {}
    if resolved_representation is not CvResultDatasetRepresentation.DERIVED_OUTPUT:
        mask_asset = _asset_for_kind(assets, "mask")
        mask_ref, mask_digest_bare, _mask_encoded, mask_image = (
            _verified_cv_image_asset(
                cv_artifacts,
                mask_asset,
                label="ROI result mask",
            )
        )
        mask_transform, _mask_window = _verified_output_transform(
            mask_asset,
            image=mask_image,
            canonical_ref=canonical_ref,
            canonical_digest_bare=canonical_digest_bare,
            canonical_size=canonical_size,
            roi_source_ref=roi_source_ref,
            roi_source_size=roi_source_size,
            label="ROI result mask",
        )
        mapped_mask = _map_mask_between_outputs(
            _qimage_binary_mask(mask_image),
            mask_to_canonical=mask_transform,
            target_to_canonical=target_transform,
            target_size=(target_image.width(), target_image.height()),
        )
        annotation_mask_rows = tuple(
            tuple(bool(value) for value in row)
            for row in (mapped_mask > 0).tolist()
        )
        ys, xs = np.where(mapped_mask > 0)
        annotation_bounds = {
            "x": float(xs.min()),
            "y": float(ys.min()),
            "w": float(xs.max() - xs.min() + 1),
            "h": float(ys.max() - ys.min() + 1),
        }
        mask_provenance = {
            "mask_artifact_ref": mask_ref,
            "mask_artifact_sha256": mask_digest_bare,
            "mask_to_source_transform": mask_transform.to_data(),
        }

    png_bytes = _encode_png(target_image)
    content_digest = "sha256:" + hashlib.sha256(png_bytes).hexdigest()
    import_id = f"selector-import:{uuid4().hex}"
    geometry_snapshot = dict(
        dict(primary_asset.get("coordinate_contract") or {}).get(
            "selection_geometry"
        )
        or {}
    ) or None
    canonical_identity = dict(canonical_asset.get("metadata") or {})
    canonical_identity_sha256 = str(
        canonical_identity.get("source_identity_sha256") or ""
    ).strip()
    canonical_identity_ref = str(
        canonical_identity.get("source_identity_ref") or ""
    ).strip()
    inherited_split_group_id = str(
        canonical_identity.get("source_split_group_id") or ""
    ).strip()
    split_group_source_sha256 = canonical_identity_sha256
    if not split_group_source_sha256 and not canonical_identity_ref:
        split_group_source_sha256 = canonical_digest_bare
    split_group_id = (
        require_stable_id(inherited_split_group_id, "source_split_group_id")
        if inherited_split_group_id
        else stable_source_split_group_id(
            source_sha256=split_group_source_sha256,
            source_ref=canonical_identity_ref,
        )
    )
    return SelectorImportPlan(
        import_id=import_id,
        dataset_id=dataset_id,
        png_bytes=png_bytes,
        content_sha256=content_digest,
        width=target_image.width(),
        height=target_image.height(),
        original_name=(
            f"source-with-{output_kind}-mask.png"
            if resolved_representation
            is CvResultDatasetRepresentation.CANONICAL_SOURCE_WITH_MASK
            else f"roi-{output_kind}.png"
        ),
        source_image_ref=target_ref,
        source_image_sha256="sha256:" + target_digest_bare,
        source_window_px=target_window,
        output_to_source_transform=target_transform.to_data(),
        geometry_snapshot=None,
        split_group_id=split_group_id,
        initial_class_id=(
            str(initial_class_id).strip() or None
            if initial_class_id is not None
            else None
        ),
        annotation_mask_rows=annotation_mask_rows,
        annotation_bounds=annotation_bounds,
        review_state="needs_review",
        representation=resolved_representation.value,
        provenance={
            "route": "roi_result_to_dataset",
            "run_id": run_id,
            "selection_id": selection_id,
            "element_id": str(payload.get("element_id") or ""),
            "output_kind": output_kind,
            "representation": resolved_representation.value,
            "artifact_ref": primary_ref,
            "artifact_sha256": primary_digest_bare,
            "canonical_source_ref": canonical_ref,
            "canonical_source_sha256": canonical_digest_bare,
            "canonical_source_identity_ref": canonical_identity_ref,
            "canonical_source_identity_sha256": canonical_identity_sha256,
            "source_split_group_id": split_group_id,
            "alpha_composite_policy": composite_policy,
            "selection_geometry": geometry_snapshot or {},
            **mask_provenance,
        },
    )


def materialize_selector_import(
    plan: SelectorImportPlan,
    *,
    artifacts: ArtifactStore,
    store: ClassificationDraftStore | DetectionDraftStore | SegmentationDraftStore,
) -> MaterializedSelectorImport:
    if not isinstance(plan, SelectorImportPlan):
        raise TypeError("plan must be SelectorImportPlan")
    if not isinstance(artifacts, ArtifactStore):
        raise TypeError("artifacts must be ArtifactStore")
    if store.draft_id != plan.dataset_id:
        raise SelectorDatasetImportError("Learning draft changed after import preview")
    geometry = (
        GeometryV1.from_payload(plan.geometry_snapshot)
        if plan.geometry_snapshot is not None
        else None
    )
    imported_mask = (
        BinaryInstanceMask.from_rows(plan.annotation_mask_rows)
        if plan.annotation_mask_rows is not None
        else None
    )
    imported_bounds = None
    if plan.annotation_bounds is not None:
        values = dict(plan.annotation_bounds)
        imported_bounds = GeometryBounds(
            float(values.get("x", 0.0)),
            float(values.get("y", 0.0)),
            float(values.get("x", 0.0)) + float(values.get("w", 0.0)),
            float(values.get("y", 0.0)) + float(values.get("h", 0.0)),
        )
    class_id = plan.initial_class_id
    class_ids = {item.class_id for item in store.list_classes()}
    carries_annotation = any(
        (
            geometry is not None,
            imported_mask is not None,
            imported_bounds is not None,
            isinstance(store, ClassificationDraftStore) and class_id is not None,
        )
    )
    if carries_annotation and class_id is None:
        raise SelectorDatasetImportError(
            "Choose the class of the selected markup before adding it to the dataset"
        )
    if class_id is not None and class_id not in class_ids:
        raise SelectorDatasetImportError("The selected markup class no longer exists")
    if isinstance(store, ClassificationDraftStore) and (
        imported_mask is not None or imported_bounds is not None
    ):
        raise SelectorDatasetImportError(
            "Classification accepts the processed image and its class, not a spatial mask"
        )
    if isinstance(store, DetectionDraftStore) and class_id is not None and (
        geometry is None and imported_bounds is None
    ):
        raise SelectorDatasetImportError(
            "Detection import requires a mapped result region"
        )
    if isinstance(store, SegmentationDraftStore) and class_id is not None and (
        geometry is None and imported_mask is None
    ):
        raise SelectorDatasetImportError(
            "Segmentation import requires a mapped result mask"
        )

    existing_sample = _find_sample_by_digest(store, plan.content_sha256)
    if existing_sample is not None:
        existing_split_group_id = source_split_group_id(
            sample_id=existing_sample.sample_id,
            source_ref=existing_sample.source_ref,
        )
        if existing_split_group_id != plan.split_group_id:
            raise SelectorDatasetImportError(
                "An identical dataset image already belongs to a different "
                "source split group; open that sample and annotate it directly"
            )
    if existing_sample is not None and not carries_annotation:
        raise SelectorDatasetImportError(
            "This source image is already present in the dataset"
        )

    detection_bounds = None
    segmentation_mask = None
    if isinstance(store, DetectionDraftStore) and (
        geometry is not None or imported_bounds is not None
    ):
        bounds = imported_bounds if imported_bounds is not None else geometry.bounds
        detection_bounds = type(bounds)(
            max(0.0, bounds.left),
            max(0.0, bounds.top),
            min(float(plan.width), bounds.right),
            min(float(plan.height), bounds.bottom),
        )
        if detection_bounds.width <= 0.0 or detection_bounds.height <= 0.0:
            raise SelectorDatasetImportError(
                "Selected detection markup is outside the source image"
            )
        if existing_sample is not None and any(
            item.class_id == class_id and item.bounds == detection_bounds
            for item in store.list_objects(existing_sample.sample_id)
        ):
            raise SelectorDatasetImportError(
                "This detection object is already present on the source image"
            )
    elif isinstance(store, SegmentationDraftStore) and (
        geometry is not None or imported_mask is not None
    ):
        if imported_mask is not None:
            segmentation_mask = imported_mask
            if (
                segmentation_mask.width != plan.width
                or segmentation_mask.height != plan.height
            ):
                raise SelectorDatasetImportError(
                    "Mapped ROI mask does not match the dataset image geometry"
                )
        else:
            try:
                segmentation_mask = BinaryInstanceMask.from_rows(
                    geometry.rasterize(plan.width, plan.height)
                )
            except ValueError as error:
                raise SelectorDatasetImportError(
                    "Selected segmentation markup does not cover any source pixels"
                ) from error
        if existing_sample is not None and any(
            item.class_id == class_id and item.mask == segmentation_mask
            for item in store.list_instances(existing_sample.sample_id)
        ):
            raise SelectorDatasetImportError(
                "This segmentation mask is already present on the source image"
            )
    elif isinstance(store, ClassificationDraftStore) and class_id is not None:
        if existing_sample is not None:
            current_label = existing_sample.state.label_id
            if current_label is not None and current_label != class_id:
                raise SelectorDatasetImportError(
                    "Classification supports one class per source image"
                )
            if current_label == class_id:
                raise SelectorDatasetImportError(
                    "This source image already has the selected class"
                )

    dataset_token = store.draft_id.split(":", 1)[-1]
    digest_hex = plan.content_sha256.removeprefix("sha256:")
    media_ref = (
        existing_sample.artifact_ref
        if existing_sample is not None
        else f"datasets/{dataset_token}/media/{digest_hex}.png"
    )
    current_digest = artifacts.current_digest(media_ref)
    reused = current_digest == plan.content_sha256
    if existing_sample is not None:
        if current_digest != plan.content_sha256:
            raise SelectorDatasetImportError(
                "The existing dataset source artifact no longer matches its digest"
            )
        record = ArtifactRecord(
            artifact_ref=existing_sample.artifact_ref,
            content_sha256=existing_sample.content_sha256,
            size_bytes=existing_sample.size_bytes,
            media_type=existing_sample.media_type,
            file_ext=existing_sample.file_ext,
            created_at=_utc_now(),
            producer="learning.selector_import",
            metadata={"original_name": existing_sample.original_name},
        )
    elif current_digest is None:
        record = artifacts.write_bytes(
            media_ref,
            plan.png_bytes,
            media_type="image/png",
            file_ext="png",
            producer="learning.selector_import",
            metadata={"original_name": plan.original_name},
        )
    elif reused:
        record = ArtifactRecord(
            artifact_ref=media_ref,
            content_sha256=plan.content_sha256,
            size_bytes=len(plan.png_bytes),
            media_type="image/png",
            file_ext="png",
            created_at=_utc_now(),
            producer="learning.selector_import",
            metadata={"original_name": plan.original_name},
        )
    else:
        raise SelectorDatasetImportError(f"Managed artifact conflicts with {media_ref}")

    import_token = plan.import_id.split(":", 1)[-1]
    entry_id = f"entry:{import_token}"
    annotation_payload: dict[str, object] = {
        "representation": plan.representation,
        "review_state": plan.review_state,
    }
    if detection_bounds is not None:
        annotation_payload["bounds"] = {
            "x": detection_bounds.left,
            "y": detection_bounds.top,
            "w": detection_bounds.width,
            "h": detection_bounds.height,
        }
    if imported_mask is not None:
        mask_array = np.unpackbits(
            np.frombuffer(imported_mask.packed_bits, dtype=np.uint8),
            count=imported_mask.width * imported_mask.height,
            bitorder="little",
        ).reshape(imported_mask.height, imported_mask.width)
        mask_array *= 255
        encoded_ok, encoded_mask = cv2.imencode(".png", mask_array)
        if not encoded_ok:
            raise SelectorDatasetImportError("Cannot encode imported annotation mask")
        mask_record = artifacts.write_bytes(
            f"datasets/{dataset_token}/imports/selector/{import_token}/annotation-mask.png",
            bytes(encoded_mask.tobytes()),
            media_type="image/png",
            file_ext="png",
            producer="learning.selector_import",
            metadata={
                "role": "annotation_mask_evidence",
                "width": imported_mask.width,
                "height": imported_mask.height,
            },
        )
        annotation_payload["mask_artifact_ref"] = mask_record.artifact_ref
        annotation_payload["mask_artifact_sha256"] = mask_record.content_sha256
        annotation_payload["mask_area_px"] = imported_mask.area
    evidence = artifacts.write_json(
        f"datasets/{dataset_token}/imports/selector/{import_token}/manifest.json",
        {
            "format": SELECTOR_DATASET_IMPORT_FORMAT,
            "import_id": plan.import_id,
            "dataset_id": plan.dataset_id,
            "source_kind": MediaSourceKind.SELECTOR.value,
            "source_image_ref": plan.source_image_ref,
            "source_image_sha256": plan.source_image_sha256,
            "source_window_px": dict(plan.source_window_px),
            "output_to_source_transform": dict(plan.output_to_source_transform),
            "geometry_snapshot": plan.geometry_snapshot,
            "annotation": annotation_payload,
            "provenance": dict(plan.provenance),
            "entry": {
                "entry_id": entry_id,
                "split_group_id": plan.split_group_id,
                "media_ref": record.artifact_ref,
                "media_digest": record.content_sha256,
                "width": plan.width,
                "height": plan.height,
                "initial_class_id": plan.initial_class_id,
            },
            "created_at": _utc_now(),
        },
        producer="learning.selector_import",
    )
    evidence_link = encode_source_evidence_link(
        evidence.artifact_ref,
        evidence.content_sha256,
        entry_id,
        plan.split_group_id,
    )
    sample = ImageSampleImport(
        sample_id=(
            existing_sample.sample_id
            if existing_sample is not None
            else f"sample:{digest_hex}"
        ),
        artifact=record,
        width=(existing_sample.width if existing_sample is not None else plan.width),
        height=(
            existing_sample.height if existing_sample is not None else plan.height
        ),
        original_name=(
            existing_sample.original_name
            if existing_sample is not None
            else plan.original_name
        ),
        source_kind=(
            existing_sample.source_kind
            if existing_sample is not None
            else MediaSourceKind.SELECTOR
        ),
        source_ref=(
            existing_sample.source_ref
            if existing_sample is not None
            else evidence_link
        ),
        initial_class_id=(
            class_id if isinstance(store, ClassificationDraftStore) else None
        ),
    )
    annotation_id = None
    if plan.review_state not in {"unreviewed", "needs_review"}:
        raise SelectorDatasetImportError("Imported review state is invalid")
    with store.atomic_write():
        if existing_sample is None:
            store.import_batch(
                classes=(),
                samples=(sample,),
                expected_revision=store.revision,
            )

        if isinstance(store, ClassificationDraftStore) and class_id is not None:
            if existing_sample is not None:
                store.set_label(
                    (sample.sample_id,),
                    class_id,
                    expected_revision=store.revision,
                )
        elif isinstance(store, DetectionDraftStore) and detection_bounds is not None:
            assert class_id is not None
            annotation_id = f"object:{uuid4().hex}"
            store.add_object(
                NewDetectionObject(
                    object_id=annotation_id,
                    sample_id=sample.sample_id,
                    class_id=class_id,
                    bounds=detection_bounds,
                    source_kind=AnnotationSourceKind.IMPORT,
                    source_ref=evidence_link,
                ),
                expected_revision=store.revision,
            )
        elif isinstance(store, SegmentationDraftStore) and segmentation_mask is not None:
            assert class_id is not None
            annotation_id = f"instance:{uuid4().hex}"
            store.add_instance(
                NewSegmentationInstance(
                    instance_id=annotation_id,
                    sample_id=sample.sample_id,
                    class_id=class_id,
                    mask=segmentation_mask,
                    source_kind=SegmentationSourceKind.IMPORT,
                    source_ref=evidence_link,
                ),
                expected_revision=store.revision,
            )

        if plan.review_state == "needs_review" and carries_annotation:
            if isinstance(store, ClassificationDraftStore):
                store.set_review_state(
                    (sample.sample_id,),
                    ReviewState.NEEDS_REVIEW,
                    expected_revision=store.revision,
                )
            elif isinstance(store, DetectionDraftStore):
                store.update_sample_workflow(
                    sample.sample_id,
                    review_state=DetectionReviewState.NEEDS_REVIEW,
                    expected_revision=store.revision,
                )
            else:
                store.update_sample_workflow(
                    sample.sample_id,
                    review_state=SegmentationReviewState.NEEDS_REVIEW,
                    expected_revision=store.revision,
                )
    return MaterializedSelectorImport(
        sample=sample,
        evidence_ref=evidence.artifact_ref,
        evidence_digest=evidence.content_sha256,
        reused_artifact=reused,
        reused_sample=existing_sample is not None,
        annotation_id=annotation_id,
    )


def _find_sample_by_digest(store, digest: str):
    after_ordinal = -1
    while True:
        page = store.list_samples(after_ordinal=after_ordinal, limit=200)
        if not page:
            return None
        for sample in page:
            if sample.content_sha256 == digest:
                return sample
        after_ordinal = page[-1].ordinal


def _encode_png(image: QImage) -> bytes:
    buffer = QBuffer()
    if not buffer.open(QIODevice.OpenModeFlag.WriteOnly):
        raise SelectorDatasetImportError("Cannot allocate PNG buffer")
    if not image.save(buffer, "PNG"):
        raise SelectorDatasetImportError("Cannot encode Canvas image as PNG")
    return bytes(buffer.data())


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


__all__ = [
    "CvResultDatasetRepresentation",
    "MaterializedSelectorImport",
    "SELECTOR_DATASET_IMPORT_FORMAT",
    "SelectorDatasetImportError",
    "SelectorImportPlan",
    "materialize_selector_import",
    "prepare_selector_import",
    "prepare_cv_result_import",
]
