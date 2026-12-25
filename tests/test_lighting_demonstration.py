from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("corruption", [None, "old_run", "recipe", "pixels", "identity", "mask", "duplicate"])
def test_saved_lighting_result_requires_fresh_roi_entry_and_exact_pixels(tmp_path, corruption):
    import cv2
    import numpy as np
    from application_test_lab.lighting_demo.roi_result import saved_result_evidence

    pixels = np.full((12, 17, 3), (10, 20, 30), dtype=np.uint8)
    path = tmp_path / "lighting.png"
    stored = pixels.copy()
    if corruption == "pixels":
        stored[0, 0] = (1, 2, 3)
    assert cv2.imwrite(str(path), stored)
    # Lighting has no output_mode; its exact raster is persisted as a cutout.
    entry = SimpleNamespace(cv_run_id="new", output_kind="cutout", image_path=str(path),
                            cv_metadata={"run_id": "new", "execution_recipe_hash": "recipe"})
    if corruption == "recipe":
        entry.cv_metadata["execution_recipe_hash"] = "another"
    if corruption == "identity":
        entry.cv_metadata["run_id"] = "foreign"
    if corruption == "mask":
        entry.output_kind = "mask"
    previous = {"old", "new"} if corruption == "old_run" else {"old"}
    element = SimpleNamespace(id="roi", image_series=[entry])
    if corruption == "duplicate":
        element.image_series.append(entry)
    request = SimpleNamespace(execution_recipe_hash="recipe")
    observations = []
    if corruption:
        with pytest.raises(AssertionError):
            saved_result_evidence(element, request, pixels, previous, lambda value: value,
                                  observe=lambda **fields: observations.append(fields))
    else:
        proof = saved_result_evidence(element, request, pixels, previous, lambda value: value,
                                      observe=lambda **fields: observations.append(fields))
        assert proof["element_id"] == "roi" and proof["cv_run_id"] == "new"
        assert proof["output_kind"] == "cutout"
        assert len(proof["file_sha256"]) == 64
    assert observations and observations[0]["element_id"] == "roi"
    assert observations[0]["series_count"] == len(element.image_series)


def test_lighting_lesson_is_launchable_from_selector_and_shared_with_main_guide():
    from application_test_lab.demonstrations import demo_plan
    from application_test_lab.help_topics import _TOPICS
    from application_test_lab.lighting_demo.content import SCENARIO_ID, SCENES
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.narration import normalized_text
    from application_test_lab.program_overview.content import SCENES as GUIDE
    from application_test_lab.registry import create_execution
    from application_test_lab.lighting_demo.execution import LightingDemoExecution
    from pathlib import Path

    plan = demo_plan([SCENARIO_ID], {"record_video": False})
    assert plan.parameters[SCENARIO_ID]["narration_enabled"] is True
    assert not plan.parameters[SCENARIO_ID]["show_hints"]
    processing = next(item for item in _TOPICS if item.key == "processing")
    assert SCENARIO_ID in processing.scenario_ids
    offset = next(i for i, item in enumerate(GUIDE) if item.surface == "processing") + 1
    assert GUIDE[offset:offset + len(SCENES)] == SCENES
    assert all(GUIDE[offset + i] is item for i, item in enumerate(SCENES))
    for identity in (SCENARIO_ID, "demo.program-overview"):
        spoken = set(source_texts([identity], include_launch_notice=False).values())
        assert all(normalized_text(item.speech_text) in spoken for item in SCENES)
    ex = create_execution(SCENARIO_ID, SimpleNamespace(workspace_root=Path("unused")),
                          parameters=plan.parameters[SCENARIO_ID])
    assert isinstance(ex, LightingDemoExecution)
    ex.deleteLater()


