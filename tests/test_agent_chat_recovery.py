"""Submission failures retain the draft and respect the selected chat surface."""

from types import SimpleNamespace
from threading import Event
from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QWidget

from ai_agent.chat.contracts import AgentChatResult
from ai_agent.chat.transient_images import AgentTransientImage
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.settings_schema import iter_ai_agent_specs
from ai_agent.ui import workspace
from ai_agent.ui.execution_surface import select_surface, selected_surface
from ai_agent.ui.workspace import AgentWorkspaceWindow
from tests.test_ai_agent_roi_chat import Target, host as roi_host
from tests.test_ai_agent_workspace_chat_runtime import (
    _FakeProposedActionsRuntime,
    _build_context_snapshot_for_test,
)


def test_execution_surface_has_one_typed_persisted_setting():
    specs = [spec for spec in iter_ai_agent_specs() if spec.key == "ai_agent.agent.execution_surface"]
    assert len(specs) == 1
    assert specs[0].owner == "ai_agent"
    assert specs[0].value_type is str
    assert specs[0].default == "embedded"
    assert specs[0].choices == ("embedded", "codex_desktop")


@pytest.fixture(autouse=True)
def isolated_model_catalog(monkeypatch):
    from llm.ui.role_model_selector import RoleLlmModelSelector
    # These controller tests must not discover personal connections or read
    # credentials while constructing their otherwise isolated fake workspaces.
    monkeypatch.setattr(RoleLlmModelSelector, "_available_rows", lambda *args: [])


@pytest.fixture
def chat(qtbot, tmp_path, monkeypatch):
    runtime = _FakeProposedActionsRuntime()
    # This controller fixture owns its adapters; do not discover live app windows.
    runtime._application_scope_fixed = True
    runtime.settings_manager.set_setting("ai_agent.agent.default_backend", "custom")
    runtime.settings_manager.set_setting("ai_agent.agent.execution_surface", "embedded")
    runtime.settings.context_payload_mode = "text_with_images"
    runtime.settings.allow_images = True
    runtime.settings.allow_artifacts = True
    runtime.settings.require_artifact_consent = True
    frame = AgentTransientImage(
        "draft-image", 2, 2, bytes([90, 100, 110, 255]) * 4,
        source={"kind": "canvas_frame", "source_ref": "draft-source"},
    )
    runtime.capture_canvas_frame = lambda: frame

    def require_current(candidate):
        assert candidate is frame

    runtime.require_current_canvas_frame = require_current
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", session_id="draft")
    window = AgentWorkspaceWindow(
        runtime=runtime, store=store,
        context=_build_context_snapshot_for_test(),
        state_store=AgentWorkspaceStateStore(path=tmp_path / "workspace.json"),
    )
    qtbot.addWidget(window)
    monkeypatch.setattr(window, "_ask_artifact_consent", lambda state: True)
    alerts = []
    monkeypatch.setattr(workspace.notifications, "critical", lambda *args: alerts.append(args))
    return SimpleNamespace(window=window, runtime=runtime, store=store, frame=frame, alerts=alerts)


def _compose_image_task(chat, text):
    chat.window.views.task_edit.setPlainText(text)
    chat.window.views.frame_attachment.capture()
    assert chat.window.views.frame_attachment.frames == (chat.frame,)


def _go_on(chat, qtbot):
    """What the next request takes when the person presses «Продолжить»."""
    window, requests = chat.window, []
    qtbot.waitUntil(lambda: not window.queued_messages.held_row.isHidden())
    window._chat_execution.start = lambda request, _context: requests.append(request)
    chat.runtime.settings_manager.set_setting("ai_agent.enabled", True)
    window.queued_messages.go_on()
    return requests


def test_synchronous_worker_start_failure_keeps_text_and_frame_in_the_dialogue(chat, monkeypatch, qtbot):
    text = "Проанализируй кадр, сохрани ограничения задачи."
    _compose_image_task(chat, text)

    def fail_start(request, context):
        assert request.text == text
        assert request.transient_images == (chat.frame,)
        raise RuntimeError("worker startup failed")

    monkeypatch.setattr(chat.window._chat_execution, "start", fail_start)
    chat.window.submit_task_text(text)

    assert chat.alerts
    assert not chat.window.views.task_edit.toPlainText() and not chat.window.views.frame_attachment.frames
    assert chat.window.views.task_edit.isEnabled()
    assert not chat.window.is_chat_busy()
    assert not chat.window._pending_chat_turns
    request, = _go_on(chat, qtbot)
    assert request.text == text and request.transient_images == (chat.frame,)


