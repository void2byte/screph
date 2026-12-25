"""
Integration of history with CVPanel.

Contains functions for initializing and using
processing history in the CV panel.
"""

from typing import Dict, Any
import copy
import json
import cv2
from screen_selector.cv.contracts import CVPanelLike
import numpy as np
from PySide6.QtCore import QCoreApplication, QRectF, QT_TRANSLATE_NOOP, Qt
from PySide6.QtGui import QImage, QPixmap

from .manager import HistoryManager, HistoryState
from .widgets import HistoryToolbar
from screen_selector.shared.selection_context import SelectionContextToken
from ..panel.constants import get_current_algo_mode_key, set_current_algo_mode
from ..utils import get_logger

logger = get_logger(__name__)

def _set_translated_metrics_status(
    panel: CVPanelLike,
    source: str,
    *,
    context: str = "CVHistoryIntegration",
    **values: object,
) -> None:
    translated = QCoreApplication.translate(context, source)
    rendered = translated.format(**values) if values else translated
    panel.metrics_label.setText(rendered)
    panel._metrics_translation_state = (source, dict(values), rendered, context)


def retranslate_metrics_status(panel: CVPanelLike) -> bool:
    """Retranslate a still-visible semantic status without replaying CV state."""
    state = getattr(panel, "_metrics_translation_state", None)
    if not isinstance(state, tuple) or len(state) != 4:
        return False
    source, values, previous_rendered, context = state
    if panel.metrics_label.text() != previous_rendered:
        panel._metrics_translation_state = None
        return False
    _set_translated_metrics_status(panel, str(source), context=context, **dict(values or {}))
    return True


def init_history(panel: CVPanelLike, max_size: int = 20) -> None:
    """
    Initializes history for the panel.

    Args:
        panel: CVPanel to initialize
        max_size: Maximum history size
    """
    panel._history_manager = HistoryManager(max_size=max_size)
    panel._history_toolbar = HistoryToolbar(panel._history_manager, panel)

    # Connect signals
    panel._history_manager.state_restored.connect(
        lambda state: _restore_state(panel, state)
    )
    panel._history_toolbar.undo_requested.connect(
        lambda: _move_unified_or_legacy(panel, "previous")
    )
    panel._history_toolbar.redo_requested.connect(
        lambda: _move_unified_or_legacy(panel, "next")
    )
    panel._history_toolbar.state_selected.connect(
        lambda state_id: _move_unified_or_legacy(panel, "to", state_id)
    )

    logger.debug("History initialized")


def _move_unified_or_legacy(
    panel: CVPanelLike,
    direction: str,
    state_id: str = "",
) -> None:
    adapter = getattr(panel, "_unified_history_adapter", None)
    router = getattr(getattr(panel, "mw", None), "undo_router", None)
    if adapter is not None and router is not None:
        if direction == "previous":
            router.move_previous(key=adapter.key)
            return
        if direction == "next":
            router.move_next(key=adapter.key)
            return
        router.move_to(str(state_id), key=adapter.key)
        return
    if direction == "previous":
        panel._history_manager.undo()
    elif direction == "next":
        panel._history_manager.redo()
    else:
        panel._history_manager.jump_to(str(state_id))


def save_to_history(panel: CVPanelLike, preview_qimg=None) -> None:
    """
    Save the current state to history.

    Args:
        panel: CVPanel
        preview_qimg: QImage for the thumbnail (optional)
    """
    if not hasattr(panel, "_history_manager"):
        return

    state = capture_history_state(panel, preview_qimg)
    panel._history_manager.push(state)
    _set_context_status(panel, "current", "")
    logger.debug(f"Saved to history: {state.display_name}")


def capture_history_state(panel: CVPanelLike, preview_qimg=None, *, exact_draft: bool = False) -> HistoryState:
    """Capture a detached checkpoint without changing history or its redo branch."""

    canvas = getattr(getattr(panel, "mw", None), "canvas_controller", None)
    subject = getattr(canvas, "selection_subject", None)
    selection_element_id = str(getattr(subject, "id", "") or "")
    roi_rect = _serialize_roi_rect(getattr(panel, "last_roi_rect", None))
    pipeline_spec, graph_spec, pipeline_runtime_mode = _snapshot_pipeline_state(panel, prefer_accepted=not exact_draft)
    pipeline_step_previews = _clone_pipeline_trace(
        getattr(panel, "_pipeline_step_previews", None)
    )
    pipeline_frame = _clone_pipeline_frame(getattr(panel, "_pipeline_frame", None))
    result_frame = _clone_pipeline_frame(getattr(panel, "_last_result_frame", None))
    context_token = _current_selection_context(panel, selection_element_id)
    execution_recipe, execution_recipe_hash = _validated_execution_recipe(
        getattr(panel, "_last_execution_recipe_graph", {}),
        getattr(panel, "_last_execution_recipe_hash", ""),
    )

    if preview_qimg is None:
        preview_qimg = _current_preview_image(panel)

    # Create a state
    state = HistoryState(
        mode=get_current_algo_mode_key(panel),
        parameters=_get_panel_parameters(panel, synchronize_method=not exact_draft),
        mask=panel.last_mask.copy() if panel.last_mask is not None else None,
        contours=(
            [c.copy() for c in panel.last_contours] if panel.last_contours else None
        ),
        metrics=(
            getattr(panel, "last_metrics", {}).copy()
            if hasattr(panel, "last_metrics")
            else {}
        ),
        selection_element_id=selection_element_id,
        roi_rect=roi_rect,
        roi_image=(
            panel.last_roi.copy()
            if isinstance(getattr(panel, "last_roi", None), np.ndarray)
            else None
        ),
        preview_image=(
            preview_qimg.copy()
            if isinstance(preview_qimg, QImage) and not preview_qimg.isNull()
            else None
        ),
        pipeline_spec=pipeline_spec,
        graph_spec=graph_spec,
        pipeline_runtime_mode=pipeline_runtime_mode,
        pipeline_step_previews=pipeline_step_previews,
        result_publication=getattr(panel, "_result_publication", None),
        pipeline_frame=pipeline_frame,
        result_frame=result_frame,
        detections=copy.deepcopy(getattr(panel, "last_detections", None)),
        elements=copy.deepcopy(getattr(panel, "last_elements", None)),
        values=copy.deepcopy(getattr(panel, "last_values", None)),
        text=copy.deepcopy(getattr(panel, "last_text", None)),
        context_token=context_token.to_dict(),
        input_provenance=copy.deepcopy(
            dict(getattr(panel, "_last_roi_input_token", {}) or {})
        ),
        roi_shape_mask=(
            np.array(panel._last_roi_shape_mask, copy=True)
            if isinstance(getattr(panel, "_last_roi_shape_mask", None), np.ndarray)
            else None
        ),
        execution_recipe=execution_recipe,
        execution_recipe_hash=execution_recipe_hash,
    )

    # Create a thumbnail
    if preview_qimg is not None:
        state.create_thumbnail(preview_qimg)

    return state


