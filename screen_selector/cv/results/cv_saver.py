import json
import hashlib
import logging
from datetime import datetime
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional

from PySide6.QtGui import QImage

from screen_selector.cv.result_store.paths import get_recent_sessions_path
from screen_selector.selector.persistence.write_report import WriteReport
from screen_selector.cv.result_store.package_writer import (
    CvResultPackageWriter,
    build_returned_data_projection,
    image_size_px,
    write_png_output,
)
from screen_selector.cv.result_store.store import save_result
from screen_selector.selector.application.annotation_requirement_policy import (
    ACTION_CV_RESULT_SAVED,
    ACTION_IMAGE_SERIES_ENTRY_CREATED,
    TARGET_KIND_IMAGE_SERIES_ENTRY,
    request_voice_annotation_on_canvas,
)
from screen_selector.selector.application.image_series_annotation_targets import (
    ensure_image_series_annotation_target_id,
    refresh_image_series_annotation_state,
)
from screen_selector.selector.domain.models import ImageAnnotationEntry
from screen_selector.cv.result_store.contracts import (
    ArtifactEnvelope,
    ExtraOutputRecord,
    cv_output_coordinate_contract,
)
from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.cv.methods.core.spatial import ensure_spatial_state, remap_mask
from screen_selector.cv.results.persistence_inputs import (
    CVBundlePersistenceInput, CVPersistenceRaster, PreparedBackgroundCVBundle,
)
from screen_selector.cv.results.run_snapshot_builder import build_config_snapshot
from screen_selector.cv.panel.constants import get_current_algo_mode_key
from screen_selector.cv.settings_access import cv_save_settings_for_panel
from screen_selector.cv.segmentation.models import (
    register_region_from_image_file,
)
from screen_selector.selector.persistence.artifact_refs import (
    build_run_artifact_layout,
    join_artifact_ref,
    sanitize_artifact_part,
)
from project_core.storage import ArtifactStore
from screen_selector.cv.image_artifacts.writer import ImageArtifactWriter
from screen_selector.selector.persistence.project_cv_store import (
    CvMetadataView,
    qimage_to_png_bytes,
)
from screen_selector.cv.methods.core.output_modes import (
    OUTPUT_SELECTION_METADATA_KEY,
    normalize_output_modes,
    output_mode_to_kind,
)
from screen_selector.cv.processing.image_processor import (
    apply_output_mode_rgba_with_window,
)
from screen_selector.cv.programmable.contracts import KINDS as RESULT_KINDS
from screph_process.messages import QT_TRANSLATE_NOOP

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from screen_selector.cv.async_ops.processing import CVApplyRequest, CVApplyWorkerResult
    from screen_selector.cv.auto_tune.background_contracts import BackgroundCVInput

INLINE_CV_CONFIG_LIMIT = 100
CV_METADATA_SCHEMA_VERSION = 1
CV_METADATA_SCHEMA_VERSION_SEMVER = "0.1.0"
PRODUCER = "Screph"
# Qt PNG quality controls lossless compression effort; avoid maximum compression
# on every CV source/preview save while preserving exact decoded RGBA.
CV_PNG_COMPRESSION_QUALITY = 50
_STANDARD_OUTPUT_KIND_ORDER = ("cutout", "grayscale", "mask")


def _with_result_json_contract(
    payload: Dict[str, Any] | None,
    *,
    json_role: str,
    schema_version: int = CV_METADATA_SCHEMA_VERSION,
) -> Dict[str, Any]:
    result = dict(payload or {})
    result.setdefault("json_role", json_role)
    result.setdefault("schema_version", int(schema_version))
    result.setdefault("schema_version_semver", CV_METADATA_SCHEMA_VERSION_SEMVER)
    result.setdefault("producer", PRODUCER)
    return result


def _output_asset_by_kind(
    assets: list[ArtifactEnvelope],
    kind: str,
) -> ArtifactEnvelope | None:
    target = str(kind or "").strip().lower()
    if not target:
        return None
    for asset in assets:
        asset_kind = str(getattr(asset, "kind", "") or getattr(asset, "role", ""))
        if asset_kind.strip().lower() == target:
            return asset
    return None


def _first_output_asset(
    assets: list[ArtifactEnvelope],
    preferred_order: tuple[str, ...] = _STANDARD_OUTPUT_KIND_ORDER,
) -> tuple[str, ArtifactEnvelope | None]:
    for kind in preferred_order:
        asset = _output_asset_by_kind(assets, kind)
        if asset is not None:
            return kind, asset
    for asset in assets:
        kind = str(getattr(asset, "kind", "") or getattr(asset, "role", ""))
        kind = kind.strip().lower()
        if kind:
            return kind, asset
    return "", None


def append_image_to_element_series(
    main_window,
    element,
    image_path: str,
    annotation: str,
    kind: str,
    cv_metadata: Optional[Dict[str, Any]] = None,
    select_element_id=None,
    set_primary_region_if_empty: bool = True,
    request_voice_annotation: bool = False,
    voice_annotation_action: str = ACTION_IMAGE_SERIES_ENTRY_CREATED,
    record_project_history: bool = True,
    replace_image_path: str | None = None,
):
    # Image-series entries are part of the canonical canvas project state.
    # Capture the boundary here because this helper is also used by CV result
    # savers and frame-bound captures, not only by the inspector.  Keeping the
    # bridge at the shared mutation point prevents one caller from bypassing
    # project Undo/Redo.
    project_gateway = None
    project_history_boundary = None
    canvas = getattr(main_window, "canvas_controller", None)
    if canvas is not None and record_project_history:
        project_gateway = getattr(
            canvas, "_project_mutation_gateway", lambda: None
        )()
        if project_gateway is not None:
            project_history_boundary = project_gateway.begin_checkpoint()

    metadata_view = CvMetadataView.from_mapping(cv_metadata)
    entry_image_path = str(image_path or metadata_view.primary_output_path or "")
    view = None
    try:
        view = register_region_from_image_file(entry_image_path, kind=kind)
    except Exception as exc:
        logger.debug("CV saver: could not register image region: %s", exc)
        view = None
    rid = ""
    try:
        rid = view.region_id if view is not None else ""
    except Exception as exc:
        logger.debug("CV saver: could not read registered region id: %s", exc)
        rid = ""
    entry = None
    try:
        entry = ImageAnnotationEntry(image_path=entry_image_path, annotation=annotation)
        try:
            setattr(entry, "region_id", rid)
        except Exception as exc:
            logger.debug("CV saver: could not assign entry region_id: %s", exc)
        try:
            if isinstance(cv_metadata, dict) and cv_metadata:
                setattr(entry, "cv_metadata", dict(cv_metadata))
                setattr(entry, "cv_metadata_path", "")
                setattr(entry, "cv_run_id", metadata_view.run_id)
                setattr(
                    entry,
                    "artifact_ref",
                    metadata_view.primary_output_artifact_ref,
                )
                setattr(
                    entry,
                    "output_kind",
                    metadata_view.primary_output_kind,
                )
        except Exception as exc:
            logger.debug("CV saver: could not assign entry cv metadata: %s", exc)
        try:
            if replace_image_path:
                element.image_series = [
                    existing
                    for existing in list(getattr(element, "image_series", []) or [])
                    if getattr(existing, "image_path", "") != replace_image_path
                ]
            element.image_series.append(entry)
        except Exception as exc:
            logger.debug("CV saver: could not append image series entry: %s", exc)
        try:
            ensure_image_series_annotation_target_id(
                str(getattr(element, "id", "") or ""),
                entry,
            )
            refresh_image_series_annotation_state(entry, origin="auto")
        except Exception as exc:
            logger.debug("CV saver: could not refresh annotation target state: %s", exc)
    except Exception as exc:
        logger.debug("CV saver: could not create image series entry: %s", exc)
        entry = None
    if set_primary_region_if_empty:
        try:
            props = getattr(element, "properties", None)
            if isinstance(props, dict) and rid and not props.get("primary_region_id"):
                props["primary_region_id"] = rid
        except Exception as exc:
            logger.debug("CV saver: could not set primary region id: %s", exc)
    history_recorded = False
    if (
        record_project_history
        and project_gateway is not None
        and project_history_boundary is not None
        and entry is not None
    ):
        try:
            history_recorded = bool(
                project_gateway.record_checkpoint_applied(
                    project_history_boundary,
                    label=QT_TRANSLATE_NOOP("HistoryEntry", "Добавить изображение в серию"),
                )
            )
        except Exception:
            logger.exception(
                "CV saver: failed to record image-series append in project history"
            )
            raise
    if entry is not None and request_voice_annotation:
        try:
            entry.annotation_request_action = str(voice_annotation_action or "")
            entry.annotation_request_target_kind = TARGET_KIND_IMAGE_SERIES_ENTRY
        except Exception as exc:
            logger.debug(
                "CV saver: could not store annotation request metadata: %s",
                exc,
            )
        try:
            if canvas is not None:
                request_voice_annotation_on_canvas(
                    canvas,
                    target_id=str(getattr(entry, "annotation_target_id", "") or ""),
                    target_kind=TARGET_KIND_IMAGE_SERIES_ENTRY,
                    action=voice_annotation_action,
                    has_existing_annotation=bool(str(annotation or "").strip()),
                    metadata={
                        "element_id": str(getattr(element, "id", "") or ""),
                        "kind": str(kind or ""),
                        "cv_run_id": str(getattr(entry, "cv_run_id", "") or ""),
                    },
                    logger=logger,
                )
        except Exception:
            logger.debug(
                "CV: Failed to request a voice annotation for the image_series entry",
                exc_info=True,
            )
    try:
        if hasattr(main_window, "info_panel_controller"):
            refreshed_element_id = str(
                select_element_id or getattr(element, "id", "") or ""
            )
            main_window.info_panel_controller.refresh_element_tree(
                refreshed_element_id or None
            )
    except Exception as exc:
        logger.debug("CV saver: could not refresh info panel tree: %s", exc)
    try:
        owns_outer_project_history = (
            not record_project_history
            and getattr(main_window, "project_undo_service", None) is not None
        )
        if (
            hasattr(main_window, "mark_dirty")
            and not history_recorded
            and not owns_outer_project_history
        ):
            main_window.mark_dirty()
    except Exception as exc:
        logger.debug("CV saver: could not mark main window dirty: %s", exc)
    return entry


def _get_algo_params(panel, mode: str) -> dict:
    """Extracts the algorithm parameters from the panel for the given mode."""
    try:
        editor = getattr(panel, "method_params_editor", None)
        if editor and mode != "Pipeline":
            editor.set_mode(mode)
            return editor.get_params()
    except Exception:
        pass
    return {}


def _with_execution_recipe(panel, applied_config: Dict[str, Any]) -> Dict[str, Any]:
    """Attach the accepted self-contained recipe to the persisted config."""
    payload = dict(applied_config or {})
    recipe_payload = dict(
        getattr(panel, "_last_execution_recipe_graph", {}) or {}
    )
    if not recipe_payload:
        return payload
    from screen_selector.cv.result_store.execution_recipe import (
        CVExecutionRecipeGraph,
    )

    recipe = CVExecutionRecipeGraph.from_dict(recipe_payload)
    expected_hash = str(
        getattr(panel, "_last_execution_recipe_hash", "") or ""
    )
    if not expected_hash or recipe.recipe_hash != expected_hash:
        raise RuntimeError(
            "CV result execution recipe does not match its accepted runtime result."
        )
    payload["execution_recipe_graph"] = recipe.to_dict()
    return payload


def _accepted_execution_recipe(panel):
    """Return only the recipe paired with the accepted runtime result."""
    recipe_payload = dict(
        getattr(panel, "_last_execution_recipe_graph", {}) or {}
    )
    if not recipe_payload:
        return None
    from screen_selector.cv.result_store.execution_recipe import (
        CVExecutionRecipeGraph,
    )

    recipe = CVExecutionRecipeGraph.from_dict(recipe_payload)
    expected_hash = str(
        getattr(panel, "_last_execution_recipe_hash", "") or ""
    )
    if not expected_hash or recipe.recipe_hash != expected_hash:
        raise RuntimeError(
            "CV result execution recipe does not match its accepted runtime result."
        )
    return recipe


def _recipe_root_node(recipe):
    from screen_selector.cv.result_store.recipe_persistence import (
        terminal_recipe_node_id,
    )

    root_id = terminal_recipe_node_id(recipe)
    return next(node for node in recipe.nodes if node.node_id == root_id)


def _accepted_dispatch_payload(
    panel,
    recipe,
    *,
    panel_attr: str,
    hash_key: str,
    label: str,
) -> Dict[str, Any]:
    expected_hash = str(
        dict(
            recipe.execution_settings.get("dispatch_payload_hashes") or {}
        ).get(hash_key)
        or ""
    ).strip()
    if not expected_hash:
        return {}
    raw_payload = str(getattr(panel, panel_attr, "") or "")
    if not raw_payload:
        raise RuntimeError(
            f"Accepted CV result is missing its immutable {label} snapshot."
        )
    actual_hash = hashlib.sha256(raw_payload.encode("utf-8")).hexdigest()
    if actual_hash != expected_hash:
        raise RuntimeError(
            f"Accepted CV result {label} snapshot does not match its execution recipe."
        )
    try:
        payload = json.loads(raw_payload)
    except (TypeError, ValueError) as exc:
        raise RuntimeError(
            f"Accepted CV result {label} snapshot is invalid JSON."
        ) from exc
    if not isinstance(payload, dict):
        raise RuntimeError(
            f"Accepted CV result {label} snapshot must be an object."
        )
    return payload


