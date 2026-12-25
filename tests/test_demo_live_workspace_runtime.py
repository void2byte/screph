"""Live edits are atomic and never replace an already running scene."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from application_test_lab.demo_authoring import empty_script
from application_test_lab.demo_live_workspace import DemoLiveWorkspace
from application_test_lab.demo_script_runtime import SceneCommands, scene_values
from application_test_lab.guided_tour.clock import ActiveClock


SCENARIO = "demo.program-overview"


class Execution(QObject):
    presentation_event = Signal(object)

    def __init__(self, now):
        super().__init__()
        self.scenario_id = SCENARIO
        self.parameters = {"demo_script": json.dumps(empty_script(SCENARIO)), "narration_enabled": False}
        self.clock = ActiveClock(now=lambda: now[0])
        self.advancing = False
        self.cancel_requested = False
        self.events = []
        self.presentation_event.connect(self.events.append)


class Session(QObject):
    def __init__(self, now):
        super().__init__()
        self.ex = Execution(now)
        self._user_paused = False
        self._zoom_record = self.zoom = self.actor = None
        self.hold_seconds = 2.
        self.status_message = ""


@pytest.fixture
def workspace(qapp):
    now = [0.]
    session = Session(now)
    adapter = DemoLiveWorkspace(session)
    yield adapter, session, now
    adapter.close()


def pause(session):
    session._user_paused = True
    session.ex.clock.pause()


def test_apply_changes_only_unstarted_scenes_and_preserves_launch_snapshot(workspace):
    adapter, session, _ = workspace
    keys = [card.key for card in adapter.cards]
    current = SceneCommands(session.ex, keys[0])
    original_values = deepcopy(current.values)
    adapter.scene_entered(current)
    document = adapter.document()
    document["scenes"][keys[0]]["visual_text"] = "Текущая сцена в следующем запуске"
    document["scenes"][keys[1]]["visual_text"] = "Будущая сцена в этом запуске"
    original_parameters = session.ex.parameters
    with pytest.raises(ValueError, match="Приостановите"):
        adapter.apply_document(document)
    assert session.ex.parameters is original_parameters
    pause(session)
    result = adapter.apply_document(document)
    assert result == {"applied_scene_keys": [keys[1]], "deferred_scene_keys": [keys[0]], "saved_path": None}
    assert current.values == original_values
    assert json.loads(original_parameters["demo_script"])["scenes"] == {}
    assert scene_values(session.ex, keys[1])["visual_text"] == "Будущая сцена в этом запуске"
    assert scene_values(session.ex, keys[0])["visual_text"] == original_values["visual_text"]
    assert adapter.document() == document
    assert session.ex.events[-1]["event"] == "demo_editor_document"


def test_missing_new_speech_rejects_whole_apply_but_allows_saved_draft(workspace, monkeypatch):
    from application_test_lab import narration, narration_locales
    adapter, session, _ = workspace
    session.ex.parameters.update(narration_enabled=True, narration_locale="ru-RU")
    document = adapter.document()
    keys = [card.key for card in adapter.cards]
    document["scenes"][keys[0]]["visual_text"] = "Эта правка тоже не должна примениться"
    document["scenes"][keys[1]]["speech_text"] = "Совершенно новая запись"
    calls = []
    monkeypatch.setattr(narration_locales, "localized_text", lambda text, locale: text)
    def unavailable(text, **kwargs):
        calls.append(text)
        raise RuntimeError("missing clip")
    monkeypatch.setattr(narration, "narration_asset", unavailable)
    original = session.ex.parameters["demo_script"]
    pause(session)
    with pytest.raises(ValueError, match="нет готовой озвучки"):
        adapter.apply_document(document)
    assert calls == ["Совершенно новая запись"]
    assert session.ex.parameters["demo_script"] == original
    assert adapter.document() != document
    assert not session.ex.events
    adapter.save_document(document)
    assert adapter.document() == document
    assert session.ex.parameters["demo_script"] == original
    assert len(calls) == 1


def test_score_marks_use_existing_audio_without_synthesis(workspace, monkeypatch):
    from application_test_lab import narration
    adapter, session, _ = workspace
    session.ex.parameters["narration_enabled"] = True
    document = adapter.document()
    key = adapter.cards[0].key
    # A valid mark changes the score while the spoken text stays byte-identical.
    document["scenes"][key]["speech_text"] += " [[skrep 00:01.000 listen 1s]]"
    monkeypatch.setattr(narration, "narration_asset", lambda *_args, **_kwargs: pytest.fail("unchanged speech checked"))
    pause(session)
    adapter.apply_document(document)
    assert "[[skrep 00:01.000 listen 1s]]" in scene_values(session.ex, key)["speech_text"]


def test_timeline_uses_shared_active_clock_and_bounds_observations(workspace):
    adapter, session, now = workspace
    key = adapter.cards[0].key
    scene = SimpleNamespace(key=key, values=adapter.document()["scenes"][key], evidence={"status": "completed"})
    adapter.scene_entered(scene)
    now[0] = 2.
    adapter.command_started(scene, 0)
    pause(session)
    now[0] = 102.
    assert adapter.snapshot()["active_s"] == 2.
    session.ex.clock.resume()
    session._user_paused = False
    now[0] = 103.
    adapter.command_finished(scene, 0)
    row = adapter.snapshot()["timeline"][0]
    assert (row["started_s"], row["finished_s"], row["status"]) == (2., 3., "completed")
    for index in range(300):
        session.ex.presentation_event.emit({"event": "wait_end", "reason": str(index)})
    assert len(adapter.snapshot()["events"]) == 160
    adapter.scene_left(scene)
    assert adapter.snapshot()["scenes"][0]["status"] == "completed"
    assert adapter.snapshot()["scenes"][1]["status"] == "upcoming"


def test_foreign_invalid_document_and_closed_session_cannot_apply(workspace, tmp_path):
    adapter, session, _ = workspace
    document = adapter.document()
    document["scenario_id"] = "demo.documentation-surfaces"
    with pytest.raises(ValueError, match="другой демонстрации"):
        adapter.save_document(document)
    document = adapter.document()
    document["scenes"][adapter.cards[0].key]["commands"].append({"kind": "arbitrary"})
    with pytest.raises(ValueError, match="Неизвестная команда"):
        adapter.save_document(document)
    session.ex.output = tmp_path
    assert adapter.save_recovery_json('{"unfinished":') == str(tmp_path / "demo-live-draft.json.txt")
    assert (tmp_path / "demo-live-draft.json.txt").read_text(encoding="utf-8") == '{"unfinished":'
    adapter.close()
    with pytest.raises(ValueError, match="завершён"):
        adapter.apply_document(adapter.document())


def test_saved_document_still_applies_and_extends_only_presentation_budget(workspace):
    from application_test_lab.plans import RunPlan
    from application_test_lab.runner import ScenarioPlanRunner
    adapter, session, _ = workspace
    runner = ScenarioPlanRunner(SimpleNamespace(session_tainted=False), RunPlan((SCENARIO,)))
    runner._index = 0
    runner._active = session.ex
    runner._editor_pause_started = 100.
    runner._scenario_deadline_clock = 1000.
    definition = runner._definitions[SCENARIO]
    runner._editor_allowance_ms = runner._authored_allowance_ms(definition, session.ex.parameters)
    session.ex.demo_editor = session
    session.workspace = adapter
    connection = session.ex.presentation_event.connect(runner._on_presentation_event)
    try:
        document = adapter.document()
        key = adapter.cards[0].key
        document["scenes"][key]["commands"].append({"kind": "pause", "seconds": 20.})
        adapter.save_document(document)
        assert runner._scenario_deadline_clock == 1000.
        pause(session)
        adapter.apply_document(document)
        assert runner._scenario_deadline_clock == 1020.
        document["scenes"][key]["commands"].pop()
        adapter.apply_document(document)
        document["scenes"][key]["commands"].append({"kind": "pause", "seconds": 20.})
        adapter.apply_document(document)
        assert runner._scenario_deadline_clock == 1020.
        request = adapter._pending_document
        runner._active = None
        acknowledgement = {"request_id": request["request_id"], "scenario_id": SCENARIO,
                           "status": "saved", "document": request["document"]}
        assert runner.acknowledge_demo_document(acknowledgement) == {"accepted": True}
        assert runner.acknowledge_demo_document(acknowledgement)["accepted"] is False
    finally:
        QObject.disconnect(connection)


def test_session_window_survives_host_swap_and_space_in_text_is_not_pause(qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLineEdit, QWidget
    from application_test_lab.demo_editor import DemoEditorSession
    from application_test_lab.execution import ScenarioExecution

    ex = ScenarioExecution()
    ex.scenario_id = SCENARIO
    ex.parameters = {"editor_mode": True, "demo_script": json.dumps(empty_script(SCENARIO))}
    ex.clock = ActiveClock()
    ex.final_evidence = {}
    ex.advancing = ex.cancel_requested = False
    ex.waiting = None
    host = QWidget()
    host.setObjectName("workspaceFirstHost")
    host.show()
    qtbot.addWidget(host)
    ex.host = host
    session = DemoEditorSession(ex)
    window = session.workspace_window
    try:
        scene = SimpleNamespace(key="introduction", values=session.workspace.document()["scenes"]["introduction"])
        session.enter_scene(scene)
        session.timer.stop()
        assert window.isWindow() and window.parentWidget() is None and window.isVisible()
        second = QWidget()
        second.setObjectName("workspaceSecondHost")
        text = QLineEdit(second)
        second.show()
        qtbot.addWidget(second)
        ex.host = second
        session._sync_host()
        assert session.workspace_window is window and window.isVisible()
        qtbot.keyClicks(text, "one two")
        assert text.text() == "one two" and not ex.clock.paused
        qtbot.keyClick(second, Qt.Key.Key_Space)
        assert ex.clock.paused
    finally:
        session.close()
    assert session.workspace_window is None
    assert not ex.clock.paused


def test_local_copy_precedes_ack_and_queued_edits_keep_merged_baseline(workspace, tmp_path):
    from application_test_lab.demo_authoring import ScriptStore
    adapter, session, _ = workspace
    session.ex.output = tmp_path
    document = adapter.document()
    first, second = [card.key for card in adapter.cards[:2]]
    document["scenes"][first]["visual_text"] = "Первый черновик"
    result = adapter.save_document(document)
    assert result["saved_path"] == str(tmp_path / "edited-scripts" / (SCENARIO + ".json"))
    assert ScriptStore(tmp_path / "edited-scripts").load(SCENARIO) == document
    request = session.ex.events[-1]
    document["scenes"][first]["visual_text"] = "Второй черновик"
    adapter.save_document(document)
    assert len(session.ex.events) == 1
    merged = deepcopy(request["document"])
    merged["scenes"][second]["visual_text"] = "Параллельная правка центра"
    merged["scenes"][first]["agent_notes"] = "Заметка центра в той же сцене"
    receipt = {"request_id": request["request_id"], "scenario_id": SCENARIO,
               "status": "saved", "document": merged}
    assert adapter.acknowledge_document(receipt) == {"accepted": True}
    queued = session.ex.events[-1]
    assert queued["request_id"] != request["request_id"]
    assert queued["base_document"] == merged
    assert queued["document"]["scenes"][first]["visual_text"] == "Второй черновик"
    assert queued["document"]["scenes"][second]["visual_text"] == "Параллельная правка центра"
    assert queued["document"]["scenes"][first]["agent_notes"] == "Заметка центра в той же сцене"
    rejection = {"request_id": queued["request_id"], "scenario_id": SCENARIO,
                 "status": "rejected", "error": "Параллельный конфликт"}
    adapter.acknowledge_document(rejection)
    assert adapter.snapshot()["persistence_status"] == "error"
    adapter.save_document(adapter.document())
    assert session.ex.events[-1]["request_id"] != queued["request_id"]
    assert session.ex.events[-1]["base_document"] == merged
    assert adapter.acknowledge_document(receipt)["accepted"] is False


def test_native_practice_pause_uses_owner_phase_timer_and_narration_once(qtbot):
    from PySide6.QtWidgets import QPushButton, QWidget
    from application_test_lab.demo_editor import DemoEditorSession
    from application_test_lab.execution import ScenarioExecution
    from application_test_lab.journeys.cv_demonstration import _link_playback_clock
    from screen_selector.cv.practice.demo_playback import DemoPlayback

    class Jobs(QObject):
        completed = Signal(object, object)
        def cancel(self, _reason):
            pass

    class Voice(QObject):
        finished = Signal()
        busy = True
        def __init__(self):
            super().__init__()
            self.pauses = self.resumes = 0
        def pause(self):
            self.pauses += 1
        def resume(self):
            self.resumes += 1
        def stop(self):
            self.busy = False

    ex = ScenarioExecution()
    ex.parameters = {"editor_mode": False}
    ex.clock = ActiveClock()
    ex.final_evidence = {}
    ex.scenario_id = SCENARIO
    ex.waiting = None
    session = DemoEditorSession(ex)
    ex.demo_editor = session
    scene = SimpleNamespace(key="practice", values={"gestures": []})
    session.enter_scene(scene)
    session.enabled = True
    dialog = QWidget()
    qtbot.addWidget(dialog)
    dialog.play, dialog.pause = QPushButton(dialog), QPushButton(dialog)
    cursor = SimpleNamespace(pause=lambda: None, resume=lambda: None, stop=lambda: None)
    jobs = Jobs()
    playback = DemoPlayback(SimpleNamespace(context_ports=SimpleNamespace(jobs=jobs), mode_box=dialog.play),
                            SimpleNamespace(initial_params=(), changed_params=()), cursor,
                            lambda _: None, dialog)
    dialog.playback = playback
    dialog._play = playback.play
    dialog.play.clicked.connect(dialog._play)
    dialog.pause.clicked.connect(playback.pause)
    voice = ex.demo_narration = Voice()
    playback.narration = voice
    playback.state = "running"
    playback._phase = "feedback"
    playback.timer.start(10000)
    _link_playback_clock(ex, dialog)
    try:
        dialog.pause.click()
        assert ex.clock.paused and playback.state == "paused" and not playback.timer.isActive()
        assert voice.pauses == 1
        # An external state emission cannot resume the editor's shared clock.
        playback.changed.emit()
        assert ex.clock.paused
        dialog.play.click()
        assert not ex.clock.paused and playback.state == "running" and playback.timer.isActive()
        assert voice.resumes == 1
    finally:
        playback.timer.stop()
        playback._narration_deadline.stop()
        session.close()