def _get_panel_parameters(panel: CVPanelLike, *, synchronize_method: bool = True) -> Dict[str, Any]:
    """Get the current panel parameters."""
    params = {}

    editor = getattr(panel, "method_params_editor", None)
    if editor:
        try:
            if synchronize_method:
                editor.set_mode(get_current_algo_mode_key(panel))
            params["__method_params"] = editor.get_params()
        except Exception:
            params["__method_params"] = {}

    numeric_attrs = [
        "alpha_slider",
        "color_r",
        "color_g",
        "color_b",
        "stroke_width",
        "dH",
        "dS",
        "dV",
    ]

    for attr in numeric_attrs:
        widget = getattr(panel, attr, None)
        if widget is not None and hasattr(widget, "value"):
            params[attr] = widget.value()

    # Checkboxes
    checkbox_attrs = [
        "apply_to_full_image_chk",
        "auto_recalculate_result_chk",
        "show_overlay_chk",
        "fill_overlay_chk",
        "per_segment_color_chk",
    ]

    for attr in checkbox_attrs:
        widget = getattr(panel, attr, None)
        if widget is not None and hasattr(widget, "isChecked"):
            params[attr] = widget.isChecked()

    return params


def _set_panel_parameters(panel: CVPanelLike, params: Dict[str, Any]) -> None:
    """Set the panel parameters."""
    for attr, value in params.items():
        if attr == "__method_params":
            editor = getattr(panel, "method_params_editor", None)
            if editor and isinstance(value, dict):
                try:
                    editor.set_mode(get_current_algo_mode_key(panel))
                    editor.update_params(value)
                except Exception:
                    pass
            continue
        widget = getattr(panel, attr, None)
        if widget is None:
            continue

        try:
            if hasattr(widget, "setValue"):
                widget.blockSignals(True)
                widget.setValue(value)
                widget.blockSignals(False)
            elif hasattr(widget, "setChecked"):
                widget.blockSignals(True)
                widget.setChecked(value)
                widget.blockSignals(False)
        except Exception as e:
            logger.warning(f"Failed to set {attr}: {e}")


