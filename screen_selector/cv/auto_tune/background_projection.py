"""Restore a completed object's view without publishing or rerunning CV."""

from dataclasses import replace
import json

import numpy as np

from screen_selector.cv.deferred_binding import binding_matches_request, element_binding
from screen_selector.selector.application.background_cv_target import (
    element_processing_identity, validate_background_target,
)


def restore_background_result(panel, target, request, frame):
    from screen_selector.cv.pipeline.authoring_scope import active_authoring_scope
    if active_authoring_scope(panel) is not None:
        return False
    current = panel.current_selection_context_token()
    if replace(current, source_revision=target.context.source_revision) != target.context:
        return False
    if current.source_revision != target.context.source_revision:
        snapshot = panel.context_ports.input.capture_selected_roi(panel)
        if snapshot is None or not np.array_equal(snapshot.image, request.image):
            return False
    element = panel.mw.selection_manager.get_element_by_id(target.element_id)
    if element is None or not binding_matches_request(element_binding(element), request):
        return False
    if getattr(panel, "_params_dirty", False):
        from .background_capture import editor_identity
        if editor_identity(panel) != target.editor_before_json:
            return False
    try:
        validate_background_target(panel.mw, replace(
            target, binding_before_json=element_processing_identity(element)))
    except ValueError:
        return False
    from screen_selector.cv.panel.params import explicit_parameter_edit
    from screen_selector.cv.panel.constants import set_current_algo_mode
    from screen_selector.cv.panel.mode import update_visible_groups_for_mode
    from screen_selector.cv.panel.apply_handler import _remember_accepted_apply_identity, finalize_apply
    from screen_selector.cv.history import mark_context_current
    automatic = getattr(panel, "automatic_compute", None)
    if automatic is not None:
        automatic.invalidate()
    with explicit_parameter_edit(panel):
        if not set_current_algo_mode(panel, request.mode, emit_signal=False):
            return False
        panel.method_params_editor.set_mode(request.mode)
        panel.method_params_editor.update_params(json.loads(request.params_json))
        update_visible_groups_for_mode(panel)
        _remember_accepted_apply_identity(panel, request, request.execution_recipe())
        panel.last_roi = np.array(request.image, copy=True)
        panel.last_roi_rect = request.rect()
        mark_context_current(panel)
        finalize_apply(panel, frame, request.mode, force_save=False,
                       show_warning_dialogs=False)
    panel._params_dirty = False
    return True
