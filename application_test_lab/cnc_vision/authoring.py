"""Drive the real Code composer and preserve authorship; no application logic."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from application_test_lab.journeys.base import PrerequisiteUnavailable
from application_test_lab.journeys.codegen_codex import _worker_stopped, _native_ids, _usage
from application_test_lab.journeys.local_tasks import worker as local_worker


def default_prompt(host_integration):
    """The request without a follow-up names the task file that this route opens."""
    if host_integration:
        return ("Прочитай experiments/cnc_vision/INDUSTRIAL_INTEGRATION.md полностью и выполни описанную "
            "работу в исходниках Screph. Ты являешься автором изменений внутри Screph Code. Не ограничивайся "
            "планом. Сохрани experiments/cnc_vision/INDUSTRIAL_DELIVERY.json и реальные результаты проверок.")
    return ("Прочитай TASK.md полностью и посмотри reference.jpg. Создай и проверь описанную готовую "
        "программу в текущей папке. Ты являешься её автором внутри Screph Code. Не ограничивайся "
        "планом. Не меняй исходники Screph. Сохрани DELIVERY.json и реальные результаты проверок.")


def authoring(ex):
    if ex.parameters.get("managed_code"):
        from .managed_authoring import authoring as managed_authoring
        yield from managed_authoring(ex)
        return
    from ide_interaction.codegen.agent_core.workspace_actions import get_codegen_llm_status
    from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file
    status = get_codegen_llm_status(settings_manager=ex.selector.settings_manager, preferred_backend="codex")
    if not status.get("available") or status.get("backend") != "codex" or not status.get("model"):
        raise PrerequisiteUnavailable("Configured Screph Code Codex profile is unavailable")
    root = Path(__file__).resolve().parents[2]
    supplied = ex.parameters.get("workspace")
    program_workspace = Path(supplied).resolve(strict=True) if supplied else ex.output / "program"
    if supplied and not program_workspace.is_relative_to(ex.context.workspace_root.resolve()):
        raise ValueError("Continuation workspace must belong to this Lab session")
    host_integration = bool(ex.parameters.get("host_integration"))
    if host_integration and not supplied:
        raise ValueError("Industrial host authoring requires the owned final-program workspace")
    workspace = root if host_integration else program_workspace
    workspace.mkdir(exist_ok=True)
    def inventory():
        if host_integration:
            result = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                                    cwd=root, check=True, capture_output=True, timeout=30)
            paths = {root / name for name in result.stdout.decode("utf-8").split("\0")
                     if name and Path(name).suffix in {".py", ".md", ".json", ".toml", ".ps1", ".sh"}
                     and not name.startswith("application_test_lab/cnc_vision/")
                     and (not name.startswith("experiments/cnc_vision/")
                          or name == "experiments/cnc_vision/INDUSTRIAL_DELIVERY.json")}
            return {p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest()
                    for p in paths if p.is_file()}
        return {str(p.relative_to(workspace)): sha256(p.read_bytes()).hexdigest()
                for p in workspace.rglob("*") if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts}
    before_files = yield from local_worker(ex, inventory, operation="cnc.authorship_inventory_before", timeout_seconds=180)
    before_sources = {k: v for k, v in before_files.items() if k.endswith(".py")}
    if not supplied:
        shutil.copy2(root / "experiments/cnc_vision/TASK.md", workspace / "TASK.md")
        shutil.copy2(root / "experiments/cnc_vision/milling-reference.jpg", workspace / "reference.jpg")
    prompt = str(ex.parameters.get("followup") or default_prompt(host_integration))
    task_file = (root / "experiments/cnc_vision/INDUSTRIAL_INTEGRATION.md"
                 if host_integration else workspace / "TASK.md")
    window = open_codegen_workspace_file(workspace, task_file, settings_manager=ex.selector.settings_manager)
    widget = window.codegen_widget
    workers = []
    ex.defer(window.close)

    def drain():
        for worker in workers:
            if not _worker_stopped(worker):
                worker.requestInterruption()
                if not worker.wait(15000):
                    ex.context.session_tainted = True
                    raise RuntimeError("CNC Code worker did not drain")
    ex.defer(drain)
    widget.codegen_chat_backend_combo.setCurrentIndex(widget.codegen_chat_backend_combo.findData("codex"))
    window.resize(1500, 960)
    window.show()
    window.raise_()
    window.activateWindow()
    yield ex.wait(lambda: widget.chat_input.isEnabled(), "Code composer is ready", 30)
    # Every batch owns its metering scope. Do not resume unmetered native
    # history from an earlier batch; preserve it and use the normal New action.
    if supplied:
        previous = widget.chat_history_controller.identity.conversation_id
        widget.chat_history_popup.popup(widget.chat_history_btn.mapToGlobal(widget.chat_history_btn.rect().bottomLeft()))
        yield ex.wait(widget.chat_history_panel.new_button.isVisible, "New Code conversation action is visible", 5)
        QTest.mouseClick(widget.chat_history_panel.new_button, Qt.MouseButton.LeftButton)
        yield ex.wait(lambda: widget.chat_history_controller.identity.conversation_id != previous,
                      "Fresh metered Code conversation opened", 5)
    request = {"prompt": prompt, "task_sha256": sha256(task_file.read_bytes()).hexdigest(),
        "workspace": str(workspace), "model": status["model"], "submitted": False}
    request_file = ex.output / "request.json"
    request_file.write_text(json.dumps(request, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.final_evidence.update(workspace=str(workspace), request=str(request_file), qualification="authoring_pending")
    widget.chat_input.setPlainText(prompt)
    QTest.keyClick(widget.chat_input, Qt.Key.Key_Return)
    worker = widget.agent_chat_controller.state.worker
    if worker is None:
        raise RuntimeError("Screph Code did not create a worker from the composer")
    workers.append(worker)
    results = []
    worker.finished_signal.connect(results.append)
    request["submitted"] = True
    request_file.write_text(json.dumps(request, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.progress.emit(10, "Кодовый агент создаёт приложение ЧПУ: " + str(workspace))
    yield ex.wait(lambda: bool(results) and _worker_stopped(worker), "Native Code authoring completed",
                  ex.context.model_budget.limits.native_request_seconds + 30)
    result = results[-1]
    payload = dict(getattr(result, "payload", {}) or {})
    thread, turn = _native_ids(result)
    after_files = yield from local_worker(ex, inventory, operation="cnc.authorship_inventory_after", timeout_seconds=180)
    recording = {"prompt": prompt, "answer": str(payload.get("text") or ""),
        "success": bool(getattr(result, "success", False)), "error": str(getattr(result, "error", "") or ""),
        "model": status["model"], "native_thread_id": thread, "native_turn_id": turn,
        "usage": _usage(result), "payload": payload,
        "files": after_files if not host_integration else
                 {k: v for k, v in after_files.items() if before_files.get(k) != v}}
    if host_integration:
        recording.update(scope="industrial_host_integration", previous_files=before_files,
                         removed_files=sorted(set(before_files) - set(after_files)))
    recording_path = ex.output / "agent-recording.json"
    recording_path.write_text(json.dumps(recording, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    if host_integration:
        program_recording = {k: v for k, v in recording.items() if k not in {"files", "previous_files", "removed_files"}}
        program_recording.update(host_recording=str(recording_path), workspace=str(program_workspace),
            files={str(p.relative_to(program_workspace)): sha256(p.read_bytes()).hexdigest()
                   for p in program_workspace.rglob("*") if p.is_file() and "__pycache__" not in p.parts and ".git" not in p.parts})
        program_recording_path = ex.output / "program-recording.json"
        program_recording_path.write_text(json.dumps(program_recording, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        ex.final_evidence["program_recording"] = str(program_recording_path)
    (ex.output / "conversation-transcript.json").write_text(
        json.dumps(widget._chat.snapshot(), ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    window.grab().save(str(ex.output / "code-result.png"))
    ex.final_evidence.update(recording=str(recording_path), native_thread_id=thread,
        native_turn_id=turn, usage=recording["usage"], qualification="authored_requires_independent_verification")
    if not recording["success"]:
        raise RuntimeError(recording["error"] or "Native Code authoring failed; exact response preserved")
    ex.check("Native author identity retained", True, bool(thread and turn), matches=bool(thread and turn))
    ex.check("Application entry point created by Code", True, (program_workspace / "main.py").is_file(), matches=(program_workspace / "main.py").is_file())
    delivery = root / "experiments/cnc_vision/INDUSTRIAL_DELIVERY.json" if host_integration else workspace / "DELIVERY.json"
    ex.check("Delivery report created by Code", True, delivery.is_file(), matches=delivery.is_file())
    after_sources = {name: digest for name, digest in after_files.items() if name.endswith(".py")}
    changed = before_sources != after_sources
    ex.check("Authoring request changed application source", True, changed, matches=changed)
