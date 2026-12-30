"""
Handler for applying CV algorithms.

Contains the logic of the apply() method moved out of cv_panel.py
for better readability and code maintenance.
"""

from dataclasses import replace
from functools import partial
import hashlib
from typing import Optional, Any
import json
import numpy as np
from PySide6.QtGui import QPixmap, QImage
from PySide6.QtCore import QCoreApplication, Qt, QRectF
from PySide6.QtWidgets import QMessageBox

from screen_selector.cv.methods.core.types import (
    CVFrame,
    CVIssue,
    CVResultStatus,
    is_problem_status,
)
from screen_selector.cv.methods.text_ocr.settings_access import (
    text_ocr_settings_for_panel,
)
from screen_selector.cv.settings_access import cv_save_settings_for_panel
from screen_selector.cv.processing import run_mode_frame
from screen_selector.cv.async_ops.processing import (
    CVApplyPublication,
    CVApplyRequest,
    CVApplyWorkerResult,
    json_snapshot,
    readonly_image_snapshot,
    readonly_mask_snapshot,
)
from screen_selector.cv.async_ops.run_journal import record_refused_run
from screen_selector.cv.panel.constants import (
    ALGO_MODE_INVALID,
    get_current_algo_mode_key,
    get_current_algo_ui_mode,
    UI_MODE_PIPELINE_LINEAR,
    UI_MODE_SINGLE_METHOD,
    UI_MODE_INVALID,
)
from screen_selector.cv.widgets import clear_overlay
from screen_selector.cv.history import mark_context_current
from screen_selector.cv.segmentation import SEGMENTATION_CLICK_MODES
from screen_selector.cv.utils import get_logger, set_context, metrics
from runtime.agent_hosts.general_stop import general_stop
from runtime.qt_jobs import JobErrorCode, JobResult, JobStatus
from screen_selector.cv.panel.context_adapters import next_request_context
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.panel.roles import CVPanelRole
from screen_selector.selector.application.change_author import author_of_run, changing_as

logger = get_logger(__name__)

# Constants
NO_PROCESSING_MODE = "без обработки"
PREVIEW_DEFAULT_WIDTH = 400
PREVIEW_DEFAULT_HEIGHT = 300


def _notify_apply_terminal(
    panel,
    *,
    force_save: bool,
    live_preview: bool = False,
) -> None:
    callback = getattr(panel, "_on_cv_apply_terminal", None)
    if callable(callback):
        callback(
            force_save=bool(force_save),
            live_preview=bool(live_preview),
        )


def _capture_method_params(panel, mode: str) -> dict[str, Any]:
    if mode == "Pipeline":
        return {}
    editor = getattr(panel, "method_params_editor", None)
    if editor is None:
        raise RuntimeError("CV method parameters editor is unavailable.")
    editor.set_mode(mode)
    params = editor.get_params()
    if not isinstance(params, dict):
        raise TypeError("CV method parameters must be a dictionary.")
    return dict(params)


def _capture_pipeline_payloads(
    panel,
    *,
    mode: str,
    ui_mode: str,
) -> tuple[str, str]:
    if mode != "Pipeline":
        return "", ""
    editor = getattr(panel, "pipeline_editor", None)
    if editor is None:
        raise RuntimeError("CV pipeline editor is unavailable.")
    if ui_mode == "pipeline_graph":
        getter = getattr(editor, "get_runtime_graph_spec", None)
        if not callable(getter):
            raise RuntimeError("Processing graph snapshot port is unavailable.")
        from screen_selector.cv.pipeline.method_graph_ui.models import (
            serialize_graph_spec,
        )

        return "", json_snapshot(
            serialize_graph_spec(getter()),
            label="processing graph snapshot",
        )

    getter = getattr(editor, "get_spec", None)
    if not callable(getter):
        raise RuntimeError("CV linear pipeline snapshot port is unavailable.")
    from screen_selector.cv.pipeline.models import serialize_pipeline_spec

    return (
        json_snapshot(
            serialize_pipeline_spec(getter()),
            label="CV pipeline snapshot",
        ),
        "",
    )


def _linear_pipeline_preflight_frame(
    panel,
    *,
    mode: str,
    ui_mode: str,
) -> CVFrame | None:
    if mode != "Pipeline" or ui_mode != UI_MODE_PIPELINE_LINEAR:
        return None
    editor = getattr(panel, "pipeline_editor", None)
    getter = getattr(editor, "get_spec", None)
    if not callable(getter):
        raise RuntimeError("CV linear pipeline snapshot port is unavailable.")

    from screen_selector.cv.pipeline.compiler import compile_pipeline_spec

    plan = compile_pipeline_spec(getter())
    if plan.compatible and plan.operations:
        return None

    issue_code = str(plan.issue_code or "empty_pipeline")
    if not plan.operations and plan.compatible:
        message = QCoreApplication.translate(
            "CVPanelApplyHandler",
            "Цепочка не содержит включённых шагов. "
            "Добавьте или включите хотя бы один шаг.",
        )
        issue_code = "empty_pipeline"
    else:
        message = {
            "unknown_step": QCoreApplication.translate(
                "CVPanelApplyHandler",
                "Цепочка содержит неизвестную операцию.",
            ),
            "incompatible_step": QCoreApplication.translate(
                "CVPanelApplyHandler",
                "Цепочка содержит несовместимый шаг.",
            ),
            "terminal_sequence_invalid": QCoreApplication.translate(
                "CVPanelApplyHandler",
                "После завершающей операции нельзя выполнять следующие шаги цепочки.",
            ),
        }.get(
            issue_code,
            QCoreApplication.translate(
                "CVPanelApplyHandler",
                "Цепочка не готова к запуску.",
            ),
        )

    issue = CVIssue(
        message,
        status=CVResultStatus.USER_CONFIG_ERROR,
        code=issue_code,
        source=UI_MODE_PIPELINE_LINEAR,
    )
    metrics_map: dict[str, Any] = {
        "error": message,
        "runtime": UI_MODE_PIPELINE_LINEAR,
        "pipeline_stop_reason": issue_code,
    }
    plan_message = str(plan.issue_message or "").strip()
    if plan_message:
        metrics_map["issues"] = [plan_message]
    return CVFrame(
        metrics=metrics_map,
        status=issue.normalized_status(),
        issues=(issue,),
    )


def _normalized_dispatch_payloads(
    recipe,
    *,
    mode: str,
    params: dict[str, Any],
    pipeline_json: str,
    method_flow_json: str,
) -> tuple[dict[str, Any], str, str]:
    normalized_by_step = {
        step.step_id: dict(step.params)
        for node in recipe.nodes
        for step in node.steps
    }
    if mode != "Pipeline":
        effective = next(iter(normalized_by_step.values()), dict(params))
        return effective, pipeline_json, method_flow_json
    if pipeline_json:
        payload = json.loads(pipeline_json)
        for step in payload.get("steps", ()):
            step_id = str(step.get("id") or "")
            if step_id in normalized_by_step:
                step["params"] = normalized_by_step[step_id]
        pipeline_json = json_snapshot(payload, label="normalized CV pipeline snapshot")
    if method_flow_json:
        payload = json.loads(method_flow_json)
        for node in payload.get("nodes", ()):
            node_id = str(node.get("id") or "")
            if node_id in normalized_by_step:
                node["params"] = normalized_by_step[node_id]
        method_flow_json = json_snapshot(
            payload,
            label="normalized processing graph snapshot",
        )
    return {}, pipeline_json, method_flow_json


def _bind_recipe_dispatch_identity(
    recipe,
    *,
    mode: str,
    ui_mode: str,
    pipeline_runtime: str,
    pipeline_json: str,
    method_flow_json: str,
):
    bindings = {}
    for key, payload in (
        ("pipeline_json_sha256", pipeline_json),
        ("method_flow_json_sha256", method_flow_json),
    ):
        if payload:
            bindings[key] = hashlib.sha256(
                payload.encode("utf-8")
            ).hexdigest()
    return replace(
        recipe,
        execution_settings={
            **dict(recipe.execution_settings or {}),
            "dispatch_contract": {
                "mode": str(mode or ""),
                "ui_mode": str(ui_mode or ""),
                "pipeline_runtime": str(pipeline_runtime or ""),
            },
            "dispatch_payload_hashes": bindings,
        },
    )