def _applied_config_for_accepted_result(
    panel,
    *,
    fallback_mode: str,
    metrics: Dict[str, Any],
) -> tuple[str, Dict[str, Any]]:
    """Freeze persisted params from recipe A, never from the current draft B."""
    recipe = _accepted_execution_recipe(panel)
    if recipe is None:
        if not bool(getattr(panel, "_allow_legacy_cv_recipe_adapter", False)):
            raise RuntimeError(
                "A new CV result cannot be saved without its accepted execution recipe."
            )
        if fallback_mode == "Pipeline":
            applied = _build_pipeline_applied_config(panel, metrics)
        else:
            applied = _get_algo_params(panel, fallback_mode)
        applied["_legacy_recipe_adapter"] = True
        return fallback_mode, applied

    graph_spec = _accepted_dispatch_payload(
        panel,
        recipe,
        panel_attr="_last_applied_method_flow_json",
        hash_key="method_flow_json_sha256",
        label="method-flow",
    )
    linear_spec = _accepted_dispatch_payload(
        panel,
        recipe,
        panel_attr="_last_applied_pipeline_json",
        hash_key="pipeline_json_sha256",
        label="linear-pipeline",
    )
    return _applied_config_from_recipe(
        recipe, fallback_mode=fallback_mode, metrics=metrics,
        graph_spec=graph_spec, linear_spec=linear_spec,
    )


def _applied_config_from_recipe(recipe, *, fallback_mode, metrics, graph_spec, linear_spec):
    root = _recipe_root_node(recipe)
    dispatch_mode = str(dict(recipe.execution_settings.get("dispatch_contract") or {}).get("mode") or "").strip()
    if graph_spec and linear_spec:
        raise RuntimeError(
            "Accepted CV result is bound to both graph and linear dispatch payloads."
        )

    if graph_spec:
        mode = "Pipeline"
        applied = {
            "advanced_method_flow": graph_spec,
            "advanced_runtime_selected": True,
            "runtime": str(
                metrics.get("runtime") or "advanced_method_flow"
            ).strip(),
        }
    elif linear_spec:
        mode = "Pipeline"
        applied = {
            "linear_pipeline": linear_spec,
            "advanced_runtime_selected": False,
            "runtime": str(
                metrics.get("runtime") or "linear_pipeline"
            ).strip(),
        }
    else:
        mode = str(
            dispatch_mode or recipe.cv_mode or fallback_mode or ""
        ).strip()
        if mode == "Pipeline" or len(root.steps) > 1:
            applied = {
                "linear_pipeline": {
                    "version": 2,
                    "steps": [
                        {
                            "id": step.step_id,
                            "type": step.method_key,
                            "params": dict(step.params),
                        }
                        for step in root.steps
                    ],
                }
            }
            runtime = str(
                recipe.execution_settings.get("runtime")
                or metrics.get("runtime")
                or "linear_pipeline"
            ).strip()
            if runtime:
                applied["runtime"] = runtime
        elif root.steps:
            applied = dict(root.steps[-1].params)
        else:
            applied = {}
    applied["execution_recipe_graph"] = recipe.to_dict()
    return mode, applied


def _augment_config_snapshot_context(
    panel,
    snapshot: Dict[str, Any],
) -> Dict[str, Any]:
    payload = dict(snapshot or {})
    metadata = dict(payload.get("metadata") or {})
    metadata["selection_context"] = _selection_context_payload(panel)
    provenance = dict(getattr(panel, "_last_roi_input_token", {}) or {})
    if provenance:
        metadata["roi_input_provenance"] = provenance
        metadata["execution_recipe_hash"] = str(
            getattr(panel, "_last_execution_recipe_hash", "") or ""
        )
    payload["metadata"] = metadata
    return payload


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


def _get_pipeline_runtime_output_modes(panel) -> tuple[str, ...]:
    frame = getattr(panel, "_pipeline_frame", None)
    metadata = getattr(frame, "data", None)
    if not isinstance(metadata, dict):
        return ()

    selection = metadata.get(OUTPUT_SELECTION_METADATA_KEY)
    if selection is None:
        return ()
    if not isinstance(selection, dict):
        logger.error(
            "CV saver: invalid pipeline output selection metadata type=%s",
            type(selection).__name__,
        )
        return ()

    selected = normalize_output_modes(
        selection.get("selected_output_modes"),
        default=(),
    )
    if not selected:
        logger.error(
            "CV saver: pipeline output selection metadata has no valid modes: %r",
            selection,
        )
    return selected


def _get_current_output_modes(panel, mode_key: str) -> tuple[str, ...]:
    recipe = _accepted_execution_recipe(panel)
    if recipe is not None:
        root = _recipe_root_node(recipe)
        for step in reversed(root.steps):
            if "output_mode" in step.params:
                selected = normalize_output_modes(
                    step.params.get("output_mode"),
                    default=(),
                )
                if selected:
                    return selected
    if str(mode_key or "").strip() == "Pipeline":
        selected = _get_pipeline_runtime_output_modes(panel)
        if selected:
            return selected
        message = (
            "Pipeline result is missing its runtime output selection contract; "
            "refusing to guess an output kind. Re-run the pipeline before saving."
        )
        logger.error("CV saver: %s", message)
        raise RuntimeError(message)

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


def _get_programmable_output_kinds(panel, mode_key: str) -> tuple[str, ...]:
    """Read declared outputs from the accepted recipe, never a newer UI draft."""

    from screen_selector.cv.results.programmable_outputs import (
        declared_output_kinds,
        programmable_operation_type,
    )

    params: Dict[str, Any] = {}
    method_key = ""
    recipe = _accepted_execution_recipe(panel)
    if recipe is not None:
        root = _recipe_root_node(recipe)
        if root.steps:
            step = root.steps[-1]
            method_key = str(step.method_key or "")
            params = dict(step.params or {})
    else:
        method_key = str(mode_key or "")
        if programmable_operation_type(method_key):
            editor = getattr(panel, "method_params_editor", None)
            if editor is not None:
                editor.set_mode(mode_key)
                params = dict(editor.get_params() or {})
    return declared_output_kinds(method_key, params)


def _infer_primary_output_kind(series_kind: str, output_mode: str) -> str:
    normalized_series_kind = str(series_kind or "").strip().lower()
    normalized_mode = str(output_mode or "").strip().lower()
    if normalized_series_kind == "cv_mask" or normalized_mode == "binary":
        return "mask"
    if normalized_mode == "grayscale":
        return "grayscale"
    return "cutout"


def _pipeline_result_kinds(frame, mode_key: str) -> list[str]:
    """Use the accepted sink, not the output mode of an intermediate branch."""
    if mode_key != "Pipeline":
        return []
    kinds = (getattr(frame, "data", None) or {}).get("declared_result_kinds") or ()
    return [kind for kind in kinds if kind in (*RESULT_KINDS, "transform")]


def _resolve_output_selection_state(panel, mode_key: str, *, series_kind: str) -> Dict[str, Any]:
    declared = _pipeline_result_kinds(_result_frame_for_persistence(panel), mode_key)
    if declared:
        return _resolve_output_selection_values([], declared, mode_key=mode_key, series_kind=series_kind)
    return _resolve_output_selection_values(
        list(_get_current_output_modes(panel, mode_key)),
        list(_get_programmable_output_kinds(panel, mode_key)),
        mode_key=mode_key, series_kind=series_kind,
    )


