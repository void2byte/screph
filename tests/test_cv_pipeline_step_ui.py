from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QCloseEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QDoubleSpinBox, QLabel, QSpinBox, QWidget

from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.methods.core.param_normalization import clamp_param_value
from screen_selector.cv.pipeline.method_graph_ui.models import GraphNodeSpec
from screen_selector.cv.pipeline.method_graph_ui.node_settings_dialog import AdvancedMethodNodeSettingsDialog
from screen_selector.cv.pipeline.registry import ParamDef, merge_params_with_defaults
from screen_selector.cv.pipeline.ui.step_previews import StepPreviewsPanel
from screen_selector.cv.pipeline.ui.step_settings_dialog import StepSettingsDialog
from screen_selector.shared.widgets.scrub_spinbox import (
    NumericParamControl,
    install_global_spinbox_scrubbing,
)

_APP = QApplication.instance() or QApplication([])


class _FakeMouseEvent:
    def __init__(
        self,
        global_x: float,
        *,
        button=Qt.MouseButton.LeftButton,
        buttons=Qt.MouseButton.LeftButton,
        modifiers=Qt.KeyboardModifier.NoModifier,
    ):
        self._global_x = float(global_x)
        self._button = button
        self._buttons = buttons
        self._modifiers = modifiers
        self.accepted = False

    def button(self):
        return self._button

    def buttons(self):
        return self._buttons

    def modifiers(self):
        return self._modifiers

    def globalPosition(self):
        return QPointF(self._global_x, 0.0)

    def accept(self):
        self.accepted = True


def _send_mouse_event(
    target,
    event_type,
    global_x: float,
    global_y: float,
    *,
    button=Qt.MouseButton.NoButton,
    buttons=Qt.MouseButton.LeftButton,
    modifiers=Qt.KeyboardModifier.NoModifier,
):
    global_pos = QPointF(float(global_x), float(global_y))
    local_point = target.mapFromGlobal(QPoint(round(global_x), round(global_y)))
    local_pos = QPointF(float(local_point.x()), float(local_point.y()))
    event = QMouseEvent(event_type, local_pos, local_pos, global_pos, button, buttons, modifiers)
    QApplication.sendEvent(target, event)
    QApplication.processEvents()
    return event


class _BrokenSettingsManager:
    def get_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings read failed")

    def set_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings write failed")


class _EditorStub(QWidget):
    def __init__(self):
        super().__init__()
        self._panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=_BrokenSettingsManager()))
        self._step = StepSpec(id="s1", type="canny", enabled=True, params={"threshold1": 10})

    def _get_step_by_id(self, step_id: str):
        return self._step if step_id == "s1" else None

    def get_spec(self):
        return PipelineSpec(steps=[self._step])

    def _on_step_param_changed(self, *_args, **_kwargs):
        return None


def test_step_settings_dialog_survives_broken_settings_backend():
    dialog = StepSettingsDialog(_EditorStub(), StepSpec(id="s1", type="canny", enabled=True, params={}))

    dialog.closeEvent(QCloseEvent())

    assert dialog._step_type == "canny"


def test_step_settings_dialog_exposes_vlm_auto_tune_controls():
    dialog = StepSettingsDialog(
        _EditorStub(),
        StepSpec(id="s1", type="canny", enabled=True, params={}),
    )

    assert dialog._auto_tune_controls.auto_tune_btn.text() == "Подобрать VLM"
    assert dialog._auto_tune_controls.auto_tune_btn.isEnabled() is True


def test_opening_step_settings_does_not_mutate_authored_params(qtbot):
    editor = _EditorStub()
    qtbot.addWidget(editor)
    original_params = dict(editor._step.params)

    dialog = StepSettingsDialog(editor, editor._step)
    qtbot.addWidget(dialog)

    assert editor._step.params == original_params
    assert "threshold2" in dialog._widgets


def test_step_settings_auto_tune_rejects_stale_editor_authority():
    editor = _EditorStub()
    generation = {"value": 0}
    editor.get_pipeline_authority_generation = lambda: generation["value"]

    def _guarded_apply(_spec, *, expected_authority_generation, **_kwargs):
        if generation["value"] != expected_authority_generation:
            raise RuntimeError("stale generation")

    editor.apply_spec_transition = _guarded_apply
    dialog = StepSettingsDialog(
        editor,
        StepSpec(id="s1", type="canny", enabled=True, params={}),
    )
    dialog._snapshot_auto_tune_params()
    generation["value"] = 1

    applied = dialog._apply_auto_tuned_params({"threshold1": 99})

    assert applied is False
    assert editor._step.params["threshold1"] == 10


