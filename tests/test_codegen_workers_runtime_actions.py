from ide_interaction.codegen.gui import workers as workers_module
from ide_interaction.codegen.gui.workers import LLMStatusWorker
import pytest


pytestmark = pytest.mark.usefixtures("qt_application")


def test_chat_worker_keeps_logical_callers_settings_after_barrier_reparenting(monkeypatch, qtbot, tmp_path):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QWidget
    from ide_interaction.codegen.agent_core.contracts import CodegenChatRequest
    from ui_common.application_shutdown import application_shutdown_barrier

    owner = QWidget()
    qtbot.addWidget(owner)
    settings = owner.settings_manager = object()
    inputs, results = [], []
    diagnostics = SimpleNamespace(selected_backend="codex", requested=True, requested_backend="codex",
        vendored_sdk_present=False, runtime_ready=True, reasons=("codex_ready",),
        missing_modules=(), import_error="")
    monkeypatch.setattr(workers_module, "inspect_agent_runtime_selection",
        lambda **kwargs: (inputs.append(kwargs), diagnostics)[1])

    def create(**kwargs):
        inputs.append(kwargs)
        return SimpleNamespace(backend_name="codex", execute_chat=lambda **_: {
            "success": True, "text": "Actual backend boundary result", "runtime_backend": "codex"})

    monkeypatch.setattr(workers_module, "create_chat_backend", create)
    request = CodegenChatRequest(system_prompt="", user_message="test", output_dir=tmp_path,
                                 workspace_root=tmp_path, preferred_backend="codex")
    worker = workers_module.CodegenChatWorker(request, owner)
    assert worker.parent() is application_shutdown_barrier()
    worker.finished_signal.connect(results.append)
    worker.run()
    assert results and results[0].success
    assert len(inputs) == 2 and all(row["settings_manager"] is settings for row in inputs)
    assert worker.parent() is application_shutdown_barrier()
    worker.deleteLater()


def test_llm_status_worker_uses_workspace_status(monkeypatch, tmp_path):
    from types import SimpleNamespace

    probes = []

    def inspect_runtime(**inputs):
        probes.append(inputs)
        return SimpleNamespace(
            selected_backend="openhands", requested_backend="openhands",
            missing_modules=(), import_error="", reasons=("openhands_ready",),
        )

    monkeypatch.setattr(
        workers_module,
        "get_codegen_llm_status",
        lambda settings_manager=None, preferred_backend="auto": {
            "available": True,
            "provider": "openai",
            "model": "gpt-test",
        },
    )
    monkeypatch.setattr(
        workers_module,
        "inspect_agent_runtime_selection",
        inspect_runtime,
    )

    results = {}
    settings = object()
    worker = LLMStatusWorker(
        settings_manager=settings, preferred_backend="openhands", workspace_root=tmp_path,
    )
    worker.status_ready.connect(lambda status: results.update(status))

    worker.run()

    assert results["available"] is True
    assert results["model"] == "gpt-test"
    assert probes == [{"preferred_backend": "openhands", "settings_manager": settings,
                       "workspace_root": tmp_path}]


def test_unconfigured_connection_does_not_probe_agent_runtime(monkeypatch):
    status = {"available": False, "error_code": "codegen_connection_required",
              "details": "No profile selected"}
    monkeypatch.setattr(workers_module, "get_codegen_llm_status", lambda **_: status)
    def unexpected_probe(**_):
        raise AssertionError("Unconfigured editing session must not import OpenHands")
    monkeypatch.setattr(workers_module, "inspect_agent_runtime_selection", unexpected_probe)
    received = []
    worker = LLMStatusWorker()
    worker.status_ready.connect(received.append)
    worker.run()
    assert received == [status]


def test_codegen_close_waits_for_native_status_thread_and_language_service(monkeypatch, qtbot, tmp_path):
    from threading import Event
    from types import SimpleNamespace
    from PySide6.QtCore import QCoreApplication, QEvent
    from shiboken6 import isValid
    from ide_interaction.codegen.gui.codegen_widget import CodegenWidget
    from ui_common.application_shutdown import application_shutdown_barrier

    admitted, release = Event(), Event()
    captured, statuses, acknowledged, language_done, debugger_done = [], [], [], [], []
    settings = object()

    def delayed_status(**inputs):
        captured.append(inputs)
        admitted.set()
        assert release.wait(5), "Test did not release its status thread"
        return {"available": False, "details": "offline status"}

    monkeypatch.setattr(workers_module, "get_codegen_llm_status", delayed_status)
    worker = LLMStatusWorker(
        settings_manager=settings, preferred_backend="codex", workspace_root=tmp_path,
    )
    barrier = application_shutdown_barrier()
    assert worker.parent() is barrier
    native_finished = []
    worker.finished.connect(lambda: native_finished.append(True))
    worker.status_ready.connect(statuses.append)
    host = SimpleNamespace(
        chat_voice_controller=SimpleNamespace(close=lambda: None),
        editor_session_controller=SimpleNamespace(
            cancel_pending=lambda: None,
            close_language_services=lambda **kwargs: language_done.append(kwargs["done"]),
        ),
        _file_runner_manager=SimpleNamespace(shutdown_active=lambda: None),
        _refresh_runtime_controls=lambda: None,
        _task_controller=None,
        _tasks=SimpleNamespace(stop_all=lambda **kwargs: None),
        _status_worker=worker,
        agent_chat_controller=SimpleNamespace(release_worker_if_idle=lambda: None),
        _history=SimpleNamespace(cancel_pending=lambda: None),
        debug_controller=SimpleNamespace(close=lambda **kwargs: debugger_done.append(kwargs["done"])),
    )
    worker.status_ready.connect(lambda status: CodegenWidget._on_llm_status_finished(host, status))
    worker.start()
    try:
        qtbot.waitUntil(admitted.is_set)
        assert worker.isRunning()
        CodegenWidget.stop_background_tasks(host, done=lambda: acknowledged.append(True))
        assert worker.isRunning() and worker.isInterruptionRequested()
        assert native_finished == acknowledged == []
        language_done[0]()
        debugger_done[0]()
        assert acknowledged == []
        release.set()
        qtbot.waitUntil(lambda: bool(acknowledged))
        assert acknowledged == native_finished == [True]
        assert statuses == [{"available": False, "details": "offline status"}]
        assert captured == [{"settings_manager": settings, "preferred_backend": "codex"}]
        assert host._status_worker is None
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not isValid(worker)
    finally:
        release.set()
        if isValid(worker):
            worker.close()
            qtbot.waitUntil(lambda: not isValid(worker))