def _resolve_output_selection_values(selected_output_modes, declared_output_kinds, *, mode_key, series_kind):
    if selected_output_modes:
        normalized_series_kind = str(series_kind or "").strip().lower()
        if normalized_series_kind == "cv_mask":
            primary_mode = "binary" if "binary" in selected_output_modes else str(
                selected_output_modes[0] or ""
            ).strip().lower()
        else:
            primary_mode = ""
            for candidate in ("cutout", "grayscale", "binary"):
                if candidate in selected_output_modes:
                    primary_mode = candidate
                    break
            if not primary_mode:
                primary_mode = str(selected_output_modes[0] or "").strip().lower()
        return {
            "selected_output_modes": selected_output_modes,
            "primary_output_kind": output_mode_to_kind(primary_mode),
            "output_mode_resolution": (
                "pipeline_runtime" if str(mode_key or "").strip() == "Pipeline"
                else "method_params"
            ),
            "warnings": [],
        }

    if declared_output_kinds:
        priority = ("mask", *RESULT_KINDS) if series_kind == "cv_mask" else RESULT_KINDS
        primary_output_kind = next(
            (kind for kind in priority if kind in declared_output_kinds),
            declared_output_kinds[0],
        )
        return {
            "selected_output_modes": (
                ["binary"] if "mask" in declared_output_kinds else []
            ),
            "declared_output_kinds": declared_output_kinds,
            "primary_output_kind": primary_output_kind,
            "output_mode_resolution": "method_contract",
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
        "Primary output was saved as a preview-derived cutout."
    )
    logger.warning("CV saver: %s mode=%s series_kind=%s", warning, mode_key, series_kind)
    return {
        "selected_output_modes": [],
        "primary_output_kind": "cutout",
        "output_mode_resolution": "unknown_output_mode",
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
            except Exception as exc:
                logger.debug(
                    "CV saver: could not export processing graph spec: %s",
                    exc,
                )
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
                to_data = getattr(conversion, "to_data", None)
                report_data = to_data() if callable(to_data) else {}
                if report_data:
                    payload["advanced_linear_export_report"] = report_data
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


def _build_pipeline_structured_context(panel) -> Dict[str, Any]:
    context: Dict[str, Any] = {}
    try:
        trace = getattr(panel, "_pipeline_step_previews", None)
        if isinstance(trace, list) and trace:
            context["runtime_trace"] = list(trace)
    except Exception as exc:
        logger.debug("CV saver: could not collect pipeline execution trace: %s", exc)
    try:
        frame = getattr(panel, "_pipeline_frame", None)
        artifacts = dict(getattr(frame, "artifacts", {}) or {})
        edge_payloads = artifacts.get("method_flow_edge_payloads")
        if isinstance(edge_payloads, list) and edge_payloads:
            context["method_flow_edge_payloads"] = list(edge_payloads)
        data = dict(getattr(frame, "data", {}) or {})
        if data:
            context["frame_data"] = data
        prompt = dict(getattr(frame, "prompt", {}) or {})
        if prompt:
            context["frame_prompt"] = prompt
    except Exception as exc:
        logger.debug("CV saver: could not collect pipeline frame context: %s", exc)
    return context


def _build_result_payloads(panel, frame=None) -> Dict[str, Any]:
    current_frame = _result_frame_for_persistence(panel, frame)
    return _frame_result_payloads(current_frame, fallback={
        key: getattr(panel, panel_key, None) for key, panel_key in (
            ("detections", "last_detections"), ("elements", "last_elements"),
            ("values", "last_values"), ("text", "last_text"),
        )
    })


def _frame_result_payloads(current_frame, *, fallback=None) -> Dict[str, Any]:
    payloads: Dict[str, Any] = {}
    if "transform" in ((getattr(current_frame, "data", None) or {}).get("declared_result_kinds") or ()):
        payloads["transform"] = current_frame.data["frame_transform_2d"]
    for key in ("detections", "elements", "values", "text"):
        value = getattr(current_frame, key, None)
        if value is None:
            value = (fallback or {}).get(key)
        if value is not None:
            payloads[key] = value
    for key in ("data", "artifacts"):
        value = getattr(current_frame, key, None)
        if value:
            payloads[key] = value
    if current_frame is not None:
        normalized_issues = getattr(current_frame, "normalized_issues", None)
        issues = (
            tuple(normalized_issues())
            if callable(normalized_issues)
            else tuple(getattr(current_frame, "issues", ()) or ())
        )
        if issues:
            payloads["issues"] = [
                issue.to_data() if hasattr(issue, "to_data") else issue
                for issue in issues
            ]
    return payloads


def _write_pipeline_step_preview_assets(
    panel,
    *,
    artifact_store: ArtifactStore,
    layout,
    source_image_ref: str,
    write_report: WriteReport,
) -> list[ArtifactEnvelope]:
    """Persist visual step evidence as first-class resources of the CV run."""
    return _write_step_preview_assets(
        getattr(panel, "_pipeline_step_previews", ()) or (),
        artifact_store=artifact_store, layout=layout,
        source_image_ref=source_image_ref, write_report=write_report,
    )


def _write_step_preview_assets(
    trace, *, artifact_store, layout, source_image_ref, write_report,
) -> list[ArtifactEnvelope]:
    assets: list[ArtifactEnvelope] = []
    for ordinal, raw_entry in enumerate(trace):
        if not isinstance(raw_entry, dict):
            continue
        qimg = raw_entry.get("qimg")
        if not isinstance(qimg, QImage) or qimg.isNull():
            continue
        try:
            step_index = int(raw_entry.get("idx", ordinal))
        except Exception:
            step_index = ordinal
        resource_id = f"pipeline_step_preview_{ordinal:03d}"
        artifact_ref = join_artifact_ref(
            layout.extra_dir_ref,
            "steps",
            f"step_{ordinal:03d}.png",
        )
        metadata = {
            "resource_id": resource_id,
            "trace_ordinal": int(ordinal),
            "step_index": int(step_index),
            "step_id": str(raw_entry.get("id") or ""),
            "step_type": str(raw_entry.get("type") or ""),
            "family": str(raw_entry.get("family") or ""),
            "io": str(raw_entry.get("io") or ""),
        }
        for key in ("ms", "mask_cov", "status"):
            value = raw_entry.get(key)
            if value is not None and isinstance(value, (str, int, float, bool)):
                metadata[key] = value
        try:
            written = write_png_output(
                artifact_store,
                artifact_ref,
                qimage_to_png_bytes(qimg, png_quality=CV_PNG_COMPRESSION_QUALITY),
                kind="pipeline_step_preview",
                role="step_preview",
                producer="cv_saver",
                image_size_px_value=image_size_px(qimg),
                output_coordinate_source_ref=source_image_ref,
                metadata=metadata,
            )
        except Exception as exc:
            write_report.warn(
                "pipeline_step_preview_write_failed",
                resource_id=resource_id,
                error=str(exc),
            )
            continue
        assets.append(written.envelope)
        write_report.add_artifact(
            "pipeline_step_preview",
            artifact_ref=written.artifact_ref,
            path=written.path,
            role="step_preview",
        )
    return assets


def _build_series_annotation_payload(
    panel,
    kind: str,
) -> tuple[str, Optional[Dict[str, Any]]]:
    try:
        metrics = dict(getattr(panel, "last_metrics", {}) or {})
    except Exception:
        metrics = {}
    try:
        draft_mode = get_current_algo_mode_key(panel)
    except Exception:
        draft_mode = ""
    mode, applied_config = _applied_config_for_accepted_result(
        panel,
        fallback_mode=draft_mode,
        metrics=metrics,
    )
    output_state = _resolve_output_selection_state(panel, mode, series_kind=kind)
    selected_output_modes = list(output_state.get("selected_output_modes") or [])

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
        "json_role": "cv_result_metadata",
        "schema_version": CV_METADATA_SCHEMA_VERSION,
        "schema_version_semver": CV_METADATA_SCHEMA_VERSION_SEMVER,
        "producer": PRODUCER,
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
    declared_output_kinds = list(output_state.get("declared_output_kinds") or [])
    if declared_output_kinds:
        metadata["declared_output_kinds"] = declared_output_kinds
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
        payload = _with_result_json_contract(
            base_metadata,
            json_role="cv_result_metadata",
        )
        try:
            mode = get_current_algo_mode_key(panel)
        except Exception:
            mode = ""
        selected_output_modes = _resolve_output_selection_state(
            panel, mode, series_kind=kind,
        )["selected_output_modes"]
        payload.setdefault("annotation_summary", annotation_text)
        payload.setdefault("annotation_full", annotation_text)
        snapshot = dict(payload.setdefault("config_snapshot", {}) or {})
        payload["config_snapshot"] = _augment_config_snapshot_context(
            panel, snapshot
        )
        payload.setdefault("applied_config", {})
        payload.setdefault("series_kind", kind)
        if selected_output_modes:
            payload.setdefault("selected_output_modes", selected_output_modes)
        return payload

    try:
        metrics = dict(getattr(panel, "last_metrics", {}) or {})
    except Exception:
        metrics = {}
    try:
        draft_mode = get_current_algo_mode_key(panel)
    except Exception:
        draft_mode = ""
    mode, applied_config = _applied_config_for_accepted_result(
        panel,
        fallback_mode=draft_mode,
        metrics=metrics,
    )
    output_state = _resolve_output_selection_state(panel, mode, series_kind=kind)
    selected_output_modes = list(output_state.get("selected_output_modes") or [])

    config_text = _safe_json_dumps(applied_config) if applied_config else ""
    runtime_name = ""
    if isinstance(applied_config, dict):
        runtime_name = str(applied_config.get("runtime") or "").strip()
    if not runtime_name:
        runtime_name = str(metrics.get("runtime") or "").strip()

    payload = {
        "json_role": "cv_result_metadata",
        "schema_version": CV_METADATA_SCHEMA_VERSION,
        "schema_version_semver": CV_METADATA_SCHEMA_VERSION_SEMVER,
        "producer": PRODUCER,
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
    declared_output_kinds = list(output_state.get("declared_output_kinds") or [])
    if declared_output_kinds:
        payload["declared_output_kinds"] = declared_output_kinds
    payload["primary_output_kind"] = str(output_state.get("primary_output_kind") or "")
    payload["output_mode_resolution"] = str(
        output_state.get("output_mode_resolution") or ""
    )
    output_warnings = list(output_state.get("warnings") or [])
    if output_warnings:
        payload["warnings"] = output_warnings
    if runtime_name:
        payload["runtime"] = runtime_name
    payload["config_snapshot"] = _augment_config_snapshot_context(
        panel,
        payload["config_snapshot"],
    )
    return payload


def _selection_context_payload(panel) -> Dict[str, Any]:
    status = str(getattr(panel, "_selection_context_status", "current") or "current")
    if status != "current":
        reason = str(
            getattr(panel, "_selection_context_stale_reason", "") or status
        )
        logger.error(
            "Refusing to persist CV result for non-current selection context: "
            "status=%s reason=%s",
            status,
            reason,
        )
        raise RuntimeError(
            "CV result belongs to a stale or unfinished selection context "
            f"(status={status}, reason={reason}). Re-run CV before saving."
        )
    getter = getattr(panel, "current_selection_context_token", None)
    if not callable(getter):
        raise RuntimeError(
            "CV result persistence requires selection context identity."
        )
    token = getter()
    serializer = getattr(token, "to_dict", None)
    if not callable(serializer):
        raise RuntimeError("Selection context token is not serializable.")
    return dict(serializer())


def _result_frame_for_persistence(panel, result_frame=None):
    if result_frame is not None:
        return result_frame
    for attribute in ("_last_result_frame", "_pipeline_frame"):
        candidate = getattr(panel, attribute, None)
        if candidate is not None:
            return candidate
    return None


def _build_rgba_from_result(raster: CVPersistenceRaster):
    """Build base-ROI RGBA without guessing across coordinate spaces."""

    import cv2
    import numpy as np

    roi = raster.roi
    mask = raster.mask
    if roi is None or not isinstance(roi, np.ndarray) or roi.size == 0:
        return None

    source_alpha = None
    if roi.ndim == 2:
        rgb = cv2.cvtColor(roi, cv2.COLOR_GRAY2RGB)
    elif roi.ndim == 3 and roi.shape[2] == 3:
        rgb = cv2.cvtColor(roi, cv2.COLOR_BGR2RGB)
    elif roi.ndim == 3 and roi.shape[2] == 4:
        rgba = cv2.cvtColor(roi, cv2.COLOR_BGRA2RGBA)
        rgb = rgba[:, :, :3]
        source_alpha = rgba[:, :, 3]
    else:
        return None

    h, w = rgb.shape[:2]
    alpha = None
    if isinstance(mask, np.ndarray) and mask.size:
        if mask.ndim != 2:
            raise ValueError("CV result mask must be a 2D array")
        if mask.shape[:2] == (h, w):
            alpha = mask
        else:
            frame = raster.frame
            if frame is None:
                raise ValueError(
                    "CV result mask differs from the ROI geometry and has no spatial state"
                )
            frame_base_image = getattr(frame, "base_image", None)
            state = ensure_spatial_state(
                getattr(frame, "data", None),
                base_image=(frame_base_image if frame_base_image is not None else roi),
                current_image=getattr(frame, "working_image", None),
            )
            alpha = state.remap_mask_current_to_base(mask)
            if alpha is None or alpha.shape[:2] != (h, w):
                raise ValueError("CV result mask cannot be mapped to the base ROI")
        alpha = np.where(alpha > 0, 255, 0).astype("uint8")
    elif source_alpha is not None and source_alpha.shape[:2] == (h, w):
        alpha = source_alpha.astype("uint8", copy=False)

    roi_shape_mask = raster.shape_mask
    if isinstance(roi_shape_mask, np.ndarray):
        if roi_shape_mask.ndim != 2 or roi_shape_mask.shape != (h, w):
            raise ValueError("Saved ROI shape mask no longer matches its base ROI")
        roi_shape_alpha = np.where(roi_shape_mask > 0, 255, 0).astype("uint8")
        alpha = roi_shape_alpha if alpha is None else cv2.bitwise_and(alpha, roi_shape_alpha)

    if alpha is None:
        alpha = np.full((h, w), 255, dtype="uint8")
    return np.dstack([rgb, alpha])


def _positive_int_window(value: Any, *, label: str) -> dict[str, int]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} is missing")
    window = {key: int(value.get(key, 0) or 0) for key in ("x", "y", "w", "h")}
    if window["x"] < 0 or window["y"] < 0:
        raise ValueError(f"{label} origin must be non-negative")
    if window["w"] <= 0 or window["h"] <= 0:
        raise ValueError(f"{label} extent must be positive")
    return window


def _mapped_window(
    matrix,
    *,
    width: int,
    height: int,
) -> dict[str, int]:
    import math
    import numpy as np
    from vision.calibration.mapping import PixelMapping

    if isinstance(matrix, PixelMapping):
        mapped = matrix.boundary((0, 0, width, height))
        x0, y0 = np.floor(mapped.min(axis=0)).astype(int)
        x1, y1 = np.ceil(mapped.max(axis=0)).astype(int)
        return {"x": int(x0), "y": int(y0), "w": int(x1-x0), "h": int(y1-y0)}

    corners = np.asarray(
        ((0.0, 0.0), (float(width), 0.0), (float(width), float(height)), (0.0, float(height))),
        dtype=np.float64,
    )
    homogeneous = np.concatenate((corners, np.ones((4, 1))), axis=1)
    mapped = (np.asarray(matrix, dtype=np.float64) @ homogeneous.T).T
    mapped = mapped[:, :2] / mapped[:, 2:3]
    x0 = int(math.floor(float(mapped[:, 0].min())))
    y0 = int(math.floor(float(mapped[:, 1].min())))
    x1 = int(math.ceil(float(mapped[:, 0].max())))
    y1 = int(math.ceil(float(mapped[:, 1].max())))
    return {"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}


def _mapped_output_coordinate_contract(
    raster: CVPersistenceRaster,
    *,
    output_kind: str,
    output_artifact_ref: str,
    output_size: tuple[int, int],
    canonical_source_artifact_ref: str,
    canonical_source_sha256: str,
    canonical_source_size: tuple[int, int],
    source_image_artifact_ref: str,
    output_to_source_matrix,
) -> dict[str, Any]:
    import numpy as np
    from vision.calibration.mapping import PixelMapping

    token = dict(raster.input_token)
    roi_window = _positive_int_window(token.get("roi_window_px"), label="ROI window")
    if (
        roi_window["x"] + roi_window["w"] > canonical_source_size[0]
        or roi_window["y"] + roi_window["h"] > canonical_source_size[1]
    ):
        raise ValueError("ROI window exceeds the canonical source image")
    width, height = (int(output_size[0]), int(output_size[1]))
    optical = isinstance(output_to_source_matrix, PixelMapping)
    matrix = output_to_source_matrix if optical else np.asarray(output_to_source_matrix, dtype=np.float64)
    source_window = _mapped_window(matrix, width=width, height=height)
    if optical:
        # The lens can leave unsupported border pixels. Window describes the
        # available source intersection; mapping retains the full optical domain.
        x0, y0 = max(0, source_window["x"]), max(0, source_window["y"])
        x1 = min(canonical_source_size[0], source_window["x"] + source_window["w"])
        y1 = min(canonical_source_size[1], source_window["y"] + source_window["h"])
        source_window = {"x": x0, "y": y0, "w": x1-x0, "h": y1-y0}
    if source_window["x"] < 0 or source_window["y"] < 0:
        raise ValueError("Mapped CV output lies outside the canonical source origin")
    transform = FrameTransform2D(
        matrix=np.eye(3) if optical else matrix,
        pixel_mapping=matrix if optical else None,
        model="optical" if optical else "affine",
        direction="source_to_target",
        source_space="cv_output_px",
        target_space="canonical_source_px",
        source_frame_ref=output_artifact_ref,
        target_frame_ref=canonical_source_artifact_ref,
        source_size=(width, height),
        target_size=canonical_source_size,
        valid=True,
        provenance={
            "operation": "roi_output_to_canonical_source",
            "roi_window_px": roi_window,
        },
    )
    selection_context = dict(token.get("selection_context") or {})
    if not selection_context:
        raise ValueError("CV persistence requires frozen selection context")
    return cv_output_coordinate_contract(
        output_kind=output_kind,
        image_size_px={"w": width, "h": height},
        source_image_artifact_ref=source_image_artifact_ref,
        source_window_px=source_window,
        roi_window_px=roi_window,
        output_to_source_transform=transform.to_data(),
        canonical_source_ref=canonical_source_artifact_ref,
        canonical_source_sha256=canonical_source_sha256,
        canonical_source_size_px={
            "w": canonical_source_size[0],
            "h": canonical_source_size[1],
        },
        selection_geometry=dict(token.get("selection_geometry") or {}),
        selection_context=selection_context,
    )


def _base_roi_output_matrix(raster: CVPersistenceRaster, source_window: tuple[int, int, int, int]):
    import numpy as np

    token = dict(raster.input_token)
    roi_window = _positive_int_window(token.get("roi_window_px"), label="ROI window")
    crop_x, crop_y, _width, _height = source_window
    return np.asarray(
        (
            (1.0, 0.0, float(roi_window["x"] + int(crop_x))),
            (0.0, 1.0, float(roi_window["y"] + int(crop_y))),
            (0.0, 0.0, 1.0),
        ),
        dtype=np.float64,
    )


def _preview_output_matrix(raster: CVPersistenceRaster, *, output_size: tuple[int, int]):
    import numpy as np

    frame = raster.frame
    if frame is None:
        raise ValueError("CV preview output has no spatial state")
    roi = raster.roi
    frame_base_image = getattr(frame, "base_image", None)
    state = ensure_spatial_state(
        getattr(frame, "data", None),
        base_image=(frame_base_image if frame_base_image is not None else roi),
        current_image=getattr(frame, "working_image", None),
    )
    current_shape = tuple(int(value) for value in state.current_shape[:2])
    if len(current_shape) != 2:
        raise ValueError("CV result frame has no current image geometry")
    current_height, current_width = current_shape
    if (current_width, current_height) != tuple(output_size):
        raise ValueError(
            "CV preview dimensions differ from the result frame spatial state"
        )
    roi_window = _positive_int_window(
        dict(raster.input_token).get("roi_window_px"),
        label="ROI window",
    )
    translation = np.asarray(
        (
            (1.0, 0.0, float(roi_window["x"])),
            (0.0, 1.0, float(roi_window["y"])),
            (0.0, 0.0, 1.0),
        ),
        dtype=np.float64,
    )
    mapping = state.current_to_base_transform()
    from vision.calibration.mapping import PixelMapping
    return mapping.then(translation) if isinstance(mapping, PixelMapping) else translation @ mapping


def _preview_with_roi_shape_alpha(raster: CVPersistenceRaster, preview: QImage) -> QImage:
    """Clip an image-only CV preview to the exact selected ROI geometry."""

    import numpy as np

    if not isinstance(preview, QImage) or preview.isNull():
        raise ValueError("CV preview output is not a readable image")
    base_mask = raster.shape_mask
    if base_mask is None:
        return preview.copy()
    base_mask = np.asarray(base_mask)
    roi = raster.roi
    if (
        base_mask.ndim != 2
        or not isinstance(roi, np.ndarray)
        or base_mask.shape != roi.shape[:2]
    ):
        raise ValueError("Saved ROI shape mask no longer matches its base ROI")

    frame = raster.frame
    if frame is None:
        raise ValueError("CV preview output has no spatial state")
    frame_base_image = getattr(frame, "base_image", None)
    state = ensure_spatial_state(
        getattr(frame, "data", None),
        base_image=(frame_base_image if frame_base_image is not None else roi),
        current_image=getattr(frame, "working_image", None),
    )
    output_shape = (int(preview.height()), int(preview.width()))
    current_shape = tuple(int(value) for value in state.current_shape[:2])
    if current_shape != output_shape:
        raise ValueError(
            "CV preview dimensions differ from the result frame spatial state"
        )
    current_mask = remap_mask(
        np.where(base_mask > 0, 255, 0).astype(np.uint8),
        state.base_to_current_transform(),
        output_shape,
        border_value=0,
    )
    if current_mask is None:
        raise ValueError("Cannot map the ROI shape mask to the CV preview")
    current_mask = np.where(current_mask > 0, 255, 0).astype(np.uint8)

    rgba_image = preview.convertToFormat(QImage.Format.Format_RGBA8888)
    height = int(rgba_image.height())
    width = int(rgba_image.width())
    stride = int(rgba_image.bytesPerLine())
    raw = np.frombuffer(
        rgba_image.bits(),
        dtype=np.uint8,
        count=stride * height,
    ).reshape(height, stride)
    rgba = raw[:, : width * 4].reshape(height, width, 4).copy()
    rgba[:, :, 3] = np.bitwise_and(rgba[:, :, 3], current_mask)
    return QImage(
        rgba.data,
        width,
        height,
        int(rgba.strides[0]),
        QImage.Format.Format_RGBA8888,
    ).copy()


def _contours_to_points_payload(contours: Any) -> list[list[list[int]]]:
    points: list[list[list[int]]] = []
    for contour in contours or []:
        try:
            contour_points: list[list[int]] = []
            for point in contour:
                value = (
                    point[0]
                    if hasattr(point, "__len__") and len(point) == 1
                    else point
                )
                if hasattr(value, "__len__") and len(value) >= 2:
                    contour_points.append([int(value[0]), int(value[1])])
            if contour_points:
                points.append(contour_points)
        except Exception:
            continue
    return points


def _map_contours_points(
    contours: list[list[list[int]]],
    matrix,
) -> list[list[list[float]]]:
    import numpy as np
    from screen_selector.cv.methods.core.spatial import remap_contour

    mapped_contours: list[list[list[float]]] = []
    for contour in contours:
        points = np.asarray(contour, dtype=np.float64)
        if points.ndim != 2 or points.shape[1] != 2 or points.size <= 0:
            continue
        mapped = remap_contour(points, matrix, round_values=False).reshape(-1, 2)
        mapped_contours.append(
            [[float(point[0]), float(point[1])] for point in mapped]
        )
    return mapped_contours


def _result_frame_coordinate_contract(
    raster: CVPersistenceRaster,
    *,
    run_id: str,
    canonical_source_artifact_ref: str,
    canonical_source_sha256: str,
    canonical_source_size: tuple[int, int],
    source_image_artifact_ref: str,
) -> dict[str, Any]:
    frame = raster.frame
    if frame is None:
        raise ValueError("Spatial CV result payload has no result frame")
    roi = raster.roi
    frame_base_image = getattr(frame, "base_image", None)
    state = ensure_spatial_state(
        getattr(frame, "data", None),
        base_image=(frame_base_image if frame_base_image is not None else roi),
        current_image=getattr(frame, "working_image", None),
    )
    current_height, current_width = tuple(
        int(value) for value in state.current_shape[:2]
    )
    if current_width <= 0 or current_height <= 0:
        raise ValueError("Spatial CV result payload has no current geometry")
    return _mapped_output_coordinate_contract(
        raster,
        output_kind="result_frame",
        output_artifact_ref=f"cv-run:{run_id}:result-frame",
        output_size=(current_width, current_height),
        canonical_source_artifact_ref=canonical_source_artifact_ref,
        canonical_source_sha256=canonical_source_sha256,
        canonical_source_size=canonical_source_size,
        source_image_artifact_ref=source_image_artifact_ref,
        output_to_source_matrix=_preview_output_matrix(
            raster,
            output_size=(current_width, current_height),
        ),
    )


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


def _panel_roi_png_bytes(roi) -> bytes:
    import cv2
    import numpy as np

    if roi is None or not isinstance(roi, np.ndarray) or roi.size == 0:
        raise ValueError("Cannot encode empty ROI")
    if roi.ndim == 2:
        rgb = cv2.cvtColor(roi, cv2.COLOR_GRAY2RGB)
        return _numpy_png_bytes(rgb)
    if roi.ndim == 3 and roi.shape[2] == 3:
        rgb = cv2.cvtColor(roi, cv2.COLOR_BGR2RGB)
        return _numpy_png_bytes(rgb)
    if roi.ndim == 3 and roi.shape[2] == 4:
        rgba = cv2.cvtColor(roi, cv2.COLOR_BGRA2RGBA)
        return _numpy_png_bytes(rgba)
    raise ValueError(f"Unsupported ROI shape for PNG encoding: {roi.shape!r}")


def _capture_cv_bundle_for_panel(
    panel,
    *,
    series_kind: str,
    primary_output_kind: str,
    primary_preview_qimg: Optional[QImage] = None,
    result_frame=None,
) -> Optional[Dict[str, Any]]:
    mw = getattr(panel, "mw", None)
    session_dir = getattr(
        getattr(mw, "screenshot_manager", None), "session_data_path", None
    )
    if not session_dir:
        return None

    annotation_text, base_metadata = _build_series_annotation_payload(panel, series_kind)
    metadata = _build_structured_cv_metadata(
        panel,
        series_kind,
        annotation_text,
        base_metadata,
    )
    selection_manager = getattr(mw, "selection_manager", None)
    subject = getattr(
        getattr(mw, "canvas_controller", None), "selection_subject", None
    )
    selected_element_id = getattr(subject, "id", None)
    element = None
    if selected_element_id and selection_manager is not None:
        try:
            element = selection_manager.get_element_by_id(selected_element_id)
        except Exception:
            element = None

    region_hint = ""
    try:
        props = getattr(element, "properties", {}) if element is not None else {}
        if isinstance(props, dict):
            region_hint = str(props.get("primary_region_id") or "").strip()
    except Exception:
        region_hint = ""

    canvas = getattr(mw, "canvas_controller", None)
    source = getattr(canvas, "image_source", None)
    context = getattr(source, "context", None)
    image = getattr(source, "image", None)
    token = dict(getattr(panel, "_last_roi_input_token", {}) or {})
    token.setdefault("selection_context", _selection_context_payload(panel))
    return CVBundlePersistenceInput(
        session_path=str(session_dir), element_id=str(selected_element_id or ""),
        region_hint=region_hint, series_kind=series_kind,
        annotation=annotation_text, metadata=metadata,
        metrics=dict(getattr(panel, "last_metrics", {}) or {}),
        raster=CVPersistenceRaster(
            roi=getattr(panel, "last_roi", None),
            mask=getattr(panel, "last_mask", None),
            shape_mask=getattr(panel, "_last_roi_shape_mask", None),
            input_token=token, frame=_result_frame_for_persistence(panel, result_frame),
        ),
        canonical_image=image.copy() if isinstance(image, QImage) else QImage(),
        canonical_source_refs=tuple(str(value).strip() for value in (
            getattr(source, "source_ref", ""),
            getattr(context, "source_image_ref", ""),
            getattr(canvas, "source_fingerprint", ""),
        ) if str(value or "").strip()),
        canonical_source_sha256=str(getattr(context, "source_image_sha256", "") or ""),
        primary_output_kind=primary_output_kind, preview=primary_preview_qimg,
        contours=getattr(panel, "last_contours", None),
        result_payloads=_build_result_payloads(panel, frame=result_frame),
        structured_context=_build_pipeline_structured_context(panel),
        step_previews=tuple(getattr(panel, "_pipeline_step_previews", ()) or ()),
    )


def _persist_cv_bundle_for_panel(panel, **kwargs):
    captured = _capture_cv_bundle_for_panel(panel, **kwargs)
    return _persist_cv_bundle(captured) if captured is not None else None


def _persist_cv_bundle(inputs: CVBundlePersistenceInput, *, checkpoint=None) -> Optional[Dict[str, Any]]:
    """Write one bundle using explicit data, without reading any live UI state."""
    check = checkpoint or (lambda: None)
    check()
    session_dir = inputs.session_path
    selected_element_id = inputs.element_id
    region_hint = inputs.region_hint
    series_kind = inputs.series_kind
    annotation_text = inputs.annotation
    metadata = dict(inputs.metadata)
    raster = inputs.raster
    result_frame = raster.frame
    primary_preview_qimg = inputs.preview
    primary_output_kind = inputs.primary_output_kind
    current_mode = str(metadata.get("mode") or "")
    primary_output_kind = str(
        metadata.get("primary_output_kind") or primary_output_kind or ""
    ).strip().lower()
    config_snapshot = dict(metadata.get("config_snapshot") or {})
    current_mode = str(
        config_snapshot.get("method_key")
        or metadata.get("mode")
        or current_mode
        or ""
    ).strip()
    metrics = dict(inputs.metrics)
    selected_output_modes = list(metadata.get("selected_output_modes") or [])
    declared_output_kinds = tuple(metadata.get("declared_output_kinds") or ())
    selected_standard_kinds = [
        output_mode_to_kind(mode)
        for mode in selected_output_modes
        if output_mode_to_kind(mode) in {"mask", "grayscale", "cutout"}
    ]
    if (
        primary_output_kind in {"mask", "grayscale", "cutout"}
        and primary_output_kind not in selected_standard_kinds
    ):
        selected_standard_kinds.append(primary_output_kind)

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
    check()
    artifact_root = Path(session_dir) / "cv_artifacts"
    artifact_store = ArtifactStore(artifact_root)
    write_report = WriteReport.create()

    execution_recipe_ref = ""
    try:
        from screen_selector.cv.result_store.recipe_persistence import (
            write_verified_recipe_artifact,
        )

        prepared_snapshot, recipe_record = write_verified_recipe_artifact(
            artifact_store,
            layout.execution_recipe_ref,
            config_snapshot,
            producer="cv_saver",
        )
        config_snapshot = prepared_snapshot.to_dict()
        metadata["config_snapshot"] = dict(config_snapshot)
        if recipe_record is not None:
            execution_recipe_ref = layout.execution_recipe_ref
            write_report.add_artifact(
                "execution_recipe",
                recipe_record,
                path=str(artifact_store.resolve_ref(execution_recipe_ref)),
                role="execution_recipe",
            )
    except Exception as exc:
        write_report.error("execution_recipe_write_or_readback_failed", error=str(exc))
        logger.error("Refusing to persist CV result without verified recipe: %s", exc)
        return None

    canonical_source_saved = False
    canonical_source_asset: ArtifactEnvelope | None = None
    canonical_source_record = None
    roi_source_asset: ArtifactEnvelope | None = None
    token = dict(raster.input_token)
    try:
        canonical_image = inputs.canonical_image
        if canonical_image is None or canonical_image.isNull():
            raise ValueError("Canonical Canvas source image is unavailable")
        declared_geometry = tuple(int(value) for value in token.get("geometry", ()))
        canonical_size = (int(canonical_image.width()), int(canonical_image.height()))
        if declared_geometry and declared_geometry != canonical_size:
            raise ValueError(
                "Canonical Canvas source geometry changed after the ROI was processed"
            )
        token_digest = str(token.get("canonical_source_sha256") or "").strip()
        token_source_ref = str(token.get("canonical_source_ref") or "").strip()
        current_context_digest = inputs.canonical_source_sha256.strip()
        if current_context_digest:
            current_context_digest = "sha256:" + current_context_digest.lower().removeprefix("sha256:")
        current_source_refs = set(inputs.canonical_source_refs)
        if (
            token_source_ref
            and current_source_refs
            and token_source_ref not in current_source_refs
        ):
            raise ValueError(
                "Canonical Canvas source reference changed after the ROI was processed"
            )
        if token_digest and current_context_digest and token_digest != current_context_digest:
            raise ValueError(
                "Canonical Canvas source identity changed after the ROI was processed"
            )
        canonical_identity_metadata: dict[str, str] = {}
        for key, value in (
            ("source_identity_ref", token_source_ref),
            ("source_identity_sha256", token_digest),
            (
                "source_split_group_id",
                str(token.get("canonical_source_split_group_id") or "").strip(),
            ),
        ):
            if value:
                canonical_identity_metadata[key] = value
        canonical_source_record = ImageArtifactWriter(
            artifact_store, producer="cv_saver",
        ).raster(
            qimage_to_png_bytes(canonical_image, png_quality=CV_PNG_COMPRESSION_QUALITY),
            metadata={
                "role": "canonical_source",
                **canonical_identity_metadata,
            },
        )
        layout = replace(layout, canonical_source_image_ref=canonical_source_record.artifact_ref)
        canonical_source_asset = ArtifactEnvelope.from_record(
            canonical_source_record,
            kind="canonical_source",
            role="source",
            path=str(artifact_store.resolve_ref(layout.canonical_source_image_ref)),
            size_px={"w": canonical_size[0], "h": canonical_size[1]},
            metadata=canonical_identity_metadata,
        )
        write_report.add_artifact(
            "canonical_source",
            canonical_source_record,
            path=str(artifact_store.resolve_ref(layout.canonical_source_image_ref)),
            role="source",
        )
        canonical_source_saved = True
    except Exception as exc:
        write_report.error("canonical_source_write_failed", error=str(exc))
        logger.error("Refusing CV result without canonical source evidence: %s", exc)
        return None

    source_saved = False
    try:
        roi = raster.roi
        if roi is None:
            raise ValueError("Processed ROI source image is unavailable")
        roi_window = _positive_int_window(
            token.get("roi_window_px"),
            label="ROI window",
        )
        roi_size = image_size_px(roi)
        if roi_size != {"w": roi_window["w"], "h": roi_window["h"]}:
            raise ValueError("Processed ROI source image no longer matches its window")
        source_record = ImageArtifactWriter(
            artifact_store, producer="cv_saver",
        ).derived(
            _panel_roi_png_bytes(roi),
            source=canonical_source_record,
            window_px=tuple(roi_window[key] for key in ("x", "y", "w", "h")),
            color_mode="rgba" if roi.ndim == 3 and roi.shape[2] == 4 else "rgb",
            metadata={"role": "roi_input"},
        )
        layout = replace(layout, source_image_ref=source_record.artifact_ref)
        roi_source_asset = ArtifactEnvelope.from_record(
            source_record,
            kind="roi_input",
            role="source",
            path=str(artifact_store.resolve_ref(layout.source_image_ref)),
            size_px=roi_size,
        )
        write_report.add_artifact(
            "source_image",
            source_record,
            path=str(artifact_store.resolve_ref(layout.source_image_ref)),
            role="source",
        )
        source_saved = True
    except Exception as exc:
        write_report.error("source_image_write_failed", error=str(exc))
        logger.error("Refusing CV result without ROI source evidence: %s", exc)
        return None

    try:
        from screen_selector.cv.result_store.recipe_persistence import (
            write_verified_config_snapshot,
        )

        prepared_snapshot, config_record = write_verified_config_snapshot(
            artifact_store,
            layout.config_snapshot_ref,
            config_snapshot,
            producer="cv_saver",
        )
        config_snapshot = prepared_snapshot.to_dict()
        metadata["config_snapshot"] = dict(config_snapshot)
        write_report.add_artifact(
            "config_snapshot",
            config_record,
            path=str(artifact_store.resolve_ref(layout.config_snapshot_ref)),
            role="config",
        )
    except Exception as exc:
        write_report.warn("config_snapshot_write_failed", error=str(exc))
        if execution_recipe_ref:
            write_report.error(
                "reproducible_config_snapshot_required",
                error=str(exc),
            )
            return None

    metrics_artifact_payload = _with_result_json_contract(
        metrics,
        json_role="cv_run_metrics",
    )
    try:
        metrics_record = artifact_store.write_json(
            layout.metrics_ref,
            metrics_artifact_payload,
            producer="cv_saver",
        )
        write_report.add_artifact(
            "metrics",
            metrics_record,
            path=str(artifact_store.resolve_ref(layout.metrics_ref)),
            role="metrics",
        )
    except Exception as exc:
        write_report.error("metrics_write_failed", error=str(exc))
        logger.error("Refusing to persist CV result without its metrics: %s", exc)
        return None

    extra_output_records: list[ExtraOutputRecord] = []
    output_assets: list[ArtifactEnvelope] = []
    preview_primary_output_used = False
    programmable_raster_output_used = False
    # Image-only pipeline/method-flow results have no mask, so building a
    # cutout from last_roi would persist the unprocessed source image. In that
    # case the runtime preview is the primary visual result.
    prefer_preview_output = (
        str(series_kind or "").strip().lower() == "cv_result"
        and primary_preview_qimg is not None
        and (
            raster.mask is None
            or str(current_mode or "").strip() == "Text / OCR"
        )
    )
    assert canonical_source_record is not None
    assert canonical_source_asset is not None
    canonical_source_size = (
        int(canonical_source_asset.size_px["w"]),
        int(canonical_source_asset.size_px["h"]),
    )
    rgba = None
    if not declared_output_kinds:
        try:
            rgba = _build_rgba_from_result(raster)
        except Exception as exc:
            write_report.error("base_roi_output_mapping_failed", error=str(exc))
            logger.error("Refusing CV result with ambiguous ROI raster mapping: %s", exc)
            return None

    if declared_output_kinds:
        check()
        from screen_selector.cv.results.programmable_outputs import raster_png_bytes

        frame = result_frame
        if frame is None:
            write_report.error("programmable_result_frame_unavailable")
            return None
        for kind_name in ("image", "mask"):
            check()
            if kind_name not in declared_output_kinds:
                continue
            value = getattr(frame, kind_name, None)
            artifact_ref = (
                layout.mask_ref
                if kind_name == "mask"
                else layout.extra_output_ref("image", file_ext="png")
            )
            try:
                size_payload = image_size_px(value)
                output_size = (
                    int(size_payload.get("w", 0) or 0),
                    int(size_payload.get("h", 0) or 0),
                )
                coordinate_contract = _mapped_output_coordinate_contract(
                    raster,
                    output_kind=kind_name,
                    output_artifact_ref=artifact_ref,
                    output_size=output_size,
                    canonical_source_artifact_ref=layout.canonical_source_image_ref,
                    canonical_source_sha256=canonical_source_record.content_sha256,
                    canonical_source_size=canonical_source_size,
                    source_image_artifact_ref=layout.source_image_ref,
                    output_to_source_matrix=_preview_output_matrix(
                        raster,
                        output_size=output_size,
                    ),
                )
                written = write_png_output(
                    artifact_store,
                    artifact_ref,
                    raster_png_bytes(kind_name, value),
                    kind=kind_name,
                    role="standard_output" if kind_name == "mask" else "typed_output",
                    producer="cv_saver",
                    image_size_px_value=size_payload,
                    output_coordinate_source_ref=layout.source_image_ref,
                    coordinate_contract_override=coordinate_contract,
                    metadata={"output_source": "result_frame"},
                )
                output_assets.append(written.envelope)
                programmable_raster_output_used = True
                write_report.add_artifact(
                    kind_name,
                    artifact_ref=written.artifact_ref,
                    path=written.path,
                    role=written.envelope.role,
                )
            except Exception as exc:
                write_report.error(
                    "programmable_raster_output_write_failed",
                    kind=kind_name,
                    error=str(exc),
                )
                return None

    if (
        not declared_output_kinds
        and prefer_preview_output
        and primary_preview_qimg is not None
    ):
        preview_ref = {
            "mask": layout.mask_ref,
            "grayscale": layout.grayscale_ref,
            "cutout": layout.cutout_ref,
        }.get(primary_output_kind, layout.cutout_ref)
        try:
            mapped_preview = _preview_with_roi_shape_alpha(
                raster,
                primary_preview_qimg,
            )
            preview_size_payload = image_size_px(mapped_preview)
            preview_size = (
                int(preview_size_payload.get("w", 0) or 0),
                int(preview_size_payload.get("h", 0) or 0),
            )
            preview_matrix = _preview_output_matrix(
                raster,
                output_size=preview_size,
            )
            preview_contract = _mapped_output_coordinate_contract(
                raster,
                output_kind=primary_output_kind or "cutout",
                output_artifact_ref=preview_ref,
                output_size=preview_size,
                canonical_source_artifact_ref=layout.canonical_source_image_ref,
                canonical_source_sha256=canonical_source_record.content_sha256,
                canonical_source_size=canonical_source_size,
                source_image_artifact_ref=layout.source_image_ref,
                output_to_source_matrix=preview_matrix,
            )
            preview_metadata = {
                "output_source": "preview_qimg",
                "output_source_role": "preview_primary_output",
            }
            written = write_png_output(
                artifact_store,
                preview_ref,
                qimage_to_png_bytes(mapped_preview, png_quality=CV_PNG_COMPRESSION_QUALITY),
                kind=primary_output_kind or "cutout",
                role="preview_primary_output",
                producer="cv_saver",
                image_size_px_value=preview_size_payload,
                output_coordinate_source_ref=layout.source_image_ref,
                coordinate_contract_override=preview_contract,
                metadata=preview_metadata,
            )
            output_assets.append(written.envelope)
            preview_primary_output_used = True
            write_report.add_artifact(
                primary_output_kind,
                artifact_ref=written.artifact_ref,
                path=written.path,
                role="preview_primary_output",
            )
        except Exception as exc:
            write_report.error(
                "preview_primary_output_write_failed",
                kind=primary_output_kind,
                error=str(exc),
            )
            return None

    if rgba is not None and not declared_output_kinds:
        requested_kinds = set(selected_standard_kinds)
        if not requested_kinds and not prefer_preview_output:
            requested_kinds.update(("cutout", "grayscale", "mask"))
        # The mask is spatial evidence for detection/segmentation imports even
        # when the user chose an image output as the primary representation.
        requested_kinds.add("mask")
        if not prefer_preview_output:
            requested_kinds.add(primary_output_kind)
        output_specs = (
            ("cutout", layout.cutout_ref, "cutout"),
            ("grayscale", layout.grayscale_ref, "grayscale"),
            ("mask", layout.mask_ref, "binary"),
        )
        for kind_name, artifact_ref, render_mode in output_specs:
            if kind_name not in requested_kinds:
                continue
            if any(asset.kind == kind_name for asset in output_assets):
                continue
            try:
                rendered = apply_output_mode_rgba_with_window(
                    rgba,
                    render_mode,
                    crop_to_mask=True,
                )
                rendered_size = (
                    int(rendered.image.shape[1]),
                    int(rendered.image.shape[0]),
                )
                coordinate_contract = _mapped_output_coordinate_contract(
                    raster,
                    output_kind=kind_name,
                    output_artifact_ref=artifact_ref,
                    output_size=rendered_size,
                    canonical_source_artifact_ref=layout.canonical_source_image_ref,
                    canonical_source_sha256=canonical_source_record.content_sha256,
                    canonical_source_size=canonical_source_size,
                    source_image_artifact_ref=layout.source_image_ref,
                    output_to_source_matrix=_base_roi_output_matrix(
                        raster,
                        rendered.source_window_px,
                    ),
                )
                role = (
                    "spatial_evidence"
                    if prefer_preview_output
                    or (
                        bool(selected_standard_kinds)
                        and kind_name not in selected_standard_kinds
                    )
                    else "standard_output"
                )
                written = write_png_output(
                    artifact_store,
                    artifact_ref,
                    _numpy_png_bytes(rendered.image),
                    image_source=source_record if kind_name != "mask" else None,
                    source_window_px=rendered.source_window_px,
                    color_mode="grayscale" if kind_name == "grayscale" else "rgba",
                    replace_alpha=True,
                    kind=kind_name,
                    role=role,
                    producer="cv_saver",
                    image_size_px_value=image_size_px(rendered.image),
                    output_coordinate_source_ref=layout.source_image_ref,
                    coordinate_contract_override=coordinate_contract,
                    metadata={
                        "source_window_in_base_roi_px": {
                            key: int(value)
                            for key, value in zip(
                                ("x", "y", "w", "h"),
                                rendered.source_window_px,
                            )
                        }
                    },
                )
                output_assets.append(written.envelope)
                write_report.add_artifact(
                    kind_name,
                    artifact_ref=written.artifact_ref,
                    path=written.path,
                    role=role,
                )
            except Exception as exc:
                write_report.error(
                    "standard_output_write_failed",
                    kind=kind_name,
                    error=str(exc),
                )
                return None

    if (
        not output_assets
        and primary_preview_qimg is not None
        and not declared_output_kinds
    ):
        # Non-CV legacy callers can reach this only without a mapped frame.
        # Do not fabricate an identity transform from image dimensions.
        write_report.error("preview_output_mapping_unavailable")
        return None

    contours_points = _contours_to_points_payload(inputs.contours)
    result_payloads = dict(inputs.result_payloads)
    coordinate_bearing_result = bool(
        contours_points
        or result_payloads.get("detections")
        or result_payloads.get("elements")
        or dict(result_payloads.get("artifacts") or {}).get("depth_map")
    )
    result_frame_contract: dict[str, Any] = {}
    if coordinate_bearing_result:
        try:
            result_frame_contract = _result_frame_coordinate_contract(
                raster,
                run_id=run_id,
                canonical_source_artifact_ref=layout.canonical_source_image_ref,
                canonical_source_sha256=canonical_source_record.content_sha256,
                canonical_source_size=canonical_source_size,
                source_image_artifact_ref=layout.source_image_ref,
            )
        except Exception as exc:
            write_report.error("result_geometry_mapping_failed", error=str(exc))
            logger.error(
                "Refusing coordinate-bearing CV results without an exact mapping: %s",
                exc,
            )
            return None
        result_payloads["spatial_mapping"] = dict(result_frame_contract)

    if contours_points:
        contours_ref = layout.extra_output_ref("contours_json", file_ext="json")
        result_transform = FrameTransform2D.from_data(
            result_frame_contract["output_to_source_transform"]
        )
        current_width, current_height = result_transform.source_size
        contours_contract = _mapped_output_coordinate_contract(
            raster,
            output_kind="contours_json",
            output_artifact_ref=contours_ref,
            output_size=(current_width, current_height),
            canonical_source_artifact_ref=layout.canonical_source_image_ref,
            canonical_source_sha256=canonical_source_record.content_sha256,
            canonical_source_size=canonical_source_size,
            source_image_artifact_ref=layout.source_image_ref,
            output_to_source_matrix=result_transform.pixel_transform(),
        )
        contours_payload = _with_result_json_contract(
            {
                "contours": contours_points,
                "coordinate_space": "cv_result_current_px",
                "coordinate_contract": contours_contract,
                "canonical_contours": _map_contours_points(
                    contours_points,
                    result_transform.pixel_transform(),
                ),
            },
            json_role="cv_contours_json",
        )
        try:
            contours_record = artifact_store.write_json(
                contours_ref,
                contours_payload,
                producer="cv_saver",
                metadata={
                    "kind": "contours_json",
                    "role": "geometry",
                    "points_count": len(contours_points),
                },
            )
            contours_path = str(artifact_store.resolve_ref(contours_ref))
            extra_output_records.append(
                ExtraOutputRecord(
                    kind="contours_json",
                    artifact_ref=contours_ref,
                    mime="application/json",
                    role="geometry",
                    metadata={"points_count": len(contours_points)},
                )
            )
            output_assets.append(
                ArtifactEnvelope.from_record(
                    contours_record,
                    kind="contours_json",
                    role="geometry",
                    path=contours_path,
                    coordinate_contract=contours_contract,
                    metadata={"points_count": len(contours_points)},
                )
            )
            write_report.add_artifact(
                "contours_json",
                artifact_ref=contours_ref,
                path=contours_path,
                role="geometry",
            )
        except Exception as exc:
            write_report.warn("contours_json_write_failed", error=str(exc))

    output_assets.extend(
        _write_step_preview_assets(
            inputs.step_previews,
            artifact_store=artifact_store,
            layout=layout,
            source_image_ref=(layout.source_image_ref if source_saved else ""),
            write_report=write_report,
        )
    )

    try:
        structured_results = CvResultPackageWriter(
            artifact_store,
            layout,
            producer="cv_saver",
        ).write_structured_results(
            algo_payload={
                "type": current_mode,
                "mode_key": current_mode,
                **dict(metadata.get("applied_config") or {}),
            },
            snapshot_payload=config_snapshot,
            metrics_payload=metrics_artifact_payload,
            mask=raster.mask,
            contours=inputs.contours,
            structured_context=dict(inputs.structured_context),
            extra_records=extra_output_records,
            output_assets=output_assets,
            result_payloads=result_payloads,
        )
    except Exception as exc:
        if result_payloads:
            write_report.error(
                "canonical_result_payloads_write_failed",
                error=str(exc),
            )
            logger.error(
                "Refusing to persist CV result without canonical structured "
                "payloads: %s",
                exc,
            )
            return None
        write_report.warn("structured_results_write_failed", error=str(exc))
        logger.warning("Failed to persist structured CV result blocks: %s", exc)
        structured_results = []

    returned_data = build_returned_data_projection(
        result_payloads=result_payloads,
        metrics_payload=metrics_artifact_payload,
        mask=raster.mask,
        contours=inputs.contours,
    )
    canonical_payload_keys = list(
        returned_data.get("canonical_payload_keys") or []
    )
    live_result_payloads = {
        key: returned_data[key]
        for key in canonical_payload_keys
        if key in returned_data
    }
    if contours_points:
        live_result_payloads["contours"] = contours_points
        live_result_payloads["spatial_mapping"] = dict(result_frame_contract)
        live_result_payloads["contours_coordinate_contract"] = dict(contours_contract)

    for record in extra_output_records:
        check()
        write_report.add_artifact(
            record.kind,
            artifact_ref=record.artifact_ref,
            path=str(artifact_store.resolve_ref(record.artifact_ref)),
            role=record.role or "extra_output",
        )

    primary_asset = _output_asset_by_kind(output_assets, primary_output_kind)
    structured_primary = bool(
        declared_output_kinds
        and primary_output_kind in {"contours", "detections", "elements", "text", "values", "transform"}
    )
    if primary_asset is None and not structured_primary:
        primary_output_kind, primary_asset = _first_output_asset(output_assets)
    if primary_asset is None and not structured_primary:
        write_report.error("no_primary_output_asset")
        return None
    primary_output_artifact_ref = str(
        getattr(primary_asset, "artifact_ref", "") or ""
    )
    primary_path = str(getattr(primary_asset, "path", "") or "")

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
            "assets": [entry.to_dict() for entry in output_assets],
            "structured_results": structured_results,
            # Live projection for the freshly appended series entry. Project
            # persistence rebuilds these fields from the canonical structured
            # descriptor, so the durable payload still has one source of truth.
            "returned_data": returned_data,
            "result_payloads": live_result_payloads,
            "write_report": write_report.to_dict(),
            "primary_output_kind": primary_output_kind,
            "primary_output_artifact_ref": primary_output_artifact_ref,
            "primary_output_path": primary_path,
            "primary_output_source": (
                "preview_primary_output"
                if preview_primary_output_used
                else "result_frame"
                if programmable_raster_output_used
                else "structured_result"
                if structured_primary
                else "standard_output"
            ),
            "primary_output_role": (
                str(getattr(primary_asset, "role", "") or "")
                if primary_asset is not None
                else "structured_result"
            ),
            "canonical_source_asset": canonical_source_asset.to_dict(),
            "roi_source_asset": (
                roi_source_asset.to_dict() if roi_source_asset is not None else {}
            ),
            "spatial_provenance": {
                "format": "screph.cv-dataset-spatial-provenance.v1",
                "canonical_source_ref": layout.canonical_source_image_ref,
                "canonical_source_sha256": canonical_source_record.content_sha256,
                "canonical_source_size_px": {
                    "w": canonical_source_size[0],
                    "h": canonical_source_size[1],
                },
                "roi_source_ref": layout.source_image_ref,
                "roi_window_px": _positive_int_window(
                    token.get("roi_window_px"),
                    label="ROI window",
                ),
                "selection_geometry": dict(token.get("selection_geometry") or {}),
                "selection_context": dict(token.get("selection_context") or {}),
            },
            "annotation_summary": str(
                metadata.get("annotation_summary") or annotation_text
            ),
            "annotation_full": str(metadata.get("annotation_full") or annotation_text),
        }
    )
    metadata["reproducibility_status"] = str(
        config_snapshot.get("reproducibility_status") or "lineage_unknown"
    )
    metadata["execution_recipe_hash"] = str(
        config_snapshot.get("execution_recipe_hash") or ""
    )
    metadata["recipe_hash"] = metadata["execution_recipe_hash"]
    metadata["root_recipe_node_id"] = str(
        config_snapshot.get("root_recipe_node_id") or ""
    )
    metadata["root_recipe_outcome"] = {
        "root_node_id": metadata["root_recipe_node_id"],
        "assets": [
            {
                "kind": asset.kind,
                "artifact_ref": asset.artifact_ref,
                "sha256": asset.sha256,
                "size_px": dict(asset.size_px or {}),
            }
            for asset in output_assets
        ],
    }
    if execution_recipe_ref:
        metadata["execution_recipe_ref"] = execution_recipe_ref
        metadata["execution_recipe_path"] = str(
            artifact_store.resolve_ref(execution_recipe_ref)
        )
    if source_saved:
        metadata["source_image_ref"] = layout.source_image_ref
        metadata["source_image_path"] = str(
            artifact_store.resolve_ref(layout.source_image_ref)
        )
    if canonical_source_saved:
        metadata["canonical_source_image_ref"] = layout.canonical_source_image_ref
        metadata["canonical_source_image_path"] = str(
            artifact_store.resolve_ref(layout.canonical_source_image_ref)
        )
        metadata["canonical_source_sha256"] = canonical_source_record.content_sha256
    return metadata


