from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
import json

import cv2
import numpy as np

from screen_selector.selector.domain.result_models import (
    CvRunOutputs,
    CvRunRecord,
    ExtraOutputRecord,
    ResultManifest,
    SourceSelection,
    StandardOutputBundle,
)
from screen_selector.selector.persistence.artifact_refs import (
    build_run_artifact_layout,
    join_artifact_ref,
    sanitize_artifact_part,
)
from screen_selector.selector.persistence.artifact_store import ArtifactStore
from vision.cv_store.paths import get_cv_session_dir


RESULT_MANIFEST_NAME = "result_manifest"
RUN_RECORD_FILENAME = "run_record.json"


@dataclass
class SavePaths:
    mask_path: Optional[Path]
    contours_path: Optional[Path]
    meta_path: Path
    grayscale_path: Optional[Path] = None
    cutout_path: Optional[Path] = None
    manifest_path: Optional[Path] = None
    run_dir: Optional[Path] = None


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _timestamp_label(value: datetime) -> str:
    return value.strftime("%Y%m%d_%H%M%S_%f")


def _roi_int(roi: Dict[str, Any], key: str) -> int:
    try:
        return int(roi.get(key, 0) or 0)
    except Exception:
        return 0


def _build_selection_id(roi: Dict[str, Any], stamp: str) -> str:
    return "__".join(
        [
            f"roi_{_roi_int(roi, 'x')}_{_roi_int(roi, 'y')}_{_roi_int(roi, 'w')}_{_roi_int(roi, 'h')}",
            stamp,
        ]
    )


def _build_run_id(algo_type: str, stamp: str) -> str:
    algo_part = sanitize_artifact_part(algo_type, fallback="cv")
    return "__".join([stamp, algo_part])


def _contours_to_points(contours: Optional[List[np.ndarray]]) -> List[List[List[int]]]:
    points: List[List[List[int]]] = []
    for contour in contours or []:
        try:
            points.append(
                [[int(point[0][0]), int(point[0][1])] for point in contour]
            )
        except Exception:
            continue
    return points


def _normalize_mask(mask: Optional[np.ndarray]) -> Optional[np.ndarray]:
    if mask is None or not isinstance(mask, np.ndarray) or mask.size == 0:
        return None
    value = mask
    if value.ndim == 3 and value.shape[2] >= 1:
        if value.shape[2] == 4:
            value = value[:, :, 3]
        else:
            value = cv2.cvtColor(value, cv2.COLOR_BGR2GRAY)
    if value.ndim != 2:
        return None
    return value.astype(np.uint8, copy=False)


def _build_rgba_source(
    source_image: Optional[np.ndarray],
    mask: Optional[np.ndarray],
) -> Optional[np.ndarray]:
    if source_image is None or not isinstance(source_image, np.ndarray) or source_image.size == 0:
        return None

    value = source_image
    if value.ndim == 2:
        rgb = cv2.cvtColor(value, cv2.COLOR_GRAY2RGB)
    elif value.ndim == 3 and value.shape[2] == 3:
        rgb = cv2.cvtColor(value, cv2.COLOR_BGR2RGB)
    elif value.ndim == 3 and value.shape[2] == 4:
        rgb = cv2.cvtColor(value, cv2.COLOR_BGRA2RGBA)
    else:
        return None

    height, width = rgb.shape[:2]
    alpha = None
    if mask is not None and isinstance(mask, np.ndarray) and mask.shape[:2] == (height, width):
        alpha = mask.astype(np.uint8, copy=False)
    if alpha is None:
        alpha = np.full((height, width), 255, dtype=np.uint8)
    return np.dstack([rgb, alpha])


def _encode_png_bytes(image: np.ndarray) -> bytes:
    if image is None or not isinstance(image, np.ndarray) or image.size == 0:
        raise ValueError("Cannot encode empty image")
    if image.ndim == 2:
        encode_src = image
    elif image.ndim == 3 and image.shape[2] == 4:
        encode_src = cv2.cvtColor(image, cv2.COLOR_RGBA2BGRA)
    elif image.ndim == 3 and image.shape[2] == 3:
        encode_src = cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
    else:
        raise ValueError(f"Unsupported image shape for PNG encoding: {image.shape!r}")
    ok, encoded = cv2.imencode(".png", encode_src)
    if not ok:
        raise ValueError("Failed to encode image as PNG")
    return bytes(encoded.tobytes())


def _apply_output_mode_rgba(
    rgba: Optional[np.ndarray],
    mode: Optional[str],
) -> Optional[np.ndarray]:
    if rgba is None:
        return None
    if mode == "binary":
        alpha = rgba[:, :, 3]
        rgb = cv2.cvtColor(alpha, cv2.COLOR_GRAY2RGB)
        return np.dstack([rgb, alpha])
    if mode == "grayscale":
        rgb = rgba[:, :, :3]
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        return np.dstack([gray, gray, gray, rgba[:, :, 3]])
    return rgba