@pytest.mark.parametrize('feedback', (True, False))
@pytest.mark.parametrize('adapter', ('lighting', 'sequence'))
def test_modal_gesture_adapter_preserves_deadline_and_actual_gesture(qtbot, feedback, adapter):
    from PySide6.QtCore import QObject
    from application_test_lab.journeys.base import AwaitCondition
    from application_test_lab.lighting_demo.navigation import _ModalGestureOwner
    from application_test_lab.sequence_scene_demo.gestures import _ModalGestures
    events = []
    ready = lambda: True
    def click(widget, *, feedback):
        events.append((widget, feedback))
        yield AwaitCondition(ready, "opened", 42, 30)
    ex = QObject()
    ex.clock = object()
    ex.presentation = SimpleNamespace(click=click)
    owner = (_ModalGestureOwner if adapter == 'lighting' else _ModalGestures)(ex)
    button = object()
    assert list(owner._click_widget(button, feedback=feedback)) == [(ready, "opened", 42)]
    assert events == [(button, feedback)]
    ex.deleteLater()


def test_cancel_restores_owned_state_without_writing_lighting_into_another_operation(qtbot, monkeypatch):
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QWidget
    from application_test_lab.lighting_demo.navigation import LightingWalkthrough
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE
    from screen_selector.cv.methods.core import params_store

    host = QWidget()
    qtbot.addWidget(host)
    events, saved = [], []
    mode, method = QComboBox(host), QComboBox(host)
    for combo in (mode, method):
        for key in ("original", "demo"):
            combo.addItem(key)
            combo.setItemData(combo.count() - 1, key, MODE_KEY_ROLE)
    control = QCheckBox(host)
    editor = SimpleNamespace(get_mode=lambda: "Edges", _cv_mode="cv",
                             update_params=lambda params: events.append("wrong_editor_write"))
    panel = SimpleNamespace(mode_box=mode, single_method_box=method,
                            method_params_editor=editor, auto_apply_future_chk=control,
                            automatic_compute=SimpleNamespace(invalidate=lambda: events.append("invalidate")))
    host.cv_panel_widget = panel
    ex = QObject()
    ex.clock, ex.selector = object(), host
    ex.defer = lambda callback: None
    ex.set_host = lambda widget: events.append("restore_host")
    ex.context = SimpleNamespace(dialog_guard=SimpleNamespace(
        release_dialog=lambda dialog: events.append("release_dialog")))
    walkthrough = LightingWalkthrough(SimpleNamespace(ex=ex))
    dialog = QDialog(host)
    qtbot.addWidget(dialog)
    dialog.show()
    walkthrough.dialog = dialog
    walkthrough.click = SimpleNamespace(stop=lambda: events.append("stop"))
    walkthrough.original_lighting = {"brightness": 12}
    walkthrough.original_cv_mode = "cv"
    walkthrough.original_controls = {"auto_apply_future_chk": True}
    mode.setCurrentIndex(1)
    method.setCurrentIndex(1)
    monkeypatch.setattr(params_store, "save_method_params",
                        lambda panel, mode, params, **kw: saved.append((mode, params, kw)))

    walkthrough.close()
    walkthrough.close()

    assert not dialog.isVisible()
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert saved == [("Lighting", {"brightness": 12}, {"cv_mode": "cv"})]
    assert "wrong_editor_write" not in events
    assert events.count("release_dialog") == events.count("stop") == 1
    assert control.isChecked()
    assert mode.currentData(MODE_KEY_ROLE) == method.currentData(MODE_KEY_ROLE) == "original"
    ex.deleteLater()