def test_step_settings_dialog_closes_when_clicking_outside(qtbot):
    editor = _EditorStub()
    qtbot.addWidget(editor)
    outside = QLabel("Outside", editor)
    outside.resize(100, 30)
    editor.resize(300, 200)
    editor.show()
    dialog = StepSettingsDialog(
        editor,
        StepSpec(id="s1", type="canny", enabled=True, params={}),
    )
    dialog.show()
    assert dialog.isVisible()

    qtbot.mouseClick(outside, Qt.MouseButton.LeftButton)

    qtbot.waitUntil(lambda: not dialog.isVisible())


def test_step_previews_panel_keeps_nonvisual_step_without_invalid_pixels():
    panel = StepPreviewsPanel()
    panel.set_trace([{"id": "bad-image", "type": "canny", "qimg": "not-a-qimage"}])
    assert len(panel.stages) == 1
    assert panel.image_view.image is None
    assert not panel.empty_label.isHidden()


def test_numeric_param_control_commits_reset_and_disables_keyboard_tracking():
    param = ParamDef("kernel", "Kernel", "int", 3, 1, 31, 2, value_rule="odd_int")
    control = NumericParamControl(param, 5)
    commits = []
    control.valueCommitted.connect(lambda old, new: commits.append((old, new)))

    control.reset_to_default()

    assert control.value() == 3
    assert commits == [(5, 3)]
    assert control.primary_widget().keyboardTracking() is False
    assert all(label.text() != "↔" for label in control.findChildren(QLabel))


@pytest.mark.parametrize(
    ("node_type", "param_name", "stored_value"),
    [
        ("hough_circles", "dp", 1.234),
        ("mser", "max_variation", 0.255),
    ],
)
def test_node_settings_preserves_existing_float_precision(
    qtbot, node_type, param_name, stored_value
):
    node = GraphNodeSpec("node", node_type, "Node", params={param_name: stored_value})
    dialog = AdvancedMethodNodeSettingsDialog(node)
    qtbot.addWidget(dialog)

    control = dialog._param_widgets[param_name]
    assert control.value() == stored_value
    assert dialog.get_result()[2][param_name] == stored_value


def test_float_step_does_not_quantize_precision_or_override_bounds():
    param = ParamDef("ratio", "Ratio", "float", 0.5, 0.0, 1.0, 0.1)
    precise = 0.123456789012
    control = NumericParamControl(param, 0.5)
    emitted = []
    control.valueCommitted.connect(lambda old, new: emitted.append((old, new)))
    try:
        control.set_value(precise)
        assert control.value() == precise
        assert control.primary_widget().decimals() >= 12
        assert control.primary_widget().minimum() == 0.0
        assert control.primary_widget().maximum() == 1.0
        assert emitted == []
        assert clamp_param_value(param, precise) == precise
        assert clamp_param_value(param, -1.0) == 0.0
        assert clamp_param_value(param, 2.0) == 1.0
        with pytest.raises(ValueError, match="finite"):
            clamp_param_value(param, float("nan"))
        with pytest.raises(ValueError, match="finite"):
            clamp_param_value(param, float("inf"))
    finally:
        control.close()

    fine_bounds = ParamDef(
        "ratio", "Ratio", "float", 0.5, 0.000000123456789, 0.999999876543211, 0.1
    )
    bounded_control = NumericParamControl(fine_bounds, 0.5)
    try:
        assert bounded_control.primary_widget().minimum() == fine_bounds.min_value
        assert bounded_control.primary_widget().maximum() == fine_bounds.max_value
        assert bounded_control.value() == 0.5
    finally:
        bounded_control.close()

    explicit = ParamDef("ratio", "Ratio", "float", 0.5, 0.0, 1.0, 0.1, decimals=2)
    explicit_control = NumericParamControl(explicit, 0.255)
    try:
        assert explicit_control.primary_widget().decimals() == 2
        assert explicit_control.value() == 0.26
        assert clamp_param_value(explicit, 0.255) == 0.26
    finally:
        explicit_control.close()

    authored = 1.234567890123
    assert merge_params_with_defaults("hough_circles", {"dp": authored})["dp"] == authored
    with pytest.raises(ValueError, match="finite"):
        merge_params_with_defaults("hough_circles", {"dp": float("nan")})


