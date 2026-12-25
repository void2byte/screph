"""Repeat the real handoff's OS activation; no Desktop process or model runs."""

from dataclasses import replace

import pytest
from PySide6.QtWidgets import QWidget

from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.external.client import ScrephClient
from ai_agent.ui import selector_integration as selector_ui
from ai_agent.ui.workspace import AgentWorkspaceWindow
from screen_selector.selector.domain.selection_subject import SelectionSubject
from tests.test_agent_conversation_subject import open_about
from tests.test_agent_external_session import isolated_external_environment, payload, remote
from tests.test_ai_agent_element_commands import commands


@pytest.fixture
def active_handoff(commands, tmp_path, qtbot, monkeypatch):
    from runtime.agent_hosts.codex import desktop

    opened = []
    monkeypatch.setattr(desktop, "open_workspace", lambda workspace, **kwargs: opened.append((workspace, kwargs)))
    window = AgentWorkspaceWindow(runtime=commands.runtime, context=commands.context,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(path=tmp_path / "ui.json"))
    session = None

    def stop_and_drain(_window):
        window.stop_task()
        if session is not None:
            qtbot.waitUntil(lambda: session._cleanup_thread is not None
                            and not session._cleanup_thread.is_alive(), timeout=20000)

    # pytest-qt closes widgets before ordinary fixture finalizers. Exercise the
    # public Stop first, so its close guard does not prompt during teardown.
    qtbot.addWidget(window, before_close_func=stop_and_drain)
    window.show()
    assert not window.views.reopen_codex_btn.isEnabled()
    assert not window.views.reopen_codex_btn.isVisible()
    commands.settings.set_setting("ai_agent.agent.default_backend", "custom")
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData("manual"))
    window.views.task_edit.setPlainText("Inspect the synthetic Canvas and prepare changes for my review.")
    window.views.codex_desktop_btn.click()
    assert window.views.desktop_notice.isVisible()
    assert window.views.desktop_notice.wordWrap()
    assert "выберите модель" in window.views.desktop_notice.text()
    assert "сообщения вручную" in window.views.desktop_notice.text()
    assert "через подключение Screph" in window.views.desktop_notice.text()
    assert "не копируется" in window.views.desktop_notice.text()
    assert "скопируйте вручную" in window.views.desktop_notice.text()
    session = window._chat_execution.external
    assert session is not None
    assert not window.views.reopen_codex_btn.isEnabled()  # No activation has been published to Qt yet.
    try:
        qtbot.waitUntil(lambda: len(opened) == 1 and window.views.reopen_codex_btn.isEnabled(), timeout=30000)
        yield window, session, opened
    finally:
        stop_and_drain(window)
        window.close()


def _identity(window, session):
    return (session.request, session._generation, session.dispatcher, session.service,
            session.server, session.bundle, session.bundle.connection_path.read_bytes(),
            session.bundle.prompt_path.read_bytes(), window._task_state.snapshot(),
            window.store.load_actions())


def _prepare_review(window, session, qtbot):
    client = ScrephClient(session.bundle.connection_path)
    queried = payload(remote(qtbot, lambda: client.call("canvas.query_elements", {})))
    result = payload(remote(qtbot, lambda: client.call("canvas.delete_elements", {
        "query_ref": queried["output"]["query_ref"]})))
    assert result["status"] == "preview"
    qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation")
    assert window._task_state.pending_action_ids and session.service.proposals


@pytest.mark.parametrize("review_pending", [False, True])
def test_reopen_while_busy_or_reviewing_keeps_exact_task_lease_and_draft(active_handoff, commands, qtbot, review_pending):
    window, session, opened = active_handoff
    assert window.is_chat_busy()
    if review_pending:
        _prepare_review(window, session, qtbot)
    original = _identity(window, session)
    # Composer admission and surface switching stay independent from reopening.
    window.views.set_chat_input_enabled(False, can_stop=True)
    assert not window.views.codex_desktop_btn.isEnabled()
    window.retranslate_ui()
    assert window.views.desktop_notice.isVisible() and window.views.desktop_notice.accessibleName()
    assert window.views.reopen_codex_btn.isVisible() and window.views.reopen_codex_btn.isEnabled()
    assert window.views.reopen_codex_btn.accessibleName()
    window.views.reopen_codex_btn.click()
    assert opened == [opened[0], opened[0]]
    assert _identity(window, session) == original
    assert window._chat_execution.external is session and not session.closed.is_set()
    assert commands.history.stack.count() == 0


def test_reopen_os_failure_preserves_the_live_lease_and_allows_another_attempt(active_handoff, qtbot, monkeypatch):
    from runtime.agent_hosts.codex import desktop

    window, session, opened = active_handoff
    original = _identity(window, session)

    def unavailable(*args, **kwargs):
        raise OSError("Desktop activation temporarily unavailable")

    monkeypatch.setattr(desktop, "open_workspace", unavailable)
    window.views.reopen_codex_btn.click()
    assert _identity(window, session) == original
    assert not session.closed.is_set() and session.waiting
    assert window.views.reopen_codex_btn.isEnabled()
    assert "Не удалось" in window.views.status_label.text()
    monkeypatch.setattr(desktop, "open_workspace", lambda workspace, **kwargs: opened.append((workspace, kwargs)))
    window.views.reopen_codex_btn.click()
    assert opened == [opened[0], opened[0]]