def persist_background_cv_bundle(
    *, frozen: "BackgroundCVInput", request: "CVApplyRequest",
    result: "CVApplyWorkerResult", validate_target: Callable[[], Any],
    execution_owner_id: str | None = None, series_kind: str = "cv_result",
) -> PreparedBackgroundCVBundle:
    """Prepare evidence for the original ROI, without publishing Canvas state.

    The caller owns the subsequent atomic element/series/binding transaction and
    must validate the target again immediately before that transaction. A written
    bundle alone is not an accepted background CV result.
    """
    import numpy as np
    from screen_selector.cv.auto_tune.background_contracts import canonical_json
    from screen_selector.cv.methods.core.types import is_problem_status
    from screen_selector.cv.results.programmable_outputs import declared_output_kinds

    validate_target()
    target = frozen.target
    snapshot = frozen.input_snapshot
    if result.request is not request:
        raise ValueError("CV worker result belongs to another request")
    if request.owner_id != (execution_owner_id or target.owner_id) or request.context_revision != target.context.stable_key:
        raise ValueError("CV request belongs to another background target")
    token = request.roi_input_token()
    if canonical_json(token) != canonical_json(snapshot.roi_input_token_payload()):
        raise ValueError("CV request ROI provenance differs from the admitted input")
    if tuple(request.roi_rect) != tuple(snapshot.rect) or not np.array_equal(request.image, snapshot.image):
        raise ValueError("CV request pixels or geometry differ from the admitted input")
    if dict(token.get("selection_context") or {}) != target.context.to_dict():
        raise ValueError("CV request selection context differs from the admitted target")
    recipe = request.execution_recipe()
    if recipe.lineage != snapshot.lineage:
        raise ValueError("CV recipe lineage differs from the admitted input")
    if not target.session_path:
        raise ValueError("Background CV target has no captured result session")

    frame = result.frame
    if is_problem_status(frame.normalized_status()):
        raise ValueError("Background CV execution returned a failed frame")
    metrics = dict(frame.metrics or {})
    mode, applied = _applied_config_from_recipe(
        recipe, fallback_mode=request.mode, metrics=metrics,
        graph_spec=json.loads(request.method_flow_json) if request.method_flow_json else None,
        linear_spec=json.loads(request.pipeline_json) if request.pipeline_json else None,
    )
    # The request carries the operation; recipe.cv_mode is the catalog mode.
    mode = request.mode
    root = _recipe_root_node(recipe)
    selected = ()
    for step in reversed(root.steps):
        selected = normalize_output_modes(step.params.get("output_mode"), default=())
        if selected:
            break
    terminal = root.steps[-1] if root.steps else None
    declared = _pipeline_result_kinds(frame, mode)
    if declared:
        selected = ()
    elif terminal:
        declared = declared_output_kinds(terminal.method_key, terminal.params)
    output_state = _resolve_output_selection_values(
        list(selected), list(declared), mode_key=mode, series_kind=series_kind,
    )
    runtime = str(applied.get("runtime") or metrics.get("runtime") or "")
    config = build_config_snapshot(mode=mode, applied_config=applied, runtime_name=runtime).to_dict()
    config["metadata"] = {
        **dict(config.get("metadata") or {}),
        "selection_context": target.context.to_dict(),
        "roi_input_provenance": token,
        "execution_recipe_hash": request.execution_recipe_hash,
    }
    config_text = _safe_json_dumps(applied)
    annotation = f"{series_kind}; mode={mode}; params=external"
    metadata = _with_result_json_contract({
        "series_kind": series_kind, "mode": mode, "runtime": runtime,
        "annotation_summary": annotation,
        "annotation_full": f"cv_result; mode={mode}; params={config_text}",
        "config_text_length": len(config_text), "applied_config": applied,
        "config_snapshot": config, **output_state,
        "background_request_id": target.request_id,
        "background_element_uuid": target.element_uuid,
    }, json_role="cv_result_metadata")
    structured_context = {}
    if result.pipeline_trace:
        structured_context["runtime_trace"] = list(result.pipeline_trace)
    artifacts = dict(frame.artifacts or {})
    if artifacts.get("method_flow_edge_payloads"):
        structured_context["method_flow_edge_payloads"] = artifacts["method_flow_edge_payloads"]
    for key, value in (("frame_data", frame.data), ("frame_prompt", frame.prompt)):
        if value:
            structured_context[key] = dict(value)
    persistence_inputs = CVBundlePersistenceInput(
        session_path=target.session_path, element_id=target.element_id,
        region_hint="", series_kind=series_kind, annotation=annotation,
        metadata=metadata, metrics=metrics,
        raster=CVPersistenceRaster(
            roi=request.image, mask=frame.mask, shape_mask=request.roi_shape_mask,
            input_token=token, frame=frame,
        ),
        canonical_image=frozen.canonical_image.copy(),
        canonical_source_refs=(snapshot.canonical_source_ref,),
        canonical_source_sha256=snapshot.canonical_source_sha256,
        primary_output_kind=output_state["primary_output_kind"],
        preview=frame.preview_qimg, contours=frame.contours,
        result_payloads=_frame_result_payloads(frame),
        structured_context=structured_context,
        step_previews=tuple(result.pipeline_trace),
    )
    persisted = (_persist_cv_bundle(persistence_inputs, checkpoint=validate_target)
                 if execution_owner_id is not None else _persist_cv_bundle(persistence_inputs))
    if not persisted:
        raise RuntimeError("Background CV bundle could not be persisted")
    if persisted.get("execution_recipe_hash") != request.execution_recipe_hash:
        raise RuntimeError("Background CV bundle recipe readback mismatch")
    validate_target()
    view = CvMetadataView.from_mapping(persisted)
    entry = ImageAnnotationEntry(image_path=view.primary_output_path, annotation=annotation)
    entry.cv_metadata = persisted
    entry.cv_metadata_path = ""
    entry.cv_run_id = view.run_id
    entry.artifact_ref = view.primary_output_artifact_ref
    entry.output_kind = view.primary_output_kind
    ensure_image_series_annotation_target_id(target.element_id, entry)
    refresh_image_series_annotation_state(entry, origin="auto")
    return PreparedBackgroundCVBundle(
        metadata=persisted, annotation=annotation, primary_path=view.primary_output_path,
        run_id=view.run_id, artifact_ref=view.primary_output_artifact_ref,
        execution_recipe_hash=request.execution_recipe_hash, entry=entry,
    )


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