def capture_apply_request(
    panel,
    *,
    input_snapshot: CVPanelInputSnapshot,
    mode: str,
    ui_mode: str,
    pipeline_runtime: str,
    force_save: bool,
    is_full_image: bool,
    show_warning_dialogs: bool,
    series_target_element_id: str = "",
    series_annotation: str = "",
    series_replace_image_path: str = "",
    save_mask_as_new: bool = False,
    execution_mode: str = "ui",
    point_prompt: tuple[float, float] | None = None,
    point_prompt_request: dict[str, Any] | None = None,
    params_override: dict[str, Any] | None = None,
    explicit_run: bool = False,
    method_flow_override=None,
) -> CVApplyRequest:
    ports = getattr(panel, "context_ports", None)
    if ports is None:
        raise RuntimeError("CV apply requires explicit panel context ports.")
    pipeline_json, method_flow_json = _capture_pipeline_payloads(
        panel,
        mode=mode,
        ui_mode=ui_mode,
    )
    if method_flow_override is not None:
        if mode != "Pipeline" or ui_mode != "pipeline_graph" or force_save:
            raise ValueError("A graph inspection override requires a transient graph request.")
        from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec
        pipeline_json = ""
        method_flow_json = json_snapshot(serialize_graph_spec(method_flow_override), label="graph inspection snapshot")
    context_getter = getattr(panel, "current_selection_context_token", None)
    context_token = context_getter() if callable(context_getter) else None
    context_revision = str(getattr(context_token, "stable_key", "") or "")
    live_preview = not (bool(force_save) or explicit_run is True)
    params = (
        dict(params_override)
        if params_override is not None
        else _capture_method_params(panel, mode)
    )
    settings_snapshot = ports.settings.worker_snapshot()
    from vision.sam.lifecycle import sam_settings_owner_key
    sam_owner_key = sam_settings_owner_key(ports.settings.parameter_store)
    execution_context = next_request_context(
        panel,
        source_revision=input_snapshot.source_revision,
        context_revision=input_snapshot.context_revision,
    )
    context_token = execution_context.context_token
    if (
        input_snapshot.source_revision != context_token.source_revision
        or input_snapshot.context_revision != context_token.context_revision
    ):
        raise ValueError("CV input revisions do not match the panel execution context")
    if (
        execution_context.role is CVPanelRole.PRESENTATION_FULL_IMAGE
        and not is_full_image
    ):
        raise ValueError("presentation CV panel accepts full-image requests only")
    recipe_capture = {
        "panel": panel,
        "input_snapshot": input_snapshot,
        "mode": mode,
        "ui_mode": ui_mode,
        "params": params,
        "pipeline_json": pipeline_json,
        "method_flow_json": method_flow_json,
        "settings_snapshot": settings_snapshot,
        "recipe_id": (
            f"{execution_context.owner_id}:"
            f"{execution_context.context_token.request_revision}"
        ),
        "presentation": (
            execution_context.role is CVPanelRole.PRESENTATION_FULL_IMAGE
        ),
    }
    recipe = ports.recipe.capture(**recipe_capture)
    authored_pipeline_json = pipeline_json
    authored_method_flow_json = method_flow_json
    effective_params, pipeline_json, method_flow_json = _normalized_dispatch_payloads(
        recipe,
        mode=mode,
        params=params,
        pipeline_json=pipeline_json,
        method_flow_json=method_flow_json,
    )
    if (
        pipeline_json != authored_pipeline_json
        or method_flow_json != authored_method_flow_json
    ):
        recipe = ports.recipe.capture(
            **{
                **recipe_capture,
                "pipeline_json": pipeline_json,
                "method_flow_json": method_flow_json,
            }
        )
        stable_params, stable_pipeline_json, stable_method_flow_json = (
            _normalized_dispatch_payloads(
                recipe,
                mode=mode,
                params=params,
                pipeline_json=pipeline_json,
                method_flow_json=method_flow_json,
            )
        )
        if (
            stable_pipeline_json != pipeline_json
            or stable_method_flow_json != method_flow_json
        ):
            raise RuntimeError("CV dispatch normalization did not converge.")
        effective_params = stable_params
    from screen_selector.cv.extension_policy import admit_recipe
    recipe = admit_recipe(panel, recipe)
    recipe = _bind_recipe_dispatch_identity(
        recipe,
        mode=mode,
        ui_mode=ui_mode,
        pipeline_runtime=pipeline_runtime,
        pipeline_json=pipeline_json,
        method_flow_json=method_flow_json,
    )
    input_token = input_snapshot.roi_input_token_payload()
    from screen_selector.selector.application.camera_calibration_source import calibration_binding_for_panel
    calibration_source = calibration_binding_for_panel(panel, input_snapshot=input_snapshot)
    if calibration_source is not None:
        recipe = replace(recipe, execution_settings={**dict(recipe.execution_settings or {}),
                                                    "calibration_source": calibration_source})
    normalized_execution_mode = str(execution_mode or "ui").strip().lower()
    if normalized_execution_mode == "point_prompt":
        if point_prompt is None or not point_prompt_request:
            raise ValueError(
                "Point-prompt apply capture requires a point and request metadata."
            )
        recipe = replace(
            recipe,
            execution_settings={
                **dict(recipe.execution_settings or {}),
                "point_prompt_request": dict(point_prompt_request),
            },
        )
    from screen_selector.cv.reference_assets import freeze_panel_references
    reference_images = freeze_panel_references(panel, effective_params)
    return CVApplyRequest(
        reference_images=reference_images,
        calibration_source_json=(json_snapshot(calibration_source, label="Calibration source") if calibration_source else ""),
        image=readonly_image_snapshot(input_snapshot.image),
        mode=mode,
        ui_mode=ui_mode,
        pipeline_runtime=pipeline_runtime,
        owner_id=execution_context.owner_id,
        execution_recipe_json=json_snapshot(
            recipe.to_dict(),
            label="CV execution recipe",
        ),
        execution_recipe_hash=recipe.recipe_hash,
        params_json=json_snapshot(
            effective_params,
            label="CV method parameters",
        ),
        settings_json=json_snapshot(settings_snapshot, label="CV settings snapshot"),
        sam_settings_owner_key=sam_owner_key,
        pipeline_json=pipeline_json,
        method_flow_json=method_flow_json,
        roi_rect=tuple(float(value) for value in input_snapshot.rect),
        force_save=bool(force_save),
        is_full_image=bool(is_full_image),
        live_preview=live_preview,
        show_warning_dialogs=bool(show_warning_dialogs),
        auto_save_on_apply=bool(getattr(panel, "_auto_save_on_apply", True)),
        context_revision=context_revision,
        input_token_json=(
            json_snapshot(
                input_token,
                label="CV ROI input token",
            )
            if input_token
            else ""
        ),
        roi_shape_mask=readonly_mask_snapshot(input_snapshot.roi_shape_mask),
        series_target_element_id=str(series_target_element_id or ""),
        series_annotation=str(series_annotation or ""),
        series_replace_image_path=str(series_replace_image_path or ""),
        save_mask_as_new=bool(save_mask_as_new),
        execution_mode=normalized_execution_mode,
        cv_app_mode=recipe.cv_mode,
        point_prompt=(
            tuple(float(value) for value in point_prompt)
            if point_prompt is not None
            else None
        ),
        point_prompt_request_json=(
            json_snapshot(
                point_prompt_request,
                label="Point-prompt candidate request",
            )
            if point_prompt_request
            else ""
        ),
    )


def _numpy_image_to_qimage(image: Any) -> Optional[QImage]:
    if not isinstance(image, np.ndarray) or image.size == 0:
        return None
    try:
        import cv2

        if image.ndim == 2:
            rgb = cv2.cvtColor(image, cv2.COLOR_GRAY2RGB)
            height, width = rgb.shape[:2]
            return QImage(
                rgb.data,
                width,
                height,
                width * 3,
                QImage.Format.Format_RGB888,
            ).copy()
        if image.ndim == 3 and image.shape[2] == 3:
            rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
            height, width = rgb.shape[:2]
            return QImage(
                rgb.data,
                width,
                height,
                width * 3,
                QImage.Format.Format_RGB888,
            ).copy()
        if image.ndim == 3 and image.shape[2] == 4:
            # CV frames use OpenCV channel ordering.  A four-channel frame is
            # therefore BGRA, while QImage.Format_RGBA8888 expects RGBA.
            # Passing the buffer through unchanged swaps red and blue when a
            # presentation editor is opened after a BGRA-producing method.
            rgba = cv2.cvtColor(image, cv2.COLOR_BGRA2RGBA)
            height, width = image.shape[:2]
            return QImage(
                rgba.data,
                width,
                height,
                width * 4,
                QImage.Format.Format_RGBA8888,
            ).copy()
    except Exception:
        logger.debug("ApplyHandler: failed to convert numpy image to QImage", exc_info=True)
    return None


def _remember_accepted_apply_identity(panel, request: CVApplyRequest, recipe) -> None:
    """Freeze the exact recipe and dispatch payloads that produced the result."""

    panel._last_execution_recipe_graph = recipe.to_dict()
    panel._last_execution_recipe_hash = recipe.recipe_hash
    panel._last_applied_pipeline_json = str(request.pipeline_json or "")
    panel._last_applied_method_flow_json = str(request.method_flow_json or "")
    panel._last_roi_input_token = request.roi_input_token()
    panel._last_roi_shape_mask = (
        np.array(request.roi_shape_mask, copy=True)
        if request.roi_shape_mask is not None
        else None
    )