def _restore_state(panel: CVPanelLike, state: HistoryState) -> None:
    """Restore a state from history."""
    logger.debug(f"Restoring state: {state.display_name}")

    try:
        set_current_algo_mode(panel, state.mode)
    except Exception as exc:
        logger.warning("Failed to restore CV mode %s: %s", state.mode, exc)

    pipeline_error = _restore_pipeline_state(panel, state)

    # Restore the parameters
    _set_panel_parameters(panel, state.parameters)

    # Restore the results
    panel.last_mask = state.mask.copy() if state.mask is not None else None
    panel.last_contours = [c.copy() for c in state.contours] if state.contours else None
    panel.last_detections = copy.deepcopy(state.detections)
    panel.last_elements = copy.deepcopy(state.elements)
    panel.last_values = copy.deepcopy(state.values)
    panel.last_text = copy.deepcopy(state.text)
    panel._pipeline_step_previews = _clone_pipeline_trace(state.pipeline_step_previews)
    panel._result_publication = state.result_publication
    panel._result_publication_trace = panel._pipeline_step_previews
    panel._pipeline_frame = _clone_pipeline_frame(state.pipeline_frame)
    panel._last_result_frame = _clone_pipeline_frame(state.result_frame)
    from ..panel.depth_result import refresh_depth_result
    refresh_depth_result(panel)
    panel.last_roi = state.roi_image.copy() if state.roi_image is not None else None
    panel._result_publication_mask = panel.last_mask
    panel._result_publication_roi = panel.last_roi
    panel.last_roi_rect = (
        QRectF(*state.roi_rect) if state.roi_rect is not None else None
    )
    panel._last_roi_input_token = copy.deepcopy(
        dict(getattr(state, "input_provenance", {}) or {})
    )
    panel._last_roi_shape_mask = (
        np.array(state.roi_shape_mask, copy=True)
        if isinstance(getattr(state, "roi_shape_mask", None), np.ndarray)
        else None
    )
    recipe_lineage_valid = True
    try:
        (
            panel._last_execution_recipe_graph,
            panel._last_execution_recipe_hash,
        ) = _validated_execution_recipe(
            getattr(state, "execution_recipe", {}),
            getattr(state, "execution_recipe_hash", ""),
        )
    except (TypeError, ValueError) as exc:
        recipe_lineage_valid = False
        panel._last_execution_recipe_graph = {}
        panel._last_execution_recipe_hash = ""
        logger.error("Rejected invalid CV history recipe lineage: %s", exc)
    panel._last_applied_pipeline_json = ""
    panel._last_applied_method_flow_json = ""
    if recipe_lineage_valid and panel._last_execution_recipe_graph:
        from screen_selector.cv.async_ops.processing import json_snapshot

        recipe_settings = dict(
            panel._last_execution_recipe_graph.get("execution_settings") or {}
        )
        dispatch_hashes = dict(recipe_settings.get("dispatch_payload_hashes") or {})
        if dispatch_hashes.get("pipeline_json_sha256") and state.pipeline_spec:
            panel._last_applied_pipeline_json = json_snapshot(
                state.pipeline_spec,
                label="CV history linear pipeline snapshot",
            )
        if dispatch_hashes.get("method_flow_json_sha256") and state.graph_spec:
            panel._last_applied_method_flow_json = json_snapshot(
                state.graph_spec,
                label="CV history method-flow snapshot",
            )
    if hasattr(panel, "last_metrics"):
        panel.last_metrics = state.metrics.copy()

    # Update the UI
    if recipe_lineage_valid:
        try:
            from ..panel.overlay import update_overlay_for_roi

            update_overlay_for_roi(panel)
        except Exception as e:
            logger.warning(f"Failed to update overlay: {e}")

    # Update the preview
    preview_image = state.preview_image
    if preview_image is not None and not preview_image.isNull():
        _set_preview_image(panel, preview_image)
    elif state.thumbnail is not None:
        panel.preview.setPixmap(
            state.thumbnail.scaled(
                panel.preview.width() or 200,
                panel.preview.height() or 150,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    try:
        from ..panel.segmentation import refresh_selected_outputs_bar

        refresh_selected_outputs_bar(
            panel,
            mode=state.mode,
            params=dict(state.parameters.get("__method_params") or {}),
        )
    except Exception as exc:
        logger.warning("Failed to restore CV output selector: %s", exc)

    from ..pipeline.result_identity import ResultDisplay, displayed_publication
    from ..widgets.result_preview_label import ResultPreviewLabel
    publication = displayed_publication(panel)
    if publication is not None and isinstance(panel.preview, ResultPreviewLabel) and (preview_image is not None or state.thumbnail is not None):
        panel.preview.result_display = ResultDisplay(publication, "result", "preview", "", "preview")
    _refresh_pipeline_previews(panel)

    if pipeline_error:
        _set_translated_metrics_status(
            panel,
            QT_TRANSLATE_NOOP(
                "CVHistoryIntegration",
                "Не удалось полностью восстановить CV-процесс: {error}",
            ),
            error=pipeline_error,
        )
    else:
        try:
            panel.metrics_label.setText(panel._format_metrics_label(state.mode))
        except Exception as exc:
            logger.debug("Failed to restore CV metrics label: %s", exc)


def _validated_execution_recipe(
    payload: object,
    expected_hash: object,
) -> tuple[Dict[str, Any], str]:
    recipe_payload = copy.deepcopy(dict(payload or {}))
    normalized_hash = str(expected_hash or "")
    if not recipe_payload:
        if normalized_hash:
            raise ValueError("execution recipe hash exists without a recipe graph")
        return {}, ""
    from screen_selector.cv.result_store.execution_recipe import (
        CVExecutionRecipeGraph,
    )

    recipe = CVExecutionRecipeGraph.from_dict(recipe_payload)
    if not normalized_hash or normalized_hash != recipe.recipe_hash:
        raise ValueError("execution recipe graph/hash mismatch")
    return recipe.to_dict(), recipe.recipe_hash


def sync_to_selected_element(
    panel: CVPanelLike,
    element_id: str | None,
    *,
    stale_policy: str | None = None,
    preserve_cv_draft: bool = False,
) -> bool:
    """Project the selected object's analysis history without executing CV."""

    previous = bool(
        getattr(panel, "_restoring_selection_analysis_state", False)
    )
    panel._restoring_selection_analysis_state = True
    try:
        if preserve_cv_draft:
            # Keep authored method/parameters/graphs, but never relabel a previous
            # result as the newly active subject's output.
            context = _current_selection_context(panel, str(element_id or ""))
            manager = getattr(panel, "_history_manager", None)
            if manager is not None:
                manager.set_active_context(context)
            policy = getattr(panel, "automatic_compute", None)
            if policy is not None:
                policy.invalidate()
            _show_unprocessed_selection(panel, str(element_id or ""))
            _set_context_status(panel, "current", "")
            return False
        return _sync_to_selected_element_analysis_state(
            panel,
            element_id,
            stale_policy=stale_policy,
        )
    finally:
        panel._restoring_selection_analysis_state = previous


def _sync_to_selected_element_analysis_state(
    panel: CVPanelLike,
    element_id: str | None,
    *,
    stale_policy: str | None = None,
) -> bool:
    """Show the current projection of one canvas object's CV history."""
    selection_id = str(element_id or "")
    context = _current_selection_context(panel, selection_id)
    if stale_policy is None:
        from screen_selector.cv.context_settings import CVSelectionContextSettings

        stale_policy = CVSelectionContextSettings.load(
            getattr(getattr(panel, "mw", None), "settings_manager", None)
        ).stale_result_policy
    manager = getattr(panel, "_history_manager", None)
    if manager is not None:
        state = manager.restore_latest_for_context(context)
        if state is not None:
            _set_context_status(panel, "current", "")
            logger.info(
                "Restored CV history for selected element id=%s state=%s",
                selection_id,
                state.id,
            )
            return True
        if selection_id and stale_policy == "keep_marked":
            stale_state, stale_reason = manager.restore_latest_stale_for_context(
                context
            )
            if stale_state is not None:
                _set_context_status(panel, "stale", stale_reason)
                logger.info(
                    "Restored stale CV history for element id=%s state=%s reason=%s",
                    selection_id,
                    stale_state.id,
                    stale_reason,
                )
                return True
        manager.set_active_context(context)

    persisted = _restore_persisted_pipeline_result(
        panel,
        selection_id,
        context,
        allow_stale=stale_policy == "keep_marked",
    )
    if persisted:
        return True

    _show_unprocessed_selection(panel, selection_id)
    _set_context_status(panel, "current", "")
    return False


def _current_selection_context(
    panel: CVPanelLike,
    element_id: str = "",
) -> SelectionContextToken:
    getter = getattr(panel, "current_selection_context_token", None)
    if callable(getter):
        try:
            token = SelectionContextToken.from_value(getter())
            if not element_id or token.element_id == str(element_id or ""):
                return token
        except Exception:
            logger.exception(
                "Failed to resolve panel-owned selection context element=%s",
                element_id,
            )
    canvas = getattr(getattr(panel, "mw", None), "canvas_controller", None)
    builder = getattr(canvas, "build_selection_context_token", None)
    if callable(builder):
        try:
            return SelectionContextToken.from_value(builder(element_id))
        except Exception:
            logger.exception(
                "Failed to build current Selector/CV context element=%s",
                element_id,
            )
    return SelectionContextToken(element_id=str(element_id or ""))


def _set_context_status(panel: CVPanelLike, status: str, reason: str) -> None:
    normalized = str(status or "current")
    setattr(panel, "_selection_context_status", normalized)
    setattr(panel, "_selection_context_stale_reason", str(reason or ""))
    label = getattr(panel, "selection_context_status_label", None)
    if label is None:
        return
    if normalized == "current":
        label.clear()
        label.setVisible(False)
        return
    reason_labels = {
        "geometry_changed": QCoreApplication.translate(
            "CVHistoryIntegration", "геометрия рамки изменена"
        ),
        "source_changed": QCoreApplication.translate(
            "CVHistoryIntegration", "изображение или кадр изменены"
        ),
        "timeline_changed": QCoreApplication.translate(
            "CVHistoryIntegration", "таймлайн изменён"
        ),
        "project_changed": QCoreApplication.translate(
            "CVHistoryIntegration", "проект изменён"
        ),
        "context_missing": QCoreApplication.translate(
            "CVHistoryIntegration", "в сохранённом запуске нет версии контекста"
        ),
    }
    detail = reason_labels.get(
        str(reason or ""),
        QCoreApplication.translate("CVHistoryIntegration", "контекст изменён"),
    )
    label.setText(
        QCoreApplication.translate(
            "CVHistoryIntegration",
            "Результат устарел: {reason}. Нажмите «Запустить и сохранить», чтобы получить результат для текущей области.",
        ).format(reason=detail)
    )
    label.setVisible(True)


def discard_element_history(panel: CVPanelLike, element_id: str | None) -> int:
    manager = getattr(panel, "_history_manager", None)
    if manager is None:
        return 0
    selection_id = str(element_id or "")
    was_active = (
        str(getattr(manager, "_active_selection_element_id", "") or "") == selection_id
    )
    removed = manager.discard_selection(selection_id)
    if was_active:
        _clear_pipeline_runtime(panel)
        _show_unprocessed_selection(panel, "")
        _set_context_status(panel, "current", "")
    return removed


def mark_context_stale(panel: CVPanelLike, reason: str) -> None:
    _set_context_status(panel, "stale", reason)


def mark_context_current(panel: CVPanelLike) -> None:
    _set_context_status(panel, "current", "")


def mark_context_edit_pending(panel: CVPanelLike) -> None:
    if str(getattr(panel, "_selection_context_status", "current")) != "editing":
        setattr(
            panel,
            "_selection_context_before_edit",
            (
                str(
                    getattr(panel, "_selection_context_status", "current") or "current"
                ),
                str(getattr(panel, "_selection_context_stale_reason", "") or ""),
            ),
        )
    setattr(panel, "_selection_context_status", "editing")
    label = getattr(panel, "selection_context_status_label", None)
    if label is None:
        return
    label.setText(
        QCoreApplication.translate(
            "CVHistoryIntegration",
            "Завершите изменение рамки. Пока показан результат для её предыдущего положения.",
        )
    )
    label.setVisible(True)


def clear_context_edit_pending(panel: CVPanelLike) -> None:
    """Restore the result status that was visible before a draft geometry edit."""
    if str(getattr(panel, "_selection_context_status", "current")) != "editing":
        setattr(panel, "_selection_context_before_edit", None)
        return
    previous = getattr(panel, "_selection_context_before_edit", ("current", ""))
    try:
        status, reason = previous
    except (TypeError, ValueError):
        status, reason = "current", ""
    setattr(panel, "_selection_context_before_edit", None)
    _set_context_status(panel, str(status or "current"), str(reason or ""))


def _show_unprocessed_selection(panel: CVPanelLike, element_id: str) -> None:
    from ..panel.overlay import clear_overlay
    from ..utils.roi import get_selected_roi

    panel.last_mask = None
    panel.last_contours = None
    panel.last_detections = None
    panel.last_elements = None
    panel.last_values = None
    panel.last_text = None
    panel.last_metrics = {}
    panel.last_roi = None
    panel.last_roi_rect = None
    panel._last_result_frame = None
    from ..panel.depth_result import refresh_depth_result
    refresh_depth_result(panel)
    _clear_pipeline_runtime(panel)
    try:
        clear_overlay(panel)
    except Exception as exc:
        logger.debug("Failed to clear CV overlay during selection sync: %s", exc)
    panel._last_roi_input_token = {}
    panel._last_roi_shape_mask = None
    panel._last_execution_recipe_graph = {}
    panel._last_execution_recipe_hash = ""
    panel._last_applied_pipeline_json = ""
    panel._last_applied_method_flow_json = ""

    if not element_id:
        panel.preview.clear()
        _set_translated_metrics_status(
            panel,
            QT_TRANSLATE_NOOP(
                "CVHistoryIntegration",
                "Выберите элемент на холсте. Если его ещё нет, выберите «Создать» → «Элемент» и протяните рамку вокруг нужной области.",
            ),
        )
        bar = getattr(panel, "preview_outputs_bar", None)
        if bar is not None and hasattr(bar, "set_preview_outputs"):
            bar.set_preview_outputs(())
        return

    roi, rect = get_selected_roi(panel)
    if roi is None or rect is None:
        panel.preview.clear()
        error = dict(getattr(panel, "last_roi_error", {}) or {})
        message = str(error.get("message") or "").strip()
        if message:
            panel.metrics_label.setText(message)
        else:
            _set_translated_metrics_status(
                panel,
                QT_TRANSLATE_NOOP(
                    "CVHistoryIntegration",
                    "Для выбранного элемента нет доступного изображения.",
                ),
            )
        logger.warning(
            "Selected element cannot be shown in CV panel id=%s error=%s",
            element_id,
            error,
        )
        return

    panel.last_roi = roi.copy()
    panel.last_roi_rect = QRectF(rect)
    _set_preview_image(panel, _bgr_to_qimage(roi))
    _set_translated_metrics_status(
        panel,
        QT_TRANSLATE_NOOP(
            "CVHistoryIntegration",
            "Показано исходное изображение области. Выберите операцию и нажмите «Запустить и сохранить», чтобы увидеть результат.",
        ),
    )
    bar = getattr(panel, "preview_outputs_bar", None)
    if bar is not None and hasattr(bar, "set_preview_outputs"):
        bar.set_preview_outputs(())


def _clone_pipeline_trace(value: object) -> list[Dict[str, Any]]:
    result: list[Dict[str, Any]] = []
    if not isinstance(value, list):
        return result
    for raw_entry in value:
        if not isinstance(raw_entry, dict):
            continue
        entry: Dict[str, Any] = {}
        for key, item in raw_entry.items():
            if isinstance(item, QImage):
                entry[str(key)] = item.copy()
            elif isinstance(item, np.ndarray):
                entry[str(key)] = item.copy()
            else:
                try:
                    entry[str(key)] = copy.deepcopy(item)
                except Exception:
                    entry[str(key)] = item
        result.append(entry)
    return result


def _clone_pipeline_frame(frame: object):
    if frame is None:
        return None
    clone = getattr(frame, "clone", None)
    if callable(clone):
        try:
            return clone()
        except Exception:
            logger.debug("Failed to clone CV pipeline frame", exc_info=True)
    try:
        return copy.deepcopy(frame)
    except Exception:
        return frame


def _refresh_pipeline_previews(panel: CVPanelLike) -> None:
    workspace = getattr(panel, "pipeline_editor", None)
    refresh = getattr(workspace, "refresh_runtime_previews", None)
    if callable(refresh):
        try:
            refresh()
            return
        except Exception:
            logger.exception("Failed to refresh restored pipeline step previews")


def _clear_pipeline_runtime(panel: CVPanelLike) -> None:
    panel._result_publication = None
    panel._result_publication_trace = None
    panel._pipeline_step_previews = []
    panel._pipeline_frame = None
    _refresh_pipeline_previews(panel)


def _restore_persisted_pipeline_result(
    panel: CVPanelLike,
    element_id: str,
    current_context: SelectionContextToken,
    *,
    allow_stale: bool,
) -> bool:
    """Restore a saved linear run, including its visual per-step evidence."""
    if not element_id:
        return False
    data_manager = getattr(
        getattr(getattr(panel, "mw", None), "canvas_controller", None),
        "data_manager",
        None,
    )
    if data_manager is None:
        return False

    try:
        from screen_selector.selector.persistence.project_cv_store import (
            build_cv_entry_projections_for_element,
        )

        entries = build_cv_entry_projections_for_element(
            project_dir=str(getattr(data_manager, "current_project_dir", "") or ""),
            artifact_root_rel=str(
                getattr(data_manager, "current_artifact_root_rel", "") or ""
            ),
            manifest_index=getattr(data_manager, "current_manifest_index", None),
            element_id=element_id,
        )
    except Exception as exc:
        logger.exception(
            "Failed to query persisted CV resources for element id=%s",
            element_id,
            exc_info=exc,
        )
        _show_restore_error(panel, str(exc))
        return True

    candidate = None
    metadata: Dict[str, Any] = {}
    for entry in reversed(entries):
        current = dict(getattr(entry, "cv_metadata", {}) or {})
        snapshot = dict(current.get("config_snapshot") or {})
        if not isinstance(snapshot.get("linear_pipeline_spec"), dict):
            continue
        candidate = entry
        metadata = current
        break
    if candidate is None:
        return False

    stored_snapshot = dict(metadata.get("config_snapshot") or {})
    stored_context = SelectionContextToken.from_value(
        dict(stored_snapshot.get("metadata") or {}).get("selection_context")
    )
    if stored_context != current_context:
        reason = (
            stored_context.stale_reason_against(current_context) or "context_missing"
        )
        logger.warning(
            "Persisted CV run is stale and will not be re-executed element=%s run=%s reason=%s",
            element_id,
            str(metadata.get("run_id") or ""),
            reason,
        )
        if not allow_stale:
            return False
        _set_context_status(panel, "stale", reason)
        _show_unprocessed_selection(panel, element_id)
        _set_context_status(panel, "stale", reason)
        return True

    try:
        from ..pipeline.models import deserialize_pipeline_spec_strict
        from ..panel.constants import UI_MODE_PIPELINE_LINEAR
        from ..utils.roi import get_selected_roi

        snapshot = dict(metadata.get("config_snapshot") or {})
        spec = deserialize_pipeline_spec_strict(snapshot["linear_pipeline_spec"])
        workspace = getattr(panel, "pipeline_editor", None)
        if workspace is None:
            raise RuntimeError("CV pipeline workspace is unavailable")
        hydrator = getattr(workspace, "hydrate_spec", None)
        if callable(hydrator):
            hydrator(
                spec,
                silent=True,
                mutation_origin="run_history",
                mutation_operation="restore_saved_pipeline_run",
            )
        else:
            workspace.set_spec(spec, silent=True)
        workspace.select_runtime_mode(UI_MODE_PIPELINE_LINEAR)
        if not set_current_algo_mode(panel, "Pipeline"):
            raise RuntimeError("CV panel refused to activate Pipeline mode")

        roi, rect = get_selected_roi(panel)
        if roi is None or rect is None:
            raise RuntimeError("Selected element image is unavailable")
        panel.last_roi = roi.copy()
        panel.last_roi_rect = QRectF(rect)

        saved_step_asset_count = sum(
            1
            for asset in list(metadata.get("assets") or [])
            if isinstance(asset, dict)
            and str(asset.get("kind") or "") == "pipeline_step_preview"
        )
        trace = _load_saved_step_preview_trace(metadata)
        if saved_step_asset_count and len(trace) != saved_step_asset_count:
            raise RuntimeError(
                "One or more saved pipeline step preview resources are unreadable"
            )
        restored_exactly = bool(trace)
        panel._result_publication = None
        panel._result_publication_trace = None
        if restored_exactly:
            panel._pipeline_step_previews = trace
            panel._pipeline_frame = None
            panel.last_mask = _load_saved_mask(metadata)
            panel.last_contours = None
            panel.last_detections = None
            panel.last_elements = None
            panel.last_values = None
            panel.last_text = None
            panel.last_metrics = dict(metadata.get("metrics") or {})
        else:
            # Older manifests did not store step bitmaps. Re-run only the saved
            # linear specification on the selected ROI; no result is persisted.
            from ..pipeline.facade import run_pipeline_frame

            frame = run_pipeline_frame(panel, roi, spec, force_save=False)
            panel.last_mask = frame.mask
            panel.last_contours = frame.contours
            panel.last_detections = getattr(frame, "detections", None)
            panel.last_elements = getattr(frame, "elements", None)
            panel.last_values = getattr(frame, "values", None)
            panel.last_text = getattr(frame, "text", None)
            panel.last_metrics = frame.metrics_with_status()
            panel.last_preview_qimg = frame.preview_qimg
            trace = _clone_pipeline_trace(
                getattr(panel, "_pipeline_step_previews", None)
            )
            if not trace:
                raise RuntimeError(
                    "Saved pipeline was re-run but produced no visual step previews"
                )

        preview = _last_trace_image(trace)
        if preview is None or preview.isNull():
            preview = _load_saved_primary_image(metadata)
        if isinstance(preview, QImage) and not preview.isNull():
            _set_preview_image(panel, preview)
        panel._last_execution_recipe_graph = {}
        panel._last_execution_recipe_hash = ""
        panel._last_applied_pipeline_json = ""
        panel._last_applied_method_flow_json = ""
        recipe_payload = dict(snapshot.get("execution_recipe_graph") or {})
        if recipe_payload:
            from screen_selector.cv.result_store.execution_recipe import (
                CVExecutionRecipeGraph,
            )

            recipe = CVExecutionRecipeGraph.from_dict(recipe_payload)
            panel._last_execution_recipe_graph = recipe.to_dict()
            panel._last_execution_recipe_hash = recipe.recipe_hash
            if restored_exactly and type(metadata.get("run_id")) is str and metadata["run_id"]:
                from ..pipeline.result_identity import ResultPublication, ResultDisplay, project_binding
                from ..widgets.result_preview_label import ResultPreviewLabel
                import hashlib
                try:
                    project, generation = project_binding(panel.mw)
                except (AttributeError, ValueError):
                    pass
                else:
                    publication = ResultPublication(metadata["run_id"], "saved_run", project, generation,
                        recipe.recipe_hash, hashlib.sha256(stored_context.stable_key.encode("utf-8")).hexdigest(), "chain")
                    panel._result_publication = publication
                    panel._result_publication_trace = panel._pipeline_step_previews
                    panel._result_publication_mask = panel.last_mask
                    panel._result_publication_roi = panel.last_roi
                    if isinstance(panel.preview, ResultPreviewLabel) and isinstance(preview, QImage) and not preview.isNull():
                        panel.preview.result_display = ResultDisplay(publication, "result", "preview", "", "preview")
            from screen_selector.cv.async_ops.processing import json_snapshot

            linear_spec = dict(snapshot.get("linear_pipeline_spec") or {})
            graph_spec = dict(snapshot.get("advanced_method_flow_spec") or {})
            if linear_spec:
                panel._last_applied_pipeline_json = json_snapshot(
                    linear_spec,
                    label="persisted CV linear pipeline snapshot",
                )
            if graph_spec:
                panel._last_applied_method_flow_json = json_snapshot(
                    graph_spec,
                    label="persisted processing graph snapshot",
                )
        _refresh_pipeline_previews(panel)
        snapshot_metadata = dict(snapshot.get("metadata") or {})
        panel._last_roi_input_token = copy.deepcopy(
            dict(snapshot_metadata.get("roi_input_provenance") or {})
        )
        save_to_history(panel, preview_qimg=preview)
        if restored_exactly:
            restore_message = QCoreApplication.translate(
                "CVHistoryIntegration",
                "Превью шагов восстановлены из ресурсов сохранённого запуска.",
            )
        else:
            restore_message = QCoreApplication.translate(
                "CVHistoryIntegration",
                "Превью шагов пересчитаны по сохранённой конфигурации запуска.",
            )
        panel.metrics_label.setText(restore_message)
        logger.info(
            "Restored persisted linear pipeline for element id=%s run=%s exact_step_previews=%s",
            element_id,
            str(metadata.get("run_id") or ""),
            restored_exactly,
        )
        return True
    except Exception as exc:
        logger.exception(
            "Failed to restore persisted linear pipeline for element id=%s run=%s",
            element_id,
            str(metadata.get("run_id") or ""),
            exc_info=exc,
        )
        _show_restore_error(panel, str(exc))
        return True


def _load_saved_step_preview_trace(metadata: Dict[str, Any]) -> list[Dict[str, Any]]:
    trace: list[Dict[str, Any]] = []
    for asset in list(metadata.get("assets") or []):
        if not isinstance(asset, dict):
            continue
        if str(asset.get("kind") or "") != "pipeline_step_preview":
            continue
        path = str(asset.get("path") or "").strip()
        from screen_selector.cv.image_artifacts.qt import load_qimage

        qimg = load_qimage(path) if path else QImage()
        if qimg.isNull():
            logger.error("Saved pipeline step preview is unreadable: %s", path)
            continue
        details = dict(asset.get("metadata") or {})
        trace.append(
            {
                "id": str(details.get("step_id") or ""),
                "idx": details.get("step_index", details.get("trace_ordinal", 0)),
                "type": str(details.get("step_type") or ""),
                "family": str(details.get("family") or ""),
                "io": str(details.get("io") or ""),
                "ms": details.get("ms"),
                "mask_cov": details.get("mask_cov"),
                "status": details.get("status"),
                "trace_ordinal": int(details.get("trace_ordinal", len(trace)) or 0),
                "qimg": qimg,
            }
        )
    trace.sort(key=lambda item: int(item.get("trace_ordinal", 0) or 0))
    return trace


def _load_saved_primary_image(metadata: Dict[str, Any]) -> QImage | None:
    path = str(metadata.get("primary_output_path") or "").strip()
    if not path:
        return None
    from screen_selector.cv.image_artifacts.qt import load_qimage

    image = load_qimage(path)
    return image if not image.isNull() else None


def _load_saved_mask(metadata: Dict[str, Any]):
    for asset in list(metadata.get("assets") or []):
        if not isinstance(asset, dict) or str(asset.get("kind") or "") != "mask":
            continue
        path = str(asset.get("path") or "").strip()
        if path:
            from screen_selector.cv.image_artifacts.reader import read_cv_image

            value = read_cv_image(path, cv2.IMREAD_GRAYSCALE)
            if value is not None and value.size:
                return value
    return None


def _last_trace_image(trace: list[Dict[str, Any]]) -> QImage | None:
    for entry in reversed(trace):
        image = entry.get("qimg") if isinstance(entry, dict) else None
        if isinstance(image, QImage) and not image.isNull():
            return image
    return None


def _show_restore_error(panel: CVPanelLike, error: str) -> None:
    _set_translated_metrics_status(
        panel,
        QT_TRANSLATE_NOOP(
            "CVHistoryIntegration",
            "Не удалось восстановить превью шагов: {error}",
        ),
        error=str(error or "unknown error"),
    )


def _serialize_roi_rect(rect: object) -> tuple[float, float, float, float] | None:
    if rect is None:
        return None
    try:
        return (
            float(rect.x()),
            float(rect.y()),
            float(rect.width()),
            float(rect.height()),
        )
    except Exception:
        logger.warning("Failed to serialize CV ROI rect", exc_info=True)
        return None


def _current_preview_image(panel: CVPanelLike) -> QImage | None:
    try:
        pixmap = panel.preview.pixmap()
        if pixmap is not None and not pixmap.isNull():
            return pixmap.toImage().copy()
    except Exception:
        logger.debug("Failed to snapshot CV preview", exc_info=True)
    return None


def _bgr_to_qimage(image: np.ndarray) -> QImage:
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    height, width = rgb.shape[:2]
    return QImage(
        rgb.data,
        width,
        height,
        rgb.strides[0],
        QImage.Format.Format_RGB888,
    ).copy()


def _set_preview_image(panel: CVPanelLike, image: QImage) -> None:
    pixmap = QPixmap.fromImage(image)
    panel.preview.setPixmap(
        pixmap.scaled(
            panel.preview.width() or 200,
            panel.preview.height() or 150,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    )


def _snapshot_pipeline_state(
    panel: CVPanelLike,
    *, prefer_accepted: bool = True,
) -> tuple[Dict[str, Any], Dict[str, Any], str]:
    workspace = getattr(panel, "pipeline_editor", None)
    if workspace is None:
        return {}, {}, ""
    try:
        from ..pipeline.models import serialize_pipeline_spec
        from ..pipeline.method_graph_ui.models import serialize_graph_spec

        pipeline_spec = serialize_pipeline_spec(workspace.get_spec())
        graph_spec = serialize_graph_spec(workspace.get_graph_spec())
        accepted_pipeline_json = str(
            getattr(panel, "_last_applied_pipeline_json", "") or ""
        )
        accepted_method_flow_json = str(
            getattr(panel, "_last_applied_method_flow_json", "") or ""
        )
        if prefer_accepted and accepted_pipeline_json:
            accepted_pipeline = json.loads(accepted_pipeline_json)
            if not isinstance(accepted_pipeline, dict):
                raise TypeError("accepted linear pipeline snapshot must be an object")
            pipeline_spec = accepted_pipeline
        if prefer_accepted and accepted_method_flow_json:
            accepted_graph = json.loads(accepted_method_flow_json)
            if not isinstance(accepted_graph, dict):
                raise TypeError("accepted method-flow snapshot must be an object")
            graph_spec = accepted_graph
        runtime_mode = str(workspace.get_runtime_mode_key() or "")
        return pipeline_spec, graph_spec, runtime_mode
    except Exception:
        logger.exception("Failed to snapshot CV pipeline state")
        return {}, {}, ""


def _restore_pipeline_state(panel: CVPanelLike, state: HistoryState) -> str:
    workspace = getattr(panel, "pipeline_editor", None)
    if workspace is None or not state.pipeline_spec:
        return ""
    try:
        from ..pipeline.models import deserialize_pipeline_spec_strict
        from ..pipeline.method_graph_ui.models import deserialize_graph_spec_strict

        pipeline_spec = deserialize_pipeline_spec_strict(state.pipeline_spec)
        hydrator = getattr(workspace, "hydrate_spec", None)
        if callable(hydrator):
            hydrator(
                pipeline_spec,
                silent=True,
                mutation_origin="history",
                mutation_operation="restore_cv_history_snapshot",
            )
        else:
            workspace.set_spec(pipeline_spec, silent=True)
        if state.graph_spec:
            workspace.graph_host.hydrate_graph_spec(
                deserialize_graph_spec_strict(state.graph_spec),
                mutation_origin="history",
                mutation_operation="restore_cv_history_snapshot",
            )
        if state.pipeline_runtime_mode:
            workspace.select_runtime_mode(state.pipeline_runtime_mode)
        return ""
    except Exception as exc:
        logger.exception("Failed to restore CV pipeline state")
        return str(exc)


def can_undo(panel: CVPanelLike) -> bool:
    """Whether undo is possible."""
    manager = getattr(panel, "_history_manager", None)
    return manager.can_undo() if manager else False


def can_redo(panel: CVPanelLike) -> bool:
    """Whether redo is possible."""
    manager = getattr(panel, "_history_manager", None)
    return manager.can_redo() if manager else False


def undo(panel: CVPanelLike) -> None:
    """Undo the last action."""
    manager = getattr(panel, "_history_manager", None)
    if manager:
        manager.undo()


def redo(panel: CVPanelLike) -> None:
    """Redo the undone action."""
    manager = getattr(panel, "_history_manager", None)
    if manager:
        manager.redo()