def _legacy_export_report_payload(
    report: WriteReport,
    cv_metadata: Dict[str, Any],
) -> Dict[str, Any]:
    return _with_result_json_contract(
        {
            "source_cv_run_id": str(cv_metadata.get("run_id") or ""),
            "source_selection_id": str(cv_metadata.get("selection_id") or ""),
            "source_artifact_root": str(cv_metadata.get("artifact_root") or ""),
            "source_primary_output_kind": str(
                cv_metadata.get("primary_output_kind") or ""
            ),
            "source_primary_output_path": str(
                cv_metadata.get("primary_output_path") or ""
            ),
            "report": report.to_dict(),
        },
        json_role="cv_legacy_export_report",
    )


def _store_legacy_export_report_on_panel(
    panel,
    payload: Dict[str, Any],
    *,
    meta_path: str = "",
) -> None:
    try:
        report_payload = dict(payload)
        if meta_path:
            report_payload["legacy_meta_path"] = str(meta_path or "")
        setattr(panel, "last_legacy_archive_export_report", report_payload)
    except Exception:
        pass


def _read_cv_json_file(
    path_value: Any,
    *,
    purpose: str = "json artifact",
    report: WriteReport | None = None,
) -> Dict[str, Any]:
    path_text = str(path_value or "").strip()
    if not path_text:
        return {}
    try:
        path = Path(path_text)
        if not path.exists():
            if report is not None:
                report.warn(
                    "missing_json_artifact",
                    purpose=purpose,
                    path=str(path),
                )
            return {}
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {}
    except Exception as exc:
        if report is not None:
            report.warn(
                "unreadable_json_artifact",
                purpose=purpose,
                path=path_text,
                error=str(exc),
            )
        logger.warning("CV archive projection: failed to read JSON artifact: %s", exc)
        return {}