@pytest.mark.parametrize("status", ["failed", "blocked"])
def test_message_of_a_failed_request_waits_in_the_dialogue(chat, monkeypatch, qtbot, status):
    text = "Весь исходный запрос должен остаться доступен для повторной отправки."
    _compose_image_task(chat, text)
    execution = chat.window._chat_execution
    submitted = []

    def start(request, context):
        submitted.append(request)

        def complete():
            execution.result.emit(AgentChatResult(
                request_id=request.request_id, session_id=request.session_id,
                status=status, answer="Запрос не выполнен.",
                diagnostics={"code": "agent.model_context_limit"},
            ))
            execution.idle.emit(request.request_id)

        QTimer.singleShot(0, complete)

    monkeypatch.setattr(execution, "start", start)
    chat.window.submit_task_text(text)
    assert len(submitted) == 1
    assert not chat.window.views.task_edit.toPlainText()
    assert not chat.window.views.frame_attachment.frames
    qtbot.waitUntil(lambda: not chat.window.queued_messages.held_row.isHidden())
    assert not chat.window.views.task_edit.toPlainText() and len(submitted) == 1
    assert chat.window.views.task_edit.isEnabled()
    assert not chat.window._pending_chat_turns
    assert not chat.window.is_chat_busy()
    request, = _go_on(chat, qtbot)
    assert request.text == text and request.transient_images == (chat.frame,)


def test_denied_image_only_submission_keeps_draft_without_user_history(chat, monkeypatch):
    _compose_image_task(chat, "")
    consent_prompts = []
    monkeypatch.setattr(chat.window, "_ask_artifact_consent", lambda state: consent_prompts.append(state) or False)
    monkeypatch.setattr(chat.window._chat_execution, "start", lambda *args: pytest.fail("Denied image must not dispatch"))

    chat.window.submit_task_text("")

    assert consent_prompts
    assert not [row for row in chat.store.load_messages() if row["role"] == "user"]
    assert not [row for row in chat.store.load_timeline() if row.get("kind") == "user_message"]
    assert chat.window.views.frame_attachment.frames == (chat.frame,)
    assert chat.window.views.task_edit.isEnabled()
    assert not chat.window._pending_chat_turns
    assert not chat.window.is_chat_busy()


@pytest.mark.parametrize("surface,expected", [("embedded", "embedded"), ("codex_desktop", "external")])
@pytest.mark.parametrize("input_channel", ["text", "cv_quick"])
def test_selected_execution_surface_routes_new_task(chat, monkeypatch, surface, expected, input_channel):
    select_surface(chat.runtime.settings_manager, surface)
    assert selected_surface(chat.runtime.settings_manager) == surface
    launches = []
    monkeypatch.setattr(chat.window._chat_execution, "start", lambda request, context: launches.append(("embedded", request)))
    monkeypatch.setattr(chat.window._chat_execution, "start_external", lambda request, context, **kwargs: launches.append(("external", request)))

    chat.window.submit_task_text("Продолжи работу в выбранной среде.", input_channel=input_channel)

    assert len(launches) == 1
    assert launches[0][0] == expected
    assert launches[0][1].text == "Продолжи работу в выбранной среде."
    assert chat.store.load_messages()[0]["metadata"]["input_channel"] == input_channel


def test_empty_desktop_switch_never_resubmits_a_previous_request_or_redirects_other_chats(chat, monkeypatch):
    window, settings = chat.window, chat.runtime.settings_manager
    monkeypatch.setattr(window, "submit_task_text", lambda *a, **k: pytest.fail("A switch cannot resend a task"))
    window._task_state.request = SimpleNamespace(text="Previous request")
    assert selected_surface(settings) == "embedded"
    window.views.task_edit.clear()
    window.views.codex_desktop_btn.click()
    assert window.views.external_surface
    assert window.views.conversation_controls.backend.isHidden() and window.views.llm_model_selector.isHidden()
    assert selected_surface(settings, conversation=window.store) == "codex_desktop"
    assert selected_surface(settings) == "embedded"
    assert not window.views.task_edit.toPlainText()
    window._task_state.request = None
    window.views.codex_desktop_btn.click()
    assert selected_surface(settings, conversation=window.store) == "embedded"
    assert not window.views.external_surface
    assert not window.views.conversation_controls.backend.isHidden() and not window.views.llm_model_selector.isHidden()