@pytest.mark.parametrize("flush_preview", [False, True])
def test_interrupted_numeric_scrub_restores_step_value(qtbot, flush_preview):
    editor = _EditorStub()
    qtbot.addWidget(editor)
    editor._step.params["threshold1"] = 50
    commits = []

    def commit_param(_step_id, name, value):
        editor._step.params[name] = value
        commits.append((name, value))

    editor._on_step_param_changed = commit_param
    dialog = StepSettingsDialog(editor, editor._step)
    qtbot.addWidget(dialog)
    control = dialog._widgets["threshold1"]
    signals = []
    control.valueCommitted.connect(lambda old, new: signals.append((old, new)))

    control._scrub_press(_FakeMouseEvent(100.0))
    control._zone_left = 0.0
    control._zone_right = 200.0
    control._scrub_move(_FakeMouseEvent(140.0))
    assert control.value() == 66
    if flush_preview:
        dialog._flush_numeric_preview()
        assert editor._step.params["threshold1"] == 66

    QApplication.sendEvent(
        control.primary_widget().lineEdit(),
        QEvent(QEvent.Type.WindowDeactivate),
    )
    dialog.reject()

    assert control.value() == 50
    assert editor._step.params["threshold1"] == 50
    assert signals == [(66, 50)]
    assert commits == (
        [("threshold1", 66), ("threshold1", 50)] if flush_preview else []
    )
    assert dialog._pending_numeric_preview is None


def test_float_scrub_keeps_display_precision_stable():
    param = ParamDef("ratio", "Ratio", "float", 0.5, 0.0, 1.0, 0.1)
    control = NumericParamControl(param, 0.5)
    try:
        control._scrub_press(_FakeMouseEvent(100.0))
        control._zone_left = 0.0
        control._zone_right = 200.0
        control._scrub_move(_FakeMouseEvent(119.0))
        assert control.primary_widget().decimals() == 6
        assert control.value() != 0.5
    finally:
        if control._pressed:
            control._scrub_release(_FakeMouseEvent(119.0))
        control.close()


def test_global_spinbox_scrubbing_covers_fields_created_after_installation():
    scrub_filter = install_global_spinbox_scrubbing(_APP)
    assert install_global_spinbox_scrubbing(_APP) is scrub_filter
    spin = QSpinBox()
    spin.setObjectName("threshold_spin")
    spin.setRange(0, 100)
    spin.setSingleStep(1)
    spin.setValue(50)
    spin.resize(100, 28)
    spin.show()
    QApplication.processEvents()
    target = spin.lineEdit()
    origin = target.mapToGlobal(target.rect().center())

    try:
        _send_mouse_event(
            target,
            QEvent.Type.MouseButtonPress,
            origin.x(),
            origin.y(),
            button=Qt.MouseButton.LeftButton,
            buttons=Qt.MouseButton.LeftButton,
        )
        _send_mouse_event(
            target,
            QEvent.Type.MouseMove,
            origin.x() + 24,
            origin.y(),
        )
        _send_mouse_event(
            target,
            QEvent.Type.MouseButtonRelease,
            origin.x() + 24,
            origin.y(),
            button=Qt.MouseButton.LeftButton,
            buttons=Qt.MouseButton.NoButton,
        )
    finally:
        spin.close()

    assert spin.value() > 50
    assert scrub_filter.active_spinbox is None


def test_global_scrub_supports_double_spinboxes_and_skips_managed_controls():
    scrub_filter = install_global_spinbox_scrubbing(_APP)
    spin = QDoubleSpinBox()
    spin.setObjectName("opacity_spin")
    spin.setRange(0.0, 1.0)
    spin.setSingleStep(0.01)
    spin.setDecimals(2)
    spin.setValue(0.5)
    spin.resize(100, 28)
    spin.show()
    QApplication.processEvents()
    target = spin.lineEdit()
    origin = target.mapToGlobal(target.rect().center())

    try:
        _send_mouse_event(
            target,
            QEvent.Type.MouseButtonPress,
            origin.x(),
            origin.y(),
            button=Qt.MouseButton.LeftButton,
            buttons=Qt.MouseButton.LeftButton,
        )
        _send_mouse_event(
            target,
            QEvent.Type.MouseMove,
            origin.x() - 24,
            origin.y(),
        )
        _send_mouse_event(
            target,
            QEvent.Type.MouseButtonRelease,
            origin.x() - 24,
            origin.y(),
            button=Qt.MouseButton.LeftButton,
            buttons=Qt.MouseButton.NoButton,
        )
    finally:
        spin.close()

    assert spin.value() < 0.5

    managed = NumericParamControl(
        ParamDef("threshold", "Threshold", "int", 50, 0, 255, 1),
        50,
    )
    managed.show()
    QApplication.processEvents()
    managed_target = managed.primary_widget().lineEdit()
    managed_origin = managed_target.mapToGlobal(managed_target.rect().center())
    try:
        _send_mouse_event(
            managed_target,
            QEvent.Type.MouseButtonPress,
            managed_origin.x(),
            managed_origin.y(),
            button=Qt.MouseButton.LeftButton,
            buttons=Qt.MouseButton.LeftButton,
        )
        assert scrub_filter.active_spinbox is None
        assert managed._pressed is True
    finally:
        if managed._pressed:
            managed._cancel_scrub_gesture()
        managed.close()


