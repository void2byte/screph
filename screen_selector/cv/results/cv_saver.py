import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from PySide6.QtGui import QImage

from vision.cv_store.paths import get_recent_sessions_path
from vision.cv_store.store import save_result
from screen_selector.selector.domain.models import ImageAnnotationEntry
from screen_selector.cv.results.run_snapshot_builder import build_config_snapshot
from screen_selector.cv.panel.constants import get_current_algo_mode_key
from screen_selector.cv.segmentation.models import (
    register_region_from_image_file,
)
from screen_selector.selector.persistence.artifact_refs import (
    build_run_artifact_layout,
    sanitize_artifact_part,
)
from screen_selector.selector.persistence.artifact_store import ArtifactStore
from screen_selector.selector.persistence.project_cv_store import qimage_to_png_bytes
from screen_selector.cv.methods.core.output_modes import (
    normalize_output_modes,
    output_mode_to_kind,
    primary_output_mode,
)
from screen_selector.cv.processing.image_processor import apply_output_mode_rgba

logger = logging.getLogger(__name__)

INLINE_CV_CONFIG_LIMIT = 100
CV_METADATA_SCHEMA_VERSION = 1


def append_image_to_element_series(
    main_window,
    element,
    image_path: str,
    annotation: str,
    kind: str,
    cv_metadata: Optional[Dict[str, Any]] = None,
    select_element_id=None,
    set_primary_region_if_empty: bool = True,
):
    view = None
    try:
        view = register_region_from_image_file(image_path, kind=kind)
    except Exception:
        view = None
    rid = ""
    try:
        rid = view.region_id if view is not None else ""
    except Exception:
        rid = ""
    entry = None
    try:
        entry = ImageAnnotationEntry(image_path=image_path, annotation=annotation)
        try:
            setattr(entry, "region_id", rid)
        except Exception:
            pass
        try:
            if isinstance(cv_metadata, dict) and cv_metadata:
                setattr(entry, "cv_metadata", dict(cv_metadata))
                setattr(entry, "cv_metadata_path", "")
                setattr(entry, "cv_run_id", str(cv_metadata.get("run_id", "") or ""))
                setattr(
                    entry,
                    "artifact_ref",
                    str(cv_metadata.get("primary_artifact_ref", "") or ""),
                )
                setattr(
                    entry,
                    "output_kind",
                    str(cv_metadata.get("primary_output_kind", "") or ""),
                )
        except Exception:
            pass
        try:
            element.image_series.append(entry)
        except Exception:
            pass
    except Exception:
        entry = None
    if set_primary_region_if_empty:
        try:
            props = getattr(element, "properties", None)
            if isinstance(props, dict) and rid and not props.get("primary_region_id"):
                props["primary_region_id"] = rid
        except Exception:
            pass
    try:
        if hasattr(main_window, "info_panel_controller"):
            main_window.info_panel_controller.refresh_element_tree(select_element_id)
    except Exception:
        pass
    try:
        if hasattr(main_window, "mark_dirty"):
            main_window.mark_dirty()
    except Exception:
        pass
    return entry


def _get_algo_params(panel, mode: str) -> dict:
    """Извлекает параметры алгоритма из панели для заданного режима."""
    try:
        editor = getattr(panel, "method_params_editor", None)
        if editor and mode != "Pipeline":
            editor.set_mode(mode)
            return editor.get_params()
    except Exception:
        pass
    return {}


def _safe_json_dumps(value: Any) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            default=str,
        )
    except Exception:
        return "{}"


def _safe_fragment(value: str, fallback: str) -> str:
    return sanitize_artifact_part(str(value or "").strip(), fallback=fallback)


def _get_current_output_mode(panel, mode_key: str) -> str:
    try:
        editor = getattr(panel, "method_params_editor", None)
        if editor is not None:
            editor.set_mode(mode_key)
            params = editor.get_params() or {}
            selected = normalize_output_modes(params.get("output_mode"), default=())
            if selected:
                return primary_output_mode(selected, default=())
    except Exception as exc:
        logger.warning(
            "CV saver: failed to resolve output_mode from method params mode=%s error=%s",
            mode_key,
            exc,
        )
    return ""


def _get_current_output_modes(panel, mode_key: str) -> tuple[str, ...]:
    try:
        editor = getattr(panel, "method_params_editor", None)
        if editor is not None:
            editor.set_mode(mode_key)
            params = editor.get_params() or {}
            return normalize_output_modes(params.get("output_mode"), default=())
    except Exception as exc:
        logger.warning(
            "CV saver: failed to resolve output modes from method params mode=%s error=%s",
            mode_key,
            exc,
        )
    return ()


def _infer_primary_output_kind(series_kind: str, output_mode: str) -> str:
    normalized_series_kind = str(series_kind or "").strip().lower()
    normalized_mode = str(output_mode or "").strip().lower()
    if normalized_series_kind == "cv_mask" or normalized_mode == "binary":
        return "mask"
    if normalized_mode == "grayscale":
        return "grayscale"
    return "cutout"