def _complete_apply_job(panel, result, request, author):
    from screen_selector.cv.async_ops.original_target import release_request_guard, report_job_outcome
    try:
        with changing_as(author):
            publication = _handle_apply_job_result(panel, result, request)
        if request.persistence_admission is not None:
            if not publication.accepted:
                policy = getattr(panel, "automatic_compute", None)
                if policy is not None:
                    frame = getattr(getattr(result, "value", None), "frame", None)
                    failed = (result.status is JobStatus.FAILED or
                              frame is not None and is_problem_status(frame.normalized_status()))
                    policy.notify_completed(request, "error" if failed else "stale", False)
            report_job_outcome(panel, result, element_id=request.persistence_admission.target.element_id,
                               accepted=publication.accepted)
        return publication
    finally:
        release_request_guard(panel, request)


def _handle_apply_job_result(
    panel, result: JobResult, submitted_request: CVApplyRequest
) -> CVApplyPublication:
    admission = submitted_request.persistence_admission
    policy = getattr(panel, "automatic_compute", None)
    if general_stop().active() and submitted_request.initiator == "agent":
        if policy is not None and admission is None:  # with an admission the caller tells the policy
            policy.notify_completed(submitted_request, "stale", False)
        logger.info("CV result of an agent discarded: the person has stopped all agents")
        return CVApplyPublication(False, "agents_stopped")
    if admission is not None:
        return _publish_original_target_result(panel, result, submitted_request)
    # Geometry previews deliberately keep the committed revision unchanged.
    # A completion delivered by a confirmation dialog's nested event loop must
    # not publish old geometry results (or replace the object being edited).
    if getattr(panel, "_selection_context_status", "") == "editing":
        if policy is not None:
            policy.notify_completed(submitted_request, "stale", False)
        logger.info("CV result discarded during an unfinished geometry edit")
        return CVApplyPublication(False, "geometry_editing")
    if policy is not None and not policy.accepts_result(submitted_request):
        policy.notify_completed(submitted_request, "discarded", False)
        logger.info("Superseded automatic CV result discarded")
        return CVApplyPublication(False, "superseded")
    active_request = getattr(result, "value", None)
    if result.status is JobStatus.CANCELLED:
        if policy is not None:
            policy.notify_completed(submitted_request, "discarded", False)
        logger.info(
            "CV apply job cancelled: %s", result.error.message if result.error else ""
        )
        return CVApplyPublication(False, "cancelled")
    if result.status is JobStatus.STALE:
        if policy is not None:
            policy.notify_completed(submitted_request, "discarded", False)
        message = QCoreApplication.translate(
            "CVPanelApplyHandler",
            "Результат CV отброшен: выбранная область или источник изменились во время обработки.",
        )
        logger.warning(
            "CV apply stale result rejected job_id=%s", result.request.job_id
        )
        _set_metrics_label_safely(panel, message, reason="stale_result")
        return CVApplyPublication(False, "source_changed")
    if result.status is not JobStatus.SUCCEEDED or not isinstance(
        active_request,
        CVApplyWorkerResult,
    ):
        error = result.error
        message = str(error.message if error is not None else "Invalid CV job result")
        code = error.code if error is not None else JobErrorCode.EXECUTION_FAILED
        logger.error("CV apply job failed code=%s message=%s", code.value, message)
        request = submitted_request
        mode = request.mode
        frame = _build_apply_exception_frame(
            panel,
            mode=mode,
            ui_mode=request.ui_mode,
            pipeline_runtime=request.pipeline_runtime,
            force_save=request.force_save,
            stage="background_job",
            exc=RuntimeError(message),
        )
        if policy is not None:
            policy.notify_completed(submitted_request, "error", False)
        finalize_apply(
            panel,
            frame,
            mode,
            force_save=request.force_save,
            show_warning_dialogs=request.show_warning_dialogs,
        )
        return CVApplyPublication(False, "worker_failed")

    request = active_request.request
    from .result_observation import input_matches_current, remember_accepted_result

    if not input_matches_current(panel, request.roi_input_token()):
        if policy is not None:
            policy.notify_completed(submitted_request, "stale", False)
        return CVApplyPublication(False, "input_material_changed")
    recipe = request.execution_recipe()
    if active_request.execution_recipe_hash != recipe.recipe_hash:
        raise RuntimeError("CV worker result recipe identity changed")
    frame = active_request.frame
    automatic = getattr(panel, "automatic_compute", None)
    if automatic is not None and frame.normalized_status() in {
        CVResultStatus.OK,
        CVResultStatus.OK_EMPTY,
    }:
        automatic.record(request, active_request.duration_ms)
    _remember_accepted_apply_identity(panel, request, recipe)
    panel.last_roi = np.array(request.image, copy=True)
    panel.last_roi_rect = request.rect()
    if request.mode == "Pipeline":
        panel._pipeline_frame = frame
        panel._pipeline_step_previews = list(active_request.pipeline_trace)
    from ..pipeline.result_identity import publish_apply_identity
    publish_apply_identity(panel, request, result.request.job_id, frame)
    is_presentation = (
        getattr(getattr(panel, "execution_context", None), "role", None)
        is CVPanelRole.PRESENTATION_FULL_IMAGE
    )
    if request.is_full_image and not is_presentation:
        panel._full_image_metrics = dict(frame.metrics or {})
        if frame.mask is not None:
            panel._full_image_processor.store_full_mask(
                frame.mask,
                frame.contours,
                request.mode,
            )
    previous_auto_save = bool(getattr(panel, "_auto_save_on_apply", True))
    panel._auto_save_on_apply = request.auto_save_on_apply
    try:
        if not is_presentation:
            mark_context_current(panel)
        finalize_apply(
            panel,
            frame,
            request.mode,
            force_save=request.force_save,
            show_warning_dialogs=request.show_warning_dialogs,
            series_target_element_id=request.series_target_element_id,
            series_annotation=request.series_annotation,
            series_replace_image_path=request.series_replace_image_path,
            save_mask_as_new=request.save_mask_as_new,
        )
    except Exception as exc:
        logger.exception("ApplyHandler: background finalize_apply failed")
        _surface_apply_exception_fallback(
            panel,
            mode=request.mode,
            ui_mode=request.ui_mode,
            pipeline_runtime=request.pipeline_runtime,
            force_save=request.force_save,
            stage="finalize_apply",
            exc=exc,
            show_warning_dialogs=request.show_warning_dialogs,
        )
        if automatic is not None:
            automatic.notify_completed(request, "ready", request.force_save)
        return CVApplyPublication(False, "finalize_failed", message=_format_exception_summary(exc))
    finally:
        panel._auto_save_on_apply = previous_auto_save
    ports = getattr(panel, "context_ports", None)
    if ports is not None:
        ports.result.publish(active_request)
    remember_accepted_result(panel, request, result)
    metrics.record(f"apply_{request.mode}", active_request.duration_ms)
    logger.info(
        "CV worker completed; result applied on UI thread mode=%s duration_ms=%.2f",
        request.mode,
        active_request.duration_ms,
    )
    _notify_apply_terminal(
        panel,
        force_save=request.force_save,
        live_preview=request.live_preview,
    )
    if automatic is not None:
        # Emit only after result persistence/final UI publication completed.
        # Batch advancement is queued by the lifecycle controller, so the
        # scheduler callback and its save receipt have fully unwound first.
        automatic.notify_completed(request, "ready", False)
    return CVApplyPublication(True, "published", active_request.execution_recipe_hash)


def _publish_original_target_result(panel, result, request):
    """Accept saved evidence on its captured owner before any panel projection."""
    from screen_selector.cv.async_ops.original_target import request_guard, editor_identity
    from screen_selector.selector.application.background_cv_publication import publish_background_cv_result
    from screen_selector.cv.results.cv_saver import _emit_result_persisted
    worker = getattr(result, "value", None)
    if result.status is not JobStatus.SUCCEEDED or not isinstance(worker, CVApplyWorkerResult):
        return CVApplyPublication(False, result.status.value)
    if is_problem_status(worker.frame.normalized_status()):
        return CVApplyPublication(False, "execution_failed_frame")
    guard = request_guard(panel, request)
    try:
        if guard is None:
            raise ValueError("Original CV target admission was released")
        guard.validate()
        if worker.request is not request or worker.prepared_bundle is None:
            raise ValueError("CV result has no verified saved bundle")
        admission = request.persistence_admission
        publish_background_cv_result(
            panel.mw, frozen=admission, request=request, result=worker,
            validate_target=guard.validate, prepared=worker.prepared_bundle,
            replace_image_path=admission.replace_image_path,
            annotation=request.series_annotation,
            clear_transient_state=False,
        )
        _emit_result_persisted(panel, worker.prepared_bundle.metadata)
    except (ValueError, RuntimeError) as exc:
        logger.warning("CV original-target publication rejected: %s", exc)
        return CVApplyPublication(False, str(exc))
    if (panel.current_selection_context_token().stable_key == request.context_revision
            and editor_identity(panel) == admission.target.editor_before_json):
        # Saved already. Projection may update only the unchanged active editor.
        projected = replace(request, persistence_admission=None, auto_save_on_apply=False,
                            automatic_revision=(-1 if not request.automatic else request.automatic_revision))
        projected_result = replace(result, value=replace(worker, request=projected))
        projection = _handle_apply_job_result(panel, projected_result, projected)
        if projection.accepted:
            # The projection's manual sentinel bypasses only its scheduling
            # admission. Observation must retain the saved request's revision.
            from .result_observation import remember_accepted_result
            remember_accepted_result(panel, request, result)
    else:
        automatic = getattr(panel, "automatic_compute", None)
        if automatic is not None:
            automatic.notify_completed(request, "ready", True)
    return CVApplyPublication(True, "published", request.execution_recipe_hash)