def _capture_external_launches(window, monkeypatch):
    select_surface(window.runtime.settings_manager, "codex_desktop")
    launches = []
    monkeypatch.setattr(window._chat_execution, "start", lambda *args: pytest.fail("Selected Desktop must own the new task"))
    monkeypatch.setattr(window._chat_execution, "start_external", lambda request, context, **kwargs: launches.append(request))
    return launches


@pytest.mark.parametrize("foreign", [False, True], ids=["own dialogue", "someone else's history"])
def test_dictated_task_is_sent_only_by_the_user(chat, monkeypatch, qtbot, foreign):
    from ai_agent.ui import selector_integration

    parent, canvas, history = QWidget(), QWidget(), QWidget()
    for widget in (parent, canvas, history):
        qtbot.addWidget(widget)
    parent.canvas_controller = canvas
    parent.project_undo_service = history
    canvas.source_revision = 1
    canvas.geometry_source_revision_token = lambda: "source-1"
    history.project_generation = 1
    history.current_entry_id = lambda: "entry-1"
    monkeypatch.setattr(selector_integration, "ensure_selector_agent_runtime", lambda _: chat.runtime)
    monkeypatch.setattr(selector_integration, "_require_agent_enabled", lambda _: None)
    monkeypatch.setattr(selector_integration, "build_selector_context", lambda _: chat.window.context)
    parent.ai_agent_workspace = window = chat.window
    launches = _capture_external_launches(window, monkeypatch)
    captured = selector_integration.prepare_selector_voice_task(parent)
    if foreign:
        window._processing_history_read_only = True
    else:
        window.views.task_edit.setPlainText("Начатый текст")

    assert selector_integration.stage_selector_voice_task(
        parent, "Задача голосом", voice_context=captured) is window

    draft = "Задача голосом" if foreign else "Начатый текст\n\nЗадача голосом"
    assert window.views.task_edit.toPlainText() == draft and window.views.task_edit.isEnabled()
    assert (window.store is chat.store) is not foreign  # The history on screen gives way to a new dialogue.
    assert not launches and not chat.store.load_messages()
    held = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier, "\r", True)
    QApplication.sendEvent(window.views.task_edit, held)
    assert not launches  # The Enter that ended the recording is still held.

    qtbot.keyClick(window.views.task_edit, Qt.Key.Key_Return)

    assert [request.text for request in launches] == [draft]


@pytest.mark.parametrize("origin", ["quick", "text", "initial_task"])
def test_roi_frontdoors_route_to_desktop_without_relabeling_origin(roi_host, monkeypatch, origin):
    from ai_agent.ui.cv_workspace import open_roi_agent_workspace

    parent, settings, opener = roi_host
    window = opener(Target())
    monkeypatch.setattr(window, "_ask_artifact_consent", lambda state: True)
    launches = _capture_external_launches(window, monkeypatch)
    if origin == "quick":
        window.submit_quick_roi()
    elif origin == "initial_task":
        open_roi_agent_workspace(
            parent, settings_manager=settings, target=Target(),
            panel=SimpleNamespace(mw=parent),
            initial_task="Объясни изображение ROI", submit=True,
        )
    else:
        window.submit_task_text("Объясни изображение ROI")

    assert len(launches) == 1
    assert launches[0].transient_images
    assert window.store.load_messages()[0]["metadata"]["input_channel"] == ("cv_quick" if origin == "quick" else "text")


