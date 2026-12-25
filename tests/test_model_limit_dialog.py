from PySide6.QtCore import Qt

from application_test_lab.model_budget import ModelLimits
from application_test_lab.model_preferences import ModelLimitsPreferences
from application_test_lab.ui.model_limit_dialog import ModelLimitDialog
from application_test_lab.ui.model_panel import ModelLimitsEditor


def _review():
    return {
        "review_id": "budget-review-1",
        "reason": "Test run token reservation would exceed its budget",
        "kind": "window_tokens",
        "model": "test-model",
        "required_tokens": 1200,
        "rolling": {
            "tokens": 800,
            "observed_tokens": 600,
            "reserved_tokens": 200,
            "seconds": 90,
            "limit_tokens": 700,
            "ceilings_removed": False,
        },
        "pending_reservation": 1200,
    }


def _dialog(qtbot):
    dialog = ModelLimitDialog(_review(), ModelLimits())
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.isVisible)
    return dialog


def test_continue_emits_edited_limits_without_closing(qtbot):
    dialog = _dialog(qtbot)
    decisions = []
    dialog.decision_made.connect(decisions.append)

    dialog.limits_editor.editors["requests"].setValue(321)
    qtbot.mouseClick(dialog.continue_button, Qt.MouseButton.LeftButton)

    assert decisions == [{"continue": True, "limits": ModelLimits(requests=321), "remove_ceilings": False}]
    assert dialog.isVisible()

    dialog.show_error("Current consumption is still above the edited limit.")
    qtbot.mouseClick(dialog.continue_button, Qt.MouseButton.LeftButton)
    assert len(decisions) == 2
    assert dialog.isVisible()


def test_close_emits_one_stop_decision(qtbot):
    dialog = _dialog(qtbot)
    decisions = []
    dialog.decision_made.connect(decisions.append)

    dialog.close()
    qtbot.waitUntil(lambda: not dialog.isVisible())

    assert decisions == [{"continue": False}]


def test_checkbox_only_changes_the_continue_payload_when_submitted(qtbot):
    dialog = _dialog(qtbot)
    decisions = []
    dialog.decision_made.connect(decisions.append)

    qtbot.mouseClick(dialog.remove_ceilings, Qt.MouseButton.LeftButton)
    assert decisions == []

    qtbot.mouseClick(dialog.continue_button, Qt.MouseButton.LeftButton)
    assert decisions == [{"continue": True, "limits": ModelLimits(), "remove_ceilings": True}]


def test_full_disable_is_persistent_and_blocks_the_temporary_choice(qtbot):
    dialog = _dialog(qtbot)
    decisions = []
    dialog.decision_made.connect(decisions.append)

    qtbot.mouseClick(dialog.limits_editor.disable_spending_limits, Qt.MouseButton.LeftButton)

    assert dialog.limits_editor.limits() == ModelLimits(enabled=False)
    for key in ("total_tokens", "output_tokens", "requests", "window_tokens", "window_seconds"):
        assert not dialog.limits_editor.editors[key].isEnabled()
    for key in ("request_seconds", "native_request_seconds", "audio_seconds"):
        assert dialog.limits_editor.editors[key].isEnabled()
    assert not dialog.remove_ceilings.isEnabled()
    assert not dialog.remove_ceilings.isChecked()

    qtbot.mouseClick(dialog.continue_button, Qt.MouseButton.LeftButton)
    assert decisions == [{"continue": True, "limits": ModelLimits(enabled=False), "remove_ceilings": False}]


def test_editor_load_is_silent_and_preferences_round_trip(qtbot, tmp_path):
    editor = ModelLimitsEditor()
    qtbot.addWidget(editor)
    changes = []
    editor.limits_changed.connect(changes.append)
    disabled = ModelLimits(enabled=False, requests=321)

    editor.load(disabled)

    assert changes == []
    assert editor.limits() == disabled
    preferences = ModelLimitsPreferences(tmp_path / "model_limits.json")
    preferences.save(disabled)
    assert ModelLimitsPreferences(tmp_path / "model_limits.json").load() == disabled


def test_review_values_are_human_readable(qtbot):
    dialog = _dialog(qtbot)

    assert dialog.review_values["reason"].text() == "Требуемый резерв превышает предел скользящего окна."
    assert dialog.review_values["observed"].text() == "600 токенов"
    assert dialog.review_values["reserved"].text() == "200 токенов Ещё требуется: 1200 токенов."
    assert dialog.review_values["window"].text() == "800 из 700 токенов за 90 с."
    assert "observed_tokens" not in dialog.review_values["window"].text()


def test_intermediate_invalid_edit_does_not_raise_from_qt_signal(qtbot):
    editor = ModelLimitsEditor()
    qtbot.addWidget(editor)
    editor.load(ModelLimits(total_tokens=100, output_tokens=50))
    changes = []
    editor.limits_changed.connect(changes.append)
    editor.editors["total_tokens"].setValue(10)
    assert not changes
    editor.editors["output_tokens"].setValue(5)
    assert changes[-1].total_tokens == 10


def test_window_saves_full_disable_and_review_edits_but_not_explicit_plan(qtbot, tmp_path):
    from application_test_lab.window import ApplicationTestLabWindow
    from application_test_lab.plans import RunPlan
    from dataclasses import asdict

    path = tmp_path / "preferences.json"
    owner = ModelLimitsPreferences(path)
    window = ApplicationTestLabWindow(session_root=tmp_path / "session", model_preferences=owner)
    qtbot.addWidget(window)
    window.options.model_limits.disable_spending_limits.setChecked(True)
    assert not ModelLimitsPreferences(path).load().enabled
    window.options.load_plan(RunPlan(("canvas.resize",), model_limits=ModelLimits(enabled=True)).validated())
    assert not ModelLimitsPreferences(path).load().enabled
    window._persist_reviewed_model_limits({"limits": asdict(ModelLimits(window_tokens=8_000_000)),
                                          "reviews": [{"action": "continue"}]})
    assert ModelLimitsPreferences(path).load().window_tokens == 8_000_000
    window.close()