def _format_exception_summary(exc: Exception) -> str:
    message = str(exc or "").strip()
    if message:
        return f"{type(exc).__name__}: {message}"
    return type(exc).__name__


def _append_metric_message(metrics_map: dict[str, Any], key: str, message: str) -> None:
    text = str(message or "").strip()
    if not text:
        return
    existing = list(metrics_map.get(key, []) or [])
    if text not in existing:
        existing.append(text)
    metrics_map[key] = existing


def _build_apply_exception_frame(
    panel,
    *,
    mode: str,
    ui_mode: str,
    pipeline_runtime: str,
    force_save: bool,
    stage: str,
    exc: Exception,
) -> CVFrame:
    summary = _format_exception_summary(exc)
    error_text = QCoreApplication.translate('CVPanelApplyHandler', "Ошибка применения CV на этапе {}: {}").format(
        str(stage or "processing"), summary
    )
    metrics_map: dict[str, Any] = {
        "error": error_text,
        "exception_type": type(exc).__name__,
        "exception_message": str(exc or ""),
        "failed_stage": str(stage or ""),
        "ui_mode": str(ui_mode or ""),
        "pipeline_runtime": str(pipeline_runtime or ""),
        "force_save": bool(force_save),
    }
    issue = CVIssue(
        f"{stage}: {summary}",
        status=CVResultStatus.RUNTIME_ERROR,
        code="apply_exception",
        source=str(stage or ""),
    )
    _append_metric_message(metrics_map, "issues", issue.message)
    return CVFrame(
        metrics=metrics_map,
        status=issue.normalized_status(),
        issues=(issue,),
    )


def _build_apply_exception_details(
    *,
    mode: str,
    ui_mode: str,
    pipeline_runtime: str,
    force_save: bool,
    stage: str,
    exc: Exception,
) -> str:
    lines = [
        f"mode={mode}",
        f"ui_mode={ui_mode}",
        f"pipeline_runtime={pipeline_runtime}",
        f"force_save={bool(force_save)}",
        f"failed_stage={stage}",
        f"exception_type={type(exc).__name__}",
        f"exception_message={str(exc or '')}",
    ]
    return "\n".join(lines)


def _surface_apply_exception_fallback(
    panel,
    *,
    mode: str,
    ui_mode: str,
    pipeline_runtime: str,
    force_save: bool,
    stage: str,
    exc: Exception,
    show_warning_dialogs: bool,
) -> None:
    frame = _build_apply_exception_frame(
        panel,
        mode=mode,
        ui_mode=ui_mode,
        pipeline_runtime=pipeline_runtime,
        force_save=force_save,
        stage=stage,
        exc=exc,
    )
    _set_last_frame_outputs(panel, frame)
    _clear_preview_safely(panel, reason="apply_exception")
    _refresh_outputs_bar_safely(panel, reason="apply_exception")
    try:
        clear_overlay(panel)
    except Exception as overlay_exc:
        logger.warning(
            "ApplyHandler: failed to clear overlay while surfacing apply exception",
            exc_info=overlay_exc,
        )
    _set_metrics_label_safely(
        panel,
        str(frame.metrics.get("error") or QCoreApplication.translate('CVPanelApplyHandler', "Ошибка применения CV.")),
        reason="apply_exception",
    )
    _show_apply_warning_dialog(
        panel,
        title=QCoreApplication.translate('CVPanelApplyHandler', "Ошибка применения CV"),
        text=str(frame.metrics.get("error") or QCoreApplication.translate('CVPanelApplyHandler', "Ошибка применения CV.")),
        details=_build_apply_exception_details(
            mode=mode,
            ui_mode=ui_mode,
            pipeline_runtime=pipeline_runtime,
            force_save=force_save,
            stage=stage,
            exc=exc,
        ),
        show_dialog=show_warning_dialogs,
    )
    _emit_result_ready(panel, frame)
    panel._params_dirty = False


def _frame_has_meaningful_result(frame: CVFrame) -> bool:
    if frame is None:
        return False
    metrics_map = dict(getattr(frame, "metrics", {}) or {})
    error_text = str(metrics_map.get("error") or "").strip()
    status = frame.normalized_status()
    # Empty declared outputs are still successful typed results. In particular,
    # an AI method's "none" decision must be persisted rather than discarded.
    if not error_text and not is_problem_status(status) and any(
        value is not None for value in (frame.mask, frame.contours, frame.detections,
                                        frame.elements, frame.text, frame.values)
    ):
        return True
    has_mask = frame.mask is not None and bool(np.any(frame.mask))
    has_contours = bool(frame.contours)
    has_detections = frame.detections is not None
    has_elements = frame.elements is not None
    has_text = frame.text not in (None, "")
    has_preview = frame.preview_qimg is not None
    if (error_text or is_problem_status(status)) and not any(
        (
            has_mask,
            has_contours,
            has_detections,
            has_elements,
            has_text,
        )
    ):
        return False
    return any(
        (
            has_mask,
            has_contours,
            has_detections,
            has_elements,
            has_text,
            has_preview,
        )
    )


def _build_result_ready_payload(
    panel, frame: Optional[CVFrame] = None
) -> dict[str, Any]:
    metrics = getattr(panel, "last_metrics", None)
    roi_input_token = dict(getattr(panel, "_last_roi_input_token", {}) or {})
    payload = {
        "mask": getattr(panel, "last_mask", None),
        "contours": getattr(panel, "last_contours", None),
        "detections": getattr(panel, "last_detections", None),
        "elements": getattr(panel, "last_elements", None),
        "values": getattr(panel, "last_values", None),
        "text": getattr(panel, "last_text", None),
        "metrics": dict(metrics or {}),
        "execution_recipe_graph": dict(
            getattr(panel, "_last_execution_recipe_graph", {}) or {}
        ),
        "execution_recipe_hash": str(
            getattr(panel, "_last_execution_recipe_hash", "") or ""
        ),
        "roi_input_token": roi_input_token,
    }
    placement = roi_input_token.get("capture_timeline_placement")
    if isinstance(placement, dict):
        payload["timeline_placement"] = dict(placement)
    if frame is not None:
        payload["frame"] = frame
        payload["preview_qimg"] = getattr(frame, "preview_qimg", None)
        frame_metrics = dict(getattr(frame, "metrics", {}) or {})
        payload["result_kind"] = frame_metrics.get("cv_result_kind", "")
        payload["save_requested"] = frame_metrics.get("cv_save_requested", False)
    return payload


def _set_result_preview(panel, frame, pixmap):
    """Publish the bitmap and its identity together; an old bitmap is never relabelled."""
    from ..pipeline.result_identity import ResultDisplay, displayed_publication
    from ..widgets.result_preview_label import ResultPreviewLabel
    panel.preview.setPixmap(pixmap)
    if dict(getattr(frame, "metrics", {}) or {}).get("cv_result_kind") in {"live_preview", "explicit_transient"}:
        panel.preview.setToolTip(QCoreApplication.translate(
            "CVPanelApplyHandler", "Временный результат предосмотра. Результат в проекте не сохранён."
        ))
    else:
        panel.preview.setToolTip("")
    publication = displayed_publication(panel)
    if isinstance(getattr(panel, "preview", None), ResultPreviewLabel) and publication is not None and frame is getattr(panel, "_result_publication_frame", None):
        if not pixmap.isNull():
            panel.preview.result_display = ResultDisplay(publication, "result", "preview", "", "preview")


def _emit_result_ready(panel, frame: Optional[CVFrame] = None) -> None:
    try:
        panel.result_ready.emit(_build_result_ready_payload(panel, frame))
    except Exception as exc:
        logger.debug(f"ApplyHandler: result_ready.emit error: {exc}")