def _owner_window(owner, chat, qtbot, tmp_path):
    """The diagnostics or training window, and its button that opens it with a question."""
    parent = QWidget()
    qtbot.addWidget(parent)
    if owner == "cv":
        from ai_agent.ui.cv_workspace import CVAgentWorkspaceWindow, open_cv_agent_workspace_window
        context = replace(chat.window.context, source="cv_panel", competence="cv")
        window = CVAgentWorkspaceWindow(
            runtime=chat.runtime, context=context, parent=parent,
            store=AgentWorkspaceStore(sessions_root=tmp_path / "cv"),
            state_store=AgentWorkspaceStateStore(path=tmp_path / "cv.json"),
        )
        parent.ai_agent_cv_diagnostics_workspace = window

        def open_initial():
            return open_cv_agent_workspace_window(
                parent, runtime=chat.runtime, context=context,
                initial_task="Объясни текущее состояние", submit_initial_task=True,
            )
    else:
        from ai_agent.ui.model_training_workspace import ModelTrainingAgentWorkspaceWindow, open_model_training_agent_workspace_window
        from tests.test_ai_agent_model_training import _port
        port = _port()
        window = ModelTrainingAgentWorkspaceWindow(
            runtime=chat.runtime, port=port, parent=parent,
            store=AgentWorkspaceStore(sessions_root=tmp_path / "learning"),
            state_store=AgentWorkspaceStateStore(path=tmp_path / "learning.json"),
        )
        parent.model_training_agent_workspace = window

        def open_initial():
            return open_model_training_agent_workspace_window(
                parent, runtime=chat.runtime, port=port,
                initial_task="Объясни текущее состояние", submit_initial_task=True,
            )
    return window, open_initial


@pytest.mark.parametrize("owner", ["cv", "learning"])
def test_initial_task_factories_use_selected_desktop_surface(chat, monkeypatch, qtbot, tmp_path, owner):
    window, open_initial = _owner_window(owner, chat, qtbot, tmp_path)
    launches = _capture_external_launches(window, monkeypatch)
    assert open_initial() is window
    assert len(launches) == 1
    assert launches[0].text == "Объясни текущее состояние"
    assert window.store.load_messages()[0]["metadata"]["input_channel"] == "text"
    if owner == "learning":
        assert launches[0].invocation_context["allowed_actions"] == []
        assert not launches[0].transient_images


@pytest.mark.parametrize("owner", ["cv", "learning"])
def test_opening_an_owner_window_again_keeps_the_change_that_waits_for_review(chat, monkeypatch, qtbot, tmp_path, owner):
    window, open_initial = _owner_window(owner, chat, qtbot, tmp_path)
    launches = _capture_external_launches(window, monkeypatch)
    window._task_state.phase = "awaiting_confirmation"
    window._pending_preview_tokens["proposal"] = ("token", "adapter")
    # A running task adds its own data to the context, so it never equals a newly built one.
    window.context = replace(window.context, metadata={**window.context.metadata, "delegated_output_root": "x"})
    context = window.context

    open_initial()

    assert window.context is context and window._pending_preview_tokens
    assert not launches and window.views.task_edit.toPlainText() == "Объясни текущее состояние"
    assert "ждёт вашего решения" in window.views.status_label.text()
    window._task_state.phase = "completed"
    open_initial()
    assert len(launches) == 1


def test_continuation_keeps_live_external_owner_after_surface_preference_changes(chat, monkeypatch):
    launches = []
    monkeypatch.setattr(chat.window._chat_execution, "start_external", lambda request, context, **kwargs: launches.append(request))
    select_surface(chat.runtime.settings_manager, "codex_desktop")
    chat.window.submit_task_text("Продолжи исходную задачу")
    assert len(launches) == 1
    # Isolate routing from the already covered task confirmation admission.
    monkeypatch.setattr(chat.window._task_state, "resume", lambda request, **kwargs: request)
    resumed = []
    closed = Event()
    owner = SimpleNamespace(
        closed=closed, waiting=False, bundle=None,
        begin_turn=lambda request, context: resumed.append(request),
        cancel=closed.set, _cleanup_thread=SimpleNamespace(is_alive=lambda: False),
    )
    chat.window._chat_execution.external = owner
    select_surface(chat.runtime.settings_manager, "embedded")

    chat.window.submit_task_text("Продолжи исходную задачу", input_channel="continuation")

    assert len(launches) == 1
    assert len(resumed) == 1
    assert chat.window._chat_execution.external is owner
    assert len([row for row in chat.store.load_messages() if row["role"] == "user"]) == 1