def _cv_asset_path_by_kind(cv_metadata: Dict[str, Any], kind: str) -> str:
    target = str(kind or "").strip().lower()
    if not target:
        return ""
    for item in list(cv_metadata.get("assets") or []):
        if not isinstance(item, dict):
            continue
        item_kind = str(item.get("kind") or item.get("role") or "").strip().lower()
        if item_kind == target:
            return str(item.get("path") or "").strip()
    if target == str(cv_metadata.get("primary_output_kind") or "").strip().lower():
        return str(cv_metadata.get("primary_output_path") or "").strip()
    return ""


def _ordered_unique(values: tuple[str, ...]) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        key = str(value or "").strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(key)
    return tuple(result)


def _load_cv_image(
    path_value: Any,
    *,
    purpose: str,
    report: WriteReport | None = None,
):
    path_text = str(path_value or "").strip()
    if not path_text:
        return None
    try:
        path = Path(path_text)
        if not path.exists():
            if report is not None:
                report.warn(
                    "missing_image_artifact",
                    purpose=purpose,
                    path=str(path),
                )
            logger.warning(
                "CV archive projection: missing %s artifact: %s",
                purpose,
                path,
            )
            return None
        from screen_selector.cv.image_artifacts.reader import read_cv_image

        image = read_cv_image(path)
        if image is None or not getattr(image, "size", 0):
            if report is not None:
                report.warn(
                    "unreadable_image_artifact",
                    purpose=purpose,
                    path=str(path),
                )
            logger.warning(
                "CV archive projection: unreadable %s artifact: %s",
                purpose,
                path,
            )
            return None
        return image
    except Exception as exc:
        if report is not None:
            report.warn(
                "image_artifact_load_failed",
                purpose=purpose,
                path=path_text,
                error=str(exc),
            )
        logger.warning(
            "CV archive projection: failed to load %s artifact: %s",
            purpose,
            exc,
        )
        return None