def _reserved_algo_keys() -> set[str]:
    return {
        "type",
        "mode_key",
        "runtime",
        "annotation",
        "annotation_full",
        "annotation_summary",
    }


def _copy_dict(value: Any) -> Dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _build_config_snapshot_dict(
    *,
    mode: str,
    applied_config: Dict[str, Any] | None,
    runtime_name: str = "",
) -> Dict[str, Any]:
    normalized_mode = str(mode or "").strip()
    runtime = str(runtime_name or "").strip()
    config = _copy_dict(applied_config)

    metadata: Dict[str, Any] = {}
    if normalized_mode == "Pipeline":
        linear_pipeline_spec = _copy_dict(config.get("linear_pipeline"))
        advanced_method_flow_spec = _copy_dict(config.get("advanced_method_flow"))
        advanced_linear_export = _copy_dict(config.get("advanced_linear_export"))
        if config.get("advanced_runtime_selected") is not None:
            metadata["advanced_runtime_selected"] = bool(
                config.get("advanced_runtime_selected")
            )
        if advanced_linear_export:
            metadata["advanced_linear_export"] = advanced_linear_export
        issues = config.get("advanced_linear_export_issues")
        if isinstance(issues, list) and issues:
            metadata["advanced_linear_export_issues"] = list(issues)
        warnings = config.get("advanced_linear_export_warnings")
        if isinstance(warnings, list) and warnings:
            metadata["advanced_linear_export_warnings"] = list(warnings)
        return {
            "schema_version": 1,
            "run_kind": (
                "advanced_method_flow"
                if advanced_method_flow_spec
                else "linear_pipeline"
            ),
            "method_key": "Pipeline",
            "runtime": runtime,
            "linear_pipeline_spec": linear_pipeline_spec,
            "advanced_method_flow_spec": advanced_method_flow_spec,
            "canonical_params": (
                linear_pipeline_spec or advanced_linear_export or _copy_dict(config)
            ),
            "ui_params": _copy_dict(config),
            "metadata": metadata,
        }

    return {
        "schema_version": 1,
        "run_kind": "single_method",
        "method_key": normalized_mode,
        "runtime": runtime,
        "single_method_params": _copy_dict(config),
        "canonical_params": _copy_dict(config),
        "ui_params": _copy_dict(config),
        "metadata": metadata,
    }


def _build_snapshot_payload(algo: Dict[str, Any]) -> Dict[str, Any]:
    payload = dict(algo or {})
    mode_key = str(payload.get("mode_key") or payload.get("type") or "CV")
    runtime_name = str(payload.get("runtime") or "").strip()
    applied_config = {
        key: value
        for key, value in payload.items()
        if key not in _reserved_algo_keys()
    }
    return _build_config_snapshot_dict(
        mode=mode_key,
        applied_config=applied_config,
        runtime_name=runtime_name,
    )


def _load_manifest(store: ArtifactStore, session_id: str) -> ResultManifest:
    manifest_path = store.manifest_path(RESULT_MANIFEST_NAME)
    if manifest_path.exists():
        return ResultManifest.from_dict(store.load_manifest(RESULT_MANIFEST_NAME))
    return ResultManifest(
        schema_version=3,
        metadata={
            "session_id": session_id,
            "storage": "artifact_manifest",
            "layout": "readable_paths",
        },
    )


def _write_standard_outputs(
    store: ArtifactStore,
    layout,
    *,
    source_rgba: Optional[np.ndarray],
    mask: Optional[np.ndarray],
    producer: str,
) -> tuple[StandardOutputBundle, Dict[str, Path]]:
    bundle = StandardOutputBundle()
    paths: Dict[str, Path] = {}

    if mask is not None:
        store.write_bytes(
            layout.mask_ref,
            _encode_png_bytes(mask),
            media_type="image/png",
            file_ext="png",
            producer=producer,
        )
        bundle.mask_ref = layout.mask_ref
        paths["mask"] = store.resolve_ref(layout.mask_ref)

    if source_rgba is not None:
        store.write_bytes(
            layout.cutout_ref,
            _encode_png_bytes(source_rgba),
            media_type="image/png",
            file_ext="png",
            producer=producer,
        )
        bundle.cutout_ref = layout.cutout_ref
        paths["cutout"] = store.resolve_ref(layout.cutout_ref)

        grayscale = _apply_output_mode_rgba(source_rgba, "grayscale")
        if grayscale is not None:
            store.write_bytes(
                layout.grayscale_ref,
                _encode_png_bytes(grayscale),
                media_type="image/png",
                file_ext="png",
                producer=producer,
            )
            bundle.grayscale_ref = layout.grayscale_ref
            paths["grayscale"] = store.resolve_ref(layout.grayscale_ref)

    return bundle, paths