def test_number_commits_pending_spin_text_by_visible_focus_change(qtbot):
    import numpy as np
    from PySide6.QtCore import QObject, QTimer, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QComboBox, QDialog, QDoubleSpinBox, QPushButton, QSpinBox, QVBoxLayout
    from application_test_lab.lighting_demo.navigation import LightingWalkthrough

    dialog = QDialog()
    qtbot.addWidget(dialog)
    layout = QVBoxLayout(dialog)
    gamma, following = QDoubleSpinBox(dialog), QSpinBox(dialog)
    gamma.setObjectName("lighting_gamma")
    following.setObjectName("lighting_black_point")
    gamma.setRange(.2, 3)
    gamma.setDecimals(4)
    gamma.setValue(1)
    gamma.setKeyboardTracking(False)
    for field in (gamma, following):
        layout.addWidget(field)
    dialog.fit_button = dialog.accept_button = QPushButton("Fit", dialog)
    layout.addWidget(dialog.fit_button)
    dialog._rows = {"gamma": (None, None, gamma), "black_point": (None, None, following)}
    draft = {"gamma": 1.0}
    dialog.get_params = lambda: dict(draft)
    dialog._preview_valid = True
    dialog._status_kind = "ready"
    dialog._result_image = np.zeros((2, 2), dtype=np.uint8)

    def updated(value):
        draft["gamma"] = value
        dialog._preview_valid = False
        QTimer.singleShot(0, ready)

    def ready():
        dialog._result_image = np.ones((2, 2), dtype=np.uint8)
        dialog._preview_valid = True

    gamma.valueChanged.connect(updated)
    mode, method = QComboBox(), QComboBox()
    dialog.cv_panel_widget = SimpleNamespace(mode_box=mode, single_method_box=method)
    ex = QObject()
    ex.clock, ex.selector = None, dialog
    ex.defer = lambda _callback: None
    ex.wait = lambda predicate, *_args: SimpleNamespace(predicate=predicate)
    clicks, pending = [], []

    def click(widget):
        clicks.append(widget)
        if widget is following:
            pending.append((gamma.value(), gamma.text()))
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
        yield None

    def key(widget, key, *, modifiers):
        assert key == Qt.Key.Key_A  # No Tab or default Apply shortcut commits.
        QTest.keyClick(widget, key, modifiers)
        yield None

    ex.presentation = SimpleNamespace(click=click, key=key)
    walkthrough = LightingWalkthrough(SimpleNamespace(ex=ex))
    walkthrough.dialog = dialog
    dialog.show()
    dialog.activateWindow()
    qtbot.waitExposed(dialog)
    qtbot.waitUntil(dialog.isActiveWindow)
    for wait in walkthrough._number("gamma", .85):
        if wait is not None:
            qtbot.waitUntil(wait.predicate)

    assert clicks == [gamma, following]
    assert pending == [(1.0, gamma.textFromValue(.85))]
    assert following.hasFocus()
    assert draft == {"gamma": .85}
    assert dialog._preview_valid and dialog._result_image.all()
    ex.deleteLater()


def test_requested_preview_does_not_accept_a_valid_previous_parameter(qtbot):
    import numpy as np
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QComboBox, QWidget
    from application_test_lab.lighting_demo.navigation import LightingWalkthrough

    host = QWidget()
    qtbot.addWidget(host)
    host.cv_panel_widget = SimpleNamespace(mode_box=QComboBox(host), single_method_box=QComboBox(host))
    ex = QObject()
    ex.clock, ex.selector = None, host
    ex.defer = lambda _callback: None
    ex.wait = lambda predicate, *_args: SimpleNamespace(predicate=predicate)
    walkthrough = LightingWalkthrough(SimpleNamespace(ex=ex))
    draft = {"gamma": 1.0}
    walkthrough.dialog = SimpleNamespace(_status_kind="ready", _preview_valid=True,
        accept_button=SimpleNamespace(isEnabled=lambda: True), get_params=lambda: draft,
        _result_image=np.zeros((2, 2), dtype=np.uint8))
    preview = walkthrough._preview(expected={"gamma": .85})
    wait = next(preview)
    assert not wait.predicate()
    draft["gamma"] = .85
    walkthrough.dialog._preview_valid = False
    assert not wait.predicate()
    walkthrough.dialog._preview_valid = True
    assert wait.predicate()
    assert list(preview) == []
    ex.deleteLater()