def _resolve_output_selection_state(panel, mode_key: str, *, series_kind: str) -> Dict[str, Any]:
    selected_output_modes = list(_get_current_output_modes(panel, mode_key))
    if selected_output_modes:
        primary_mode = str(selected_output_modes[0] or "").strip().lower()
        return {
            "selected_output_modes": selected_output_modes,
            "primary_output_kind": output_mode_to_kind(primary_mode),
            "output_mode_resolution": "method_params",
            "warnings": [],
        }

    if str(series_kind or "").strip().lower() == "cv_mask":
        return {
            "selected_output_modes": [],
            "primary_output_kind": "mask",
            "output_mode_resolution": "forced_mask_export",
            "warnings": [],
        }

    warning = (
        "Could not resolve output_mode from method parameters. "
        "Primary output was saved as a visual cutout fallback."
    )
    logger.warning("CV saver: %s mode=%s series_kind=%s", warning, mode_key, series_kind)
    return {
        "selected_output_modes": [],
        "primary_output_kind": "cutout",
        "output_mode_resolution": "visual_fallback",
        "warnings": [warning],
    }


def _build_pipeline_applied_config(panel, metrics: Dict[str, Any]) -> Dict[str, Any]:
    payload: Dict[str, Any] = {}
    editor = getattr(panel, "pipeline_editor", None)
    if editor is None:
        return payload

    try:
        from screen_selector.cv.pipeline.models import serialize_pipeline_spec
    except Exception:
        serialize_pipeline_spec = None

    try:
        get_spec = getattr(editor, "get_spec", None)
        linear_spec = get_spec() if callable(get_spec) else None
    except Exception:
        linear_spec = None
    if linear_spec is not None and callable(serialize_pipeline_spec):
        try:
            payload["linear_pipeline"] = serialize_pipeline_spec(linear_spec)
        except Exception:
            pass

    advanced_selected = False
    try:
        selector = getattr(editor, "is_advanced_runtime_selected", None)
        advanced_selected = bool(selector()) if callable(selector) else False
    except Exception:
        advanced_selected = False
    payload["advanced_runtime_selected"] = advanced_selected

    runtime_name = str(metrics.get("runtime") or "").strip()
    graph_spec = None
    if advanced_selected:
        try:
            get_runtime_graph_spec = getattr(editor, "get_runtime_graph_spec", None)
            graph_spec = (
                get_runtime_graph_spec() if callable(get_runtime_graph_spec) else None
            )
        except Exception:
            graph_spec = None
        if graph_spec is not None:
            try:
                from screen_selector.cv.pipeline.method_graph_ui.models import (
                    serialize_graph_spec,
                )

                payload["advanced_method_flow"] = serialize_graph_spec(graph_spec)
            except Exception:
                pass
            try:
                from screen_selector.cv.pipeline.method_graph_ui.adapters import (
                    graph_spec_to_pipeline_spec,
                )

                conversion = graph_spec_to_pipeline_spec(graph_spec)
                if conversion.spec is not None and callable(serialize_pipeline_spec):
                    payload["advanced_linear_export"] = serialize_pipeline_spec(
                        conversion.spec
                    )
                if conversion.issues:
                    payload["advanced_linear_export_issues"] = list(
                        conversion.issues or []
                    )
                if conversion.warnings:
                    payload["advanced_linear_export_warnings"] = list(
                        conversion.warnings or []
                    )
                if not runtime_name and conversion.spec is not None:
                    runtime_name = "advanced_linear_export"
            except Exception:
                pass
        if not runtime_name:
            runtime_name = (
                "advanced_method_flow" if graph_spec is not None else "advanced_selected"
            )
    elif not runtime_name:
        runtime_name = "linear_pipeline"

    if runtime_name:
        payload["runtime"] = runtime_name
    return payload


def _build_series_annotation_payload(
    panel,
    kind: str,
) -> tuple[str, Optional[Dict[str, Any]]]:
    try:
        mode = get_current_algo_mode_key(panel)
    except Exception:
        mode = ""
    output_state = _resolve_output_selection_state(panel, mode, series_kind=kind)
    selected_output_modes = list(output_state.get("selected_output_modes") or [])

    try:
        metrics = dict(getattr(panel, "last_metrics", {}) or {})
    except Exception:
        metrics = {}

    applied_config: Dict[str, Any] = {}
    if mode == "Pipeline":
        applied_config = _build_pipeline_applied_config(panel, metrics)
    else:
        applied_config = _get_algo_params(panel, mode)

    config_text = _safe_json_dumps(applied_config) if applied_config else ""
    runtime_name = ""
    if isinstance(applied_config, dict):
        runtime_name = str(applied_config.get("runtime") or "").strip()
    if not runtime_name:
        runtime_name = str(metrics.get("runtime") or "").strip()

    parts = [kind, f"mode={mode}"]
    if runtime_name and mode == "Pipeline":
        parts.append(f"runtime={runtime_name}")

    full_annotation = "; ".join(parts)
    if config_text:
        full_annotation = f"{full_annotation}; params={config_text}"

    if not config_text or len(config_text) <= INLINE_CV_CONFIG_LIMIT:
        return full_annotation, None

    summary_annotation = f"{'; '.join(parts)}; params=external"
    metadata = {
        "schema_version": CV_METADATA_SCHEMA_VERSION,
        "series_kind": kind,
        "mode": mode,
        "annotation_full": full_annotation,
        "annotation_summary": summary_annotation,
        "config_text_length": len(config_text),
        "applied_config": applied_config,
        "config_snapshot": build_config_snapshot(
            mode=mode,
            applied_config=applied_config,
            runtime_name=runtime_name,
        ).to_dict(),
    }
    if selected_output_modes:
        metadata["selected_output_modes"] = selected_output_modes
    metadata["primary_output_kind"] = str(
        output_state.get("primary_output_kind") or ""
    )
    metadata["output_mode_resolution"] = str(
        output_state.get("output_mode_resolution") or ""
    )
    output_warnings = list(output_state.get("warnings") or [])
    if output_warnings:
        metadata["warnings"] = output_warnings
    if runtime_name:
        metadata["runtime"] = runtime_name
    return summary_annotation, metadata


