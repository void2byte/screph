from types import SimpleNamespace

from ide_interaction.codegen.gui.codegen_widget import CodegenWidget


class _TaskManager:
    def stop_all(self, *, wait_ms: int) -> None:
        return None

    def is_running(self, _task_name: str) -> bool:
        return False


def test_codegen_shutdown_cancels_and_disposes_top_level_voice_widget() -> None:
    calls: list[str] = []
    host = SimpleNamespace(
        chat_voice_controller=SimpleNamespace(
            close=lambda: calls.append("voice.close")
        ),
        editor_session_controller=SimpleNamespace(
            cancel_pending=lambda: calls.append("editor.cancel"),
            close_language_services=lambda **kwargs: calls.append("editor.close")
        ),
        _file_runner_manager=SimpleNamespace(shutdown_active=lambda: None),
        _refresh_runtime_controls=lambda: None,
        _task_controller=None,
        _tasks=_TaskManager(),
        _status_worker=None,
        agent_chat_controller=SimpleNamespace(
            release_worker_if_idle=lambda: calls.append("worker.release")
        ),
        _history=SimpleNamespace(cancel_pending=lambda: None),
        debug_controller=SimpleNamespace(
            close=lambda **kwargs: calls.append("debugger.close")
        ),
    )

    CodegenWidget.stop_background_tasks(host)

    assert calls == [
        "voice.close", "editor.cancel", "worker.release", "debugger.close", "editor.close",
    ]
