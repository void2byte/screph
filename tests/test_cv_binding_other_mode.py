"""Selecting a frame whose CV processing is set up in another CV mode is not a failure."""

import logging
from types import SimpleNamespace

from screen_selector.selector.application.selection_coordinator import SelectionCoordinator
from tests.test_ai_agent_cv_saved_binding import saved  # noqa: F401  (fixture)
from tests.test_ai_agent_element_commands import commands  # noqa: F401  (fixture of saved)


def test_saved_binding_reports_another_mode_without_raising(saved, monkeypatch):  # noqa: F811
    _actions, panel, args, binding, _canvas = saved
    owner = panel.mw.deferred_cv_binding
    subject = args["subject_id"]
    assert owner.other_mode(subject) is None          # the panel is in the binding's mode
    monkeypatch.setattr("screen_selector.selector.application.deferred_cv_binding.cv_app_mode_for_panel",
                        lambda *_args, **_kwargs: "industrial")
    assert owner.other_mode(subject) == binding["cv_mode"]
    assert owner.other_mode("no-such-element") is None


def test_selection_of_a_frame_set_up_in_another_mode_logs_no_failure(caplog):
    """A logged failure would stop every Test Lab route; the status bar names the other mode."""
    shown, restored = [], []
    deferred = SimpleNamespace(has_binding=lambda _id: True, other_mode=lambda _id: "general",
                               restore=lambda element_id: restored.append(element_id))
    panel = SimpleNamespace(sync_to_selected_element=lambda *_args, **_kwargs: False,
                            frame_trials=None, background_auto_tune=None,
                            automatic_compute=SimpleNamespace(enabled=False))
    coordinator = SimpleNamespace(
        _current_cv_panel=lambda: panel, _is_selection_area=lambda _id: False,
        _draft_activation_subject=None, canvas=SimpleNamespace(selection_subject="element:1694"),
        mw=SimpleNamespace(deferred_cv_binding=deferred, update_status_bar=shown.append),
    )
    with caplog.at_level(logging.INFO):
        SelectionCoordinator._sync_cv_panel_to_selection(coordinator, "1694")
    assert restored == []
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]
    assert shown and "general" in shown[0]
