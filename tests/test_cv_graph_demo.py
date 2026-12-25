from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest


def test_functional_actions_allow_owned_child_window_but_not_unrelated_modal_target(qtbot, qapp):
    from PySide6.QtWidgets import QDialog, QPushButton
    from application_test_lab.ros_film.workflow_actions import NativeQtActions
    modal = QDialog()
    qtbot.addWidget(modal)
    modal.setModal(True)
    modal.show()
    child = QDialog(modal)
    button = QPushButton("Child editor", child)
    child.show()
    unrelated = QPushButton("Other window")
    qtbot.addWidget(unrelated)
    unrelated.show()
    qapp.processEvents()
    actions = NativeQtActions(SimpleNamespace(panel_focus=SimpleNamespace(focus=lambda widget: None)))
    assert list(actions.move(button)) == []
    assert list(actions.click(button)) == []
    with pytest.raises(RuntimeError, match="bypass an active modal"):
        list(actions.move(unrelated))
    child.close()
    modal.close()


def test_functional_graph_route_has_no_presentation_parameters_or_holds(qapp, tmp_path):
    from application_test_lab.catalog import scenario_catalog
    from application_test_lab.registry import create_execution
    from application_test_lab.cv_graph_demo.workflow import FUNCTIONAL_ID, GraphWorkflowExecution, functional_route
    definition = next(item for item in scenario_catalog() if item.scenario_id == FUNCTIONAL_ID)
    assert {item.name for item in definition.parameters} == {"screenshots"}
    execution = create_execution(FUNCTIONAL_ID, SimpleNamespace(workspace_root=tmp_path),
                                 parameters={"screenshots": True})
    assert isinstance(execution, GraphWorkflowExecution)
    assert execution.journey is functional_route
    assert execution.timer.interval() == 10
    with pytest.raises(AssertionError, match="presentation delays"):
        execution.settle(1)
    execution.deleteLater()


def test_graph_demo_reuses_every_functional_step_and_has_narration():
    from application_test_lab.cv_graph_demo.content import SCENARIO_ID, SCENES
    from application_test_lab.cv_graph_demo.execution import GraphDemoNavigation
    from application_test_lab.cv_graph_demo.workflow import STEP_IDS, GraphNavigation
    from application_test_lab.demo_script_catalog import scene_cards
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.narration import text_key
    assert tuple(scene.surface for scene in SCENES) == STEP_IDS
    assert GraphDemoNavigation.prepare is GraphNavigation.prepare
    assert GraphDemoNavigation.present is GraphNavigation.present
    assert list(GraphNavigation.checkpoint(None, "graph_visible")) == []
    cards = scene_cards(SCENARIO_ID)
    assert tuple(card.key for card in cards[1:]) == STEP_IDS
    texts = source_texts((SCENARIO_ID,), include_launch_notice=False)
    assert all(card.speech_text and text_key(card.speech_text) in texts for card in cards)


def test_graph_narration_preflight_prepares_exact_route(qtbot, monkeypatch):
    from application_test_lab.cv_graph_demo.content import SCENARIO_ID
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.narration_preparation import NarrationPreparation

    calls = []
    monkeypatch.setattr("application_test_lab.narration_preparation.prepare_narration",
                        lambda **options: calls.append(options) or "prepared")
    preparation = NarrationPreparation()
    try:
        with qtbot.waitSignal(preparation.finished, timeout=5000) as result:
            preparation.start((SCENARIO_ID,), include_launch_notice=False,
                              scenario_parameters={SCENARIO_ID: {"narration_locale": "ru-RU"}})
        assert result.args[0].ok
        assert len(calls) == 1 and calls[0]["locale"] == "ru-RU"
        assert set(calls[0]["texts"]) == set(source_texts(
            (SCENARIO_ID,), include_launch_notice=False, jokes_enabled=False).values())
        assert not preparation.busy
    finally:
        preparation.deleteLater()


def test_graph_dialog_returns_recording_host_on_synchronous_hide(qtbot):
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QDialog
    from application_test_lab.cv_graph_demo.modal import GraphDialogs

    class Execution(QObject):
        def defer(self, *args):
            pass
        def set_host(self, host):
            self.host = host

    parent, child = QDialog(), QDialog()
    qtbot.addWidget(parent)
    qtbot.addWidget(child)
    parent.show()
    child.show()
    ex = Execution()
    ex.host = child
    dialogs = GraphDialogs(ex, None)
    try:
        dialogs.track_return(child, parent)
        child.hide()
        assert ex.host is parent and ex.host.isVisible()
    finally:
        dialogs.close()