def test_finished_task_hides_reopen_without_restarting_it(active_handoff, qtbot):
    window, session, opened = active_handoff
    client = ScrephClient(session.bundle.connection_path)
    assert payload(remote(qtbot, lambda: client.tool("screph_finish", {"answer": "Read-only task complete."})))["status"] == "completed"
    qtbot.waitUntil(lambda: window._task_state.phase == "completed")
    assert any(message.get("role") == "assistant" and message.get("content") == "Read-only task complete."
               for message in window.store.load_messages(limit=20))
    assert not window.views.reopen_codex_btn.isEnabled()
    assert not window.views.reopen_codex_btn.isVisible()
    window.reopen_in_codex()
    assert len(opened) == 1 and session.bundle.connection_path.exists()
    assert window._task_state.phase == "completed"


@pytest.mark.parametrize("revoke", ["stop", "context", "conversation"])
def test_reopen_is_unavailable_after_authority_revocation_and_ignores_late_opened(active_handoff, commands, qtbot, revoke):
    window, session, opened = active_handoff
    if revoke == "stop":
        window.stop_task()
    elif revoke == "context":
        window.set_invocation_context(replace(commands.context, subject_id="another-object"))
    else:
        _prepare_review(window, session, qtbot)
        window.conversations.new()
    qtbot.waitUntil(session.closed.is_set)
    assert not window.views.reopen_codex_btn.isEnabled()
    assert not window.views.reopen_codex_btn.isVisible()
    window.reopen_in_codex()
    with pytest.raises(RuntimeError):
        window._chat_execution.reopen_external()
    session.opened.emit(session.request.request_id)
    window._chat_execution._external_opened(session.request.request_id)  # A retired QObject can have no sender.
    assert not window.views.reopen_codex_btn.isEnabled()
    assert len(opened) == 1



@pytest.fixture
def selector(active_handoff, commands, monkeypatch):
    """The Selector window whose agent button and menus open the handed-over conversation again."""
    host = QWidget()
    host.canvas_controller, host.project_undo_service = commands.canvas, commands.history
    host.ai_agent_workspace = active_handoff[0]
    monkeypatch.setattr(selector_ui, "ensure_selector_agent_runtime", lambda _: commands.runtime)
    yield host
    host.deleteLater()


def _approve(window, commands, qtbot, session):
    proposal = next(row for row in window.store.load_actions()
                    if row.get("metadata", {}).get("phase") == "proposed_action")
    window._approve_action_record(proposal)
    qtbot.waitUntil(lambda: not commands.canvas.elements_cache, timeout=20000)
    qtbot.waitUntil(lambda: session.waiting and window._task_state.phase == "running", timeout=20000)


@pytest.mark.parametrize("review_pending", [False, True])
@pytest.mark.parametrize("subject", ["", "another"])
def test_opening_the_window_again_leaves_the_handed_over_work_alone(active_handoff, commands, qtbot, selector,
                                                                   review_pending, subject):
    window, session, _ = active_handoff
    if review_pending:
        _prepare_review(window, session, qtbot)
    original, context = _identity(window, session), window.context
    commands.canvas.set_selection_subject(SelectionSubject.element("4"))

    if subject:
        open_about(selector, commands.runtime, "element", "3")
    else:
        selector_ui.open_selector_agent_workspace(selector)

    assert _identity(window, session) == original and window.context == context
    assert window._chat_execution.external is session and not session.closed.is_set()
    assert window.isVisible() and not window.views.task_edit.toPlainText()
    # Only a question about something else needs an answer why it did not start.
    reason = "предмет разговора не изменён"
    assert (reason in window.views.status_label.text()) is bool(subject)
    assert (reason in window.subject_line.notice_label.text()) is bool(subject)
    if review_pending:
        _approve(window, commands, qtbot, session)


def test_question_about_another_object_opens_after_the_handed_over_work(active_handoff, commands, qtbot, selector):
    window, session, _ = active_handoff
    open_about(selector, commands.runtime, "element", "3")
    client = ScrephClient(session.bundle.connection_path)
    remote(qtbot, lambda: client.tool("screph_finish", {"answer": "Done."}))
    qtbot.waitUntil(lambda: not window.has_live_task(), timeout=20000)
    qtbot.waitUntil(lambda: not window.subject_line.notice_label.text())

    open_about(selector, commands.runtime, "element", "3")

    assert window.context.subject_id == "3"
    assert "О чём: рамка «Frame 3»" == window.subject_line.text()
    assert window.views.task_edit.toPlainText()


def test_spoken_question_waits_in_the_field_while_the_handed_over_work_goes_on(active_handoff, commands, qtbot, selector):
    window, session, _ = active_handoff
    _prepare_review(window, session, qtbot)
    original = _identity(window, session)
    recorded = selector_ui.prepare_selector_voice_task(selector)
    selector_ui.stage_selector_voice_task(selector, "Что ещё здесь есть?", voice_context=recorded)
    assert _identity(window, session) == original and not session.closed.is_set()
    assert window.views.task_edit.toPlainText() == "Что ещё здесь есть?"
    assert "ждёт вашего решения" in window.views.status_label.text()
