"""The character sidecar must not add barriers to product demonstrations."""
from types import SimpleNamespace

from PySide6.QtWidgets import QSpinBox, QWidget

from screph_character.demos.coins_showcase import CharacterCoinsExecution, CharacterCoinsWorkflow
from screph_character.demos.showcase_director import CharacterDirector
from application_test_lab.applied_cv_demo.canvas_workflow import CoinsWorkflow


class Clock:
    value = 0.
    paused = False

    def elapsed(self):
        return self.value


def execution(qtbot, tmp_path):
    from screph_character.demos.run_showcase import parse_arguments, showcase_parameters
    host = QWidget()
    host.resize(1000, 700)
    qtbot.addWidget(host)
    host.show()
    ex = CharacterCoinsExecution(SimpleNamespace(workspace_root=tmp_path),
                                parameters=showcase_parameters(parse_arguments([])))
    ex.clock, ex.host = Clock(), host
    ex.character = CharacterDirector(ex)
    ex._character_frame()
    return ex


def test_finite_scene_cues_freeze_and_do_not_survive_scene_switch(qtbot, tmp_path):
    ex = execution(qtbot, tmp_path)
    try:
        ex.clock.value = 1.3
        ex._character_frame()
        ex.later(.2, "wave", seconds=.8)
        ex.clock.paused = True
        ex._character_frame()
        assert not any(row["kind"] == "wave" for row in ex.character.report())
        ex.clock.paused = False
        ex.begin_character_scene("next")
        ex.clock.value = 3.
        ex._character_frame()
        assert not any(row["kind"] == "wave" for row in ex.character.report())
        assert not ex._cues
    finally:
        ex.character.close()


def test_parameter_carry_preserves_the_exact_original_yields(qtbot, monkeypatch):
    widget = QSpinBox()
    qtbot.addWidget(widget)
    barriers = [object(), object()]
    def parameter(_self, name, value):
        yield barriers[0]
        widget.setValue(value)
        yield barriers[1]
        return "accepted"
    monkeypatch.setattr(CoinsWorkflow, "parameter", parameter)
    calls = []
    workflow = CharacterCoinsWorkflow.__new__(CharacterCoinsWorkflow)
    workflow.surface = "coins.configure"
    workflow.ex = SimpleNamespace(character=SimpleNamespace(cue=lambda *a, **kw: calls.append((a, kw))))
    workflow.panel = SimpleNamespace(method_params_editor=SimpleNamespace(parameter_widget=lambda name: widget))
    flow = workflow.parameter("min_dist", 31)
    assert next(flow) is barriers[0]
    assert next(flow) is barriers[1]
    try:
        next(flow)
    except StopIteration as completed:
        assert completed.value == "accepted"
    else:
        raise AssertionError("Character added a wait after the actual parameter change")
    assert widget.value() == 31
    assert calls[0][0] == ("present", widget)


def test_speech_binding_uses_actual_clip_and_silent_run_needs_no_assets(qtbot, tmp_path, monkeypatch):
    ex = execution(qtbot, tmp_path)
    try:
        calls = []
        monkeypatch.setattr(ex.character, "bind_audio", lambda player, paths: calls.append((player, paths)))
        ex._character_frame()  # No DemoNarration: no file lookup or synthesis.
        assert calls == []
        player = object()
        clip = tmp_path / "selected-locale.wav"
        ex.demo_narration = SimpleNamespace(path=clip, audio=SimpleNamespace(player=player))
        ex._character_frame()
        ex._character_frame()
        assert calls == [(player, (clip,))]
    finally:
        ex.character.close()


def test_scene_change_discards_scopes_but_keeps_attention_and_position(qtbot, tmp_path):
    from PySide6.QtCore import QPointF

    ex = execution(qtbot, tmp_path)
    try:
        ex.clock.value = 1.3
        ex._character_frame()
        actor = ex.character.actor
        actor.place(QPointF(820, 430))
        before = QPointF(actor.robot.pos())
        calls = []
        ex.activity = SimpleNamespace(clear_scopes=lambda: calls.append("scopes"))
        ex.begin_character_scene("coins.next")
        assert calls == ["scopes"]
        assert actor.robot.pos() == before
    finally:
        ex.character.close()


def test_source_and_region_do_not_schedule_decorative_trips_or_greetings(monkeypatch):
    barriers = [object(), object()]
    def present(_self, _surface):
        yield from barriers
    monkeypatch.setattr(CoinsWorkflow, "present", present)
    calls = []
    workflow = CharacterCoinsWorkflow.__new__(CharacterCoinsWorkflow)
    workflow.ex = SimpleNamespace(
        character=SimpleNamespace(cue=lambda *a, **kw: calls.append((a, kw))),
        later=lambda *a, **kw: calls.append((a, kw)))
    for scene in ("coins.source", "coins.region"):
        assert list(workflow.present(scene)) == barriers
    assert calls == []


def test_farewell_shares_final_crop_interval_without_extra_steps(qtbot, monkeypatch):
    from screph_character.demos import coins_showcase

    preview = QWidget()
    qtbot.addWidget(preview)
    preview.show()
    barriers = [object(), object(), object()]
    def assets(_self):
        yield from barriers
    monkeypatch.setattr(CoinsWorkflow, "assets", assets)
    monkeypatch.setattr(coins_showcase, "verify_feature_crop", lambda *a, **kw: None)
    cues, scheduled = [], []
    review = SimpleNamespace(_current_payload=dict(feature_id="crop", role="crop", path="verified.png"),
                             preview_label=preview)
    workflow = CharacterCoinsWorkflow.__new__(CharacterCoinsWorkflow)
    workflow._asset_presented = False
    workflow.detail, workflow.asset = SimpleNamespace(id="crop"), SimpleNamespace(image=None)
    workflow.detail_bounds = (1, 2, 3, 4)
    workflow.ex = SimpleNamespace(
        selector=SimpleNamespace(feature_assets_review_widget=review), output=None,
        character=SimpleNamespace(cue=lambda *a, **kw: cues.append((a, kw))),
        later=lambda *a, **kw: scheduled.append((a, kw)))
    assert list(workflow.assets()) == barriers
    assert len(cues) == 1 and cues[0][0] == ("present", preview)
    assert scheduled == [((2.8, "wave"), {"seconds": 1.})]