def _build_structured_cv_metadata(
    panel,
    kind: str,
    annotation_text: str,
    base_metadata: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    if isinstance(base_metadata, dict) and base_metadata:
        payload = dict(base_metadata)
        try:
            mode = get_current_algo_mode_key(panel)
        except Exception:
            mode = ""
        selected_output_modes = list(_get_current_output_modes(panel, mode))
        payload.setdefault("annotation_summary", annotation_text)
        payload.setdefault("annotation_full", annotation_text)
        payload.setdefault("config_snapshot", {})
        payload.setdefault("applied_config", {})
        payload.setdefault("series_kind", kind)
        if selected_output_modes:
            payload.setdefault("selected_output_modes", selected_output_modes)
        return payload

    try:
        mode = get_current_algo_mode_key(panel)
    except Exception:
        mode = ""
    output_state = _resolve_output_selection_state(panel, mode, series_kind=kind)
    selected_output_modes = list(output_state.get("selected_output_modes") or [])

    try:
        metrics = dict(getattr(panel, "last_metrics", {}) or {})
    except Exception:
        metrics = {}

    applied_config: Dict[str, Any] = {}
    if mode == "Pipeline":
        applied_config = _build_pipeline_applied_config(panel, metrics)
    else:
        applied_config = _get_algo_params(panel, mode)

    config_text = _safe_json_dumps(applied_config) if applied_config else ""
    runtime_name = ""
    if isinstance(applied_config, dict):
        runtime_name = str(applied_config.get("runtime") or "").strip()
    if not runtime_name:
        runtime_name = str(metrics.get("runtime") or "").strip()

    payload = {
        "schema_version": CV_METADATA_SCHEMA_VERSION,
        "series_kind": kind,
        "mode": mode,
        "annotation_full": annotation_text,
        "annotation_summary": annotation_text,
        "config_text_length": len(config_text),
        "applied_config": applied_config,
        "config_snapshot": build_config_snapshot(
            mode=mode,
            applied_config=applied_config,
            runtime_name=runtime_name,
        ).to_dict(),
    }
    if selected_output_modes:
        payload["selected_output_modes"] = selected_output_modes
    payload["primary_output_kind"] = str(output_state.get("primary_output_kind") or "")
    payload["output_mode_resolution"] = str(
        output_state.get("output_mode_resolution") or ""
    )
    output_warnings = list(output_state.get("warnings") or [])
    if output_warnings:
        payload["warnings"] = output_warnings
    if runtime_name:
        payload["runtime"] = runtime_name
    return payload


def _build_rgba_from_panel_state(panel):
    try:
        import cv2
        import numpy as np
    except Exception:
        return None

    roi = getattr(panel, "last_roi", None)
    mask = getattr(panel, "last_mask", None)
    if roi is None or not isinstance(roi, np.ndarray) or roi.size == 0:
        return None

    if roi.ndim == 2:
        rgb = cv2.cvtColor(roi, cv2.COLOR_GRAY2RGB)
    elif roi.ndim == 3 and roi.shape[2] == 3:
        rgb = cv2.cvtColor(roi, cv2.COLOR_BGR2RGB)
    elif roi.ndim == 3 and roi.shape[2] == 4:
        rgb = cv2.cvtColor(roi, cv2.COLOR_BGRA2RGBA)
    else:
        return None

    h, w = rgb.shape[:2]
    if isinstance(mask, np.ndarray) and mask.shape[:2] == (h, w):
        alpha = mask.astype("uint8", copy=False)
    else:
        alpha = np.full((h, w), 255, dtype="uint8")
    return np.dstack([rgb, alpha])


def _numpy_png_bytes(image) -> bytes:
    import cv2
    import numpy as np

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


def _persist_cv_bundle_for_panel(
    panel,
    *,
    series_kind: str,
    primary_output_kind: str,
    primary_preview_qimg: Optional[QImage] = None,
) -> Optional[Dict[str, Any]]:
    session_dir = getattr(
        getattr(panel.mw, "screenshot_manager", None), "session_data_path", None
    )
    if not session_dir:
        return None

    try:
        current_mode = get_current_algo_mode_key(panel)
    except Exception:
        current_mode = ""

    annotation_text, base_metadata = _build_series_annotation_payload(panel, series_kind)
    metadata = _build_structured_cv_metadata(
        panel,
        series_kind,
        annotation_text,
        base_metadata,
    )
    config_snapshot = dict(metadata.get("config_snapshot") or {})
    metrics = dict(getattr(panel, "last_metrics", {}) or {})

    selected_element_id = getattr(panel.mw.selection_manager, "selected_element_id", None)
    element = None
    if selected_element_id:
        try:
            element = panel.mw.selection_manager.get_element_by_id(selected_element_id)
        except Exception:
            element = None

    region_hint = ""
    try:
        props = getattr(element, "properties", {}) if element is not None else {}
        if isinstance(props, dict):
            region_hint = str(props.get("primary_region_id") or "").strip()
    except Exception:
        region_hint = ""

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    selection_id = "__".join(
        part
        for part in [
            _safe_fragment(f"sel_{selected_element_id or 'unknown'}", "selection"),
            _safe_fragment(region_hint, ""),
            timestamp,
        ]
        if part
    )
    run_id = "__".join(
        [
            _safe_fragment(f"run_{series_kind}", "run"),
            timestamp,
        ]
    )
    source_kind = "element_region" if region_hint else "element_view"
    layout = build_run_artifact_layout(
        selection_id=selection_id,
        run_id=run_id,
        source_kind=source_kind,
        element_id=str(selected_element_id or ""),
        run_kind=str(config_snapshot.get("run_kind", "") or ""),
        method_key=str(config_snapshot.get("method_key", current_mode) or current_mode),
        runtime=str(
            metadata.get("runtime", "") or config_snapshot.get("runtime", "") or ""
        ),
    )
    artifact_root = Path(session_dir) / "cv_artifacts"
    artifact_store = ArtifactStore(artifact_root)

    source_saved = False
    try:
        roi = getattr(panel, "last_roi", None)
        if roi is not None:
            artifact_store.write_bytes(
                layout.source_image_ref,
                _numpy_png_bytes(roi),
                media_type="image/png",
                file_ext="png",
                producer="cv_saver",
            )
            source_saved = True
    except Exception:
        source_saved = False

    try:
        artifact_store.write_json(
            layout.config_snapshot_ref,
            config_snapshot,
            producer="cv_saver",
        )
    except Exception:
        pass

    try:
        artifact_store.write_json(
            layout.metrics_ref,
            metrics,
            producer="cv_saver",
        )
    except Exception:
        pass

    standard_outputs: Dict[str, Dict[str, str]] = {}
    rgba = _build_rgba_from_panel_state(panel)
    if rgba is not None:
        for kind_name, artifact_ref, rgba_value in (
            ("cutout", layout.cutout_ref, rgba),
            ("grayscale", layout.grayscale_ref, apply_output_mode_rgba(rgba, "grayscale")),
            ("mask", layout.mask_ref, apply_output_mode_rgba(rgba, "binary")),
        ):
            try:
                artifact_store.write_bytes(
                    artifact_ref,
                    _numpy_png_bytes(rgba_value),
                    media_type="image/png",
                    file_ext="png",
                    producer="cv_saver",
                )
                standard_outputs[kind_name] = {
                    "artifact_ref": artifact_ref,
                    "path": str(artifact_store.resolve_ref(artifact_ref)),
                }
            except Exception:
                continue

    if not standard_outputs and primary_preview_qimg is not None:
        fallback_ref = {
            "mask": layout.mask_ref,
            "grayscale": layout.grayscale_ref,
            "cutout": layout.cutout_ref,
        }.get(primary_output_kind, layout.cutout_ref)
        try:
            artifact_store.write_bytes(
                fallback_ref,
                qimage_to_png_bytes(primary_preview_qimg),
                media_type="image/png",
                file_ext="png",
                producer="cv_saver",
            )
            standard_outputs[primary_output_kind] = {
                "artifact_ref": fallback_ref,
                "path": str(artifact_store.resolve_ref(fallback_ref)),
            }
        except Exception:
            return None

    if not standard_outputs:
        return None

    if primary_output_kind not in standard_outputs:
        if "cutout" in standard_outputs:
            primary_output_kind = "cutout"
        else:
            primary_output_kind = next(iter(standard_outputs.keys()))

    primary_artifact_ref = standard_outputs[primary_output_kind]["artifact_ref"]
    primary_path = standard_outputs[primary_output_kind]["path"]

    metadata.update(
        {
            "run_id": run_id,
            "selection_id": selection_id,
            "run_kind": str(config_snapshot.get("run_kind", "") or ""),
            "method_key": str(config_snapshot.get("method_key", current_mode) or current_mode),
            "artifact_root": str(artifact_root),
            "source_kind": source_kind,
            "element_id": str(selected_element_id or ""),
            "region_id": region_hint,
            "config_snapshot_ref": layout.config_snapshot_ref,
            "config_snapshot_path": str(
                artifact_store.resolve_ref(layout.config_snapshot_ref)
            ),
            "metrics_ref": layout.metrics_ref,
            "metrics_path": str(artifact_store.resolve_ref(layout.metrics_ref)),
            "standard_outputs": standard_outputs,
            "primary_output_kind": primary_output_kind,
            "primary_artifact_ref": primary_artifact_ref,
            "primary_output_path": primary_path,
            "annotation_summary": str(
                metadata.get("annotation_summary") or annotation_text
            ),
            "annotation_full": str(metadata.get("annotation_full") or annotation_text),
        }
    )
    if source_saved:
        metadata["source_image_ref"] = layout.source_image_ref
        metadata["source_image_path"] = str(
            artifact_store.resolve_ref(layout.source_image_ref)
        )
    return metadata


def _normalize_ocr_metrics_for_export(metrics: dict) -> dict:
    if not isinstance(metrics, dict):
        return {}

    data = dict(metrics)
    normalized: list[dict] = []
    ocr_data = data.get("ocr_data")

    if isinstance(ocr_data, list):
        for item in ocr_data:
            if not isinstance(item, dict):
                continue
            text_raw = item.get("text", "")
            try:
                text = str(text_raw).strip()
            except Exception:
                text = ""

            box = item.get("box")
            if isinstance(box, (list, tuple)) and len(box) == 4:
                try:
                    box = [int(box[0]), int(box[1]), int(box[2]), int(box[3])]
                except Exception:
                    box = None
            else:
                box = None

            conf_raw = item.get("conf", item.get("confidence"))
            conf = None
            if conf_raw is not None and conf_raw != "":
                try:
                    conf = float(conf_raw)
                except Exception:
                    conf = None

            if text or box is not None or conf is not None:
                entry = {}
                entry["text"] = text
                if box is not None:
                    entry["box"] = box
                if conf is not None:
                    entry["conf"] = conf
                normalized.append(entry)

    if not normalized:
        text_raw = data.get("ocr_text", data.get("text", ""))
        try:
            text = str(text_raw).strip() if text_raw is not None else ""
        except Exception:
            text = ""
        box = data.get("ocr_box")
        if isinstance(box, (list, tuple)) and len(box) == 4:
            try:
                box = [int(box[0]), int(box[1]), int(box[2]), int(box[3])]
            except Exception:
                box = None
        else:
            box = None
        conf_raw = data.get("ocr_confidence", data.get("avg_conf"))
        conf = None
        if conf_raw is not None and conf_raw != "":
            try:
                conf = float(conf_raw)
            except Exception:
                conf = None
        if text or box is not None or conf is not None:
            entry = {}
            if text:
                entry["text"] = text
            if box is not None:
                entry["box"] = box
            if conf is not None:
                entry["conf"] = conf
            normalized.append(entry)

    if normalized:
        data["ocr_data"] = normalized

    texts = [item.get("text", "") for item in normalized if item.get("text")]
    try:
        data["words_count"] = int(data.get("words_count", len(texts)))
    except Exception:
        data["words_count"] = len(texts)

    try:
        avg_conf = data.get("avg_conf")
        if avg_conf is None or avg_conf == "":
            raise ValueError("missing avg_conf")
        data["avg_conf"] = float(avg_conf)
    except Exception:
        confs = [
            item.get("conf")
            for item in normalized
            if isinstance(item.get("conf"), (int, float))
        ]
        data["avg_conf"] = float(sum(confs) / len(confs)) if confs else 0.0

    if not data.get("ocr_text"):
        try:
            lines = data.get("ocr_lines")
            if isinstance(lines, list):
                lines_clean = [str(v).strip() for v in lines if str(v).strip()]
                if lines_clean:
                    data["ocr_text"] = "\n".join(lines_clean).strip()
        except Exception:
            pass
        if not data.get("ocr_text") and texts:
            data["ocr_text"] = " ".join(texts).strip()

    if not data.get("text_preview") and texts:
        data["text_preview"] = (
            (" ".join(texts[:5]) + "...") if len(texts) > 5 else " ".join(texts)
        )

    if data.get("ocr_lines") is None and data.get("ocr_text"):
        try:
            lines = [
                line.strip()
                for line in str(data.get("ocr_text")).splitlines()
                if line.strip()
            ]
            if lines:
                data["ocr_lines"] = lines
        except Exception:
            pass

    return data


def archive_cv_results(panel, session_id: str) -> Optional[str]:
    """
    Архивирует результаты CV эксперимента в vision/results.

    Это хранилище используется для:
    - Истории экспериментов с параметрами
    - Отладки алгоритмов
    - Сравнения результатов разных запусков

    Args:
        panel: CV Panel с результатами алгоритма
        session_id: Идентификатор сессии для группировки результатов

    Returns:
        Путь к сохраненному JSON файлу или None при ошибке
    """
    if (
        getattr(panel, "last_mask", None) is None
        or getattr(panel, "last_roi_rect", None) is None
    ):
        logger.warning("Cannot archive CV results: missing mask or ROI")
        return None

    rect = panel.last_roi_rect
    roi_info = {
        "x": int(rect.x()),
        "y": int(rect.y()),
        "w": int(rect.width()),
        "h": int(rect.height()),
        "source_image_id": "canvas",
    }

    current_mode = get_current_algo_mode_key(panel)
    algo_params = _get_algo_params(panel, current_mode)

    algo = {"type": current_mode.lower(), "mode_key": current_mode, **algo_params}

    metrics = dict(getattr(panel, "last_metrics", {}) or {})
    if (
        current_mode == "Text / OCR"
        or metrics.get("ocr_data")
        or metrics.get("ocr_text")
    ):
        metrics = _normalize_ocr_metrics_for_export(metrics)

    # Для OCR режима не сохраняем маску и контуры (только структурированные данные)
    save_mask = getattr(panel, "last_mask", None)
    save_contours = getattr(panel, "last_contours", None)

    if current_mode == "Text / OCR":
        save_mask = None
        save_contours = None

    runtime_name = str(algo_params.get("runtime") or metrics.get("runtime") or "").strip()
    config_snapshot = build_config_snapshot(
        mode=current_mode,
        applied_config=algo_params,
        runtime_name=runtime_name,
    ).to_dict()
    output_state = _resolve_output_selection_state(
        panel,
        current_mode,
        series_kind="cv_result",
    )
    primary_output_kind = str(output_state.get("primary_output_kind") or "")

    try:
        saved = save_result(
            session_id,
            roi_info,
            algo,
            save_mask,
            save_contours,
            metrics,
            source_image=getattr(panel, "last_roi", None),
            config_snapshot=config_snapshot,
            primary_output_kind=primary_output_kind,
        )
        logger.debug(f"CV results archived: {saved.meta_path}")
        return str(saved.meta_path)
    except Exception as e:
        logger.error(f"Failed to archive CV results: {e}")
        return None


def update_element_with_cv_data(element, mode: str, metrics: dict) -> bool:
    """
    Обновляет ScreenElement результатами CV алгоритма.

    Это продакшн хранилище данных проекта. Данные сохраняются в:
    - autosave_session.json (основной файл проекта)
    - Используются для генерации кода автоматизации
    - Доступны через InfoPanel

    Args:
        element: ScreenElement для обновления
        mode: Режим CV ("Text / OCR", "Edges", etc.)
        metrics: Результаты алгоритма

    Returns:
        True если обновление успешно, False при ошибке
    """
    try:
        if mode == "Pipeline":
            if not isinstance(metrics, dict):
                return False
            if metrics.get("ocr_data") or metrics.get("ocr_text") or metrics.get("ocr_lines"):
                m = _normalize_ocr_metrics_for_export(dict(metrics))
                ocr_text = m.get("ocr_text")
                if isinstance(ocr_text, str) and ocr_text.strip():
                    element.ocr_text = ocr_text
                else:
                    ocr_data = m.get("ocr_data", [])
                    if ocr_data:
                        full_text = " ".join([item.get("text", "") for item in ocr_data]).strip()
                        element.ocr_text = full_text
                    else:
                        element.ocr_text = m.get("text_preview", "")

                element.ocr_confidence = m.get("avg_conf", 0.0)
                element.properties["ocr_data"] = m.get("ocr_data")
                if "ocr_lines" in m:
                    element.properties["ocr_lines"] = m.get("ocr_lines")

                logger.debug(
                    f"Updated ScreenElement {element.id} with OCR (pipeline): '{(element.ocr_text or '')[:50]}...'"
                )
                return True
            if metrics.get("elements"):
                elements_data = metrics.get("elements", [])
                if elements_data:
                    first_elem = elements_data[0] if elements_data else {}
                    element.properties["ui_label"] = first_elem.get("label", "")
                    element.properties["ui_class"] = first_elem.get("class", "")
                    element.properties["ui_confidence"] = first_elem.get("confidence", 0.0)
                    element.properties["omniparser_data"] = {
                        "elements": elements_data,
                        "count": metrics.get("count", len(elements_data)),
                        "labels": metrics.get("labels", []),
                        "confidences": metrics.get("confidences", []),
                        "bboxes": metrics.get("bboxes", []),
                    }
                    logger.debug(
                        f"Updated ScreenElement {element.id} with OmniParser (pipeline): "
                        f"'{str(element.properties.get('ui_label', ''))[:50]}' "
                        f"({metrics.get('count', 0)} elements)"
                    )
                    return True
            return False

        if mode == "Text / OCR":
            metrics = _normalize_ocr_metrics_for_export(metrics)
        if mode == "Text / OCR" and "ocr_data" in metrics:
            ocr_text = metrics.get("ocr_text")
            if isinstance(ocr_text, str) and ocr_text.strip():
                element.ocr_text = ocr_text
            else:
                ocr_data = metrics.get("ocr_data", [])
                if ocr_data:
                    full_text = " ".join(
                        [item.get("text", "") for item in ocr_data]
                    ).strip()
                    element.ocr_text = full_text
                else:
                    element.ocr_text = metrics.get("text_preview", "")

            element.ocr_confidence = metrics.get("avg_conf", 0.0)

            # Детальные данные в properties для дальнейшего использования
            element.properties["ocr_data"] = metrics.get("ocr_data")
            if "ocr_lines" in metrics:
                element.properties["ocr_lines"] = metrics.get("ocr_lines")

            logger.debug(
                f"Updated ScreenElement {element.id} with OCR: '{element.ocr_text[:50]}...'"
            )
            return True

        # Можно добавить обработку других режимов здесь в будущем
        # elif mode == "Seg-GrabCut":
        #     element.properties["segmentation_mask"] = ...

        elif mode == "OmniParser":
            elements_data = metrics.get("elements", [])
            if elements_data:
                # Главный label (первый или выбранный элемент)
                first_elem = elements_data[0] if elements_data else {}
                element.properties["ui_label"] = first_elem.get("label", "")
                element.properties["ui_class"] = first_elem.get("class", "")
                element.properties["ui_confidence"] = first_elem.get("confidence", 0.0)
                
                # Полные данные OmniParser
                element.properties["omniparser_data"] = {
                    "elements": elements_data,
                    "count": metrics.get("count", len(elements_data)),
                    "labels": metrics.get("labels", []),
                    "confidences": metrics.get("confidences", []),
                    "bboxes": metrics.get("bboxes", []),
                }
                
                logger.debug(
                    f"Updated ScreenElement {element.id} with OmniParser: "
                    f"'{element.properties.get('ui_label', '')[:50]}' "
                    f"({metrics.get('count', 0)} elements)"
                )
                return True

        return False

    except Exception as e:
        logger.error(f"Error updating element with CV data: {e}")
        return False


def save_panel_results(panel):
    """
    Сохраняет результаты CV Panel.

    Выполняет две операции:
    1. Архивирует результаты в vision/results/ (история экспериментов)
    2. Обновляет ScreenElement (продакшн данные проекта)
    """
    # Получаем session_id
    sid = "cv_session"
    try:
        sid = panel.session_id_edit.text().strip() or sid
    except Exception:
        pass

    sm = getattr(panel.mw, "settings_manager", None)
    save_data_enabled = sm.get_setting("cv_save_results_data", True) if sm else True
    if not save_data_enabled:
        return

    archive_cv_results(panel, sid)

    # Обновляем список recent sessions
    try:
        recent_path = get_recent_sessions_path()
        recent_path.parent.mkdir(parents=True, exist_ok=True)
        recent = []
        if recent_path.exists():
            recent = json.loads(recent_path.read_text(encoding="utf-8"))
        if sid not in recent:
            recent.insert(0, sid)
            recent = recent[:10]
        recent_path.write_text(
            json.dumps(recent, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if hasattr(panel, "_load_recent_sessions"):
            panel._load_recent_sessions()
    except Exception:
        pass

    # 2. Обновляем ScreenElement (если элемент выбран)
    try:
        sel_id = getattr(panel.mw.selection_manager, "selected_element_id", None)
        if sel_id:
            element = panel.mw.selection_manager.get_element_by_id(sel_id)
            if element:
                current_mode = get_current_algo_mode_key(panel)
                metrics = dict(getattr(panel, "last_metrics", {}) or {})

                if update_element_with_cv_data(element, current_mode, metrics):
                    # Сохраняем изменения проекта
                    if hasattr(panel.mw, "action_handler") and hasattr(
                        panel.mw.action_handler, "save_elements"
                    ):
                        panel.mw.action_handler.save_elements()
    except Exception as e:
        logger.error(f"Error updating element in save_panel_results: {e}")


def save_mask_to_results(panel, overwrite: bool = False):
    try:
        import numpy as np
    except Exception:
        return
    m = getattr(panel, "last_mask", None)
    if m is None:
        return
    sel_id_obj = getattr(panel.mw.selection_manager, "selected_element_id", None)
    prev_path = None
    if overwrite and sel_id_obj:
        cache = getattr(panel, "_auto_mask_paths", None)
        if cache is None:
            cache = {}
            setattr(panel, "_auto_mask_paths", cache)
        prev_path = cache.get(sel_id_obj)
    structured_metadata = _persist_cv_bundle_for_panel(
        panel,
        series_kind="cv_mask",
        primary_output_kind="mask",
    )
    if structured_metadata is None:
        return
    fpath = str(structured_metadata.get("primary_output_path") or "")
    logger.info(f"CV: Маска сохранена в bundle: {fpath}")
    try:
        element = (
            panel.mw.selection_manager.get_element_by_id(sel_id_obj)
            if sel_id_obj
            else None
        )
    except Exception:
        element = None
    if element:
        annotation_text = str(
            structured_metadata.get("annotation_summary")
            or structured_metadata.get("annotation_full")
            or "cv_mask"
        )
        if overwrite and sel_id_obj:
            if prev_path is None:
                try:
                    for e in reversed(element.image_series):
                        ap = getattr(e, "annotation", "")
                        if isinstance(ap, str) and ap.startswith("cv_mask"):
                            prev_path = getattr(e, "image_path", None)
                            break
                except Exception:
                    prev_path = None
            if prev_path:
                try:
                    element.image_series = [
                        e
                        for e in element.image_series
                        if getattr(e, "image_path", "") != prev_path
                    ]
                except Exception:
                    pass
            cache = getattr(panel, "_auto_mask_paths", None)
            if cache is None:
                cache = {}
                setattr(panel, "_auto_mask_paths", cache)
            cache[sel_id_obj] = fpath
        append_image_to_element_series(
            panel.mw,
            element,
            fpath,
            annotation_text,
            "cv_mask",
            cv_metadata=structured_metadata,
            select_element_id=sel_id_obj,
        )
    return
    if m.dtype != np.uint8:
        if m.dtype == bool:
            m = (m.astype(np.uint8)) * 255
        else:
            m = m.astype(np.uint8)
    h, w = m.shape[:2]
    qimg = QImage(m.data, w, h, m.strides[0], QImage.Format.Format_Grayscale8).copy()
    try:
        sm = getattr(panel.mw, "settings_manager", None)
        png_comp = int(sm.get_setting("files.png_compression", 0)) if sm else 0
    except Exception:
        png_comp = 0
    session_dir = getattr(
        getattr(panel.mw, "screenshot_manager", None), "session_data_path", None
    )
    if not session_dir:
        return
    sel_id_obj = getattr(panel.mw.selection_manager, "selected_element_id", None)
    sel_id = sel_id_obj or "unknown"
    prev_path = None
    if overwrite and sel_id_obj:
        cache = getattr(panel, "_auto_mask_paths", None)
        if cache is None:
            cache = {}
            setattr(panel, "_auto_mask_paths", cache)
        prev_path = cache.get(sel_id_obj)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    fname = f"cv_mask_{sel_id}_{ts}.png"
    fpath = os.path.join(session_dir, fname)
    if qimg.save(fpath, "PNG", png_comp):
        logger.info(f"CV: Маска сохранена: {fpath}")
        try:
            element = (
                panel.mw.selection_manager.get_element_by_id(sel_id_obj)
                if sel_id_obj
                else None
            )
        except Exception:
            element = None
        if element:
            annotation_text, cv_metadata = _build_series_annotation_payload(
                panel, "cv_mask"
            )
            if overwrite and sel_id_obj:
                if prev_path is None:
                    try:
                        for e in reversed(element.image_series):
                            ap = getattr(e, "annotation", "")
                            if isinstance(ap, str) and ap.startswith("cv_mask"):
                                prev_path = getattr(e, "image_path", None)
                                break
                    except Exception:
                        prev_path = None
                if prev_path:
                    try:
                        element.image_series = [
                            e
                            for e in element.image_series
                            if getattr(e, "image_path", "") != prev_path
                        ]
                    except Exception:
                        pass
                    try:
                        if os.path.exists(prev_path):
                            os.remove(prev_path)
                    except Exception:
                        pass
                cache = getattr(panel, "_auto_mask_paths", None)
                if cache is None:
                    cache = {}
                    setattr(panel, "_auto_mask_paths", cache)
                cache[sel_id_obj] = fpath
            append_image_to_element_series(
                panel.mw,
                element,
                fpath,
                annotation_text,
                "cv_mask",
                cv_metadata=cv_metadata,
                select_element_id=sel_id_obj,
            )


def save_preview_to_results(panel, preview_qimg: QImage, overwrite: bool = False):
    if preview_qimg is None:
        return
    sel_id_obj = getattr(panel.mw.selection_manager, "selected_element_id", None)
    prev_path = None
    if overwrite and sel_id_obj:
        cache = getattr(panel, "_auto_result_paths", None)
        if cache is None:
            cache = {}
            setattr(panel, "_auto_result_paths", cache)
        prev_path = cache.get(sel_id_obj)
    try:
        current_mode = get_current_algo_mode_key(panel)
    except Exception:
        current_mode = ""
    output_state = _resolve_output_selection_state(
        panel,
        current_mode,
        series_kind="cv_result",
    )
    primary_output_kind = str(output_state.get("primary_output_kind") or "")
    structured_metadata = _persist_cv_bundle_for_panel(
        panel,
        series_kind="cv_result",
        primary_output_kind=primary_output_kind,
        primary_preview_qimg=preview_qimg,
    )
    if structured_metadata is None:
        return
    fpath = str(structured_metadata.get("primary_output_path") or "")
    logger.debug(f"CV: Результат сохранён в bundle: {fpath}")
    try:
        element = (
            panel.mw.selection_manager.get_element_by_id(sel_id_obj)
            if sel_id_obj
            else None
        )
    except Exception:
        element = None
    if element:
        annotation_text = str(
            structured_metadata.get("annotation_summary")
            or structured_metadata.get("annotation_full")
            or "cv_result"
        )
        if overwrite and sel_id_obj:
            if prev_path is None:
                try:
                    for e in reversed(element.image_series):
                        ap = getattr(e, "annotation", "")
                        if isinstance(ap, str) and ap.startswith("cv_result"):
                            prev_path = getattr(e, "image_path", None)
                            break
                except Exception:
                    prev_path = None
            if prev_path:
                try:
                    element.image_series = [
                        e
                        for e in element.image_series
                        if getattr(e, "image_path", "") != prev_path
                    ]
                except Exception:
                    pass
            cache = getattr(panel, "_auto_result_paths", None)
            if cache is None:
                cache = {}
                setattr(panel, "_auto_result_paths", cache)
            cache[sel_id_obj] = fpath
        append_image_to_element_series(
            panel.mw,
            element,
            fpath,
            annotation_text,
            "cv_result",
            cv_metadata=structured_metadata,
            select_element_id=sel_id_obj,
        )
    return
    try:
        sm = getattr(panel.mw, "settings_manager", None)
        png_comp = int(sm.get_setting("files.png_compression", 0)) if sm else 0
    except Exception:
        png_comp = 0
    session_dir = getattr(
        getattr(panel.mw, "screenshot_manager", None), "session_data_path", None
    )
    if not session_dir:
        return
    sel_id_obj = getattr(panel.mw.selection_manager, "selected_element_id", None)
    sel_id = sel_id_obj or "unknown"
    prev_path = None
    if overwrite and sel_id_obj:
        cache = getattr(panel, "_auto_result_paths", None)
        if cache is None:
            cache = {}
            setattr(panel, "_auto_result_paths", cache)
        prev_path = cache.get(sel_id_obj)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    fname = f"cv_result_{sel_id}_{ts}.png"
    fpath = os.path.join(session_dir, fname)
    if preview_qimg.save(fpath, "PNG", png_comp):
        logger.debug(f"CV: Результат сохранён: {fpath}")
        try:
            element = (
                panel.mw.selection_manager.get_element_by_id(sel_id_obj)
                if sel_id_obj
                else None
            )
        except Exception:
            element = None
        if element:
            annotation_text, cv_metadata = _build_series_annotation_payload(
                panel, "cv_result"
            )
            if overwrite and sel_id_obj:
                if prev_path is None:
                    try:
                        for e in reversed(element.image_series):
                            ap = getattr(e, "annotation", "")
                            if isinstance(ap, str) and ap.startswith("cv_result"):
                                prev_path = getattr(e, "image_path", None)
                                break
                    except Exception:
                        prev_path = None
                if prev_path:
                    try:
                        element.image_series = [
                            e
                            for e in element.image_series
                            if getattr(e, "image_path", "") != prev_path
                        ]
                    except Exception:
                        pass
                    try:
                        if os.path.exists(prev_path):
                            os.remove(prev_path)
                    except Exception:
                        pass
                cache = getattr(panel, "_auto_result_paths", None)
                if cache is None:
                    cache = {}
                    setattr(panel, "_auto_result_paths", cache)
                cache[sel_id_obj] = fpath
            append_image_to_element_series(
                panel.mw,
                element,
                fpath,
                annotation_text,
                "cv_result",
                cv_metadata=cv_metadata,
                select_element_id=sel_id_obj,
            )
