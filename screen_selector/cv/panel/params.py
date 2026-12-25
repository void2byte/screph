from __future__ import annotations

from contextlib import contextmanager

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QMessageBox

from screen_selector.cv.panel.constants import (
    get_current_algo_mode_key,
    get_current_algo_ui_mode,
    UI_MODE_INVALID,
    UI_MODE_NO_PROCESSING,
    UI_MODE_PIPELINE_LINEAR,
)
from screen_selector.cv.panel.settings_access import (
    _settings_manager_for_panel,
    save_cv_panel_control_values_for_panel,
)
from screen_selector.cv.utils import get_logger
from ui_common.interaction_policy import is_simplified_mode

logger = get_logger(__name__)


# These lists are used to serialize/restore UI state via settings_manager:
# see save_control_values() and restore_ui_state() in the neighbouring state.py module.
CONTROL_ATTRS = [
    "alpha_slider",
    "color_r",
    "color_g",
    "color_b",
    "stroke_width",
    "dH",
    "dS",
    "dV",
]

TOGGLE_ATTRS = [
    "show_overlay_chk",
    "fill_overlay_chk",
    "per_segment_color_chk",
    "apply_to_full_image_chk",
]


def _auto_recalculate_has_enabled_linear_step(panel) -> bool:
    try:
        if get_current_algo_ui_mode(panel) != UI_MODE_PIPELINE_LINEAR:
            return True
        editor = getattr(panel, "pipeline_editor", None)
        getter = getattr(editor, "get_spec", None)
        if not callable(getter):
            return True
        spec = getter()
        return any(
            bool(getattr(step, "enabled", False))
            for step in tuple(getattr(spec, "steps", ()) or ())
        )
    except Exception as exc:
        logger.debug(
            "CVPanel params: failed to inspect linear pipeline before auto recalculation: %s",
            exc,
        )
        return True


def auto_recalculate_result_enabled(panel) -> bool:
    if is_simplified_mode(_settings_manager_for_panel(panel)):
        return True
    checkbox = getattr(panel, "auto_recalculate_result_chk", None)
    return bool(checkbox is not None and checkbox.isChecked())


def run_auto_recalculate_result(panel, *, force_save: bool = False) -> bool:
    """Refresh configured processing, saving it in simplified mode."""
    trials = getattr(panel, "frame_trials", None)
    if trials is not None and (trials.viewing or trials.is_running):
        return False

    force_save = bool(force_save or is_simplified_mode(_settings_manager_for_panel(panel)))
    from ..variant_lab.editor_scope import dispatch_scoped_apply
    if dispatch_scoped_apply(panel, automatic=True):
        return False
    if not force_save and not auto_recalculate_result_enabled(panel):
        return False
    ui_mode = get_current_algo_ui_mode(panel)
    if ui_mode in {UI_MODE_INVALID, UI_MODE_NO_PROCESSING}:
        return False
    if not _auto_recalculate_has_enabled_linear_step(panel):
        return False
    router = getattr(panel, "roi_source_router", None)
    descriptor = getattr(router, "descriptor", None)
    if descriptor is not None and not bool(getattr(descriptor, "available", False)):
        return False
    panel.apply(force_save=force_save, show_warning_dialogs=False, automatic=True)
    return True


def request_auto_recalculate_result(panel, *_args) -> bool:
    """Debounce an automatic result refresh through the panel-owned timer."""

    if bool(getattr(panel, "_restoring_selection_analysis_state", False)):
        return False
    from ..variant_lab.editor_scope import dispatch_scoped_apply
    if dispatch_scoped_apply(panel, automatic=True):
        return False
    automatic = getattr(panel, "automatic_compute", None)
    if automatic is not None:
        automatic.clear_pending()
    if not auto_recalculate_result_enabled(panel):
        return False
    force_save = is_simplified_mode(_settings_manager_for_panel(panel))
    if automatic is not None:
        automatic.request(force_save=force_save)
        return True
    timer = getattr(panel, "_auto_recalculate_result_timer", None)
    if timer is None:
        return run_auto_recalculate_result(panel, force_save=force_save)
    timer.start()
    return True


def on_auto_recalculate_result_toggled(panel, checked: bool) -> None:
    from screen_selector.cv.panel.settings_access import (
        save_cv_panel_auto_recalculate_result_for_panel,
    )

    save_cv_panel_auto_recalculate_result_for_panel(panel, checked)
    if checked:
        request_auto_recalculate_result(panel)
    else:
        automatic = getattr(panel, "automatic_compute", None)
        if automatic is not None:
            automatic.invalidate()


@contextmanager
def explicit_parameter_edit(panel):
    """Suspend automatic processing for a reviewed parameter transaction."""
    from ..pipeline.authoring_scope import active_authoring_scope

    if active_authoring_scope(panel) is not None:
        raise ValueError("An active temporary editor owns the CV parameters")
    previous = bool(getattr(panel, "_restoring_selection_analysis_state", False))
    automatic = getattr(panel, "automatic_compute", None)
    if automatic is not None:
        automatic.invalidate()
    timer = getattr(panel, "_auto_recalculate_result_timer", None)
    if timer is not None:
        timer.stop()
    panel._restoring_selection_analysis_state = True
    try:
        yield
    finally:
        panel._restoring_selection_analysis_state = previous


