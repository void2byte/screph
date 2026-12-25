"""Native Screph Code authors a bounded Shotcut automation task; no actuation."""

from hashlib import sha256
import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from .base import LiveJourneyExecution, PrerequisiteUnavailable
from .codegen_codex import _close_window, _native_ids, _screenshot, _usage, _worker_stopped
from .llm_services import account_ready
from .video_editor_artifacts import copy_assets, copy_revision, verified_authoring


SCENARIO_ID = "code.video-editor-cv.external"
PROMPT = (
    "Read AGENT_INSTRUCTIONS.md and task.md, then inspect the supplied context assets. "
    "Implement the requested Shotcut CV automation in automation.py and document it in README.md. "
    "Use the saved Screph runtime contracts. Do not operate Shotcut, send input, run the automation, "
    "install dependencies, or download anything during this authoring turn. You may run syntax checks "
    "and the program's explicitly read-only --preflight. Preserve all supplied input files. "
    "Report implementation files and checks; stop with a concrete blocker if a contract is unavailable."
)

REVISION_PROMPT = (
    "Read AGENT_INSTRUCTIONS.md and the new task.md. The existing automation.py and README.md "
    "are verified outputs of a prior native Code task. Revise them to satisfy the new task and "
    "the supplied context contracts. Preserve all other supplied files. Do not operate Shotcut, "
    "send input, run the live automation, install dependencies, or download anything during this "
    "authoring turn. You may run syntax checks and explicitly read-only --preflight/--passive/--project-check "
    "checks as defined by task.md. Report changed implementation files and actual check outputs."
)


def initialize_empty_project(ex):
    # This Code-only fixture has no saved Canvas document. Initialize that
    # existing owner's empty-project lifecycle before its close-time autosave.
    # Never clear data or revive an unavailable nonempty/loaded project.
    from screen_selector.capture.domain.frame_bound_image_series_index import FrameBoundImageSeriesIndexError
    index = ex.selector.frame_bound_image_series_index_service
    try:
        index.require_project_state_available()
    except FrameBoundImageSeriesIndexError:
        capture = ex.selector.screen_capture_widget.controller.model
        if (ex.canvas.current_project_file_path or ex.canvas.elements_map or ex.canvas.features_map
                or index.index.areas or capture.get_frame_count()):
            raise PrerequisiteUnavailable("Code authoring cannot reset an unavailable nonempty Selector project")
        if not ex.selector.frame_bound_series_capture_controller.reset_project_state():
            raise RuntimeError("The existing owner could not initialize its empty frame-bound project state")
        index.require_project_state_available()
        ex.final_evidence["empty_project_initialization"] = {
            "owner": "frame_bound_series_capture_controller.reset_project_state",
            "empty_canvas": True, "empty_capture": True, "saved_project": False,
        }