def _is_nonempty_image(value: Any) -> bool:
    return bool(
        value is not None
        and hasattr(value, "shape")
        and hasattr(value, "size")
        and getattr(value, "size", 0)
    )


def _mask_from_cv_artifact_image(image):
    if not _is_nonempty_image(image):
        return None
    try:
        import cv2
        import numpy as np

        if image.ndim == 2:
            return image.astype(np.uint8, copy=False)
        if image.ndim == 3 and image.shape[2] == 4:
            return image[:, :, 3].astype(np.uint8, copy=False)
        if image.ndim == 3 and image.shape[2] == 3:
            return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(
                np.uint8,
                copy=False,
            )
    except Exception as exc:
        logger.warning("CV archive projection: failed to normalize mask: %s", exc)
    return None


def _legacy_roi_info_from_panel(panel) -> Optional[Dict[str, Any]]:
    rect = getattr(panel, "last_roi_rect", None)
    if rect is None:
        logger.warning("Cannot archive CV results: missing ROI")
        return None
    return {
        "x": int(rect.x()),
        "y": int(rect.y()),
        "w": int(rect.width()),
        "h": int(rect.height()),
        "source_image_id": "canvas",
    }


def _legacy_metrics_from_cv_metadata(cv_metadata: Dict[str, Any]) -> Dict[str, Any]:
    metrics = _read_cv_json_file(cv_metadata.get("metrics_path"))
    if not metrics:
        metrics = dict(cv_metadata.get("metrics") or {})
    return metrics


def _legacy_config_snapshot_from_cv_metadata(
    cv_metadata: Dict[str, Any],
) -> Dict[str, Any]:
    snapshot = dict(cv_metadata.get("config_snapshot") or {})
    if not snapshot:
        snapshot = _read_cv_json_file(cv_metadata.get("config_snapshot_path"))
    return snapshot


def _legacy_algo_params_from_cv_metadata(
    cv_metadata: Dict[str, Any],
    config_snapshot: Dict[str, Any],
) -> Dict[str, Any]:
    params = dict(cv_metadata.get("applied_config") or {})
    if params:
        return params
    if str(cv_metadata.get("mode") or "").strip() == "Pipeline":
        for key in (
            "linear_pipeline_spec",
            "advanced_method_flow_spec",
            "canonical_params",
            "ui_params",
        ):
            value = config_snapshot.get(key)
            if value:
                params[key] = value
        runtime = str(config_snapshot.get("runtime") or "").strip()
        if runtime:
            params["runtime"] = runtime
        return params
    return dict(
        config_snapshot.get("single_method_params")
        or config_snapshot.get("canonical_params")
        or config_snapshot.get("ui_params")
        or {}
    )


def _legacy_mask_from_cv_metadata(
    cv_metadata: Dict[str, Any],
    *,
    current_mode: str,
    report: WriteReport | None = None,
):
    if str(current_mode or "").strip() == "Text / OCR":
        return None
    mask_path = _cv_asset_path_by_kind(cv_metadata, "mask")
    if not mask_path:
        return None
    return _mask_from_cv_artifact_image(
        _load_cv_image(mask_path, purpose="mask output", report=report)
    )


def _legacy_contours_from_cv_metadata(
    cv_metadata: Dict[str, Any],
    *,
    report: WriteReport | None = None,
):
    contours_path = _cv_asset_path_by_kind(cv_metadata, "contours_json")
    if not contours_path:
        return None
    payload = _read_cv_json_file(
        contours_path,
        purpose="contours_json",
        report=report,
    )
    contours_payload = payload.get("contours")
    if contours_payload is None and isinstance(payload.get("payload"), dict):
        contours_payload = payload["payload"].get("contours")
    if not isinstance(contours_payload, list):
        return None
    try:
        import numpy as np
    except Exception:
        return None

    contours = []
    for contour_points in contours_payload:
        try:
            arr = np.asarray(contour_points, dtype=np.int32)
            if arr.ndim == 2 and arr.shape[1] >= 2:
                contours.append(arr[:, :2].reshape((-1, 1, 2)))
            elif arr.ndim == 3 and arr.shape[-1] >= 2:
                contours.append(arr[:, :, :2].reshape((-1, 1, 2)))
        except Exception:
            continue
    return contours or None