def mark_params_dirty(panel, *args):
    from ..pipeline.authoring_scope import active_authoring_scope
    scope = active_authoring_scope(panel)
    if scope is not None:
        scope.authored()
        return
    if bool(getattr(panel, "_restoring_selection_analysis_state", False)):
        return
    # _params_dirty: used for the "ask how to save before leaving/changing the selection" case.
    panel._params_dirty = True
    # A single user flag controls all automatic transient applies:
    # changes of parameters/structure, of the input material and of the processing mode.
    if auto_recalculate_result_enabled(panel):
        if _auto_recalculate_has_enabled_linear_step(panel):
            request_auto_recalculate_result(panel, "parameters_changed")
        else:
            panel._params_dirty = False
            automatic = getattr(panel, "automatic_compute", None)
            if automatic is not None:
                automatic.invalidate()
    else:
        automatic = getattr(panel, "automatic_compute", None)
        if automatic is not None:
            automatic.invalidate()
    save_control_values(panel)


def has_dirty_params(panel) -> bool:
    # "Dirtiness" only makes sense when there is a current image/ROI.
    if not getattr(panel, "_params_dirty", False):
        return False
    if panel.last_roi is None:
        return False
    return True


def apply_or_save_if_dirty(panel, parent):
    from ..pipeline.authoring_scope import active_authoring_scope
    if active_authoring_scope(panel) is not None:
        return
    # Used as a "guard" step: do not lose parameter changes
    # if the user switched/selected another element/leaves the panel.
    if not has_dirty_params(panel):
        return
    if is_simplified_mode(_settings_manager_for_panel(panel)):
        # Configuration edits already request a saved run in simplified mode.
        # Complete the same immutable dispatch now when leaving before debounce;
        # context changes can still cancel or reject its publication normally.
        automatic = getattr(panel, "automatic_compute", None)
        jobs = getattr(getattr(panel, "context_ports", None), "jobs", None)
        active_request = getattr(jobs, "active_request", None)
        current_context = getattr(panel, "current_selection_context_token", None)
        if (
            automatic is not None
            and active_request is not None
            and active_request.force_save
            and active_request.automatic_revision == automatic.revision
            and callable(current_context)
            and active_request.context_revision == current_context().stable_key
        ):
            # Reuse the matching saved snapshot without invalidating it.
            return
        if automatic is not None:
            automatic.invalidate()
        run_auto_recalculate_result(panel, force_save=True)
        return
    try:
        box = QMessageBox(parent)
    except Exception as exc:
        logger.debug("CVPanel params: failed to create dirty-params dialog: %s", exc)
        panel._params_dirty = False
        return
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(
        QCoreApplication.translate("CVPanelParams", "Изменены параметры обработки области")
    )
    box.setText(
        QCoreApplication.translate(
            "CVPanelParams",
            "Параметры алгоритма были изменены. Как сохранить результат?",
        )
    )
    overwrite_btn = box.addButton(
        QCoreApplication.translate("CVPanelParams", "Перезаписать"),
        QMessageBox.ButtonRole.AcceptRole,
    )
    add_btn = box.addButton(
        QCoreApplication.translate("CVPanelParams", "Добавить как новый"),
        QMessageBox.ButtonRole.ActionRole,
    )
    box.addButton(
        QCoreApplication.translate("CVPanelParams", "Продолжить без сохранения"),
        QMessageBox.ButtonRole.DestructiveRole,
    )
    box.setDefaultButton(overwrite_btn)
    box.exec()
    clicked = box.clickedButton()
    if clicked == overwrite_btn:
        # Overwrite: apply with the usual force_save=True (default).
        panel.apply()
    elif clicked == add_btn:
        # The save intent travels with the immutable async request. A stale or
        # cancelled job therefore cannot leak a one-shot callback into a later run.
        panel.apply(force_save=True, save_mask_as_new=True)
    panel._params_dirty = False


def save_control_values(panel):
    from ..pipeline.authoring_scope import active_authoring_scope
    scope = active_authoring_scope(panel)
    if scope is not None:
        scope.authored()
        return
    # Saves some widget values in settings_manager to restore them at the next launch.
    # The field list is strictly limited to CONTROL_ATTRS/TOGGLE_ATTRS to avoid saving "heavy" data.
    state = {}
    for name in CONTROL_ATTRS:
        w = getattr(panel, name, None)
        if w is None:
            continue
        try:
            state[name] = w.value()
        except Exception as exc:
            logger.debug(
                "CVPanel params: failed to snapshot control '%s' numeric value: %s",
                name,
                exc,
            )
            continue
    for name in TOGGLE_ATTRS:
        w = getattr(panel, name, None)
        if w is None:
            continue
        try:
            state[name] = bool(w.isChecked())
        except Exception as exc:
            logger.debug(
                "CVPanel params: failed to snapshot toggle '%s' checked state: %s",
                name,
                exc,
            )
            continue
    try:
        save_cv_panel_control_values_for_panel(panel, state)
    except Exception as exc:
        logger.debug("CVPanel params: failed to persist control values: %s", exc)
