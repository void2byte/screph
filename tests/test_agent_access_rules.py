"""Whose switch closes what: the model Screph calls itself and an agent which the person connected."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.chat.transient_images import AgentImageError
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from ai_agent.history import AgentHistoryStore
from ai_agent.runtime import AIAgentRuntime
from runtime.agent_hosts.general_stop import CODE as ALL_STOPPED
from tests.agents_stop_test_support import stop  # noqa: F401
from tests.settings_test_double import MutableSettingsTestDouble

OFF = "agent.disabled"
ACCESS_OFF = "agent.connected_agents_disabled"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


class Settings(MutableSettingsTestDouble):
    def __init__(self, **values):
        self.values = {f"ai_agent.{key}": value for key, value in values.items()}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return value if expected_type is None or value is None else expected_type(value)


@pytest.fixture
def program(app, tmp_path):
    """A Canvas with one element and one frame; Screph's own agent is switched off."""
    from screen_selector.selector.application.canvas.presentations.pixel_source_resolver import CanvasPixelSourceResolver
    from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
    from screen_selector.selector.domain.image_source import CanvasImageSource
    from tests.test_selector_canvas_selection_area_multi_selection import _make_controller

    canvas, view, element, _feature = _make_controller()
    canvas.main_window_logic.project_undo_service = ProjectUndoService(project_generation=0)
    image = QImage(64, 48, QImage.Format.Format_RGBA8888)
    image.fill(QColor(120, 30, 40))
    source = CanvasImageSource.from_qimage(image, source_ref="timeline-1", frame_ref="frame-1")
    canvas.set_image_source(source)
    canvas.canvas_pixel_source_resolver = CanvasPixelSourceResolver(
        source_provider=lambda: source, revision_provider=lambda: (1, 1))
    settings = Settings(**{"context.allow_images": True, "context.default_payload_mode": "text_with_images"})
    runtime = AIAgentRuntime(settings_manager=settings, history_store=AgentHistoryStore(
        history_path=tmp_path / "history.jsonl", mirror_project_history=False))
    runtime.attach("selector_canvas", canvas)
    context = AgentContextSnapshot(source="selector", competence="canvas", subject_type="element",
                                   subject_id=element.id, session_id="session")
    yield SimpleNamespace(runtime=runtime, settings=settings, element=element, embedded=context,
                          connected=replace(context, connected_agent=True))
    view.close()
    view.deleteLater()


def propose(program, context):
    """The query of the turn and the proposal; what refused it, when nothing is proposed."""
    tools = program.runtime.create_tool_session(AgentChatRequest(
        "turn", "session", "Rename", invocation_context={"surface": "selector", "competence": "canvas"}), context)
    query = tools.invoke("canvas.query_elements", {}).payload
    if query["status"] != "applied":
        return query, None
    proposed = tools.invoke("canvas.rename_elements", {
        "query_ref": query["output"]["query_ref"], "mode": "replace", "text": "Renamed"})
    return proposed.payload, next(iter(proposed.proposed_actions), None)


def confirm(program, context, proposal):
    result = program.runtime.apply_action(ActionRequest(
        proposal["kind"], proposal["input_payload"], context=context, confirmed=True,
        request_id=proposal["action_id"], preview_token=proposal["preview_token"]))
    return {"status": result.status.value, "error_code": result.error_code, "message": result.message,
            "output": dict(result.output_payload)}


def rename(program, context):
    """The whole path of one edit: the query of the turn, the proposal and its confirmation."""
    answer, proposal = propose(program, context)
    return answer if proposal is None else confirm(program, context, proposal)


def test_the_switch_of_screphs_agent_does_not_reach_a_connected_agent(program):
    refused = rename(program, program.embedded)
    assert (refused["status"], refused["error_code"]) == ("blocked", OFF)
    assert "«Агенты»" in refused["message"] and program.element.name != "Renamed"
    assert rename(program, program.connected)["status"] == "applied"
    assert program.element.name == "Renamed"


def test_closed_access_keeps_back_a_change_already_on_its_way(program):
    program.settings.set_setting("ai_agent.connected_agents.enabled", False)
    refused = rename(program, program.connected)
    assert (refused["status"], refused["error_code"]) == ("blocked", ACCESS_OFF)
    assert "person" in refused["output"]["message"] and refused["output"]["next"]
    program.settings.set_setting("ai_agent.enabled", True)
    assert rename(program, program.connected)["error_code"] == ACCESS_OFF
    assert rename(program, program.embedded)["status"] == "applied"


