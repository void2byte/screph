import json
import threading
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMainWindow

from screen_selector.selector.application import code_tool_service
from screen_selector.selector.application.project_actions import ProjectActions


def _handler(qtbot, tool_name: str = "Codex"):
    window = QMainWindow()
    qtbot.addWidget(window)
    window.show()
    return SimpleNamespace(
        main_window_ref=window,
        _active_code_tool_display_name=tool_name,
    )


def test_native_codex_dispatch_is_background_and_one_console(qtbot, tmp_path, monkeypatch):
    handler = _handler(qtbot)
    opened = []
    monkeypatch.setattr(code_tool_service, "_resolve_backend", lambda _: SimpleNamespace(
        mode="codex_cli", display_name="Codex for Windows", open=lambda path: opened.append(path)))
    code_tool_service.launch_code_tool(handler, str(tmp_path), for_generation=True)
    assert not opened
    gui_thread = threading.get_ident()
    def sender(**kwargs):
        assert threading.get_ident() != gui_thread
        kwargs["checkpoint"]()
        opened.append(kwargs["workspace"])
        return tmp_path / "transport.json"
    initial = code_tool_service._schedule_native_codex_generation(handler, sender, tmp_path, None, None)
    assert initial.status == "starting" and not initial.accepted
    qtbot.waitUntil(lambda: not handler._codex_cli_dispatch_pending)
    assert opened == [tmp_path]
    assert handler._last_code_tool_dispatch_result.code == "adapter_accepted"


def test_native_codex_project_change_cancels_before_launch(qtbot, tmp_path):
    handler = _handler(qtbot)
    started, proceed = threading.Event(), threading.Event()
    opened = []
    def sender(**kwargs):
        started.set()
        assert proceed.wait(3)
        kwargs["checkpoint"]()
        opened.append(True)
        return tmp_path / "transport.json"
    code_tool_service._schedule_native_codex_generation(handler, sender, tmp_path, None, None)
    qtbot.waitUntil(started.is_set)
    code_tool_service.reset_code_tool_handoff_for_project_transition(handler)
    proceed.set()
    qtbot.waitUntil(lambda: not handler.main_window_ref._agent_handoff_jobs._job.is_running)
    assert not opened and handler._last_code_tool_dispatch_result is None


def _request_path(workspace: Path, request_id: str) -> Path:
    request_dir = workspace / "codex_artifacts" / "requests"
    request_dir.mkdir(parents=True, exist_ok=True)
    path = request_dir / f"{request_id}.json"
    path.write_text("{}", encoding="utf-8")
    return path


def test_owned_native_cancellation_reaches_dispatch_and_running_turn(qtbot, tmp_path):
    handler = _handler(qtbot)
    cancellation = threading.Event()
    entered, proceed = threading.Event(), threading.Event()
    observed, callbacks = [], []

    def sender(**kwargs):
        # This callback becomes NativeAgentExecution's cancellation source.
        observed.append(kwargs["session_options"]["cancelled"])
        entered.set()
        assert proceed.wait(3)
        kwargs["checkpoint"]()
        raise AssertionError("Cancelled dispatch must not start a native turn")

    code_tool_service._schedule_native_codex_generation(
        handler, sender, tmp_path, None, None,
        cancelled=cancellation.is_set, on_dispatch=callbacks.append)
    qtbot.waitUntil(entered.is_set)
    assert not observed[0]()
    cancellation.set()
    proceed.set()
    qtbot.waitUntil(lambda: not handler._codex_cli_dispatch_pending)
    assert observed[0]()
    assert len(callbacks) == 1 and callbacks[0].status == "cancelled"
    assert callbacks[0].code == "cancelled"


def _write_marker(request_path: Path, status: str, details: str = "") -> None:
    marker = (
        request_path.parent.parent
        / "responses"
        / f"{request_path.stem}.bridge.json"
    )
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(
        json.dumps(
            {
                "id": request_path.stem,
                "status": status,
                "details": details,
            }
        ),
        encoding="utf-8",
    )


def test_terminal_handoff_failure_has_persistent_status_indicator(qtbot):
    handler = _handler(qtbot)
    result = code_tool_service.CodeToolDispatchResult(
        status="failed",
        code="adapter_unavailable",
        message="Codex Bridge недоступен.",
        details="bridge heartbeat missing",
    )

    code_tool_service._publish_dispatch_result(handler, result)

    button = handler._code_tool_handoff_status_button
    assert button.objectName() == "codeToolHandoffStatusButton"
    assert button.isHidden() is False
    assert button.text() == "Codex: требуется действие"
    assert "code=adapter_unavailable" in button.toolTip()

    handler.main_window_ref.statusBar().showMessage("Обычное сообщение холста", 1)
    qtbot.wait(20)

    assert button.isHidden() is False
    assert button.text() == "Codex: требуется действие"


