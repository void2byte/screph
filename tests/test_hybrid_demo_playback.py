from types import SimpleNamespace
import sys

import pytest
from PySide6.QtCore import QObject, Signal

from application_test_lab.demo_playback import DemonstrationPlayback
from application_test_lab.launch_notice_preferences import LaunchNoticePreferences
from application_test_lab.model_preferences import ModelLimitsPreferences
from application_test_lab.playback_policy import PlaybackRoute, playback_routes, route_groups


class Controller(QObject):
    event_received = Signal(object)
    report_saved = Signal(object, str)
    error_received = Signal(str)
    process_finished = Signal(int)
    instances = []

    def __init__(self, owner, *, session_root, parent=None):
        super().__init__(parent)
        self.owner, self.session_root = owner, session_root
        self.stopped = 0
        self.session = SimpleNamespace(is_process_running=False, terminate=self.shutdown)
        self.instances.append(self)

    def run(self, plan):
        self.plan = plan
        self.session.is_process_running = True

    def shutdown(self):
        self.stopped += 1

    def finish(self, status="passed"):
        self.report_saved.emit({"status": status}, str(self.session_root / "report.json"))
        self.session.is_process_running = False
        self.process_finished.emit(0)


class Notice(QObject):
    proceed_requested = Signal()
    cancel_requested = Signal()
    instances = []

    def __init__(self, entries, parent=None, **options):
        super().__init__(parent)
        self.entries = entries
        self.options = options
        self.visible = False
        self.instances.append(self)

    def open(self):
        self.visible = True

    def accept(self):
        self.visible = False
        self.proceed_requested.emit()

    def reject(self):
        self.visible = False
        self.cancel_requested.emit()


class ReadyNarration(QObject):
    progress = Signal(int, int)
    finished = Signal(object)
    busy = False

    def start(self, scenario_ids=None, *, include_launch_notice=True, **options):
        self.options = options
        self.finished.emit(SimpleNamespace(ok=True))

    def cancel(self):
        pass


@pytest.fixture
def player_factory(qapp, tmp_path, monkeypatch):
    Controller.instances = []
    Notice.instances = []
    monkeypatch.setattr("application_test_lab.narration_preparation.NarrationPreparation", ReadyNarration)
    monkeypatch.setattr("application_test_lab.demo_playback.TestLabController", Controller)
    monkeypatch.setattr("application_test_lab.demo_playback.LivePlaybackController", Controller)
    monkeypatch.setattr("application_test_lab.demo_playback.get_project_root", lambda: tmp_path)
    monkeypatch.setattr("application_test_lab.runtime_commands.script_python", lambda *_: sys.executable)
    application = SimpleNamespace(main_window=None)
    monkeypatch.setattr("application_test_lab.demo_playback.playback_routes", lambda ids, app: tuple(
        PlaybackRoute(i, "current" if i == "demo.setup-models-accounts" else "isolated", "reason") for i in ids))
    players = []

    def make(*, notice=True):
        from application_test_lab.demo_authoring import ScriptStore
        preferences = (LaunchNoticePreferences(tmp_path / "notices.json") if notice
                       else SimpleNamespace(should_show=lambda: False))
        player = DemonstrationPlayback(qapp,
            preferences=ModelLimitsPreferences(tmp_path / "limits.json"),
            notice_preferences=preferences, notice_factory=Notice,
            application_provider=lambda: application, script_store=ScriptStore(tmp_path / "scripts"))
        players.append(player)
        return player

    yield make
    for player in players:
        player.close()
        player.deleteLater()


@pytest.mark.parametrize("language", ["en_US", "zh_CN"])
def test_ui_english_and_chinese_freeze_english_speech_for_batch(qtbot, player_factory, language):
    from PySide6.QtWidgets import QWidget
    player = player_factory()
    window = QWidget()
    qtbot.addWidget(window)
    window.translation_manager = SimpleNamespace(current_language=language)
    player.application_provider = lambda: SimpleNamespace(main_window=window)
    player.start(["demo.applied-learning"], None)
    assert player._narration_preparation.options["locale"] == "en-US"
    notice = Notice.instances[-1]
    assert notice.options["narration_locale"] == "en-US"
    window.translation_manager.current_language = "ru_RU"
    notice.accept()
    qtbot.waitUntil(lambda: player.controller is not None)
    assert player.controller.plan.parameters["demo.applied-learning"]["narration_locale"] == "en-US"
    player.controller.finish()