def _write_extra_output(
    store: ArtifactStore,
    layout,
    payload: Dict[str, Any],
    *,
    producer: str,
) -> Optional[ExtraOutputRecord]:
    if not isinstance(payload, dict):
        return None

    kind = str(payload.get("kind") or payload.get("name") or "extra_output").strip()
    role = str(payload.get("role") or "").strip()
    label = str(payload.get("label") or "").strip()
    metadata = dict(payload.get("metadata") or {})
    artifact_ref = str(payload.get("artifact_ref") or "").strip()
    file_ext = str(payload.get("file_ext") or "").strip().lstrip(".")
    mime = str(payload.get("mime") or "").strip()

    data = payload.get("payload")
    source_path = str(payload.get("path") or "").strip()
    if data is None and not source_path:
        return None

    if not artifact_ref:
        if not file_ext:
            if isinstance(data, (dict, list)):
                file_ext = "json"
            elif source_path:
                file_ext = Path(source_path).suffix.lstrip(".")
            else:
                file_ext = "bin"
        artifact_ref = layout.extra_output_ref(kind, file_ext or "bin")

    if source_path:
        raw = Path(source_path).read_bytes()
        if not file_ext:
            file_ext = Path(source_path).suffix.lstrip(".")
        store.write_bytes(
            artifact_ref,
            raw,
            media_type=mime,
            file_ext=file_ext,
            producer=producer,
            metadata=metadata,
        )
    elif isinstance(data, (bytes, bytearray)):
        store.write_bytes(
            artifact_ref,
            bytes(data),
            media_type=mime,
            file_ext=file_ext or "bin",
            producer=producer,
            metadata=metadata,
        )
    else:
        store.write_json(
            artifact_ref,
            data,
            producer=producer,
            metadata=metadata,
        )
        if not mime:
            mime = "application/json"

    return ExtraOutputRecord(
        kind=kind,
        artifact_ref=artifact_ref,
        mime=mime,
        role=role,
        label=label,
        metadata=metadata,
    )


