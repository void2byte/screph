"""What is sent as the subject of a question, and how the line above the field names it.

A stand-in canvas keeps these checks short; test_agent_conversation_subject.py covers the real window.
"""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QWidget

from ai_agent.contracts import AgentContextSnapshot
from ai_agent.runtime import AIAgentRuntime


class _Canvas(QObject):
    selection_subject_changed = Signal()
    selection_set_changed = Signal()
    elements_changed_signal = Signal()
    features_changed_signal = Signal()
    edges_changed_signal = Signal()
    project_data_loaded = Signal()

    def __init__(self):
        super().__init__()
        self.elements_cache = {key: SimpleNamespace(id=key, name=name, image_series=[])
                               for key, name in (("2", "Вход"), ("4", "Выход"))}
        self.features_cache, self.edges_map = {}, {}
        self.feature_matches_map = {"match-1": SimpleNamespace(id="match-1", feature_id="")}
        self.selection_set, self._project_generation = (), 1
        self.current_project_file_path = "C:/projects/menu.json"
        self.select("4")

    def select(self, element_id):
        self.selection_subject = SimpleNamespace(
            kind=SimpleNamespace(value="element" if element_id else "none"), id=element_id)


class _Execution(QObject):
    idle = Signal()
    drain_changed = Signal()


GENERAL = AgentContextSnapshot(source="selector", competence="canvas")


def _about(kind, subject_id):
    return AgentContextSnapshot(source="selector", competence="canvas", subject_type=kind, subject_id=subject_id,
                                metadata={"entrypoint": "context_menu"})


@pytest.fixture
def canvas():
    QApplication.instance() or QApplication([])
    return _Canvas()


@pytest.fixture
def runtime(canvas):
    runtime = AIAgentRuntime.__new__(AIAgentRuntime)
    runtime._attachments = {"selector_canvas": canvas}
    runtime.action_router = SimpleNamespace(adapters={})
    return runtime


@pytest.mark.parametrize("kind,subject_id", [("element", "2"), ("match", "match-1")])
def test_question_about_an_object_stays_about_it_in_the_project_as_it_is_now(runtime, canvas, kind, subject_id):
    canvas.current_project_file_path = "C:/projects/moved.json"
    context = runtime.refresh_chat_context(_about(kind, subject_id))
    assert (context.subject_type, context.subject_id) == (kind, subject_id)
    assert context.project_path == "C:/projects/moved.json"


def test_general_question_follows_the_selection(runtime, canvas):
    first = runtime.refresh_chat_context(GENERAL)
    canvas.select("2")
    assert (first.subject_id, runtime.refresh_chat_context(first).subject_id) == ("4", "2")


def test_deleted_object_or_another_project_is_reported_and_undo_brings_it_back(runtime, canvas):
    context = runtime.refresh_chat_context(_about("element", "2"))
    frame = canvas.elements_cache.pop("2")
    gone = runtime.refresh_chat_context(context)
    assert gone.subject_id == "2" and gone.metadata["subject_missing"] is True
    canvas.elements_cache["2"] = frame
    assert "subject_missing" not in runtime.refresh_chat_context(gone).metadata
    canvas._project_generation, canvas.current_project_file_path = 2, "C:/projects/other.json"
    assert runtime.refresh_chat_context(context).metadata["subject_missing"] is True  # Its own frame "2" is another one.


def test_line_names_the_subject_that_is_sent_and_offers_the_selection(runtime, canvas):
    from ai_agent.ui.conversation_subject import ConversationSubjectLine

    composer, live = QWidget(), []
    workspace = SimpleNamespace(views=SimpleNamespace(composer_frame=composer), runtime=runtime, isVisible=lambda: True,
                                _chat_execution=_Execution(), has_live_task=lambda: bool(live),
                                context=runtime.refresh_chat_context(_about("element", "2")))
    workspace.set_invocation_context = lambda context: setattr(workspace, "context", context)
    line = ConversationSubjectLine(workspace)

    def shown():
        line.refresh()
        return line.text(), "" if line.take_button.isHidden() else line.take_button.text()

    assert shown() == ("О чём: рамка «Вход»", "Взять текущее выделение")
    canvas.select("2")
    assert shown() == ("О чём: рамка «Вход»", "")  # The same object is selected: there is nothing to take.
    canvas.select("4")
    live.append("task")
    assert shown()[1] == ""  # Unfinished work keeps its subject.
    live.clear()
    del canvas.elements_cache["2"]
    assert shown()[0] == "О чём: рамка «Вход» — такого предмета в открытом проекте уже нет"
    line.take_button.click()
    assert shown() == ("О чём: рамка «Выход» — текущее выделение", "")
    composer.deleteLater()