@pytest.mark.parametrize("agent", ["embedded", "connected"])
def test_the_stop_of_all_agents_holds_a_new_and_a_proposed_change(program, stop, agent):  # noqa: F811
    program.settings.set_setting("ai_agent.enabled", True)
    context = getattr(program, agent)
    _answer, proposal = propose(program, context)
    stop.stop()
    for refused in (confirm(program, context, proposal), rename(program, context)):
        assert (refused["status"], refused["error_code"]) == ("blocked", ALL_STOPPED)
        assert "«Разрешить продолжить»" in refused["message"]  # for the person
    assert program.element.name != "Renamed"
    stop.release()
    assert rename(program, context)["status"] == "applied" and program.element.name == "Renamed"


@pytest.mark.parametrize("setting,value,code", [
    ("ai_agent.policy.denied_actions", ["canvas.rename_elements"], "agent.action_disabled"),
    ("ai_agent.competencies.canvas.enabled", False, "agent.competence_disabled"),
])
def test_a_connected_agent_keeps_every_other_limit(program, setting, value, code):
    program.settings.set_setting(setting, value)
    direct = program.runtime.preview_action(ActionRequest(
        "canvas.rename_elements", {"query_ref": "q", "mode": "replace", "text": "x"}, context=program.connected))
    assert (direct.status, direct.error_code) == (ActionStatus.BLOCKED, code)
    assert rename(program, program.connected)["status"] == "blocked"


@pytest.mark.parametrize("kind", [
    "cv.start_auto_tune", "learning.annotate_images", "agent.subagents.spawn", "agent.chats.send",
    "voice.open_agent_workspace", "capture.create_action_cv_consumer_request",
])
def test_work_of_screphs_model_names_the_switch_to_both_readers(program, kind):
    request = ActionRequest(kind, {}, context=program.connected)
    result = program.runtime.preview_action(request)
    assert (result.status, result.error_code) == (ActionStatus.BLOCKED, OFF)
    assert "«Агенты»" in result.message  # for the person
    assert "Screph's own agent" in result.output_payload["message"]  # for the agent
    assert "person" in result.output_payload["next"]
    program.settings.set_setting("ai_agent.enabled", True)
    assert program.runtime.preview_action(request).error_code != OFF


def test_frames_need_the_image_permission_and_not_the_switch(program):
    frame = program.runtime.capture_canvas_frame()
    program.runtime.require_current_canvas_frame(frame)
    program.settings.set_setting("ai_agent.competencies.canvas.enabled", False)
    with pytest.raises(AgentImageError, match="agent.competence_disabled"):
        program.runtime.capture_canvas_frame()
    program.settings.set_setting("ai_agent.competencies.canvas.enabled", True)
    program.settings.set_setting("ai_agent.context.allow_images", False)
    with pytest.raises(AgentImageError, match="agent.images_disabled"):
        program.runtime.capture_canvas_frame()


def test_frames_are_delivered_only_to_an_agent_which_may_work(program):
    frame = program.runtime.capture_canvas_frame()
    request = AgentChatRequest("turn", "session", "Look", transient_images=(frame,),
        invocation_context={"surface": "selector", "competence": "canvas"},
        attachment_context={"allow_images": True, "artifact_consent_granted": True,
                            "mode": "text_with_images", "image_refs": [frame.reference()]})
    connected = program.runtime.create_tool_session(request, program.connected)
    connected.validate_images()
    with pytest.raises(AgentImageError, match=OFF):
        program.runtime.create_tool_session(request, program.embedded).validate_images()
    program.settings.set_setting("ai_agent.connected_agents.enabled", False)
    with pytest.raises(AgentImageError, match=ACCESS_OFF):
        connected.validate_images()


def test_an_agent_cannot_open_its_own_access():
    from settings_modules.agent_settings import is_user_permission_setting

    assert is_user_permission_setting("ai_agent.connected_agents.enabled")


def test_an_empty_dataset_needs_no_model(tmp_path):
    from learning_data import DETECTION_TASK_REF
    from learning_workspace.dataset_assistant.dataset_creation import DatasetCreationSubmissions
    from tests.test_ai_agent_dataset_creation import _owner

    owner = _owner(tmp_path)
    owner.workspace._settings_manager = Settings()
    creation = DatasetCreationSubmissions(owner)
    arguments = {"expected_revision": creation.describe()["revision"], "name": "Parts",
                 "task_ref": DETECTION_TASK_REF, "class_names": ["Bolt"]}
    token, _preview = creation.prepare(arguments)
    assert creation.apply(token, arguments)["classes"][0]["name"] == "Bolt"


def test_running_annotation_and_auto_tune_name_the_switch(app):
    from ai_agent.adapters.cv_auto_tune import CVAutoTuneAgentAdapter
    from ai_agent.dataset_tasks import require_dataset_job_policy

    host = SimpleNamespace(settings_manager=Settings())
    with pytest.raises(ValueError, match="«Агенты»"):
        require_dataset_job_policy(host, images=True)
    with pytest.raises(ValueError, match="«Агенты»"):
        CVAutoTuneAgentAdapter(SimpleNamespace(mw=host))._authorize()

