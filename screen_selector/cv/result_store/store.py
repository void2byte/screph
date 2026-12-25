import hashlib
import json
import shutil
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import cv2
import numpy as np

from screen_selector.cv.result_store.contracts import (
    ArtifactEnvelope,
    CvRunOutputs,
    CvRunRecord,
    ExtraOutputRecord,
    ResultManifest,
    SourceSelection,
    cv_image_coordinate_contract,
)
from screen_selector.selector.persistence.artifact_refs import (
    build_run_artifact_layout,
    join_artifact_ref,
    sanitize_artifact_part,
)
from project_core.paths import validate_artifact_ref
from screen_selector.cv.image_artifacts.writer import ImageArtifactWriter
from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.write_report import WriteReport
from screen_selector.cv.result_store.package_writer import (
    CvResultPackageWriter,
    image_size_px,
    write_png_output,
)
from screen_selector.cv.result_store.paths import get_cv_session_dir


RESULT_MANIFEST_NAME = "result_manifest"
RUN_RECORD_FILENAME = "run_record.json"
CV_STORE_SCHEMA_VERSION_SEMVER = "0.1.0"
PRODUCER = "Screph"
_SAVE_RESULT_LOCK = threading.RLock()
_UNPUBLISHED_RESULT_MARKER = "unpublished_cv_result.json"


def _with_result_json_contract(
    payload: Dict[str, Any] | None,
    *,
    json_role: str,
    schema_version: int = 1,
) -> Dict[str, Any]:
    result = dict(payload or {})
    result.setdefault("json_role", json_role)
    result.setdefault("schema_version", int(schema_version))
    result.setdefault("schema_version_semver", CV_STORE_SCHEMA_VERSION_SEMVER)
    result.setdefault("producer", PRODUCER)
    return result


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
    source_alpha = None
    if value.ndim == 2:
        rgb = cv2.cvtColor(value, cv2.COLOR_GRAY2RGB)
    elif value.ndim == 3 and value.shape[2] == 3:
        rgb = cv2.cvtColor(value, cv2.COLOR_BGR2RGB)
    elif value.ndim == 3 and value.shape[2] == 4:
        rgba = cv2.cvtColor(value, cv2.COLOR_BGRA2RGBA)
        rgb = rgba[:, :, :3]
        source_alpha = rgba[:, :, 3]
    else:
        return None

    height, width = rgb.shape[:2]
    alpha = None
    if mask is not None and isinstance(mask, np.ndarray) and mask.shape[:2] == (height, width):
        alpha = mask.astype(np.uint8, copy=False)
    elif source_alpha is not None and source_alpha.shape[:2] == (height, width):
        alpha = source_alpha.astype(np.uint8, copy=False)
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
    *,
    crop_to_mask: bool = False,
) -> Optional[np.ndarray]:
    if rgba is None:
        return None
    def _crop_to_alpha_bbox(image: np.ndarray) -> np.ndarray:
        if image is None or image.ndim != 3 or image.shape[2] < 4:
            return image
        alpha = image[:, :, 3]
        ys, xs = np.where(alpha > 0)
        if len(xs) == 0 or len(ys) == 0:
            return image
        x0 = int(xs.min())
        x1 = int(xs.max()) + 1
        y0 = int(ys.min())
        y1 = int(ys.max()) + 1
        return image[y0:y1, x0:x1].copy()

    if mode == "binary":
        alpha = rgba[:, :, 3]
        rgb = cv2.cvtColor(alpha, cv2.COLOR_GRAY2RGB)
        return np.dstack([rgb, alpha])
    if mode == "grayscale":
        rgb = rgba[:, :, :3]
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        merged = np.dstack([gray, gray, gray, rgba[:, :, 3]])
        return _crop_to_alpha_bbox(merged) if crop_to_mask else merged
    return _crop_to_alpha_bbox(rgba) if crop_to_mask else rgba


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


def _with_bbox_coordinate_contract(
    payload: Dict[str, Any],
    *,
    source_kind: str = "",
) -> Dict[str, Any]:
    result = dict(payload or {})
    if result.get("bbox") and not result.get("bbox_coordinate_contract"):
        result["bbox_coordinate_contract"] = cv_image_coordinate_contract(
            source_kind=source_kind,
        )
    return result