def test_generic_backend_indicator_uses_its_own_display_name(qtbot):
    handler = _handler(qtbot, tool_name="Screph Code")

    code_tool_service._publish_dispatch_result(
        handler,
        code_tool_service.CodeToolDispatchResult(
            status="queued",
            code="request_materialized",
            message="Generation task materialized.",
            request_path=Path("request.json"),
        ),
    )

    assert handler._code_tool_handoff_status_button.text() == (
        "Screph Code: задача в очереди"
    )
    assert handler._last_code_tool_dispatch_result.tool_name == "Screph Code"


def test_project_transition_resets_selection_and_generation_handoff(qtbot):
    handler = _handler(qtbot)
    resets = []
    handler.main_window_ref.selection_ide_handoff_service = SimpleNamespace(
        reset_for_project_transition=lambda: resets.append(True)
    )
    handler._code_tool_handoff_epoch = 4

    code_tool_service.reset_code_tool_handoff_for_project_transition(handler)

    assert resets == [True]
    assert handler._code_tool_handoff_epoch == 5


def test_post_pending_bridge_failure_updates_persistent_selector_state(
    qtbot,
    tmp_path,
):
    handler = _handler(qtbot)
    request_path = _request_path(tmp_path, "request_pending_failure")
    code_tool_service._publish_dispatch_result(
        handler,
        code_tool_service.CodeToolDispatchResult(
            status="queued",
            code="request_materialized",
            message="Request materialized.",
            request_path=request_path,
            attempts=1,
        ),
    )
    code_tool_service._start_codex_marker_projection(handler, request_path)

    _write_marker(
        request_path,
        "pending_user_send",
        "Waiting for explicit user action.",
    )
    qtbot.waitUntil(
        lambda: handler._last_code_tool_dispatch_result.code
        == "pending_user_send",
        timeout=3000,
    )
    assert handler._last_code_tool_dispatch_result.status == "queued"

    _write_marker(
        request_path,
        "failed_open_codex_sidebar",
        "Codex sidebar command failed.",
    )
    qtbot.waitUntil(
        lambda: handler._last_code_tool_dispatch_result.code
        == "failed_open_codex_sidebar",
        timeout=3000,
    )

    latest = handler._last_code_tool_dispatch_result
    assert latest.status == "failed"
    assert latest.request_path == request_path
    assert "сохраните проект ещё раз, чтобы создать новую задачу" in latest.message
    assert handler._code_tool_handoff_status_button.isHidden() is False

    _write_marker(
        request_path,
        "sending_to_codex",
        "Retry started in the same VS Code session.",
    )
    qtbot.waitUntil(
        lambda: handler._last_code_tool_dispatch_result.code
        == "sending_to_codex",
        timeout=3000,
    )
    assert handler._last_code_tool_dispatch_result.status == "preparing"
    _write_marker(
        request_path,
        "context_attached_prompt_copied_for_user",
        "Composer prepared after retry.",
    )
    qtbot.waitUntil(
        lambda: handler._last_code_tool_dispatch_result.status == "prepared",
        timeout=3000,
    )
    assert handler._code_tool_handoff_status_button.text() == (
        "Codex: файлы приложены, prompt скопирован"
    )


def test_changed_attachment_failure_requires_a_new_task(qtbot, tmp_path):
    handler = _handler(qtbot)
    request_path = _request_path(tmp_path, "request_changed_attachment")
    code_tool_service._publish_dispatch_result(
        handler,
        code_tool_service.CodeToolDispatchResult(
            status="queued",
            code="request_materialized",
            message="Request materialized.",
            request_path=request_path,
            attempts=1,
        ),
    )
    code_tool_service._start_codex_marker_projection(handler, request_path)

    _write_marker(
        request_path,
        "failed_attachment_changed",
        "project.json no longer matches its attachment manifest",
    )
    qtbot.waitUntil(
        lambda: handler._last_code_tool_dispatch_result.code
        == "failed_attachment_changed",
        timeout=3000,
    )

    latest = handler._last_code_tool_dispatch_result
    assert latest.status == "failed"
    assert "Данные или контракт задачи Codex изменились" in latest.message
    assert "сохраните проект ещё раз, чтобы создать новую задачу" in latest.message
    assert "Prepare Next or Retry" not in latest.message