def _legacy_source_image_from_cv_metadata(
    cv_metadata: Dict[str, Any],
    *,
    mask,
    report: WriteReport | None = None,
):
    primary_kind = str(cv_metadata.get("primary_output_kind") or "").strip().lower()
    if mask is not None:
        preferred_kinds = _ordered_unique(("cutout", "grayscale", primary_kind, "mask"))
    else:
        preferred_kinds = _ordered_unique((primary_kind, "cutout", "grayscale", "mask"))

    for kind in preferred_kinds:
        image = _load_cv_image(
            _cv_asset_path_by_kind(cv_metadata, kind),
            purpose=f"{kind} output",
            report=report,
        )
        if not _is_nonempty_image(image):
            continue
        if mask is not None and image.shape[:2] != mask.shape[:2]:
            if report is not None:
                report.warn(
                    "output_shape_mismatch",
                    purpose=f"{kind} output",
                    output_shape=list(image.shape[:2]),
                    mask_shape=list(mask.shape[:2]),
                )
            continue
        return image

    if mask is None:
        image = _load_cv_image(
            cv_metadata.get("primary_output_path"),
            purpose="primary output",
            report=report,
        )
        if _is_nonempty_image(image):
            return image

    return None


def export_legacy_archive_from_cv_run(
    panel,
    session_id: str,
    cv_metadata: Dict[str, Any],
    *, roi_info=None, report_sink=None,
) -> Optional[str]:
    """
    Export a frozen legacy/debug archive record from canonical cv_artifacts metadata.

    The exporter intentionally treats ``cv_metadata`` and its artifact files as the
    source of truth. The panel is still used for the legacy ROI contract only.
    """
    if not isinstance(cv_metadata, dict) or not cv_metadata:
        logger.warning("Cannot archive CV results: missing cv_artifacts metadata")
        return None

    export_report = WriteReport.create()
    roi_info = dict(roi_info) if roi_info is not None else _legacy_roi_info_from_panel(panel)
    if roi_info is None:
        return None

    current_mode = str(
        cv_metadata.get("mode") or cv_metadata.get("method_key") or ""
    ).strip()
    if not current_mode:
        try:
            current_mode = get_current_algo_mode_key(panel)
        except Exception:
            current_mode = "CV"

    config_snapshot = _legacy_config_snapshot_from_cv_metadata(cv_metadata)
    algo_params = _legacy_algo_params_from_cv_metadata(cv_metadata, config_snapshot)
    algo = {"type": current_mode.lower(), "mode_key": current_mode, **algo_params}

    metrics = _legacy_metrics_from_cv_metadata(cv_metadata)
    if (
        current_mode == "Text / OCR"
        or metrics.get("ocr_data")
        or metrics.get("ocr_text")
    ):
        metrics = _normalize_ocr_metrics_for_export(metrics)

    save_mask = _legacy_mask_from_cv_metadata(
        cv_metadata,
        current_mode=current_mode,
        report=export_report,
    )
    source_image = _legacy_source_image_from_cv_metadata(
        cv_metadata,
        mask=save_mask,
        report=export_report,
    )
    save_contours = _legacy_contours_from_cv_metadata(
        cv_metadata,
        report=export_report,
    )
    if save_mask is None and not _is_nonempty_image(source_image):
        export_report.warn(
            "missing_projected_output_image",
            primary_output_kind=str(cv_metadata.get("primary_output_kind") or ""),
            primary_output_path=str(cv_metadata.get("primary_output_path") or ""),
        )
        logger.warning(
            "CV archive projection: writing diagnostic-only legacy archive; "
            "missing projected output image"
        )

    primary_output_kind = str(cv_metadata.get("primary_output_kind") or "").strip()
    extra_outputs = []
    report_payload: Dict[str, Any] = {}
    if export_report.warnings or export_report.errors:
        report_payload = _legacy_export_report_payload(export_report, cv_metadata)
        extra_outputs.append(
            {
                "kind": "legacy_export_report",
                "role": "diagnostic",
                "label": "Legacy export report",
                "payload": report_payload,
                "mime": "application/json",
            }
        )
    try:
        saved = save_result(
            session_id,
            roi_info,
            algo,
            save_mask,
            save_contours,
            metrics,
            source_image=source_image,
            config_snapshot=config_snapshot,
            primary_output_kind=primary_output_kind,
            extra_outputs=extra_outputs,
            producer="cv_artifacts_projection",
        )
        if report_payload:
            if panel is not None:
                _store_legacy_export_report_on_panel(panel, report_payload, meta_path=str(saved.meta_path))
            elif report_sink is not None:
                report_sink.update(report_payload)
        logger.debug("CV legacy archive projected from cv_artifacts: %s", saved.meta_path)
        return str(saved.meta_path)
    except Exception as exc:
        export_report.error("legacy_archive_write_failed", error=str(exc))
        if panel is not None:
            _store_legacy_export_report_on_panel(panel, _legacy_export_report_payload(export_report, cv_metadata))
        elif report_sink is not None:
            report_sink.update(_legacy_export_report_payload(export_report, cv_metadata))
        logger.error("Failed to export legacy CV archive from cv_artifacts: %s", exc)
        return None


def archive_cv_results(panel, session_id: str) -> Optional[str]:
    """
    Archives the results of a CV experiment in vision/results.

    This storage is used for:
    - The history of experiments with parameters
    - Debugging algorithms
    - Comparing the results of different runs

    Args:
        panel: processing workspace with the algorithm results
        session_id: Session identifier for grouping results

    Returns:
        Path to the saved JSON file, or None on error
    """
    if _legacy_roi_info_from_panel(panel) is None:
        return None

    current_mode = get_current_algo_mode_key(panel)
    output_state = _resolve_output_selection_state(
        panel,
        current_mode,
        series_kind="cv_result",
    )
    primary_output_kind = str(output_state.get("primary_output_kind") or "")
    preview_qimg = getattr(panel, "last_preview_qimg", None)
    if not isinstance(preview_qimg, QImage) or preview_qimg.isNull():
        preview_qimg = None

    cv_metadata = _persist_cv_bundle_for_panel(
        panel,
        series_kind="cv_result",
        primary_output_kind=primary_output_kind,
        primary_preview_qimg=preview_qimg,
    )
    if cv_metadata is None:
        logger.warning("Cannot archive CV results: cv_artifacts bundle was not written")
        return None
    return export_legacy_archive_from_cv_run(panel, session_id, cv_metadata)


def save_panel_results(panel):
    """
    Archives the immutable results of the processing workspace and updates recent sessions.

    Changing the canonical Selector markup is done separately through the
    candidate-to-markup preview/confirm/apply transaction.
    """
    from screen_selector.cv.utils.selection_context_guard import (
        require_current_selection_context,
    )

    if not require_current_selection_context(
        panel,
        operation="save_cv_results",
        show_dialog=True,
    ):
        return None

    # Get the session_id
    sid = "cv_session"
    try:
        sid = panel.session_id_edit.text().strip() or sid
    except Exception:
        pass

    if not cv_save_settings_for_panel(panel).save_results_data:
        return

    if getattr(getattr(panel, "context_ports", None), "jobs", None) is not None:
        from .async_save import save_archive_async
        return save_archive_async(panel, sid)

    archive_cv_results(panel, sid)
    _update_recent_cv_sessions(sid)
    if hasattr(panel, "_load_recent_sessions"):
        panel._load_recent_sessions()


def _update_recent_cv_sessions(sid):
    # Update the list of recent sessions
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
    except Exception:
        logger.exception("Failed to update recent CV sessions after archive save")


def _emit_result_persisted(panel, metadata: Dict[str, Any]) -> None:
    """Publish only canonical saved bundles, never transient result previews."""

    if not metadata or not str(metadata.get("run_id") or "").strip():
        return
    # Creating a region may already have started an autosave snapshot before
    # CV appended its result. Request a fresh snapshot so the last result does
    # not depend on another gesture or closing Selector to reach project JSON.
    canvas = getattr(getattr(panel, "mw", None), "canvas_controller", None)
    request_autosave = getattr(canvas, "trigger_auto_save", None)
    if callable(request_autosave):
        request_autosave()
    signal = getattr(panel, "result_persisted", None)
    if signal is not None and hasattr(signal, "emit"):
        signal.emit(dict(metadata))


def save_mask_to_results(
    panel,
    overwrite: bool = False,
    *,
    result_frame=None,
):
    from screen_selector.cv.utils.selection_context_guard import (
        require_current_selection_context,
    )

    if not require_current_selection_context(
        panel,
        operation="save_mask_to_results",
        show_dialog=not overwrite,
    ):
        return None
    m = getattr(panel, "last_mask", None)
    if m is None:
        return
    if getattr(getattr(panel, "context_ports", None), "jobs", None) is not None:
        from .async_save import save_series_async
        return save_series_async(panel, series_kind="cv_mask", primary_output_kind="mask",
                                 result_frame=result_frame, overwrite=overwrite)
    subject = getattr(
        getattr(panel.mw, "canvas_controller", None), "selection_subject", None
    )
    sel_id_obj = getattr(subject, "id", None)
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
        result_frame=result_frame,
    )
    if structured_metadata is None:
        return
    fpath = str(structured_metadata.get("primary_output_path") or "")
    logger.info(f"CV: Mask saved in bundle: {fpath}")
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
            cache = getattr(panel, "_auto_mask_paths", None)
            if cache is None:
                cache = {}
                setattr(panel, "_auto_mask_paths", cache)
            cache[sel_id_obj] = fpath
        entry = append_image_to_element_series(
            panel.mw,
            element,
            fpath,
            annotation_text,
            "cv_mask",
            cv_metadata=structured_metadata,
            select_element_id=sel_id_obj,
            request_voice_annotation=True,
            voice_annotation_action=ACTION_CV_RESULT_SAVED,
            replace_image_path=prev_path if overwrite else None,
        )
        if entry is not None:
            _emit_result_persisted(panel, structured_metadata)
        return entry


def current_result_preview_qimage(
    panel,
    preferred: Optional[QImage] = None,
) -> Optional[QImage]:
    for candidate in (preferred, getattr(panel, "last_preview_qimg", None)):
        if isinstance(candidate, QImage) and not candidate.isNull():
            return candidate
    mask = getattr(panel, "last_mask", None)
    if mask is None:
        return None
    try:
        from screen_selector.cv.utils.roi import numpy_mask_to_qimage

        candidate = numpy_mask_to_qimage(mask)
        if isinstance(candidate, QImage) and not candidate.isNull():
            return candidate
    except Exception:
        logger.debug(
            "CV saver: failed to create an image-series preview from last_mask",
            exc_info=True,
        )
    return None


def save_preview_to_results(
    panel,
    preview_qimg: QImage | None,
    overwrite: bool = False,
    *,
    target_element=None,
    select_element_id=None,
    annotation: str = "",
    result_frame=None,
    replace_image_path: str | None = None,
):
    from screen_selector.cv.utils.selection_context_guard import (
        require_current_selection_context,
    )

    if not require_current_selection_context(
        panel,
        operation="save_preview_to_results",
        show_dialog=False,
    ):
        return None
    sel_id_obj = select_element_id
    if sel_id_obj is None:
        subject = getattr(
            getattr(panel.mw, "canvas_controller", None), "selection_subject", None
        )
        sel_id_obj = getattr(subject, "id", None)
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
    if preview_qimg is None:
        declared_output_kinds = tuple(
            output_state.get("declared_output_kinds") or ()
        )
        frame = _result_frame_for_persistence(panel, result_frame)
        if (
            not declared_output_kinds
            or frame is None
            or any(
                (frame.data.get("frame_transform_2d") if kind == "transform" else getattr(frame, kind, None)) is None
                for kind in declared_output_kinds
            )
        ):
            return None
    primary_output_kind = str(output_state.get("primary_output_kind") or "")
    if getattr(getattr(panel, "context_ports", None), "jobs", None) is not None:
        from .async_save import save_series_async
        return save_series_async(
            panel, series_kind="cv_result", primary_output_kind=primary_output_kind,
            preview=preview_qimg, result_frame=result_frame, overwrite=overwrite,
            annotation=annotation, replace_image_path=replace_image_path or "",
            target_element=target_element,
        )
    structured_metadata = _persist_cv_bundle_for_panel(
        panel,
        series_kind="cv_result",
        primary_output_kind=primary_output_kind,
        primary_preview_qimg=preview_qimg,
        result_frame=result_frame,
    )
    if structured_metadata is None:
        logger.error(
            "Refusing to add a CV result without its canonical source and "
            "spatial provenance bundle."
        )
        return None
    fpath = str(structured_metadata.get("primary_output_path") or "")
    logger.debug(f"CV: Result saved in bundle: {fpath}")
    element = target_element
    if element is None:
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
            annotation
            or structured_metadata.get("annotation_summary")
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
            cache = getattr(panel, "_auto_result_paths", None)
            if cache is None:
                cache = {}
                setattr(panel, "_auto_result_paths", cache)
            cache[sel_id_obj] = fpath
        entry = append_image_to_element_series(
            panel.mw,
            element,
            fpath,
            annotation_text,
            "cv_result",
            cv_metadata=structured_metadata,
            select_element_id=sel_id_obj,
            request_voice_annotation=True,
            voice_annotation_action=ACTION_CV_RESULT_SAVED,
            replace_image_path=(
                (replace_image_path or prev_path)
                if overwrite
                else replace_image_path
            ),
        )
        if entry is not None:
            _emit_result_persisted(panel, structured_metadata)
        return entry
    logger.warning(
        "CV result was persisted but not added to the info panel: "
        "target element is unavailable (selected=%r)",
        sel_id_obj,
    )
    return None