def _set_last_frame_outputs(panel, frame: CVFrame) -> None:
    panel._last_result_frame = frame.clone()
    from .depth_result import refresh_depth_result
    refresh_depth_result(panel)
    panel.last_mask = frame.mask
    panel.last_contours = frame.contours
    panel.last_detections = getattr(frame, "detections", None)
    panel.last_elements = getattr(frame, "elements", None)
    panel.last_values = getattr(frame, "values", None)
    panel.last_text = getattr(frame, "text", None)
    panel.last_metrics = frame.metrics_with_status()
    panel.last_preview_qimg = frame.preview_qimg
    if frame is getattr(panel, "_result_publication_frame", None):
        panel._result_publication_mask = panel.last_mask
        panel._result_publication_roi = panel.last_roi
    else:
        panel._result_publication = None
        panel._result_publication_trace = None


def _first_frame_issue_message(frame: Optional[CVFrame]) -> str:
    if frame is None:
        return ""
    for issue in frame.normalized_issues():
        message = str(issue.message or "").strip()
        if message:
            return message
    return ""


def _build_structured_result_label(panel, mode: str, frame: CVFrame) -> str:
    base = _build_spatial_text_result_label(panel, mode, frame)
    if frame.values is None:
        return base
    from ..pipeline.method_graph_ui.graph_runtime import _describe_payload
    value_summary = _describe_payload("values", frame.values)["summary"]
    if any(value is not None for value in (frame.detections, frame.elements, frame.text)):
        return f"{base}; {value_summary}"
    return value_summary


def _build_spatial_text_result_label(panel, mode: str, frame: CVFrame) -> str:
    if getattr(frame, "detections", None) is not None:
        detections = frame.detections
        if isinstance(detections, dict):
            objects = detections.get("objects")
            classes = detections.get("classes")
            if objects is not None:
                base = QCoreApplication.translate('CVPanelApplyHandler', "Найдено объектов: {}").format(objects)
                if classes is not None:
                    return base + QCoreApplication.translate('CVPanelApplyHandler', "; классов: {}").format(classes)
                return base
        try:
            return QCoreApplication.translate('CVPanelApplyHandler', "Найдено объектов: {}").format(len(detections))
        except Exception as exc:
            logger.debug(
                "ApplyHandler: failed to summarize detections payload", exc_info=exc
            )
            return QCoreApplication.translate('CVPanelApplyHandler', "Получены детекции")
    if getattr(frame, "elements", None) is not None:
        elements = frame.elements
        if isinstance(elements, dict) and isinstance(elements.get("elements"), list):
            return QCoreApplication.translate('CVPanelApplyHandler', "Найдено элементов: {}").format(
                len(elements.get("elements") or [])
            )
        try:
            return QCoreApplication.translate('CVPanelApplyHandler', "Найдено элементов: {}").format(len(elements))
        except Exception as exc:
            logger.debug(
                "ApplyHandler: failed to summarize elements payload", exc_info=exc
            )
            return QCoreApplication.translate('CVPanelApplyHandler', "Получены элементы")
    text_value = getattr(frame, "text", None)
    if text_value not in (None, ""):
        text = str(text_value or "").strip()
        if text:
            preview = text[:80]
            if len(text) > 80:
                preview = preview.rstrip() + "..."
            return QCoreApplication.translate('CVPanelApplyHandler', "Распознан текст: {}").format(preview)
        return QCoreApplication.translate('CVPanelApplyHandler', "Распознан текст")
    return QCoreApplication.translate('CVPanelApplyHandler', "Результат получен")


def _build_no_visible_result_label(panel, mode: str, frame: Optional[CVFrame]) -> str:
    metrics_map = dict(getattr(frame, "metrics", {}) or {})
    error_text = str(metrics_map.get("error") or "").strip()
    if error_text:
        if mode == "Text / OCR" and "tesseract" in error_text.lower():
            return QCoreApplication.translate('CVPanelApplyHandler',
                "Tesseract OCR не найден. Установите Tesseract или укажите путь к tesseract.exe в настройках OCR."
            )
        return error_text
    issue_text = _first_frame_issue_message(frame)
    if issue_text:
        return issue_text
    warnings = list(metrics_map.get("warnings", []) or [])
    for warning in warnings:
        warning_text = str(warning or "").strip()
        if warning_text:
            return warning_text
    if str(metrics_map.get("runtime") or "") == "advanced_method_flow":
        return QCoreApplication.translate('CVPanelApplyHandler',
            "Граф не вернул видимых результатов. Проверьте, что хотя бы один узел операции выполнился и его выход подключён к узлу «Выход результата»."
        )
    return QCoreApplication.translate(
        "ApplyHandler", "Алгоритм не вернул видимых результатов."
    )


def _build_apply_warning_details(
    panel, mode: str, frame: Optional[CVFrame]
) -> str | None:
    metrics_map = dict(getattr(frame, "metrics", {}) or {})
    error_text = str(metrics_map.get("error") or "").strip()
    details: list[str] = []
    if mode == "Text / OCR" and "tesseract" in error_text.lower():
        tesseract_path = text_ocr_settings_for_panel(panel).tesseract_path
        details.append(QCoreApplication.translate('CVPanelApplyHandler', "Проверьте настройку OCR и доступность tesseract.exe."))
        details.append(
            QCoreApplication.translate('CVPanelApplyHandler', "Текущий путь к Tesseract: {}").format(
                tesseract_path or QCoreApplication.translate('CVPanelApplyHandler', "не задан")
            )
        )
        details.append(QCoreApplication.translate('CVPanelApplyHandler', "Раздел настроек: Настройки компьютерного зрения -> OCR."))
    for issue in list(metrics_map.get("issues", []) or []):
        issue_text = str(issue or "").strip()
        if issue_text:
            details.append(issue_text)
    for issue in frame.normalized_issues() if frame is not None else ():
        issue_text = str(issue.message or "").strip()
        if issue_text and issue_text not in details:
            details.append(issue_text)
    for warning in list(metrics_map.get("warnings", []) or []):
        warning_text = str(warning or "").strip()
        if warning_text:
            details.append(warning_text)
    return "\n".join(details) if details else None