def save_result(
    session_id: str,
    roi: Dict[str, Any],
    algo: Dict[str, Any],
    mask: Optional[np.ndarray],
    contours: Optional[List[np.ndarray]],
    metrics: Dict[str, Any],
    *,
    source_image: Optional[np.ndarray] = None,
    config_snapshot: Optional[Dict[str, Any]] = None,
    primary_output_kind: str = "",
    extra_outputs: Optional[List[Dict[str, Any]]] = None,
    producer: str = "vision.cv_store",
    session_dir: str | Path | None = None,
) -> SavePaths:
    base = Path(session_dir) if session_dir is not None else get_cv_session_dir(session_id)
    base.mkdir(parents=True, exist_ok=True)
    store = ArtifactStore(base)
    manifest = _load_manifest(store, session_id)

    created_at = _utc_now()
    created_at_iso = created_at.isoformat()
    stamp = _timestamp_label(created_at)

    roi_payload = dict(roi or {})
    algo_payload = dict(algo or {})
    metrics_payload = dict(metrics or {})
    algo_type = str(algo_payload.get("type") or algo_payload.get("mode_key") or "cv")
    mode_key = str(algo_payload.get("mode_key") or algo_type or "cv")
    source_kind = str(roi_payload.get("source_image_id") or "canvas")

    selection_id = _build_selection_id(roi_payload, stamp)
    run_id = _build_run_id(algo_type, stamp)
    snapshot_payload = (
        dict(config_snapshot or {})
        if isinstance(config_snapshot, dict) and config_snapshot
        else _build_snapshot_payload(algo_payload)
    )
    layout = build_run_artifact_layout(
        selection_id=selection_id,
        run_id=run_id,
        source_kind=source_kind,
        run_kind=str(snapshot_payload.get("run_kind", "") or ""),
        method_key=str(snapshot_payload.get("method_key", mode_key) or mode_key),
        runtime=str(snapshot_payload.get("runtime", "") or ""),
    )

    normalized_mask = _normalize_mask(mask)
    source_rgba = _build_rgba_source(source_image, normalized_mask)

    source_image_ref = ""
    if source_rgba is not None:
        store.write_bytes(
            layout.source_image_ref,
            _encode_png_bytes(source_rgba),
            media_type="image/png",
            file_ext="png",
            producer=producer,
        )
        source_image_ref = layout.source_image_ref

    store.write_json(
        layout.config_snapshot_ref,
        snapshot_payload,
        producer=producer,
    )
    store.write_json(
        layout.metrics_ref,
        metrics_payload,
        producer=producer,
    )

    standard_bundle, standard_paths = _write_standard_outputs(
        store,
        layout,
        source_rgba=source_rgba,
        mask=normalized_mask,
        producer=producer,
    )

    extra_records: List[ExtraOutputRecord] = []
    contours_path = None
    contour_points = _contours_to_points(contours)
    if contour_points:
        contours_ref = layout.extra_output_ref("contours_json")
        store.write_json(
            contours_ref,
            {"contours": contour_points},
            producer=producer,
        )
        contour_record = ExtraOutputRecord(
            kind="contours_json",
            artifact_ref=contours_ref,
            mime="application/json",
            metadata={"points_count": len(contour_points)},
        )
        extra_records.append(contour_record)
        contours_path = store.resolve_ref(contours_ref)

    for item in extra_outputs or []:
        record = _write_extra_output(store, layout, item, producer=producer)
        if record is not None:
            extra_records.append(record)

    effective_primary = str(primary_output_kind or "").strip().lower()
    if not effective_primary:
        if standard_bundle.mask_ref:
            effective_primary = "mask"
        elif standard_bundle.cutout_ref:
            effective_primary = "cutout"
        elif standard_bundle.grayscale_ref:
            effective_primary = "grayscale"
    if effective_primary == "mask" and not standard_bundle.mask_ref:
        effective_primary = "cutout" if standard_bundle.cutout_ref else "grayscale"
    if effective_primary == "cutout" and not standard_bundle.cutout_ref:
        effective_primary = "mask" if standard_bundle.mask_ref else "grayscale"
    if effective_primary == "grayscale" and not standard_bundle.grayscale_ref:
        effective_primary = "cutout" if standard_bundle.cutout_ref else "mask"

    selection = SourceSelection(
        selection_id=selection_id,
        source_kind=source_kind,
        bbox={
            "x": _roi_int(roi_payload, "x"),
            "y": _roi_int(roi_payload, "y"),
            "w": _roi_int(roi_payload, "w"),
            "h": _roi_int(roi_payload, "h"),
        },
        source_image_artifact_ref=source_image_ref,
        created_at=created_at_iso,
        metadata={
            "session_id": session_id,
            "roi": roi_payload,
        },
    )
    cv_run = CvRunRecord(
        run_id=run_id,
        selection_id=selection_id,
        run_kind=str(snapshot_payload.get("run_kind", "") or ""),
        method_key=str(snapshot_payload.get("method_key", mode_key) or mode_key),
        runtime=str(snapshot_payload.get("runtime", "") or ""),
        config_snapshot_ref=layout.config_snapshot_ref,
        metrics_ref=layout.metrics_ref,
        outputs=CvRunOutputs(
            standard=standard_bundle,
            extra=extra_records,
            primary_output_kind=effective_primary,
        ),
        created_at=created_at_iso,
        status="completed",
        metadata={
            "session_id": session_id,
            "algorithm": algo_payload,
            "roi": roi_payload,
        },
    )

    manifest.selections.append(selection)
    manifest.cv_runs.append(cv_run)
    store.write_manifest(RESULT_MANIFEST_NAME, manifest)

    run_record_ref = join_artifact_ref(layout.run_dir_ref, RUN_RECORD_FILENAME)
    run_record_payload = {
        "schema_version": 3,
        "session_id": session_id,
        "roi": roi_payload,
        "algorithm": algo_payload,
        "selection": selection.to_dict(),
        "cv_run": cv_run.to_dict(),
        "artifacts": {
            "source_image_ref": source_image_ref,
            "config_snapshot_ref": layout.config_snapshot_ref,
            "metrics_ref": layout.metrics_ref,
            "standard_outputs": {
                key: value
                for key, value in {
                    "mask_ref": standard_bundle.mask_ref,
                    "grayscale_ref": standard_bundle.grayscale_ref,
                    "cutout_ref": standard_bundle.cutout_ref,
                }.items()
                if value
            },
            "extra_outputs": [entry.to_dict() for entry in extra_records],
        },
        "metrics": metrics_payload,
    }
    store.write_json(run_record_ref, run_record_payload, producer=producer)

    return SavePaths(
        mask_path=standard_paths.get("mask"),
        contours_path=contours_path,
        meta_path=store.resolve_ref(run_record_ref),
        grayscale_path=standard_paths.get("grayscale"),
        cutout_path=standard_paths.get("cutout"),
        manifest_path=store.manifest_path(RESULT_MANIFEST_NAME),
        run_dir=store.resolve_ref(layout.run_dir_ref),
    )