def _normalize_metric_json_arrays(value: Any) -> Any:
    """Map runtime array-like scalars to explicit JSON values before storage."""

    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, tuple):
        return [_normalize_metric_json_arrays(item) for item in value]
    if isinstance(value, list):
        return [_normalize_metric_json_arrays(item) for item in value]
    if isinstance(value, dict):
        if any(type(key) is not str for key in value):
            raise TypeError("CV metric object keys must be strings")
        return {
            key: _normalize_metric_json_arrays(item)
            for key, item in value.items()
        }
    return value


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
        advanced_linear_export_report = _copy_dict(
            config.get("advanced_linear_export_report")
        )
        if config.get("advanced_runtime_selected") is not None:
            metadata["advanced_runtime_selected"] = bool(
                config.get("advanced_runtime_selected")
            )
        if advanced_linear_export:
            metadata["advanced_linear_export"] = advanced_linear_export
        if advanced_linear_export_report:
            metadata["advanced_linear_export_report"] = (
                advanced_linear_export_report
            )
        issues = config.get("advanced_linear_export_issues")
        if isinstance(issues, list) and issues:
            metadata["advanced_linear_export_issues"] = list(issues)
        warnings = config.get("advanced_linear_export_warnings")
        if isinstance(warnings, list) and warnings:
            metadata["advanced_linear_export_warnings"] = list(warnings)
        return {
            "json_role": "cv_config_snapshot",
            "schema_version": 1,
            "schema_version_semver": CV_STORE_SCHEMA_VERSION_SEMVER,
            "producer": PRODUCER,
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
        "json_role": "cv_config_snapshot",
        "schema_version": 1,
        "schema_version_semver": CV_STORE_SCHEMA_VERSION_SEMVER,
        "producer": PRODUCER,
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


def _recover_unpublished_results(
    store: ArtifactStore,
    manifest: ResultManifest,
) -> None:
    selections_root = store.root_dir / "selections"
    if not selections_root.is_dir():
        return
    published_selection_ids = {
        str(item.selection_id or "") for item in manifest.selections
    }
    published_run_bindings = {
        (str(item.run_id or ""), str(item.selection_id or ""))
        for item in manifest.cv_runs
    }
    for selection_dir in selections_root.iterdir():
        if not selection_dir.is_dir():
            continue
        marker_path = selection_dir / _UNPUBLISHED_RESULT_MARKER
        marker_tmp_path = marker_path.with_name(f"{marker_path.name}.tmp")
        try:
            if not any(selection_dir.iterdir()):
                selection_dir.rmdir()
                continue
        except OSError:
            continue
        if not marker_path.is_file() and marker_tmp_path.is_file():
            shutil.rmtree(selection_dir)
            continue
        if not marker_path.is_file():
            continue
        try:
            marker = json.loads(marker_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(marker, dict) or marker.get("json_role") != (
            "cv_unpublished_result"
        ):
            continue
        selection_id = str(marker.get("selection_id") or "")
        run_id = str(marker.get("run_id") or "")
        selection_dir_ref = str(marker.get("selection_dir_ref") or "")
        if not selection_id or not run_id or not selection_dir_ref:
            continue
        try:
            expected_dir = store.resolve_ref(selection_dir_ref)
            matches_dir = expected_dir.resolve() == selection_dir.resolve()
        except Exception:
            matches_dir = False
        if not matches_dir:
            continue
        if (
            selection_id in published_selection_ids
            and (run_id, selection_id) in published_run_bindings
        ):
            marker_path.unlink(missing_ok=True)
            continue
        shutil.rmtree(selection_dir)


def _cleanup_unpublished_results(
    base: Path,
    paths: List[Path],
    error: Exception,
) -> None:
    selections_root = (base / "selections").resolve()
    for path in reversed(paths):
        try:
            candidate = path.resolve()
            if candidate.parent != selections_root:
                continue
            if candidate.is_dir():
                shutil.rmtree(candidate)
        except OSError as cleanup_error:
            if hasattr(error, "add_note"):
                error.add_note(
                    "CV unpublished result cleanup failed: "
                    f"{cleanup_error}"
                )


def _verify_unpublished_result(
    store: ArtifactStore,
    *,
    selection: SourceSelection,
    cv_run: CvRunRecord,
    run_record_ref: str,
    run_record_hash: str,
    write_report: WriteReport,
) -> None:
    expected_hashes = {
        str(item.get("artifact_ref") or item.get("ref") or ""): str(
            item.get("sha256") or ""
        )
        for item in write_report.artifacts_written
        if str(item.get("artifact_ref") or item.get("ref") or "")
    }
    output_refs = [
        str(asset.artifact_ref or "") for asset in cv_run.outputs.assets
    ]
    output_identities = [(asset.kind, asset.artifact_ref) for asset in cv_run.outputs.assets]
    if len(output_identities) != len(set(output_identities)):
        raise RuntimeError("CV result contains duplicate output artifact refs for one kind.")
    for asset in cv_run.outputs.assets:
        ref = str(asset.artifact_ref or "")
        if ref:
            expected_hashes[ref] = str(asset.sha256 or "")
    expected_hashes[run_record_ref] = str(run_record_hash or "")
    required_refs = {
        str(selection.source_image_artifact_ref or ""),
        str(cv_run.config_snapshot_ref or ""),
        str(cv_run.execution_recipe_ref or ""),
        str(cv_run.metrics_ref or ""),
        run_record_ref,
        *output_refs,
    }
    from screen_selector.cv.image_artifacts.reader import image_reader, is_image_view

    for artifact_ref in sorted(ref for ref in required_refs if ref):
        if is_image_view(artifact_ref):
            image_reader.read(store.resolve_ref(artifact_ref), verify=True)
        try:
            payload = store.read_bytes(artifact_ref)
        except Exception as exc:
            raise RuntimeError(
                f"CV result artifact readback failed: {artifact_ref}: {exc}"
            ) from exc
        expected_hash = expected_hashes.get(artifact_ref, "")
        if expected_hash and hashlib.sha256(payload).hexdigest() != expected_hash:
            raise RuntimeError(
                "CV result artifact readback digest mismatch: "
                f"{artifact_ref}"
            )
    try:
        run_record = store.load_json(run_record_ref)
    except Exception as exc:
        raise RuntimeError(
            f"CV result run record readback failed: {exc}"
        ) from exc
    persisted_cv_run = (
        run_record.get("cv_run")
        if isinstance(run_record, dict)
        else None
    )
    if (
        not isinstance(persisted_cv_run, dict)
        or str(persisted_cv_run.get("run_id") or "")
        != cv_run.run_id
    ):
        raise RuntimeError("CV result run record readback does not match the run.")


def _write_standard_outputs(
    store: ArtifactStore,
    layout,
    *,
    source_rgba: Optional[np.ndarray],
    mask: Optional[np.ndarray],
    output_coordinate_source_ref: str,
    producer: str,
) -> tuple[Dict[str, Path], List[ArtifactEnvelope]]:
    paths: Dict[str, Path] = {}
    assets: List[ArtifactEnvelope] = []

    if mask is not None:
        written = write_png_output(
            store,
            layout.mask_ref,
            _encode_png_bytes(mask),
            kind="mask",
            role="standard_output",
            producer=producer,
            image_size_px_value=image_size_px(mask),
            output_coordinate_source_ref=output_coordinate_source_ref,
        )
        paths["mask"] = Path(written.path)
        assets.append(written.envelope)

    if source_rgba is not None:
        from screen_selector.cv.processing.image_processor import apply_output_mode_rgba_with_window

        source_record = ImageArtifactWriter(store, producer=producer).raster(_encode_png_bytes(source_rgba))
        rendered_cutout = apply_output_mode_rgba_with_window(source_rgba, "cutout", crop_to_mask=True)
        cutout = rendered_cutout.image
        written = write_png_output(
            store,
            layout.cutout_ref,
            _encode_png_bytes(cutout),
            image_source=source_record,
            source_window_px=rendered_cutout.source_window_px,
            kind="cutout",
            role="standard_output",
            producer=producer,
            image_size_px_value=image_size_px(cutout),
            output_coordinate_source_ref=output_coordinate_source_ref,
        )
        paths["cutout"] = Path(written.path)
        assets.append(written.envelope)

        grayscale = _apply_output_mode_rgba(
            source_rgba,
            "grayscale",
            crop_to_mask=True,
        )
        if grayscale is not None:
            written = write_png_output(
                store,
                layout.grayscale_ref,
                _encode_png_bytes(grayscale),
                image_source=source_record,
                source_window_px=rendered_cutout.source_window_px,
                color_mode="grayscale",
                kind="grayscale",
                role="standard_output",
                producer=producer,
                image_size_px_value=image_size_px(grayscale),
                output_coordinate_source_ref=output_coordinate_source_ref,
            )
            paths["grayscale"] = Path(written.path)
            assets.append(written.envelope)

    return paths, assets


def _output_asset_kind(asset: ArtifactEnvelope) -> str:
    return str(getattr(asset, "kind", "") or getattr(asset, "role", "")).strip().lower()


def _has_output_asset_kind(
    assets: List[ArtifactEnvelope],
    kind: str,
) -> bool:
    target = str(kind or "").strip().lower()
    return bool(target) and any(_output_asset_kind(asset) == target for asset in assets)


def _first_output_asset_kind(
    assets: List[ArtifactEnvelope],
    preferred_order: tuple[str, ...],
) -> str:
    for kind in preferred_order:
        if _has_output_asset_kind(assets, kind):
            return kind
    for asset in assets:
        kind = _output_asset_kind(asset)
        if kind:
            return kind
    return ""


def _extra_output_artifact_ref(layout, payload: Dict[str, Any]) -> str:
    if not isinstance(payload, dict):
        return ""
    data = payload.get("payload")
    source_path = str(payload.get("path") or "").strip()
    if data is None and not source_path:
        return ""
    artifact_ref = str(payload.get("artifact_ref") or "").strip()
    if artifact_ref:
        normalized = validate_artifact_ref(artifact_ref)
        if not normalized.startswith(f"{layout.extra_dir_ref}/"):
            raise ValueError(
                "CV extra output artifact_ref must stay inside the current "
                "run extra directory."
            )
        return normalized
    kind = str(payload.get("kind") or payload.get("name") or "extra_output").strip()
    file_ext = str(payload.get("file_ext") or "").strip().lstrip(".")
    if not file_ext:
        if isinstance(data, (dict, list)):
            file_ext = "json"
        elif source_path:
            file_ext = Path(source_path).suffix.lstrip(".")
        else:
            file_ext = "bin"
    return layout.extra_output_ref(kind, file_ext or "bin")


def _write_extra_output(
    store: ArtifactStore,
    layout,
    payload: Dict[str, Any],
    *,
    producer: str,
) -> Optional[tuple[ExtraOutputRecord, ArtifactEnvelope]]:
    if not isinstance(payload, dict):
        return None

    kind = str(payload.get("kind") or payload.get("name") or "extra_output").strip()
    role = str(payload.get("role") or "").strip()
    label = str(payload.get("label") or "").strip()
    metadata = dict(payload.get("metadata") or {})
    artifact_ref = _extra_output_artifact_ref(layout, payload)
    file_ext = str(payload.get("file_ext") or "").strip().lstrip(".")
    mime = str(payload.get("mime") or "").strip()

    data = payload.get("payload")
    source_path = str(payload.get("path") or "").strip()
    if not artifact_ref:
        return None
    artifact_record = None

    if not file_ext:
        if isinstance(data, (dict, list)):
            file_ext = "json"
        elif source_path:
            file_ext = Path(source_path).suffix.lstrip(".")
        else:
            file_ext = "bin"

    if source_path:
        source = Path(source_path).expanduser().resolve(strict=True)
        if not file_ext:
            file_ext = source.suffix.lstrip(".")
        artifact_record = store.write_file(
            artifact_ref,
            source,
            media_type=mime or "application/octet-stream",
            file_ext=file_ext,
            producer=producer,
            metadata=metadata,
        )
    elif isinstance(data, (bytes, bytearray)):
        artifact_record = store.write_bytes(
            artifact_ref,
            bytes(data),
            media_type=mime,
            file_ext=file_ext or "bin",
            producer=producer,
            metadata=metadata,
        )
    else:
        artifact_record = store.write_json(
            artifact_ref,
            data,
            producer=producer,
            metadata=metadata,
        )
        if not mime:
            mime = "application/json"

    if artifact_record is None:
        return None
    extra_record = ExtraOutputRecord(
        kind=kind,
        artifact_ref=artifact_ref,
        mime=mime,
        role=role,
        label=label,
        metadata=metadata,
    )
    envelope_metadata = dict(metadata)
    if label:
        envelope_metadata.setdefault("label", label)
    return extra_record, ArtifactEnvelope.from_record(
        artifact_record,
        kind=kind,
        role=role or "extra_output",
        metadata=envelope_metadata,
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
    structured_context: Optional[Dict[str, Any]] = None,
    result_payloads: Optional[Dict[str, Any]] = None,
    producer: str = "screen_selector.cv.result_store",
    session_dir: str | Path | None = None,
) -> SavePaths:
    base = Path(session_dir) if session_dir is not None else get_cv_session_dir(
        session_id
    )
    with _SAVE_RESULT_LOCK:
        unpublished_paths: List[Path] = []
        try:
            return _save_result_unlocked(
                session_id,
                roi,
                algo,
                mask,
                contours,
                metrics,
                source_image=source_image,
                config_snapshot=config_snapshot,
                primary_output_kind=primary_output_kind,
                extra_outputs=extra_outputs,
                structured_context=structured_context,
                result_payloads=result_payloads,
                producer=producer,
                session_dir=base,
                _unpublished_paths=unpublished_paths,
            )
        except Exception as exc:
            _cleanup_unpublished_results(base, unpublished_paths, exc)
            raise


def _save_result_unlocked(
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
    structured_context: Optional[Dict[str, Any]] = None,
    result_payloads: Optional[Dict[str, Any]] = None,
    producer: str = "screen_selector.cv.result_store",
    session_dir: str | Path | None = None,
    _unpublished_paths: Optional[List[Path]] = None,
) -> SavePaths:
    base = Path(session_dir) if session_dir is not None else get_cv_session_dir(session_id)
    base.mkdir(parents=True, exist_ok=True)
    store = ArtifactStore(base)
    manifest = _load_manifest(store, session_id)
    _recover_unpublished_results(store, manifest)
    write_report = WriteReport.create()

    created_at = _utc_now()
    created_at_iso = created_at.isoformat()
    stamp = _timestamp_label(created_at)

    roi_payload = dict(roi or {})
    algo_payload = dict(algo or {})
    algo_type = str(algo_payload.get("type") or algo_payload.get("mode_key") or "cv")
    mode_key = str(algo_payload.get("mode_key") or algo_type or "cv")
    source_kind = str(roi_payload.get("source_image_id") or "canvas")
    metrics_payload = _with_result_json_contract(
        _normalize_metric_json_arrays(
            _with_bbox_coordinate_contract(metrics, source_kind=source_kind)
        ),
        json_role="cv_run_metrics",
    )

    selection_id = _build_selection_id(roi_payload, stamp)
    run_id = _build_run_id(algo_type, stamp)
    snapshot_payload = (
        dict(config_snapshot or {})
        if isinstance(config_snapshot, dict) and config_snapshot
        else _build_snapshot_payload(algo_payload)
    )
    from screen_selector.cv.result_store.recipe_persistence import (
        prepare_config_snapshot_for_persistence,
    )

    prepared_snapshot = prepare_config_snapshot_for_persistence(
        snapshot_payload,
        legacy_reason=str(
            snapshot_payload.get("metadata", {}).get("reproducibility_reason")
            if isinstance(snapshot_payload.get("metadata"), dict)
            else ""
        )
        or f"{producer} did not provide an immutable execution recipe",
    )
    snapshot_payload = prepared_snapshot.to_dict()
    layout = build_run_artifact_layout(
        selection_id=selection_id,
        run_id=run_id,
        source_kind=source_kind,
        run_kind=str(snapshot_payload.get("run_kind", "") or ""),
        method_key=str(snapshot_payload.get("method_key", mode_key) or mode_key),
        runtime=str(snapshot_payload.get("runtime", "") or ""),
    )
    prospective_extra_refs = [
        ref
        for ref in (
            _extra_output_artifact_ref(layout, item)
            for item in (extra_outputs or [])
        )
        if ref
    ]
    if _contours_to_points(contours):
        prospective_extra_refs.append(layout.extra_output_ref("contours_json"))
    if len(prospective_extra_refs) != len(set(prospective_extra_refs)):
        raise RuntimeError("CV result contains duplicate output artifact refs.")
    selection_dir = store.resolve_ref(layout.selection_dir_ref)
    if selection_dir.exists():
        raise FileExistsError(
            f"CV result selection directory already exists: {selection_dir}"
        )
    if _unpublished_paths is not None:
        _unpublished_paths.append(selection_dir)
    marker_ref = join_artifact_ref(
        layout.selection_dir_ref,
        _UNPUBLISHED_RESULT_MARKER,
    )
    store.write_json(
        marker_ref,
        {
            "json_role": "cv_unpublished_result",
            "schema_version": 1,
            "selection_id": selection_id,
            "run_id": run_id,
            "selection_dir_ref": layout.selection_dir_ref,
            "created_at": created_at_iso,
        },
        producer=producer,
    )

    normalized_mask = _normalize_mask(mask)
    source_rgba = _build_rgba_source(source_image, normalized_mask)

    source_image_ref = ""
    if source_rgba is not None:
        source_record = ImageArtifactWriter(store, producer=producer).raster(
            _encode_png_bytes(source_rgba),
        )
        source_image_ref = source_record.artifact_ref
        write_report.add_artifact(
            "source_image",
            source_record,
            path=str(store.resolve_ref(source_image_ref)),
            role="source",
        )

    from screen_selector.cv.result_store.recipe_persistence import (
        write_verified_recipe_artifact,
    )

    prepared_snapshot, recipe_record = write_verified_recipe_artifact(
        store,
        layout.execution_recipe_ref,
        snapshot_payload,
        producer=producer,
    )
    snapshot_payload = prepared_snapshot.to_dict()
    execution_recipe_ref = ""
    if recipe_record is not None:
        execution_recipe_ref = layout.execution_recipe_ref
        write_report.add_artifact(
            "execution_recipe",
            recipe_record,
            path=str(store.resolve_ref(execution_recipe_ref)),
            role="execution_recipe",
        )

    from screen_selector.cv.result_store.recipe_persistence import (
        write_verified_config_snapshot,
    )

    prepared_snapshot, config_record = write_verified_config_snapshot(
        store,
        layout.config_snapshot_ref,
        snapshot_payload,
        producer=producer,
    )
    snapshot_payload = prepared_snapshot.to_dict()
    write_report.add_artifact(
        "config_snapshot",
        config_record,
        path=str(store.resolve_ref(layout.config_snapshot_ref)),
        role="config",
    )
    metrics_record = store.write_json(
        layout.metrics_ref,
        metrics_payload,
        producer=producer,
    )
    write_report.add_artifact(
        "metrics",
        metrics_record,
        path=str(store.resolve_ref(layout.metrics_ref)),
        role="metrics",
    )

    standard_paths, output_assets = _write_standard_outputs(
        store,
        layout,
        source_rgba=source_rgba,
        mask=normalized_mask,
        output_coordinate_source_ref=source_image_ref,
        producer=producer,
    )

    extra_records: List[ExtraOutputRecord] = []
    contours_path = None
    contour_points = _contours_to_points(contours)
    if contour_points:
        contours_ref = layout.extra_output_ref("contours_json")
        contour_artifact_record = store.write_json(
            contours_ref,
            _with_result_json_contract(
                {"contours": contour_points},
                json_role="cv_contours_json",
            ),
            producer=producer,
        )
        contour_record = ExtraOutputRecord(
            kind="contours_json",
            artifact_ref=contours_ref,
            mime="application/json",
            metadata={"points_count": len(contour_points)},
        )
        extra_records.append(contour_record)
        output_assets.append(
            ArtifactEnvelope.from_record(
                contour_artifact_record,
                kind="contours_json",
                role="extra_output",
                metadata={"points_count": len(contour_points)},
            )
        )
        contours_path = store.resolve_ref(contours_ref)

    for item in extra_outputs or []:
        extra_result = _write_extra_output(store, layout, item, producer=producer)
        if extra_result is not None:
            record, envelope = extra_result
            extra_records.append(record)
            output_assets.append(envelope)

    structured_results = CvResultPackageWriter(
        store,
        layout,
        producer=producer,
    ).write_structured_results(
        algo_payload=algo_payload,
        snapshot_payload=snapshot_payload,
        metrics_payload=metrics_payload,
        mask=normalized_mask,
        contours=contours,
        structured_context=structured_context,
        extra_records=extra_records,
        output_assets=output_assets,
        result_payloads=result_payloads,
    )
    for asset in output_assets:
        write_report.add_artifact(
            asset.kind,
            artifact_ref=asset.artifact_ref,
            path=asset.path,
            role=asset.role,
        )

    effective_primary = str(primary_output_kind or "").strip().lower()
    if not effective_primary or not _has_output_asset_kind(
        output_assets,
        effective_primary,
    ):
        preference_by_requested_kind = {
            "mask": ("cutout", "grayscale"),
            "cutout": ("mask", "grayscale"),
            "grayscale": ("cutout", "mask"),
        }
        effective_primary = _first_output_asset_kind(
            output_assets,
            preference_by_requested_kind.get(
                effective_primary,
                ("mask", "cutout", "grayscale"),
            ),
        )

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
        coordinate_contract=cv_image_coordinate_contract(
            source_kind=source_kind,
            source_image_artifact_ref=source_image_ref,
        ),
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
        execution_recipe_ref=execution_recipe_ref,
        metrics_ref=layout.metrics_ref,
        outputs=CvRunOutputs(
            assets=output_assets,
            primary_output_kind=effective_primary,
        ),
        created_at=created_at_iso,
        status={
            "reproducible": "completed",
            "non_reproducible": "completed_non_reproducible",
        }.get(
            str(snapshot_payload.get("reproducibility_status") or ""),
            "completed_legacy",
        ),
        metadata={
            "session_id": session_id,
            "algorithm": algo_payload,
            "roi": roi_payload,
            "structured_results": structured_results,
            "write_report": write_report.to_dict(),
            "execution_recipe_hash": str(
                snapshot_payload.get("execution_recipe_hash") or ""
            ),
            "recipe_hash": str(
                snapshot_payload.get("execution_recipe_hash") or ""
            ),
            "reproducibility_status": str(
                snapshot_payload.get("reproducibility_status")
                or "lineage_unknown"
            ),
            "root_recipe_node_id": str(
                snapshot_payload.get("root_recipe_node_id") or ""
            ),
            "root_recipe_outcome": {
                "root_node_id": str(
                    snapshot_payload.get("root_recipe_node_id") or ""
                ),
                "assets": [
                    {
                        "kind": asset.kind,
                        "artifact_ref": asset.artifact_ref,
                        "sha256": asset.sha256,
                        "size_px": dict(asset.size_px or {}),
                    }
                    for asset in output_assets
                ],
            },
        },
    )

    run_record_ref = join_artifact_ref(layout.run_dir_ref, RUN_RECORD_FILENAME)
    run_record_payload = {
        "json_role": "cv_run_record",
        "schema_version": 3,
        "schema_version_semver": CV_STORE_SCHEMA_VERSION_SEMVER,
        "producer": PRODUCER,
        "session_id": session_id,
        "roi": roi_payload,
        "algorithm": algo_payload,
        "selection": selection.to_dict(),
        "cv_run": cv_run.to_dict(),
        "artifacts": {
            "source_image_ref": source_image_ref,
            "config_snapshot_ref": layout.config_snapshot_ref,
            "execution_recipe_ref": execution_recipe_ref,
            "metrics_ref": layout.metrics_ref,
            "assets": [entry.to_dict() for entry in output_assets],
        },
        "metrics": metrics_payload,
        "structured_results": structured_results,
        "write_report": write_report.to_dict(),
    }
    run_record = store.write_json(
        run_record_ref,
        run_record_payload,
        producer=producer,
    )
    _verify_unpublished_result(
        store,
        selection=selection,
        cv_run=cv_run,
        run_record_ref=run_record_ref,
        run_record_hash=run_record.content_sha256.removeprefix("sha256:"),
        write_report=write_report,
    )

    # The manifest is the publication boundary and is intentionally written
    # only after every referenced run artifact has passed its write/readback.
    manifest.selections.append(selection)
    manifest.cv_runs.append(cv_run)
    manifest_ref = store.manifest_path(RESULT_MANIFEST_NAME).relative_to(
        store.root_dir
    ).as_posix()
    store.write_manifest(
        RESULT_MANIFEST_NAME,
        manifest.to_dict(),
        expected_current_digest=store.current_digest(manifest_ref),
    )
    if _unpublished_paths is not None:
        _unpublished_paths.clear()
    try:
        store.resolve_ref(marker_ref).unlink(missing_ok=True)
    except OSError:
        # A stale marker is harmless after manifest publication and is removed
        # by the next single-writer recovery pass.
        pass

    return SavePaths(
        mask_path=standard_paths.get("mask"),
        contours_path=contours_path,
        meta_path=store.resolve_ref(run_record_ref),
        grayscale_path=standard_paths.get("grayscale"),
        cutout_path=standard_paths.get("cutout"),
        manifest_path=store.manifest_path(RESULT_MANIFEST_NAME),
        run_dir=store.resolve_ref(layout.run_dir_ref),
    )