def _scale_preview_pixmap(panel, qimg: QImage) -> QPixmap:
    """
    Scales a QImage for display in the preview.
    """
    if qimg is None:
        return None
    width = panel.preview.width() or PREVIEW_DEFAULT_WIDTH
    height = panel.preview.height() or PREVIEW_DEFAULT_HEIGHT
    return QPixmap.fromImage(qimg).scaled(
        width,
        height,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def _show_apply_warning_dialog(
    panel,
    *,
    title: str,
    text: str,
    details: str | None = None,
    show_dialog: bool,
    action_label: str | None = None,
    action_callback=None,
) -> None:
    if not show_dialog:
        return
    try:
        box = QMessageBox(panel)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(title)
        box.setText(text)
        if details:
            box.setDetailedText(details)
        action_button = None
        if action_label and callable(action_callback):
            action_button = box.addButton(
                action_label, QMessageBox.ButtonRole.ActionRole
            )
        box.addButton(QMessageBox.StandardButton.Ok)
        from ui_common.non_blocking_dialogs import show_non_blocking_action_message

        show_non_blocking_action_message(
            box, {action_button: action_callback} if action_button is not None else {}
        )
    except Exception as exc:
        logger.debug(f"ApplyHandler: failed to show warning dialog: {exc}")


def _open_cv_settings_from_warning(panel) -> None:
    try:
        from screen_selector.cv.auto_tune.ui import open_auto_tune_settings

        open_auto_tune_settings(panel)
    except Exception as exc:
        logger.debug(
            f"ApplyHandler: failed to open CV settings from warning dialog: {exc}"
        )


def _refresh_outputs_bar_safely(panel, *, reason: str) -> None:
    try:
        from screen_selector.cv.panel import segmentation as cvp_segmentation

        cvp_segmentation.refresh_selected_outputs_bar(panel)
    except Exception as exc:
        logger.debug(
            "ApplyHandler: failed to refresh outputs bar (%s): %s", reason, exc
        )


def _clear_preview_safely(panel, *, reason: str) -> None:
    try:
        panel.preview.clear()
    except Exception as exc:
        logger.debug("ApplyHandler: failed to clear preview (%s): %s", reason, exc)


def _set_metrics_label_safely(panel, text: str, *, reason: str) -> None:
    try:
        panel.metrics_label.setText(text)
    except Exception as exc:
        logger.debug("ApplyHandler: failed to set metrics label (%s): %s", reason, exc)


def handle_no_processing_mode(panel) -> bool:
    """
    Handles the "no processing" mode.

    Returns:
        True if the mode was handled (apply must be interrupted)
    """
    panel.last_mask = None
    panel.last_contours = None
    panel.last_detections = None
    panel.last_elements = None
    panel.last_values = None
    panel.last_text = None
    panel._last_result_frame = None
    from .depth_result import refresh_depth_result
    refresh_depth_result(panel)
    panel._clear_full_image_data()
    try:
        panel.metrics_label.clear()
        panel.preview.clear()
    except Exception as e:
        logger.debug(f"handle_no_processing_mode: Error clearing the UI: {e}")
    _refresh_outputs_bar_safely(panel, reason="no_processing_mode")
    try:
        clear_overlay(panel)
    except Exception as e:
        logger.debug(f"handle_no_processing_mode: Error clearing the overlay: {e}")
    return True


def handle_segmentation_click_mode(panel, roi_selected, mode: str) -> bool:
    """
    Handles segmentation modes with selection by click.

    Returns:
        True if apply must be interrupted (waiting for a click)
    """
    if mode not in SEGMENTATION_CLICK_MODES:
        return False

    if panel._full_image_mask is None:
        return False

    if roi_selected is not None:
        # The user is trying to select an ROI — warn that they need to click on an object
        logger.info(
            "ApplyHandler: For segmentation algorithms, click on an object to cut it out"
        )
        if mode == "Text / OCR":
            panel.metrics_label.setText(QCoreApplication.translate('CVPanelApplyHandler', "Кликните на рамку слова для выбора"))
        else:
            panel.metrics_label.setText(QCoreApplication.translate('CVPanelApplyHandler', "Кликните на объект для вырезки"))
        return True

    # If no ROI is selected and a full mask already exists, do nothing
    if panel._full_image_mode == mode:
        logger.debug("ApplyHandler: The full mask already exists, waiting for a click on a segment")
        return True

    return False


def process_full_image(panel, mode: str, force_save: bool) -> CVFrame:
    """
    Processes the full image.

    Returns:
        CVFrame
    """
    ports = getattr(panel, "context_ports", None)
    snapshot = ports.input.capture_full_image(panel) if ports is not None else None
    if snapshot is None:
        logger.warning("ApplyHandler.process_full_image: No image to process")
        return CVFrame()

    roi = snapshot.image
    rect = QRectF(*snapshot.rect)

    logger.debug(
        "ApplyHandler (FULL IMAGE): mode=%s size=%sx%s",
        mode,
        roi.shape[1],
        roi.shape[0],
    )

    panel.last_roi = roi
    panel.last_roi_rect = rect

    # Run the algorithm on the full image
    frame = run_mode_frame(panel, roi, force_save=force_save)
    try:
        panel._full_image_metrics = dict(frame.metrics or {})
    except Exception as exc:
        logger.debug("ApplyHandler: failed to snapshot full-image metrics: %s", exc)
        panel._full_image_metrics = None

    if frame.mask is not None:
        # Save the full mask via ImageProcessor
        panel._full_image_processor.store_full_mask(frame.mask, frame.contours, mode)

    return frame


def process_roi(panel, roi_selected, roi_rect, mode: str, force_save: bool) -> CVFrame:
    """
    Processes only the selected ROI.

    Returns:
        CVFrame
    """
    if roi_selected is None:
        return CVFrame()

    logger.debug(
        f"ApplyHandler (ROI): mode={mode} rect=({roi_rect.x()},{roi_rect.y()},{roi_rect.width()},{roi_rect.height()})"
    )

    panel.last_roi = roi_selected
    panel.last_roi_rect = roi_rect

    # Run the algorithm on the ROI only
    return run_mode_frame(panel, roi_selected, force_save=force_save)


def finalize_apply(
    panel,
    frame: CVFrame,
    mode: str,
    force_save: bool = False,
    show_warning_dialogs: bool = False,
    series_target_element_id: str = "",
    series_annotation: str = "",
    series_replace_image_path: str = "",
    save_mask_as_new: bool = False,
):
    """
    Finishes apply: updates the UI and saves the results.

    Args:
        force_save: If True, save the result; otherwise only update the transient preview.
    """
    if not _frame_has_meaningful_result(frame):
        logger.warning(
            "ApplyHandler: frame has no visible outputs for mode=%s error=%s warnings=%s",
            mode,
            dict(getattr(frame, "metrics", {}) or {}).get("error"),
            list(dict(getattr(frame, "metrics", {}) or {}).get("warnings", []) or []),
        )
        _set_last_frame_outputs(panel, frame)
        _clear_preview_safely(panel, reason="empty_result")
        _refresh_outputs_bar_safely(panel, reason="empty_result")
        try:
            clear_overlay(panel)
        except Exception as exc:
            logger.debug(
                f"finalize_apply: failed to clear overlay after empty result: {exc}"
            )
        _set_metrics_label_safely(
            panel,
            _build_no_visible_result_label(panel, mode, frame),
            reason="empty_result",
        )
        if mode == "Pipeline" or dict(getattr(frame, "metrics", {}) or {}).get("error"):
            metrics_map = dict(getattr(frame, "metrics", {}) or {})
            error_text = str(metrics_map.get("error") or "").strip().lower()
            is_ocr_tesseract_missing = (
                mode == "Text / OCR" and "tesseract" in error_text
            )
            method_action_label = method_action_callback = None
            if mode == "Seg-YOLO":
                from screen_selector.cv.methods.seg_yolo.method import yolo_error_action

                method_action_label, method_action_callback = yolo_error_action(
                    panel, error_text
                )
            elif mode == "OmniParser":
                from screen_selector.cv.methods.omniparser.method import omniparser_error_action

                method_action_label, method_action_callback = omniparser_error_action(
                    panel, error_text
                )
            _show_apply_warning_dialog(
                panel,
                title=QCoreApplication.translate('CVPanelApplyHandler', "CV результат не получен"),
                text=_build_no_visible_result_label(panel, mode, frame),
                details=_build_apply_warning_details(panel, mode, frame),
                show_dialog=show_warning_dialogs,
                action_label=(
                    QCoreApplication.translate('CVPanelApplyHandler', "Открыть настройки CV")
                    if is_ocr_tesseract_missing
                    else method_action_label
                ),
                action_callback=(
                    (lambda panel=panel: _open_cv_settings_from_warning(panel))
                    if is_ocr_tesseract_missing
                    else method_action_callback
                ),
            )
        _emit_result_ready(panel, frame)
        return

    _set_last_frame_outputs(panel, frame)
    output_flags = {
        "mask": panel.last_mask is not None,
        "contours": bool(panel.last_contours),
        "detections": panel.last_detections is not None,
        "elements": panel.last_elements is not None,
        "text": panel.last_text not in (None, ""),
        "preview": frame.preview_qimg is not None,
    }
    log_message = "ApplyHandler: mode=%s outputs mask=%s contours=%s detections=%s elements=%s text=%s preview=%s"
    log_args = (
        mode,
        output_flags["mask"],
        output_flags["contours"],
        output_flags["detections"],
        output_flags["elements"],
        output_flags["text"],
        output_flags["preview"],
    )
    if (
        output_flags["detections"] or output_flags["elements"] or output_flags["text"]
    ) and not output_flags["mask"]:
        logger.info(log_message, *log_args)
    else:
        logger.debug(log_message, *log_args)

    try:
        panel._segment_colors = {}
    except Exception as e:
        logger.debug(f"finalize_apply: Error resetting segment colors: {e}")

    # Update the preview
    pixmap = _scale_preview_pixmap(panel, frame.preview_qimg)
    if pixmap is not None:
        _set_result_preview(panel, frame, pixmap)
    elif frame.mask is None:
        _clear_preview_safely(panel, reason="finalize_apply_no_mask")
    _refresh_outputs_bar_safely(panel, reason="finalize_apply")

    # Build the metrics label
    label = panel._format_metrics_label(mode)

    # For segmentation modes that use a click, add a hint
    if (
        mode in SEGMENTATION_CLICK_MODES
        and frame.contours
        and panel.apply_to_full_image_chk.isChecked()
        and getattr(panel, "panel_role", CVPanelRole.MAIN_ROI) is CVPanelRole.MAIN_ROI
    ):
        count = len(frame.contours)
        if mode == "Text / OCR":
            label = QCoreApplication.translate('CVPanelApplyHandler', "Найдено слов: {}. Кликните на рамку для выбора.").format(count)
        else:
            label = QCoreApplication.translate('CVPanelApplyHandler', "Найдено объектов: %1. Кликните на объект для выбора.").replace(
                "%1", str(count)
            )

    if label:
        if frame.values is not None:
            from ..pipeline.method_graph_ui.graph_runtime import _describe_payload
            label += "; " + _describe_payload("values", frame.values)["summary"]
        panel.metrics_label.setText(label)
    elif _frame_has_meaningful_result(frame):
        panel.metrics_label.setText(_build_structured_result_label(panel, mode, frame))

    _emit_result_ready(panel, frame)

    # Update the overlay
    if frame.preview_qimg is None and frame.mask is None and not frame.contours:
        clear_overlay(panel)
    else:
        panel._update_overlay_for_roi()

    # Saving is determined by the intent of the call, not by the state of a UI flag:
    # explicit apply passes force_save=True, any auto-recalculation passes False.
    should_save = bool(force_save)

    if getattr(panel, "_auto_save_on_apply", True) and should_save:
        if mode == "Text / OCR" and panel.apply_to_full_image_chk.isChecked():
            panel._params_dirty = False
            return
        try:

            from screen_selector.cv.results.cv_saver import (
                current_result_preview_qimage,
                save_mask_to_results,
                save_preview_to_results,
            )

            save_settings = cv_save_settings_for_panel(panel)
            save_ocr_images = False
            if mode == "Text / OCR":
                try:
                    mpe = getattr(panel, "method_params_editor", None)
                    if mpe is None:
                        save_ocr_images = save_settings.save_ocr_images
                    else:
                        mpe.set_mode(mode)
                        params = mpe.get_params()
                        if "save_image_to_results" in (params or {}):
                            save_ocr_images = bool(
                                params.get("save_image_to_results", False)
                            )
                        else:
                            save_ocr_images = save_settings.save_ocr_images
                except Exception as exc:
                    logger.warning(
                        "ApplyHandler: failed to resolve OCR save_image_to_results flag",
                        exc_info=exc,
                    )
                    save_ocr_images = save_settings.save_ocr_images
            if save_mask_as_new and panel.last_mask is not None:
                save_mask_to_results(
                    panel,
                    overwrite=False,
                    result_frame=frame,
                )
            elif mode != "Text / OCR" or save_ocr_images or series_target_element_id:
                qimg_to_save = current_result_preview_qimage(
                    panel,
                    frame.preview_qimg,
                )
                if mode == "Text / OCR":
                    qimg_to_save = _numpy_image_to_qimage(
                        getattr(panel, "last_roi", None)
                    )
                has_structured_output = any(value is not None for value in (
                    frame.text, frame.contours, frame.detections, frame.elements, frame.values,
                )) and not is_problem_status(frame.normalized_status())
                if qimg_to_save is not None or has_structured_output:
                    target_element = None
                    if series_target_element_id:
                        manager = getattr(
                            getattr(panel, "mw", None),
                            "selection_manager",
                            None,
                        )
                        getter = getattr(manager, "get_element_by_id", None)
                        if callable(getter):
                            target_element = getter(series_target_element_id)
                    save_preview_to_results(
                        panel,
                        qimg_to_save,
                        overwrite=not bool(series_target_element_id),
                        target_element=target_element,
                        select_element_id=series_target_element_id or None,
                        annotation=series_annotation,
                        result_frame=frame,
                        replace_image_path=series_replace_image_path or None,
                    )

        except Exception as exc:
            logger.exception("ApplyHandler: CV artifact auto-save failed")
            _show_apply_warning_dialog(
                panel,
                title=QCoreApplication.translate('CVPanelApplyHandler', "Ошибка применения CV"),
                text=QCoreApplication.translate('CVPanelApplyHandler', "Ошибка применения CV."),
                details=str(exc),
                show_dialog=show_warning_dialogs,
            )

    panel._params_dirty = False


def execute_apply(
    panel,
    force_save: bool = True,
    show_warning_dialogs: bool | None = None,
    *,
    series_target_element_id: str = "",
    series_annotation: str = "",
    series_replace_image_path: str = "",
    save_mask_as_new: bool = False,
    automatic: bool = False,
    explicit_run: bool = False,
    initiator: str = "user",
):
    """
    Main apply function — called from cv_panel.apply().

    Args:
        force_save: If True, save the mask after processing.
                    Defaults to True for explicit apply() calls.
        initiator: Who asked for this run: "user", "agent" or "automatic".
    """
    trials = getattr(panel, "frame_trials", None)
    if trials is not None:
        if trials.editable:
            trials.rerun()
            return
        if trials.is_running or (trials.viewing and (automatic or not explicit_run and not force_save)):
            return
        if trials.viewing:
            trials.leave_preview()
    from screen_selector.program_mode_runtime import program_mode_projection_error
    projection_error = program_mode_projection_error(panel)
    if automatic or not force_save and explicit_run is not True:
        initiator = "automatic"
    if projection_error:
        message = QCoreApplication.translate(
            'CVPanelApplyHandler', "Запуск CV заблокирован: режим программы не восстановлен. {reason}"
        ).format(reason=projection_error)
        record_refused_run(panel, "program_mode_projection_failed", message, initiator=initiator)
        _set_metrics_label_safely(panel, message, reason="program_mode_projection_failed")
        _show_apply_warning_dialog(
            panel, title=QCoreApplication.translate('CVPanelApplyHandler', "Режим программы не восстановлен"),
            text=message, show_dialog=bool(show_warning_dialogs),
        )
        return
    from ..variant_lab.editor_scope import dispatch_scoped_apply
    if dispatch_scoped_apply(panel):
        if initiator == "agent":  # The person sees the preview of the open variant instead.
            record_refused_run(panel, "variant_open", "A variant of the method is open: Apply previews the variant.",
                               initiator=initiator)
        return
    mode = get_current_algo_mode_key(panel)
    ui_mode = ""
    pipeline_runtime = ""
    try:
        ui_mode = str(get_current_algo_ui_mode(panel) or "")
    except Exception as exc:
        logger.debug("ApplyHandler: failed to resolve current ui_mode: %s", exc)
        ui_mode = ""
    try:
        workspace = getattr(panel, "pipeline_editor", None)
        runtime_getter = getattr(workspace, "get_runtime_mode_key", None)
        pipeline_runtime = (
            str(runtime_getter() or "") if callable(runtime_getter) else ""
        )
    except Exception as exc:
        logger.debug("ApplyHandler: failed to resolve pipeline runtime mode: %s", exc)
        pipeline_runtime = ""
    show_warning_dialogs = (
        bool(force_save) if show_warning_dialogs is None else bool(show_warning_dialogs)
    )
    is_live_preview = not (bool(force_save) or explicit_run is True)

    # Set the logging context
    set_context(mode=mode)
    logger.info(
        "ApplyHandler: execute_apply ui_mode=%s mode=%s pipeline_runtime=%s force_save=%s live_preview=%s apply_to_full=%s",
        ui_mode,
        mode,
        pipeline_runtime,
        force_save,
        is_live_preview,
        bool(
            getattr(panel, "apply_to_full_image_chk", None)
            and panel.apply_to_full_image_chk.isChecked()
        ),
    )

    # Handle the "no processing" mode
    series_target_element_id = str(series_target_element_id or "")
    series_annotation = str(series_annotation or "")
    series_replace_image_path = str(series_replace_image_path or "")

    if mode == NO_PROCESSING_MODE:
        ports = getattr(panel, "context_ports", None)
        if ports is None:
            raise RuntimeError("CV panel input port is unavailable.")
        is_presentation = (
            getattr(getattr(panel, "execution_context", None), "role", None)
            is CVPanelRole.PRESENTATION_FULL_IMAGE
        )
        if series_target_element_id:
            input_snapshot = ports.input.capture_selected_roi(panel)
            if input_snapshot is None:
                message = QCoreApplication.translate('CVPanelApplyHandler', "Не удалось получить текущий вырез выбранной рамки.")
                _set_metrics_label_safely(panel, message, reason="series_roi_missing")
                _show_apply_warning_dialog(
                    panel,
                    title=QCoreApplication.translate('CVPanelApplyHandler', "Текущий вид недоступен"),
                    text=message,
                    show_dialog=show_warning_dialogs,
                )
                return
            preview_qimg = _numpy_image_to_qimage(input_snapshot.image)
            if preview_qimg is None:
                raise RuntimeError("Failed to convert the current ROI to an image.")
            panel.last_roi = input_snapshot.image
            panel.last_roi_rect = QRectF(*input_snapshot.rect)
            if not is_presentation:
                mark_context_current(panel)
            finalize_apply(
                panel,
                CVFrame(
                    preview_qimg=preview_qimg,
                    metrics={"unprocessed_series_capture": True},
                ),
                mode,
                force_save=True,
                show_warning_dialogs=show_warning_dialogs,
                series_target_element_id=series_target_element_id,
                series_annotation=series_annotation,
                series_replace_image_path=series_replace_image_path,
            )
            _notify_apply_terminal(
                panel,
                force_save=True,
                live_preview=is_live_preview,
            )
            return
        if is_presentation:
            input_snapshot = ports.input.capture_full_image(panel)
            if input_snapshot is None:
                raise RuntimeError("Presentation material is unavailable.")
            preview_qimg = _numpy_image_to_qimage(input_snapshot.image)
            panel.last_roi = np.array(input_snapshot.image, copy=True)
            panel.last_roi_rect = QRectF(*input_snapshot.rect)
            finalize_apply(
                panel,
                CVFrame(
                    preview_qimg=preview_qimg,
                    metrics={"identity_presentation": True},
                ),
                mode,
                force_save=False,
                show_warning_dialogs=show_warning_dialogs,
            )
            _notify_apply_terminal(
                panel,
                force_save=False,
                live_preview=is_live_preview,
            )
            return
        handle_no_processing_mode(panel)
        _notify_apply_terminal(
            panel,
            force_save=force_save,
            live_preview=is_live_preview,
        )
        return

    refused = partial(record_refused_run, panel, mode=mode, ui_mode=ui_mode, initiator=initiator)
    if ui_mode == UI_MODE_INVALID or mode == ALGO_MODE_INVALID:
        message = QCoreApplication.translate('CVPanelApplyHandler', "Выбран некорректный режим обработки. Проверьте список режимов.")
        logger.error(
            "ApplyHandler: invalid mode state ui_mode=%s mode=%s pipeline_runtime=%s",
            ui_mode,
            mode,
            pipeline_runtime,
        )
        refused("invalid_mode", message)
        _set_metrics_label_safely(panel, message, reason="invalid_mode")
        _show_apply_warning_dialog(
            panel,
            title=QCoreApplication.translate('CVPanelApplyHandler', "Некорректный режим CV"),
            text=message,
            details=f"ui_mode={ui_mode}\nmode={mode}\npipeline_runtime={pipeline_runtime}",
            show_dialog=show_warning_dialogs,
        )
        return

    if ui_mode == UI_MODE_SINGLE_METHOD:
        from screen_selector.cv.methods.core.registry import get_method
        from screen_selector.cv.settings_access import cv_method_catalog_mode_for_panel

        catalog_mode = cv_method_catalog_mode_for_panel(
            panel, context="CVPanelApplyHandler.single_method"
        )
        if catalog_mode is None or get_method(mode, cv_mode=catalog_mode) is None:
            message = QCoreApplication.translate(
                'CVPanelApplyHandler',
                "Операция «{method}» недоступна в текущем режиме. Выберите замену или вернитесь к исходному режиму.",
            ).format(method=mode)
            refused("method_unavailable", message)
            _set_metrics_label_safely(panel, message, reason="method_unavailable")
            _show_apply_warning_dialog(
                panel,
                title=QCoreApplication.translate('CVPanelApplyHandler', "Операция недоступна"),
                text=message,
                details=f"method={mode}",
                show_dialog=show_warning_dialogs,
            )
            return

    submitted = False
    try:
        ports = getattr(panel, "context_ports", None)
        if ports is None:
            raise RuntimeError("CV apply input port is unavailable.")
        preflight_frame = _linear_pipeline_preflight_frame(
            panel,
            mode=mode,
            ui_mode=ui_mode,
        )
        if preflight_frame is not None:
            issue = preflight_frame.issue_data()[0]
            logger.info(
                "ApplyHandler: linear pipeline execution skipped by preflight code=%s",
                issue["code"],
            )
            refused(issue["code"], issue["message"])
            finalize_apply(
                panel,
                preflight_frame,
                mode,
                force_save=force_save,
                show_warning_dialogs=False,
            )
            panel._params_dirty = False
            _notify_apply_terminal(
                panel,
                force_save=force_save,
                live_preview=is_live_preview,
            )
            return
        apply_to_full = bool(
            panel.apply_to_full_image_chk.isChecked()
            and not series_target_element_id
        )

        prepare_saved_input = getattr(ports, "prepare_saved_input", None)
        from ui_common.interaction_policy import is_simplified_mode

        if (
            automatic
            and force_save
            and ui_mode != UI_MODE_INVALID
            and mode != ALGO_MODE_INVALID
            and callable(prepare_saved_input)
            and is_simplified_mode(ports.settings.parameter_store)
            and not prepare_saved_input(panel)
        ):
            # Publication changed the input context. Its new debounce captures
            # the authoritative source; this invocation cannot freeze old pixels.
            return

        is_presentation = (
            getattr(getattr(panel, "execution_context", None), "role", None)
            is CVPanelRole.PRESENTATION_FULL_IMAGE
        )
        selected_snapshot = (
            None if is_presentation else ports.input.capture_selected_roi(panel)
        )
        roi_selected = (
            selected_snapshot.image if selected_snapshot is not None else None
        )
        roi_error = getattr(panel, "last_roi_error", {}) or {}
        roi_error_code = str(roi_error.get("code") or "")
        if roi_error_code and roi_error_code != "selected_element_missing":
            message = str(
                roi_error.get("message")
                or QCoreApplication.translate('CVPanelApplyHandler', "Нужен реальный источник изображения для CV-обработки.")
            )
            refused(roi_error_code, message)
            _set_metrics_label_safely(panel, message, reason=roi_error_code)
            _show_apply_warning_dialog(
                panel,
                title=QCoreApplication.translate('CVPanelApplyHandler', "CV недоступен для geometry-only области"),
                text=message,
                details=f"reason={roi_error_code}",
                show_dialog=show_warning_dialogs,
            )
            logger.warning("ApplyHandler: apply blocked by ROI diagnostic code=%s", roi_error_code)
            return

        if apply_to_full:
            # Check segmentation modes that use a click
            if handle_segmentation_click_mode(panel, roi_selected, mode):
                refused("waiting_for_click", "The whole image is processed already: a click takes an object from it.")
                return

            # A full-image Apply owns a fresh full-source request. A cached mask
            # cannot be relabelled as a selected crop with the old recipe/token.
            input_snapshot = ports.input.capture_full_image(panel)
            if input_snapshot is None:
                raise RuntimeError("A real source image is required for full-image CV.")
            is_full_image = True
        else:
            if selected_snapshot is None:
                refused("region_missing", "No region is selected.")
                frame = CVFrame()
                finalize_apply(
                    panel,
                    frame,
                    mode,
                    force_save=force_save,
                    show_warning_dialogs=show_warning_dialogs,
                )
                _notify_apply_terminal(
                    panel,
                    force_save=force_save,
                    live_preview=is_live_preview,
                )
                return
            input_snapshot = selected_snapshot
            is_full_image = False

        request = capture_apply_request(
            panel,
            input_snapshot=input_snapshot,
            mode=mode,
            ui_mode=ui_mode,
            pipeline_runtime=pipeline_runtime,
            force_save=force_save,
            is_full_image=is_full_image,
            show_warning_dialogs=show_warning_dialogs,
            series_target_element_id=series_target_element_id,
            series_annotation=series_annotation,
            series_replace_image_path=series_replace_image_path,
            save_mask_as_new=save_mask_as_new,
            explicit_run=explicit_run,
        )
        coordinator = ports.jobs
        if coordinator is None:
            raise RuntimeError("CV background job coordinator is unavailable.")
        policy = getattr(panel, "automatic_compute", None)
        request = replace(request, automatic=bool(automatic), initiator=initiator)
        if policy is not None:
            request = replace(request, automatic_revision=policy.revision)
        if policy is not None and not policy.admit(request, automatic=automatic):
            return
        if (policy is not None and not request.automatic
                and request.force_save and not request.live_preview):
            # A manual Apply authors the selected object's operation. Merely
            # running or deferring a transient draft never grants that right.
            policy.authored_apply.emit(request)
        from screen_selector.cv.async_ops.original_target import capture_apply_persistence, release_request_guard
        request = capture_apply_persistence(panel, request, input_snapshot)
        author = author_of_run(initiator)
        # From here on the job owner records the outcome of this run.
        submitted = True
        accepted = coordinator.submit(
            request,
            lambda result: _complete_apply_job(panel, result, request, author),
        )
        if accepted and policy is not None:
            policy.notify_submitted(request)
        if not accepted:
            release_request_guard(panel, request)
            message = QCoreApplication.translate(
                "CVPanelApplyHandler",
                "CV обработка уже выполняется. Дождитесь завершения или отмените её.",
            )
            logger.warning("Manual CV apply rejected by overlap backpressure")
            _set_metrics_label_safely(panel, message, reason="job_overlap")
            _show_apply_warning_dialog(
                panel,
                title=QCoreApplication.translate(
                    "CVPanelApplyHandler",
                    "CV обработка занята",
                ),
                text=message,
                show_dialog=show_warning_dialogs,
            )
        return
    except Exception as exc:
        logger.exception(
            "ApplyHandler: execute_apply failed before finalize_apply mode=%s ui_mode=%s pipeline_runtime=%s",
            mode,
            ui_mode,
            pipeline_runtime,
        )
        if not submitted:
            refused("launch_failed", _format_exception_summary(exc))
        frame = _build_apply_exception_frame(
            panel,
            mode=mode,
            ui_mode=ui_mode,
            pipeline_runtime=pipeline_runtime,
            force_save=force_save,
            stage="processing",
            exc=exc,
        )
        try:
            finalize_apply(
                panel,
                frame,
                mode,
                force_save=force_save,
                show_warning_dialogs=show_warning_dialogs,
            )
        except Exception:
            logger.exception(
                "ApplyHandler: failed to surface processing exception via finalize_apply"
            )
            _surface_apply_exception_fallback(
                panel,
                mode=mode,
                ui_mode=ui_mode,
                pipeline_runtime=pipeline_runtime,
                force_save=force_save,
                stage="processing",
                exc=exc,
                show_warning_dialogs=show_warning_dialogs,
            )
        return