@pytest.mark.parametrize("narration_after_action", [False, True])
def test_graph_speech_cues_hold_sentences_until_the_ui_checkpoint(
        qtbot, tmp_path, monkeypatch, narration_after_action):
    from hashlib import sha256
    from PySide6.QtCore import QObject, Signal
    from application_test_lab.cv_graph_demo import speech_cues

    class Player(QObject):
        positionChanged = Signal(int)
        def position(self):
            return self.current

    class Execution(QObject):
        presentation_event = Signal(object)
        def defer(self, *args):
            pass
        def wait(self, predicate, *args):
            return predicate

    path = tmp_path / "voice.wav"
    path.write_bytes(b"qualified recording")
    monkeypatch.setattr(speech_cues, "CUES", {"scene": (sha256(path.read_bytes()).hexdigest(),
                                                        (("visible", 1.0), ("computed", 2.0)))})
    monkeypatch.setattr(speech_cues, "emit_timing", lambda *args, **kwargs: None)
    commands = ["action", "narration"] if narration_after_action else ["narration", "action"]
    monkeypatch.setattr(speech_cues, "scene_values", lambda *args: {
        "commands": [{"kind": kind} for kind in commands]})
    ex, player, actions = Execution(), Player(), []
    ex.parameters = {"narration_enabled": True}
    ex.recording = SimpleNamespace(_trace_step="scene")
    ex.demo_narration = SimpleNamespace(locale="ru-RU", path=path, busy=True,
        audio=SimpleNamespace(player=player), pause=lambda **kwargs: actions.append("pause"),
        resume=lambda **kwargs: actions.append("resume"))
    gate = speech_cues.GraphSpeechCues(ex)
    ex.presentation_event.emit({"event": "audio_playing", "step": "scene"})
    try:
        player.current = 1000
        player.positionChanged.emit(1000)
        if narration_after_action:
            assert not actions and gate.connection is None
            assert list(gate.checkpoint("visible")) == []
            assert list(gate.checkpoint("computed")) == []
            return
        assert actions == ["pause"]
        wait = gate.checkpoint("visible")
        assert next(wait)()
        assert list(wait) == [] and actions == ["pause", "resume"]
        wait = gate.checkpoint("computed")
        ready = next(wait)
        assert not ready()
        player.current = 2000
        player.positionChanged.emit(2000)
        assert ready()
        assert list(wait) == [] and actions == ["pause", "resume", "pause", "resume"]
        gate.close()
        player.positionChanged.emit(3000)
        assert len(actions) == 4
    finally:
        gate.close()


def test_graph_select_all_delete_preserves_required_nodes_and_undo(qtbot, qapp):
    from screen_selector.cv.pipeline.method_graph_ui.host_widget import AdvancedCVMethodFlowHost
    from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
    from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec, new_graph_edge
    from screen_selector.cv.pipeline.settings_access import CVPipelineSettingsContext
    from screen_selector.cv.panel.context_ports import InMemorySettingsManager
    host = AdvancedCVMethodFlowHost(settings_context=CVPipelineSettingsContext(InMemorySettingsManager()))
    qtbot.addWidget(host)
    nodes = [build_graph_node(kind, node_id=key) for kind, key in
             (("source_image", "source"), ("preprocess_gamma", "gamma"), ("result_output", "result"))]
    edges = [new_graph_edge("source", "image", "gamma", "image"),
             new_graph_edge("gamma", "image", "result", "image")]
    host.set_graph_spec(GraphSpec(nodes=nodes, edges=edges))
    host.resize(1000, 800)
    host.show()
    host.activateWindow()
    qtbot.waitUntil(host.isActiveWindow)
    view = host.graph_view.view
    view.setFocus()
    qapp.processEvents()
    qtbot.waitUntil(view.hasFocus)
    QTest.keyClick(view, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    assert set(host.graph_view.get_selected_node_ids()) == {"source", "gamma", "result"}
    assert set(host.graph_view.get_selected_edge_ids()) == {edge.id for edge in edges}
    QTest.keyClick(view, Qt.Key.Key_Delete)
    assert {node.node_type for node in host.get_graph_spec().nodes} == {"source_image", "result_output"}
    assert not host.get_graph_spec().edges
    QTest.keyClick(view, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert {node.id for node in host.get_graph_spec().nodes} == {"source", "gamma", "result"}
    assert len(host.get_graph_spec().edges) == 2
