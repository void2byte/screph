"""Shared setting, ordinary runner integration and optional character teardown."""
from contextlib import ExitStack
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt
from PySide6.QtWidgets import QPushButton, QWidget

from application_test_lab.demo_timing import emit_timing
from application_test_lab.context import ScenarioContext
from application_test_lab.demonstrations import DEMONSTRATIONS, demo_plan
from application_test_lab.demonstration_preferences import CHARACTER_ENABLED_KEY, DemonstrationPreferences
from application_test_lab.execution import ScenarioExecution
from application_test_lab.guided_tour.clock import ActiveClock
from application_test_lab.guided_tour.overlay import TourCursor
from application_test_lab.plans import RunPlan
from application_test_lab.runner import ScenarioPlanRunner
from application_test_lab.ui.demonstrations_panel import DemonstrationsPanel
from gui.demonstration_settings import DemonstrationSettingsGroup
from screph_character.demos.companion import attach_character
from screph_character.robot_actor import RobotActor
from settings_core import SettingsValidationError
from settings_modules.settings_manager import SettingsManager


@pytest.mark.parametrize("enabled", [False, True])
def test_every_catalogue_demonstration_accepts_one_replayable_character_option(enabled):
    plan = demo_plan(tuple(d.scenario_id for d in DEMONSTRATIONS), {"character_enabled": enabled})
    restored = RunPlan.from_document(plan.to_document())
    assert all(parameters["character_enabled"] is enabled for parameters in restored.parameters.values())
    with pytest.raises(ValueError):
        demo_plan((DEMONSTRATIONS[0].scenario_id,), {"character_enabled": "false"})


