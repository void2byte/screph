"""Selecting a frame whose CV processing is set up in another CV mode is not a failure."""

import logging
from types import SimpleNamespace

from ai_agent.adapters.cv_saved_binding import panel_configuration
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


def test_selection_of_a_frame_set_up_in_another_mode_logs_no_failure(saved, monkeypatch, caplog):  # noqa: F811
    """A logged failure would stop every Test Lab route; the status bar says what to do."""
    _actions, saved_panel, args, _binding, _canvas = saved
    owner, subject = saved_panel.mw.deferred_cv_binding, args["subject_id"]
    shown = []
    owner.mw.update_status_bar = shown.append
    monkeypatch.setattr("screen_selector.selector.application.deferred_cv_binding.cv_app_mode_for_panel",
                        lambda *_args, **_kwargs: "industrial")
    before = panel_configuration(saved_panel)
    panel = SimpleNamespace(sync_to_selected_element=lambda *_args, **_kwargs: False,
                            frame_trials=None, background_auto_tune=None,
                            automatic_compute=SimpleNamespace(enabled=False))
    coordinator = SimpleNamespace(
        _current_cv_panel=lambda: panel, _is_selection_area=lambda _id: False,
        _draft_activation_subject=None, canvas=SimpleNamespace(selection_subject="element:1694"),
        mw=SimpleNamespace(deferred_cv_binding=owner),
    )
    with caplog.at_level(logging.INFO):
        SelectionCoordinator._sync_cv_panel_to_selection(coordinator, subject)
    assert panel_configuration(saved_panel) == before and not owner.shows(subject)
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]
    assert len(shown) == 1 and "режим" in shown[0]