def test_mixed_batch_preserves_order_and_uses_both_hosts(qtbot, player_factory):
    player = player_factory()
    player.start(["demo.canvas-project", "demo.setup-models-accounts", "demo.program-overview"], None)
    assert player.busy and not Controller.instances
    notice = Notice.instances[-1]
    assert [entry.mode for entry in notice.entries] == ["isolated", "current", "isolated"]
    notice.accept()
    qtbot.waitUntil(lambda: player.controller is not None)
    first = player.controller
    assert first.plan.scenario_ids == ("demo.program-overview",)
    first.finish()
    qtbot.waitUntil(lambda: player.controller is not None and player.controller is not first)
    second = player.controller
    assert second.owner is player._application
    assert second.plan.scenario_ids == ("demo.setup-models-accounts",)
    second.event_received.emit({"event": "scenario_started", "scenario_id": "demo.setup-models-accounts"})
    assert "2 из 3" in player.message
    second.finish()
    qtbot.waitUntil(lambda: player.controller is not None and player.controller is not second)
    third = player.controller
    assert third.plan.scenario_ids == ("demo.canvas-project",)
    third.finish()
    assert not player.busy
    assert player.report["status"] == "passed"
    assert len(player.report["batches"]) == 3
    assert len(Notice.instances) == 1


def test_notice_and_voice_are_skipped_after_four_actual_presentations(player_factory):
    for _ in range(4):
        player = player_factory()
        player.start(["demo.canvas-project"], None)
        assert player.busy and player.controller is None
        Notice.instances[-1].reject()
        assert not player.busy
    player = player_factory()
    player.start(["demo.canvas-project"], None)
    assert len(Notice.instances) == 4
    assert player.controller is not None
    assert len(Controller.instances) == 1
    player.controller.finish()


def test_playback_reports_use_project_tmp(player_factory, tmp_path, qtbot):
    player = player_factory()
    player.start(["demo.canvas-project"], None)
    assert player._session_root.is_relative_to(tmp_path / ".tmp" / "application-test-lab")
    assert player.controller is None
    Notice.instances[-1].accept()
    qtbot.waitUntil(lambda: player.controller is not None)
    player.controller.finish()
    assert player.report_path and player.report_path.startswith(str(tmp_path / ".tmp"))


def test_invalid_selection_does_not_use_notice_allowance(player_factory):
    player = player_factory()
    player.start(["unknown"], None)
    assert not Notice.instances and not Controller.instances
    assert player.notice_preferences.should_show()


def test_cancel_between_hosts_does_not_launch_remaining_group(qtbot, player_factory):
    player = player_factory(notice=False)
    player.start(["demo.program-overview", "demo.setup-models-accounts"], None)
    player.controller.finish()
    player.stop()
    qtbot.wait(1)
    assert not player.busy and len(Controller.instances) == 1


def test_safe_host_becoming_unavailable_does_not_silently_launch_process(qtbot, player_factory, monkeypatch):
    player = player_factory()
    player.start(["demo.setup-models-accounts"], None)
    monkeypatch.setattr("application_test_lab.demo_playback.playback_routes", lambda ids, app: (
        PlaybackRoute(ids[0], "isolated", "Window closed"),))
    Notice.instances[-1].accept()
    qtbot.waitUntil(lambda: not player.busy)
    assert not player.busy and not Controller.instances
    assert "Window closed" in player.message


def test_policy_defaults_mutating_and_new_routes_to_educational_window(monkeypatch):
    monkeypatch.setattr("application_test_lab.playback_policy.current_selector", lambda app: object())
    monkeypatch.setattr("application_test_lab.playback_policy.live_unavailable_reason", lambda *args: "")
    ids = ("demo.program-overview", "demo.setup-models-accounts", "demo.canvas-project", "demo.project-code")
    routes = playback_routes(ids, object())
    assert [route.mode for route in routes] == ["isolated", "current", "isolated", "isolated"]
    assert [len(group) for group in route_groups(routes)] == [1, 1, 2]
    monkeypatch.setattr("application_test_lab.playback_policy.live_unavailable_reason", lambda *args: "Recording")
    fallback = playback_routes(("demo.setup-models-accounts",), object())[0]
    assert fallback.mode == "isolated" and "Recording" in fallback.reason


