"""Orchestrate Screph's managed native Code session; author no product code."""
from hashlib import sha256
import json
from pathlib import Path
import threading

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest

from application_test_lab.journeys.base import PrerequisiteUnavailable
from application_test_lab.journeys.delivery import save_delivery
from application_test_lab.journeys.local_tasks import worker as local_worker


def inventory(workspace):
    excluded = {".git", "__pycache__", ".screph", "screph_agent_handoff"}
    return {str(p.relative_to(workspace)): sha256(p.read_bytes()).hexdigest()
            for p in workspace.rglob("*") if p.is_file() and not excluded.intersection(p.parts)}


def authoring(ex):
    from ide_interaction.codegen.agent_core.workspace_actions import get_codegen_llm_status
    from ide_interaction.codex_session_ui import show_coding_session
    from runtime.dependencies import RuntimeDependencyService

    program_workspace = Path(ex.parameters["workspace"]).resolve(strict=True)
    if not program_workspace.is_relative_to(ex.context.workspace_root.resolve()):
        raise ValueError("Managed authoring workspace must belong to this Lab")
    host_integration = bool(ex.parameters.get("host_integration"))
    workspace = Path(__file__).resolve().parents[2] if host_integration else program_workspace
    from .authoring_scope import HOST_ALLOW, host_inventory
    collect = (lambda: host_inventory(workspace)) if host_integration else (lambda: inventory(workspace))
    settings = ex.selector.settings_manager
    status = get_codegen_llm_status(settings_manager=settings, preferred_backend="codex")
    if not status.get("available") or status.get("backend") != "codex" or not status.get("model"):
        raise PrerequisiteUnavailable("Configured Screph Code model is unavailable")
    # The user requested coding inside Screph. Only this disposable Lab profile
    # chooses the existing managed UI; selected permissions/model are preserved.
    ex.preserve_setting("codex_cli.enabled", True)
    ex.preserve_setting("codex_agent.use_desktop_ui", False)
    components = RuntimeDependencyService(settings_manager=settings).load_policy()
    components["script.runtime"].update(enabled=True, selected_source="custom",
                                       custom_path=str(ex.context.python_executable))
    ex.preserve_setting("runtime_dependencies.components", components)
    before = yield from local_worker(ex, collect,
                                    operation="cnc.native_inventory_before", timeout_seconds=180)
    # Handoff needs an actual canonical project, not an empty Canvas. This is
    # visual context only; the runtime never receives test-oracle geometry.
    from screen_selector.selector.domain.image_source import CanvasImageSource
    source = QImage(str(program_workspace / "operator-three-fixture-preview.png"))
    if source.isNull():
        raise RuntimeError("Authored CNC scene is unavailable for the Code context")
    ex.canvas.set_image_source(CanvasImageSource.from_qimage(source))
    ex.scene.add("ordinary", (0, 0, source.width(), source.height()), name="CNC Runtime — обзор кадра")
    yield ex.settle()
    descriptor = save_delivery(ex, ex.output / "authoring-context", name="cnc_authoring")
    from screen_selector.selector.persistence.project_location import resolve_code_project_location
    canonical = resolve_code_project_location(descriptor).canonical_path
    objective = str(ex.parameters["followup"])
    request = {"prompt": objective, "workspace": str(workspace), "model": status["model"],
               "authoring_route": "screph_managed_native_code", "submitted": False}
    request_file = ex.output / "request.json"
    request_file.write_text(json.dumps(request, ensure_ascii=False, indent=2), encoding="utf-8")
    session = None
    closed = threading.Event()
    public_deltas = []

    def checkpoint():
        if closed.is_set() or ex.cancel_requested:
            raise RuntimeError("Managed CNC authoring cancelled")

    def cleanup():
        closed.set()
        if session:
            session.stop()
            session.join(15)
            if not session.done:
                ex.context.session_tainted = True
                raise RuntimeError("Managed CNC authoring did not drain")

    ex.defer(cleanup)
    from .native_task import PROGRAM_ALLOW, stage
    session, transport = yield from local_worker(ex, lambda: stage(
        workspace=workspace, canonical=canonical, settings=settings,
        objective=objective, model=status["model"], checkpoint=checkpoint,
        cancelled=lambda: closed.is_set() or ex.cancel_requested,
        on_delta=public_deltas.append, timeout=ex.context.model_budget.limits.native_request_seconds,
        allow=HOST_ALLOW if host_integration else PROGRAM_ALLOW,
        primary="ide_interaction/codegen/industrial_package.py" if host_integration else "main.py"),
        operation="cnc.native_draft", timeout_seconds=180)
    dialog = show_coding_session(ex.selector, workspace)
    if dialog is None:
        raise RuntimeError("Screph did not expose its managed coding session")
    ex.defer(dialog.close)
    dialog.resize(1200, 800)
    dialog.show()
    yield ex.wait(lambda: dialog.start_button.isVisible() and dialog.start_button.isEnabled(),
                  "Managed Code draft is visible inside Screph", 10)
    dialog.grab().save(str(ex.output / "code-draft.png"))
    QTest.mouseClick(dialog.start_button, Qt.MouseButton.LeftButton)
    request.update(submitted=True, transport=str(transport))
    request_file.write_text(json.dumps(request, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.final_evidence.update(workspace=str(workspace), request=str(request_file),
                            qualification="authoring_pending", authoring_route=request["authoring_route"])
    ex.progress.emit(10, "Управляемый Code в Screph создаёт программу: " + str(workspace))
    yield ex.wait(lambda: session.done, "Managed native Code finished",
                  ex.context.model_budget.limits.native_request_seconds + 30)
    state = session.snapshot()
    after = yield from local_worker(ex, collect,
                                   operation="cnc.native_inventory_after", timeout_seconds=180)
    recording = {"prompt": objective, "dispatched_prompt": session.prompt,
        "answer": state["result"], "success": state["status"] == "completed",
        "error": state["error_code"] or (state["message"] if state["status"] != "completed" else ""),
        "model": state["model"], "native_thread_id": state["thread_id"],
        "native_turn_id": state["turn_id"], "usage": state["usage"], "files": after,
        "payload": {"native_session": state}, "authoring_route": request["authoring_route"]}
    if host_integration:
        recording["scope"] = "industrial_host_integration"
    recording_path = ex.output / "agent-recording.json"
    recording_path.write_text(json.dumps(recording, ensure_ascii=False, indent=2), encoding="utf-8")
    (ex.output / "conversation-transcript.json").write_text(json.dumps({
        "schema": "cnc.managed-code-transcript.v1", "prompt": session.prompt,
        "public_agent_deltas": public_deltas, "final": state["result"],
        "thread_id": state["thread_id"], "turn_id": state["turn_id"]},
        ensure_ascii=False, indent=2), encoding="utf-8")
    dialog.refresh()
    dialog.grab().save(str(ex.output / "code-result.png"))
    ex.final_evidence.update(recording=str(recording_path), native_session=state,
        native_thread_id=state["thread_id"], native_turn_id=state["turn_id"], usage=state["usage"],
        qualification="authored_requires_independent_verification")
    if not recording["success"]:
        raise RuntimeError("Managed Code: " + recording["error"])
    ex.check("Managed Code preserved selected model", status["model"], state["model"])
    ex.check("Managed Code verified its writable workspace", True, bool(state["workspace_check"]))
    ex.check("Managed Code returned exact native identity", True, bool(state["thread_id"] and state["turn_id"]))
    ex.check("Managed Code changed application sources", True,
             {k: v for k, v in before.items() if k.endswith(".py")} !=
             {k: v for k, v in after.items() if k.endswith(".py")})