@pytest.mark.parametrize("identity", [d.scenario_id for d in DEMONSTRATIONS])
def test_every_real_catalogue_executor_can_attach_and_release_the_common_adapter(qapp, tmp_path, identity):
    from application_test_lab.registry import create_execution
    context = ScenarioContext(SimpleNamespace(), workspace_root=tmp_path)
    plan = demo_plan((identity,), {"character_enabled": True})
    execution = create_execution(identity, context, parameters=plan.parameters[identity])
    companion = attach_character(execution)
    assert companion.timer.isActive()
    execution.finishing.emit()
    assert not companion.timer.isActive()
    assert execution.final_evidence["character"]["enabled"]
    execution.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_program_and_development_controls_persist_the_same_typed_preference(qtbot, tmp_path, monkeypatch):
    path = str(tmp_path / "settings.json")
    program_settings, development_settings = SettingsManager(path), SettingsManager(path)
    preference = DemonstrationPreferences(program_settings)
    spec = program_settings._settings_registry.get(CHARACTER_ENABLED_KEY)
    assert spec.owner == "application_test_lab" and spec.scope == "user"
    assert preference.character_enabled() is True
    with pytest.raises(SettingsValidationError):
        spec.validate("not-a-boolean")
    monkeypatch.setattr("gui.demonstration_settings.missing_demo_assets", lambda: ())
    program = DemonstrationSettingsGroup(settings_manager=program_settings)
    panel = DemonstrationsPanel(settings_manager=development_settings)
    qtbot.addWidget(program)
    qtbot.addWidget(panel)
    program.show()
    qtbot.mouseClick(program.character_enabled, Qt.MouseButton.LeftButton,
                     pos=QPoint(8, program.character_enabled.height() // 2))
    assert not program.character_enabled.isChecked()
    panel.show()
    assert not panel.character_enabled.isChecked()
    plans = []
    panel.plan_requested.connect(plans.append)
    panel.run_all.click()
    assert len(plans) == 1
    assert all(not parameters["character_enabled"] for parameters in plans[0].parameters.values())
    panel.character_enabled.click()
    assert DemonstrationPreferences(SettingsManager(path)).character_enabled() is True
    assert all(not parameters["character_enabled"] for parameters in plans[0].parameters.values())
    program.refresh()
    assert program.character_enabled.isChecked()
    program.set_playback_state(True, "Playing")
    panel.set_running(True)
    assert not program.character_enabled.isEnabled() and not panel.character_enabled.isEnabled()


class WaitingDemo(ScenarioExecution):
    def __init__(self, host, *, parameters, parent=None):
        super().__init__(parent)
        self.host = host
        self.scenario_id = "demo.setup-models-accounts"
        self.parameters = parameters
        self.clock = ActiveClock()
        self.cleanup = ExitStack()
        self.final_evidence = {}
        self.done = False
        self.started = False

    def defer(self, callback):
        self.cleanup.callback(callback)

    def start(self):
        self.cursor = TourCursor(self.host, active_clock=self.clock)
        self.defer(self.cursor.deleteLater)
        self.defer(self.cursor.stop)
        self.started = True
        emit_timing(self, "scene_ready", surface="introduction")

    def _finish(self, error="", details=""):
        if self.done:
            return
        self.done = True
        self.cleanup.close()
        if error:
            self.failed.emit(error, details)
        else:
            self.completed.emit(self.final_evidence)

    def cancel(self):
        self._finish("cancelled")


@pytest.mark.parametrize("event", ["click_end", "key_end", "typing_end", "action_complete"])
def test_input_end_preserves_displayed_work_target_until_scene_end(qtbot, event):
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(1000, 650)
    target = QPushButton("Explain this control", host)
    target.setGeometry(300, 420, 230, 110)
    host.show()
    wall = [0.]
    execution = WaitingDemo(host, parameters={})
    execution.clock = ActiveClock(lambda: wall[0])
    companion = attach_character(execution)
    companion.timer.stop()
    execution.start()
    for _ in range(60):
        wall[0] += .05
        companion._tick()
    actor = companion.director.actor
    actor.place(QPointF(330, 480))
    with execution.cursor.intent("click", action_seconds=.1):
        execution.cursor.point(lambda: target, 1, reduced_motion=True)
    assert actor.work_area.overlapping and companion._scope is not None
    emit_timing(execution, event, target="Explain this control")
    assert companion._scope is None and actor.work_area.overlapping
    actor._update_foreground()
    assert actor.work_area.regions and actor.robot.opacity() == 1
    emit_timing(execution, "step_end", step="introduction")
    assert not actor.work_area.overlapping and actor.robot.opacity() == 1
    execution._finish()
    execution.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("outcome", ["complete", "cancel"])
def test_ordinary_runner_creates_character_only_when_enabled_and_releases_it(qtbot, enabled, outcome):
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(1000, 650)
    host.show()
    created = []
    def factory(_identity, _context, *, parameters, parent):
        execution = WaitingDemo(host, parameters=parameters, parent=parent)
        created.append(execution)
        return execution
    plan = demo_plan(("demo.setup-models-accounts",), {"character_enabled": enabled})
    runner = ScenarioPlanRunner(SimpleNamespace(session_tainted=False), plan, execution_factory=factory)
    reports = []
    runner.completed.connect(reports.append)
    runner.start()
    qtbot.waitUntil(lambda: bool(created) and created[0].started)
    execution = created[0]
    if enabled:
        companion = execution.demonstration_character
        assert companion is attach_character(execution)
        assert companion.director.actor.power.busy  # Start did not await the entrance animation.
        assert len(host.findChildren(RobotActor)) == 1
    else:
        assert not hasattr(execution, "demonstration_character")
        assert not host.findChildren(RobotActor)
    if outcome == "complete":
        execution._finish()
    else:
        runner.cancel()
    qtbot.waitUntil(lambda: bool(reports))
    assert reports[0]["status"] == ("passed" if outcome == "complete" else "cancelled")
    if enabled:
        evidence = execution.final_evidence["character"]
        assert evidence["enabled"] and evidence["extra_animation_waits"] == 0
        assert evidence["hosts"] == 1 and "error" not in evidence
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not host.findChildren(RobotActor)


def test_action_scopes_follow_sustained_work_pause_and_switch_host_without_polling_mouse(qtbot, monkeypatch):
    import screph_character.demos.companion as module
    wall = [0.]
    monkeypatch.setattr(module, "monotonic", lambda: wall[0])
    host, second = QWidget(), QWidget()
    for window in (host, second):
        qtbot.addWidget(window)
        window.resize(1000, 650)
        window.show()
    target = QPushButton("Actual UI control", host)
    target.setGeometry(730, 65, 160, 45)
    target.show()
    geometry = target.geometry()
    execution = WaitingDemo(host, parameters={})
    companion = attach_character(execution)
    companion.timer.stop()
    execution.clock = ActiveClock(lambda: wall[0])
    execution.start()
    def advance(seconds):
        for _ in range(round(seconds / .05)):
            wall[0] += .05
            companion._tick()
            QCoreApplication.processEvents()
    advance(2.)
    actor = companion.director.actor
    assert companion.evidence["greetings"] == 1
    with execution.cursor.intent("click", action_seconds=8.):
        execution.cursor.point(lambda: target, 100, reduced_motion=True)
    emit_timing(execution, "pointer_start", target=target.objectName())
    advance(4.2)
    assert companion.evidence["action_scopes"] == 1
    assert companion.activity.records and companion.activity.records[-1]["status"] == "reached"
    assert target.geometry() == geometry
    clicked = []
    target.clicked.connect(lambda: clicked.append(True))
    qtbot.mouseClick(target, Qt.MouseButton.LeftButton)
    assert clicked == [True]
    execution.clock.pause()
    pose, elapsed = QPointF(actor.robot.pos()), actor.robot.time
    advance(20.)
    assert actor.robot.pos() == pose and actor.robot.time == elapsed
    execution.clock.resume()
    emit_timing(execution, "action_complete", action="current")
    assert not companion.activity._scopes
    execution.host = second
    execution.cursor.set_host(second)
    emit_timing(execution, "scene_ready", surface="next")
    assert companion.director.host is second and companion.director.actor is not actor
    advance(.2)
    assert companion.evidence["greetings"] == 1
    execution._finish()
    assert not companion.timer.isActive()
    assert not execution.final_evidence["character"].get("error")
    execution.deleteLater()


def test_rapid_corner_pointer_transit_never_opens_companion_relocation_scopes(qtbot, monkeypatch):
    import screph_character.demos.companion as module
    wall = [0.]
    monkeypatch.setattr(module, "monotonic", lambda: wall[0])
    host = QWidget()
    host.resize(1000, 650)
    qtbot.addWidget(host)
    first, second = QPushButton("First", host), QPushButton("Second", host)
    first.setGeometry(30, 30, 90, 30)
    second.setGeometry(880, 570, 90, 30)
    host.show()
    execution = WaitingDemo(host, parameters={})
    execution.clock = ActiveClock(lambda: wall[0])
    companion = attach_character(execution)
    companion.timer.stop()
    execution.start()

    def advance(seconds):
        for _ in range(round(seconds/.05)):
            wall[0] += .05
            companion._tick()
            QCoreApplication.processEvents()

    advance(3.)
    actor = companion.director.actor
    position = QPointF(actor.robot.pos())
    for target in (first, second)*8:
        execution.cursor.point(lambda target=target: target, 100, reduced_motion=True)
        emit_timing(execution, "pointer_start", target=target.text())
        advance(.1)
        assert actor.robot.pos() == position
        assert not actor.relocation.active and not companion.activity._scopes
    assert not companion.activity.records and companion.evidence["action_scopes"] == 0
    with execution.cursor.intent("click", action_seconds=2.):
        execution.cursor.point(lambda: second, 100, reduced_motion=True)
    assert companion.activity._scopes
    advance(2.)
    assert not actor.relocation.active and not companion.activity.records
    execution.cursor.stop()
    assert not companion.activity._scopes and not actor.relocation.active
    assert not companion.activity.records
    execution._finish()
    execution.deleteLater()


def test_destroying_execution_without_finish_releases_the_surviving_host_overlay(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(1000, 650)
    host.show()
    execution = WaitingDemo(host, parameters={})
    attach_character(execution)
    execution.start()
    qtbot.waitUntil(lambda: bool(host.findChildren(RobotActor)))
    evidence = execution.final_evidence
    execution.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not host.findChildren(RobotActor)
    assert evidence["character"]["hosts"] == 1 and "error" not in evidence["character"]


def test_prepared_narration_event_binds_mp3_to_the_same_player_and_cleans_up(qtbot, tmp_path):
    from application_test_lab.narration import DemoNarration
    from screph_character.tests.audio_fixture import narration_bundle
    root, text = narration_bundle(tmp_path / "narration")
    host = QWidget()
    qtbot.addWidget(host)
    host.resize(1000, 650)
    host.show()
    execution = WaitingDemo(host, parameters={"narration_locale": "ru-RU"}, parent=host)
    companion = attach_character(execution)
    execution.start()
    voice = execution.demo_narration = DemoNarration(
        execution, asset_directory=root, text_resolver=lambda text, locale: text)
    voice.audio.output.setVolume(0)
    execution.defer(voice.stop)
    try:
        voice.play(text)
        actor = companion.director.actor
        assert companion.evidence["audio_bindings"] == 1
        assert actor.lip_sync.player is voice.audio.player
        qtbot.waitUntil(lambda: actor.lip_sync._track is not None or bool(actor.lip_sync.error), timeout=5000)
        assert not actor.lip_sync.error
        assert actor.lip_sync._track.duration == pytest.approx(6, abs=.15)
        emit_timing(execution, "audio_start", text=text)
        assert companion.evidence["audio_bindings"] == 1
        execution._finish()
        assert not voice.busy and not companion.timer.isActive()
        assert actor.lip_sync.player is None
    finally:
        execution._finish()
        execution.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