def test_late_signals_cannot_change_or_stop_the_next_host(qtbot, player_factory, monkeypatch):
    monkeypatch.setattr(Controller, "deleteLater", lambda _self: None)
    player = player_factory(notice=False)
    player.start(["demo.program-overview", "demo.setup-models-accounts"], None)
    previous = player.controller
    previous.finish()
    qtbot.waitUntil(lambda: player.controller is not None and player.controller is not previous)
    current = player.controller
    previous.report_saved.emit({"status": "failed"}, "late.json")
    previous.error_received.emit("late error")
    previous.event_received.emit({"event": "scenario_started", "scenario_id": "demo.program-overview"})
    qtbot.wait(1)
    assert current.stopped == 0 and player._group_report is None
    assert not player._error_message and len(player._reports) == 1
    current.finish()
    assert player.report["status"] == "passed"


@pytest.mark.parametrize("fatal", [False, True])
def test_completed_demo_with_scene_errors_continues_next_host_but_report_stays_failed(qtbot, player_factory, fatal):
    player = player_factory(notice=False)
    player.start(["demo.program-overview", "demo.setup-models-accounts"], None)
    first = player.controller
    report = {"status": "failed", "requires_restart": fatal, "results": [
        {"status": "failed", "evidence": {"demonstration_completed_with_errors": True}}]}
    first.report_saved.emit(report, str(first.session_root / "report.json"))
    first.session.is_process_running = False
    first.process_finished.emit(0)
    if fatal:
        assert not player.busy and len(Controller.instances) == 1
    else:
        qtbot.waitUntil(lambda: player.controller is not None and player.controller is not first)
        assert player.controller.plan.scenario_ids == ("demo.setup-models-accounts",)
        player.controller.finish()
        assert not player.busy and player.report["status"] == "failed"
        assert len(player.report["batches"]) == 2


def test_startup_failure_closes_notice_without_leaving_player_busy(player_factory):
    class BrokenNotice(Notice):
        def open(self):
            super().open()
            raise RuntimeError("cannot show")

    player = player_factory()
    player.notice_factory = BrokenNotice
    player.start(["demo.canvas-project"], None)
    assert not player.busy and player._notice is None
    assert not Notice.instances[-1].visible
    assert "cannot show" in player.message


@pytest.mark.parametrize("notice_enabled", [True, False])
def test_skills_demo_prepares_voice_before_launch_and_uses_narrated_notice(
        qtbot, player_factory, monkeypatch, notice_enabled):
    player = player_factory(notice=notice_enabled)
    preparation = []
    def prepare(ids, **kwargs):
        preparation.append((ids, kwargs))
        player._narration_preparation.finished.emit(SimpleNamespace(ok=True))
    monkeypatch.setattr(player._narration_preparation, "start", prepare)

    class NarratedNotice(Notice):
        def __init__(self, entries, parent=None, *, narration_enabled=True, **options):
            super().__init__(entries, parent, **options)
            self.narration_enabled = narration_enabled

    player.notice_factory = NarratedNotice
    player.start(["demo.agent-skills"], None)
    expected_preparation = [(("demo.agent-skills",), {"include_launch_notice": notice_enabled, "locale": "ru-RU"})]
    assert preparation == expected_preparation and player.busy
    if notice_enabled:
        notice = Notice.instances[-1]
        assert notice.narration_enabled is True and notice.visible
        assert player.controller is None
        notice.accept()
        qtbot.waitUntil(lambda: player.controller is not None)
    else:
        assert Notice.instances == []
    assert player.controller.plan.scenario_ids == ("demo.agent-skills",)
    assert player.controller.plan.parameters["demo.agent-skills"]["narration_enabled"] is True
    assert player.controller.plan.parameters["demo.agent-skills"]["show_hints"] is False
    player.controller.finish()
    assert not player.busy and preparation == expected_preparation


def test_skills_and_canvas_batch_requires_both_narration_catalogues(
        player_factory, monkeypatch):
    player = player_factory()
    starts = []
    monkeypatch.setattr(player._narration_preparation, "start", lambda ids, **kwargs: starts.append((ids, kwargs)))
    player.start(["demo.agent-skills", "demo.canvas-project"], None)
    assert starts == [(("demo.agent-skills", "demo.canvas-project"), {"include_launch_notice": True, "locale": "ru-RU"})] and player.busy
    assert player.controller is None and Notice.instances == []
    player._narration_prepared(SimpleNamespace(ok=False, error=SimpleNamespace(message="audio unavailable")))
    assert not player.busy and "audio unavailable" in player.message
    assert player.controller is None and Notice.instances == []