def video_editor_cv(ex):
    from ide_interaction.codegen.agent_core.workspace_actions import get_codegen_llm_status
    from ide_interaction.codegen.editor_host.monaco_widget import inspect_monaco_widget_prerequisites
    from ide_interaction.codegen.gui.codegen_window import CodegenWindow
    from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file
    from llm.core.profiles import LLMProfileService

    initialize_empty_project(ex)
    if QApplication.platformName() != "windows":
        raise PrerequisiteUnavailable("Shotcut Code authoring requires the Windows Screph Code UI")
    if not inspect_monaco_widget_prerequisites().ready_for_runtime:
        raise PrerequisiteUnavailable("Prepared local QtWebEngine and Monaco assets are required")
    if any(isinstance(candidate, CodegenWindow) for candidate in QApplication.topLevelWidgets()):
        raise PrerequisiteUnavailable("An existing Screph Code window must finish before this owned task")
    settings = ex.selector.settings_manager
    status = get_codegen_llm_status(settings_manager=settings, preferred_backend="codex")
    requested = str(ex.parameters.get("profile_id") or "").strip()
    if (not status.get("available") or status.get("backend") != "codex"
            or status.get("kind") != "chatgpt" or not status.get("model")
            or (requested and requested != status.get("profile_id"))):
        raise PrerequisiteUnavailable("Select a saved native ChatGPT Code profile and model")
    service = LLMProfileService(settings)
    profile = service.get_profile(status["profile_id"])
    ex.final_evidence.update(saved_profile_id=status["profile_id"], saved_model=status["model"],
        authoring_only=True, automation_execution="not_requested", model_request_sent=False)
    yield from account_ready(ex, service, profile, status["model"])
    ex.final_evidence["preflight"] = {"monaco_ready": True, "account_ready": True,
                                      "model": status["model"], "profile_id": status["profile_id"]}
    if ex.parameters.get("preflight_only"):
        return
    source = str(ex.parameters.get("asset_directory") or "").strip()
    if not source:
        raise PrerequisiteUnavailable("Supply the prepared Shotcut asset_directory")
    workspace = ex.output / "workspace"
    prior_directory = str(ex.parameters.get("revision_directory") or "").strip()
    prior_receipt = str(ex.parameters.get("authoring_receipt") or "").strip()
    if bool(prior_directory) != bool(prior_receipt):
        raise ValueError("Revision requires both revision_directory and authoring_receipt")
    prior = verified_authoring(prior_receipt, directory=prior_directory) if prior_directory else None
    manifest = copy_assets(source, workspace)
    if prior is not None:
        copy_revision(prior, workspace)
        ex.final_evidence["revision_origin"] = prior
    prompt = PROMPT if prior is None else REVISION_PROMPT
    ex.final_evidence.update(workspace=str(workspace), input_assets=manifest,
        task_sha256=sha256((workspace / "task.md").read_bytes()).hexdigest(),
        composer_prompt_sha256=sha256(prompt.encode()).hexdigest())
    ex.preserve_setting("codex_agent.use_desktop_ui", False)
    window = open_codegen_workspace_file(workspace, workspace / "task.md", settings_manager=settings)
    workers = []

    def stop_workers():
        from shiboken6 import isValid
        for worker in workers:
            if isValid(worker) and worker.isRunning():
                worker.requestInterruption()
                if not worker.wait(15_000):
                    ex.context.session_tainted = True
                    raise RuntimeError("Owned native Code worker did not stop before window cleanup")

    ex.defer(_close_window, window)
    ex.defer(stop_workers)
    widget = window.codegen_widget
    combo = widget.codegen_chat_backend_combo
    index = combo.findData("codex")
    if index < 0:
        raise PrerequisiteUnavailable("Embedded Screph Code composer does not offer Codex")
    combo.setCurrentIndex(index)
    window.showMaximized()
    window.raise_()
    window.activateWindow()
    yield ex.settle()
    if combo.currentData() != "codex":
        raise PrerequisiteUnavailable("Embedded Screph Code did not select Codex")
    widget.chat_input.setPlainText(prompt)
    QTest.keyClick(widget.chat_input, Qt.Key.Key_Return)
    worker = widget.agent_chat_controller.state.worker
    if worker is None:
        raise RuntimeError("Native Code composer did not create its authoring worker")
    workers.append(worker)
    results = []
    worker.finished_signal.connect(results.append)
    ex.final_evidence["composer_submitted"] = True
    yield ex.wait(lambda: bool(results) and _worker_stopped(worker),
                  "Native Screph Code completed the Shotcut automation authoring turn",
                  ex.context.model_budget.limits.native_request_seconds + 30)
    result = results[-1]
    payload = dict(getattr(result, "payload", {}) or {})
    thread_id, turn_id = _native_ids(result)
    usage = _usage(result)
    ex.final_evidence.update(native_thread_id=thread_id, native_turn_id=turn_id,
        usage=usage, runtime_backend=payload.get("runtime_backend"),
        model_request_sent=bool(turn_id),
        screenshot=_screenshot(ex, window, "shotcut-code-authoring"))
    if not getattr(result, "success", False):
        raise RuntimeError(str(getattr(result, "error", "") or payload.get("error") or "Native Code authoring failed"))
    ex.check("Native Code retained the saved model", status["model"], payload.get("llm_metrics", {}).get("model"),
             matches=status["model"] == payload.get("llm_metrics", {}).get("model"))
    ex.check("Code authoring has actual native thread and turn identities", True, bool(thread_id and turn_id),
             matches=bool(thread_id and turn_id) and payload.get("runtime_backend") == "codex")
    ex.check("Native authoring recorded complete token usage", True, usage,
             matches=bool(usage.get("usage_complete")) and int(usage.get("total_tokens") or 0) > 0)
    ex.check("Native authoring recorded workspace changes", True, bool(payload.get("workspace_changes")),
             matches=bool(payload.get("workspace_changes")))
    for asset in manifest:
        path = workspace / asset["path"]
        if not path.is_file() or path.is_symlink() or sha256(path.read_bytes()).hexdigest() != asset["sha256"]:
            raise ValueError("Native authoring changed a supplied input asset: " + asset["path"])
    outputs = {}
    for name in ("automation.py", "README.md"):
        path = workspace / name
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 2_000_000:
            raise ValueError("Native authoring did not produce a bounded regular " + name)
        data = path.read_bytes()
        if name.endswith(".py"):
            compile(data, str(path), "exec")
        else:
            data.decode("utf-8")
        outputs[name] = {"path": str(path), "sha256": sha256(data).hexdigest(), "size": len(data)}
    if prior is not None:
        ex.check("Native revision changed the prior automation program", "a new program digest",
                 outputs["automation.py"]["sha256"],
                 matches=outputs["automation.py"]["sha256"] != prior["authored_files"]["automation.py"]["sha256"])
    ex.final_evidence["authored_files"] = outputs
    receipt = ex.output / "authoring-receipt.json"
    receipt.write_text(json.dumps({"format": "screph.video-editor-code-authoring.v1",
        "scenario_id": SCENARIO_ID, **ex.final_evidence}, ensure_ascii=False, indent=2), encoding="utf-8")
    ex.final_evidence["authoring_receipt"] = str(receipt)


def create_execution(context, parameters, parent=None):
    return LiveJourneyExecution(context, scenario_id=SCENARIO_ID, parameters=parameters,
                                journey=video_editor_cv, parent=parent, prepare=False, manage_canvas=False)
