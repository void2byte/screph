"""Actual Sequence widget values drive feedback; cues never repeat commands."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QComboBox, QLabel, QListWidget, QPushButton, QSpinBox

from ai_agent.contracts import ActionRequest, ActionResult, ActionStatus
from screen_selector.cv.sequences.contracts import SequenceScope
from tests.test_ai_agent_action_presentation import _surface


def _sequence_surface(qtbot):
    panel, agent_workspace, _runtime, controller = _surface(qtbot)
    method = QListWidget(panel)
    method.addItem("Слежение")
    frame = QLabel("Кадр 0", panel)
    scope = QLabel("0–19", panel)
    status = QLabel("Готово", panel)
    run = QPushButton("Запустить", panel)
    cancel = QPushButton("Отменить", panel)
    param = QSpinBox(panel)
    param.setRange(0, 50)
    param.setValue(12)
    param.setAccessibleName("История фона")
    stride = QSpinBox(panel)
    stride.setRange(1, 100)
    stride.setValue(1)
    direction = QComboBox(panel)
    direction.addItem("Вперёд", "forward")
    direction.addItem("Назад", "backward")
    provider = QComboBox(panel)
    provider.addItem("Слежение", "tracker")
    provider.addItem("Вычитание фона", "background")
    for widget in (method, frame, scope, status, run, cancel, param, stride, direction, provider):
        panel.layout().addWidget(widget)
    context = SimpleNamespace(scope=SequenceScope(0, 19, 0), digest="source-A")
    sequence = SimpleNamespace(snapshot=SimpleNamespace(context=context, selected_provider_id="tracker", selected_run_id="",
                                                       baseline_ref=None, experiment_library=None),
                               method_list=method, active_input_label=frame, scope_label=scope,
                               status_label=status, run_button=run, cancel_run_button=cancel)
    # The real target owner must be a QWidget, independently of this state DTO.
    from PySide6.QtWidgets import QWidget
    owner = QWidget(panel)
    owner.snapshot = sequence.snapshot
    for key, value in vars(sequence).items():
        setattr(owner, key, value)
    owner.show()
    panel.mw.sequence_workspace = owner
    video = SimpleNamespace(provider_box=provider, direction_box=direction, stride_spin=stride,
                            sequence_parameter_widget=lambda name: param if name == "history" else None)
    video.sequence_configuration = lambda: {
        "params": {"history": param.value()}, "stride": stride.value(),
        "direction": direction.currentData(), "seed_frame_ref": {}, "seed_source_size": [],
    }
    panel.video_cv_workspace = video
    panel.resize(650, 1100)
    qtbot.waitUntil(lambda: param.isVisible())
    return panel, agent_workspace, controller, owner, video, param


def _receipt(kind, **output):
    return ActionResult(ActionStatus.APPLIED, kind, "cv", message="Accepted", output_payload=output)


def test_sequence_feedback_uses_normalized_widget_value_and_stops_after_manual_change(qtbot):
    _panel, _agent, controller, _sequence, _video, param = _sequence_surface(qtbot)
    calls, seen = [], []
    controller.presenter.step_presented.connect(lambda _index, step: seen.append(step))
    def operation():
        calls.append(True)
        param.setValue(99)  # Real widget clamps the requested value to 50.
        return _receipt("cv.sequence.configure", requested_value=99)
    result = controller.execute(ActionRequest("cv.sequence.configure"), operation)
    qtbot.waitUntil(lambda: controller.presenter.active)
    assert result.status is ActionStatus.APPLIED and calls == [True]
    assert seen[0].resolve() is param
    assert "История фона: 12 → 50" in controller.presenter.caption.text()
    assert "99" not in controller.presenter.caption.text()
    param.setValue(23)
    qtbot.waitUntil(lambda: not controller.presenter.active)
    assert calls == [True] and param.value() == 23


@pytest.mark.parametrize("change", ["source", "owner", "cancel"])
def test_sequence_queued_cue_cannot_survive_source_or_owner_replacement(qtbot, change):
    panel, _agent, controller, sequence, _video, param = _sequence_surface(qtbot)
    seen = []
    controller.presenter.step_presented.connect(lambda *_: seen.append(True))
    def operation():
        param.setValue(40)
        return _receipt("cv.sequence.configure")
    controller.execute(ActionRequest("cv.sequence.configure"), operation)
    if change == "source":
        sequence.snapshot.context.digest = "source-B"
    elif change == "owner":
        panel.mw.sequence_workspace = QLabel("Replacement", panel)
    else:
        controller.cancel()
    qtbot.wait(45)  # Drain the already queued post-layout callback.
    assert not seen and not controller.presenter.active
    assert param.value() == 40


def test_sequence_range_and_playhead_cues_target_their_actual_projection(qtbot):
    _panel, _agent, controller, sequence, _video, _param = _sequence_surface(qtbot)
    seen = []
    controller.presenter.step_presented.connect(lambda _index, step: seen.append(step))
    def operation():
        sequence.snapshot.context.scope = SequenceScope(3, 17, 4)
        return _receipt("cv.sequence.select_range")
    controller.execute(ActionRequest("cv.sequence.select_range"), operation)
    qtbot.waitUntil(lambda: bool(seen))
    assert seen[0].resolve() is sequence.scope_label
    assert "0–19 → 3–17" in controller.presenter.caption.text()
    queued = tuple(controller.presenter._queue)
    assert queued[-1][1].resolve() is sequence.active_input_label
    assert "0 → 4" in queued[-1][1].text
    controller.cancel()


@pytest.mark.parametrize("embedded", [False, True])
@pytest.mark.parametrize("kind, caption", [
    ("cv.sequence.run", "Запуск последовательности кадров передан на обработку"),
    ("cv.sequence.verify_source", "Проверка содержимого источника кадров передана на обработку"),
])
def test_sequence_launch_feedback_is_submission_and_preserves_hidden_duplicate_controls(qtbot, embedded, kind, caption):
    _panel, _agent, controller, sequence, video, _param = _sequence_surface(qtbot)
    sequence.run_button.setHidden(embedded)
    before = deepcopy(video.sequence_configuration())
    seen, calls = [], []
    controller.presenter.step_presented.connect(lambda _index, step: seen.append(step))
    def operation():
        calls.append(True)
        return _receipt(kind, runtime_run_id="run-A", state="running")
    controller.execute(ActionRequest(kind), operation)
    qtbot.waitUntil(lambda: bool(seen))
    assert seen[0].resolve() is (sequence.run_button if kind == "cv.sequence.run" and not embedded else sequence.status_label)
    assert caption in controller.presenter.caption.text()
    assert calls == [True] and sequence.run_button.isHidden() is embedded
    assert video.sequence_configuration() == before
    controller.cancel()
