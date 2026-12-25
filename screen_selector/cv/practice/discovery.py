"""Bounded description shared by existing CV context and navigation entries."""
from __future__ import annotations

import hashlib

from screen_selector.cv.panel.constants import MODE_KEY_ROLE
from screen_selector.cv.panel.roles import CVPanelRole
from .catalog import EXERCISE, EXERCISES, get_exercise
from .content import lesson_title


def describe_practice(panel, guide_id=None):
    session = getattr(panel, "cv_practice", None)
    active_exercise = session.state.exercise if session is not None else EXERCISE
    exercise = get_exercise(guide_id or active_exercise.guide_id)
    available = (panel.panel_role is CVPanelRole.MAIN_ROI and not panel._cv_shutdown
                 and panel.single_method_box.findData(exercise.method_id, MODE_KEY_ROLE) >= 0)
    progress = dict(active=False, seen=[], satisfied_now={}, transferred=False)
    if session is not None and active_exercise == exercise:
        # Read fresh owner evidence, even if the card has been closed.
        from copy import deepcopy
        state = deepcopy(session.state)
        step = state.evaluate(session.observe()) if available else "unavailable"
        progress.update(active=session.active, seen=sorted(session.state.seen),
                        satisfied_now=state.satisfied_now, step=step,
                        independent=session.active and state.independent,
                        last_assessment=(state.last_attempt or {}).get("assessment"))
    return dict(
        guide_id=exercise.guide_id, revision=exercise.revision,
        task_id=exercise.task_id, method_id=exercise.method_id, mode="guided",
        title=lesson_title(exercise),
        available=available,
        reason="" if available else "main_roi_method_unavailable",
        effect="open_help_only; sample_import_is_a_separate_user_action",
        context_revision=(hashlib.sha256((panel.current_selection_context_token().stable_key
                                         + active_exercise.guide_id).encode()).hexdigest()
                          if available else ""),
        progress=progress,
        lessons=[dict(guide_id=item.guide_id, revision=item.revision, title=lesson_title(item),
                      method_id=item.method_id,
                      available=(panel.panel_role is CVPanelRole.MAIN_ROI and not panel._cv_shutdown
                                 and panel.single_method_box.findData(item.method_id, MODE_KEY_ROLE) >= 0))
                 for item in EXERCISES],
    )