def test_numeric_param_control_pauses_scrub_outside_active_zone_without_jump():
    param = ParamDef("threshold", "Threshold", "int", 50, 0, 255, 1)
    control = NumericParamControl(param, 50)
    previews = []
    commits = []
    control.previewValueChanged.connect(previews.append)
    control.valueCommitted.connect(lambda old, new: commits.append((old, new)))

    try:
        assert control._scrub_press(_FakeMouseEvent(100.0)) is True
        control._zone_left = 0.0
        control._zone_right = 200.0

        assert control._scrub_move(_FakeMouseEvent(106.0)) is True
        assert control.value() == 50
        assert previews == []

        assert control._scrub_move(_FakeMouseEvent(110.0)) is True
        assert control.value() == 51
        assert previews == [51]

        assert control._scrub_move(_FakeMouseEvent(350.0)) is True
        assert control.value() == 51
        assert previews == [51]

        assert control._scrub_move(_FakeMouseEvent(150.0)) is True
        assert control.value() == 51
        assert previews == [51]

        assert control._scrub_move(_FakeMouseEvent(160.0)) is True
        assert control.value() == 56
        assert previews == [51, 56]

        assert control._scrub_release(_FakeMouseEvent(350.0)) is True
    finally:
        if control._pressed:
            control._cancel_scrub_gesture()
        control.close()
    assert commits == [(50, 56)]


def test_numeric_param_control_line_edit_mouse_events_pause_outside_zone_and_release():
    param = ParamDef("threshold", "Threshold", "int", 50, 0, 255, 1)
    control = NumericParamControl(param, 50)
    target = control.primary_widget().lineEdit()
    press_x = 100.0
    press_y = 10.0
    previews = []
    commits = []
    control.previewValueChanged.connect(previews.append)
    control.valueCommitted.connect(lambda old, new: commits.append((old, new)))

    try:
        _send_mouse_event(
            target,
            QEvent.Type.MouseButtonPress,
            press_x,
            press_y,
            button=Qt.MouseButton.LeftButton,
            buttons=Qt.MouseButton.LeftButton,
        )
        assert control._pressed is True
        control._zone_left = 0.0
        control._zone_right = 200.0

        _send_mouse_event(target, QEvent.Type.MouseMove, press_x + 8.0, press_y)
        assert control.value() == 50
        assert previews == []
        assert control._scrubbing is False

        _send_mouse_event(target, QEvent.Type.MouseMove, press_x + 20.0, press_y)
        assert control.value() == 56
        assert previews == [56]

        outside_x = control._zone_right + 80.0
        _send_mouse_event(target, QEvent.Type.MouseMove, outside_x, press_y)
        assert control.value() == 56
        assert previews == [56]

        _send_mouse_event(target, QEvent.Type.MouseMove, press_x + 40.0, press_y)
        assert control.value() == 56
        assert previews == [56]

        _send_mouse_event(target, QEvent.Type.MouseMove, press_x + 50.0, press_y)
        assert control.value() == 61
        assert previews == [56, 61]

        _send_mouse_event(
            target,
            QEvent.Type.MouseButtonRelease,
            outside_x,
            press_y,
            button=Qt.MouseButton.LeftButton,
            buttons=Qt.MouseButton.NoButton,
        )
    finally:
        if control._pressed:
            control._cancel_scrub_gesture()
        control.close()

    assert control._pressed is False
    assert control._cursor_overridden is False
    assert commits == [(50, 61)]


def test_numeric_param_control_b6_timer_keeps_changing_from_press_anchor():
    param = ParamDef("threshold", "Threshold", "int", 50, 0, 255, 1)
    control = NumericParamControl(param, 50)
    previews = []
    control.previewValueChanged.connect(previews.append)

    try:
        assert control._scrub_press(_FakeMouseEvent(100.0)) is True
        control._zone_left = 0.0
        control._zone_right = 200.0

        assert control._scrub_move(_FakeMouseEvent(120.0)) is True
        assert control.value() == 56
        assert control._scrubbing is True
        first_dx = control._accum_dx

        control._scrub_timer_tick()

        assert control._accum_dx > first_dx
        assert control.value() > 56
        assert previews[0] == 56
        assert previews[-1] == control.value()
    finally:
        if control._pressed:
            control._scrub_release(_FakeMouseEvent(120.0))
        control.close()