def test_old_request_marker_cannot_overwrite_newer_visible_task(qtbot, tmp_path):
    handler = _handler(qtbot)
    old_request = _request_path(tmp_path, "request_old")
    new_request = _request_path(tmp_path, "request_new")
    code_tool_service._publish_dispatch_result(
        handler,
        code_tool_service.CodeToolDispatchResult(
            status="queued",
            code="request_materialized",
            message="Old request.",
            request_path=old_request,
            attempts=1,
        ),
    )
    code_tool_service._start_codex_marker_projection(handler, old_request)

    code_tool_service._publish_dispatch_result(
        handler,
        code_tool_service.CodeToolDispatchResult(
            status="queued",
            code="request_materialized",
            message="New request.",
            request_path=new_request,
            attempts=1,
        ),
    )
    _write_marker(
        old_request,
        "failed_invalid_json",
        "Late failure from the old request.",
    )
    qtbot.wait(700)

    latest = handler._last_code_tool_dispatch_result
    assert latest.request_path == new_request
    assert latest.code == "request_materialized"


def test_stale_active_marker_requests_attention_without_claiming_failure(
    monkeypatch,
    qtbot,
    tmp_path,
):
    monkeypatch.setattr(
        code_tool_service,
        "CODEX_MARKER_ACTIVE_STALE_SECONDS",
        0.01,
    )
    handler = _handler(qtbot)
    request_path = _request_path(tmp_path, "request_stale_active")
    code_tool_service._publish_dispatch_result(
        handler,
        code_tool_service.CodeToolDispatchResult(
            status="queued",
            code="request_materialized",
            message="Request materialized.",
            request_path=request_path,
            attempts=1,
        ),
    )
    _write_marker(
        request_path,
        "sending_to_codex",
        "Composer preparation started.",
    )
    code_tool_service._start_codex_marker_projection(handler, request_path)

    qtbot.waitUntil(
        lambda: handler._last_code_tool_dispatch_result.code
        == "bridge_status_stale",
        timeout=3000,
    )

    latest = handler._last_code_tool_dispatch_result
    assert latest.status == "attention"
    assert "не считает её завершённой" in latest.message
    assert handler._code_tool_handoff_status_button.text() == (
        "Codex: проверьте IDE"
    )


def test_project_transition_clears_indicator_and_all_async_handoff_timers(qtbot):
    handler = _handler(qtbot)
    generation_timer = QTimer(handler.main_window_ref)
    marker_timer = QTimer(handler.main_window_ref)
    generation_timer.start(1000)
    marker_timer.start(1000)
    handler._codex_generation_dispatch_timers = {"workspace-a": generation_timer}
    handler._codex_marker_projection_timers = {"request-a": marker_timer}
    code_tool_service._publish_dispatch_result(
        handler,
        code_tool_service.CodeToolDispatchResult(
            status="failed",
            code="input_changed",
            message="Project A handoff failed.",
        ),
    )

    code_tool_service.reset_code_tool_handoff_for_project_transition(handler)

    assert generation_timer.isActive() is False
    assert marker_timer.isActive() is False
    assert handler._codex_generation_dispatch_timers == {}
    assert handler._codex_marker_projection_timers == {}
    assert handler._last_code_tool_dispatch_result is None
    assert handler._code_tool_handoff_status_button.isHidden() is True
    assert handler._code_tool_handoff_epoch == 1


def test_project_loaded_presentation_hook_does_not_repeat_owner_handoff_reset(qtbot):
    handler = _handler(qtbot)
    window = handler.main_window_ref
    window.action_handler = handler
    window.project_undo_service = None
    window.unsaved_changes = False
    window.update_status_bar = lambda _message: None
    code_tool_service._publish_dispatch_result(
        handler,
        code_tool_service.CodeToolDispatchResult(
            status="failed",
            code="input_changed",
            message="Project A handoff failed.",
        ),
    )

    ProjectActions(window, canvas_controller=None).on_project_loaded()

    # The atomic load owner resets handoff at commit (project_load_state.py).
    # A subsequent presentation notification must not cancel newer work again.
    assert handler._last_code_tool_dispatch_result.code == "input_changed"
    assert handler._code_tool_handoff_status_button.isHidden() is False
