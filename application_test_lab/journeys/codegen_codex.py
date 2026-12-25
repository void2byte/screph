"""Real Screph Code Codex qualification through the embedded composer."""

from __future__ import annotations

import json
import secrets
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from .base import PrerequisiteUnavailable


def _close_window(window) -> None:
    try:
        window.close()
    except RuntimeError:
        pass


def _screenshot(ex, window, name: str) -> str:
    path = ex.output / f"{name}.png"
    if not window.grab().save(str(path)):
        raise RuntimeError("Could not save embedded Screph Code evidence")
    return str(path)


def _native_ids(result) -> tuple[str, str]:
    payload = dict(getattr(result, "payload", {}) or {})
    recovery = dict(payload.get("recovery") or {})
    return (
        str(recovery.get("native_thread_id") or ""),
        str(recovery.get("native_turn_id") or ""),
    )


def _usage(result) -> dict:
    payload = dict(getattr(result, "payload", {}) or {})
    return dict(dict(payload.get("llm_metrics") or {}).get("usage") or {})


def _worker_stopped(worker):
    from shiboken6 import isValid
    return not isValid(worker) or not worker.isRunning()


def codegen_codex_agent(ex):
    """Use the ordinary composer for two Codex turns in one workspace."""
    from PySide6.QtWidgets import QApplication
    from ide_interaction.codegen.editor_host.monaco_widget import inspect_monaco_widget_prerequisites
    from ide_interaction.codegen.agent_core.workspace_actions import get_codegen_llm_status
    from ide_interaction.codegen.gui.codegen_window import CodegenWindow
    from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file

    if QApplication.platformName() != "windows":
        raise PrerequisiteUnavailable("code.codex-agent.external requires the Windows Screph Code UI")
    if any(isinstance(candidate, CodegenWindow) for candidate in QApplication.topLevelWidgets()):
        raise PrerequisiteUnavailable("Close an existing Screph Code window before running code.codex-agent.external")
    if not inspect_monaco_widget_prerequisites().ready_for_runtime:
        raise PrerequisiteUnavailable("Prepared local QtWebEngine and Monaco assets are required")
    status = get_codegen_llm_status(
        settings_manager=ex.selector.settings_manager,
        preferred_backend="codex",
    )
    requested_profile = str(ex.parameters.get("profile_id") or "").strip()
    if (
        not bool(status.get("available"))
        or status.get("backend") != "codex"
        or status.get("kind") != "chatgpt"
        or not str(status.get("model") or "").strip()
        or (requested_profile and requested_profile != str(status.get("profile_id") or ""))
    ):
        raise PrerequisiteUnavailable(
            "code.codex-agent.external requires the saved ChatGPT Codegen "
            "profile and a non-empty selected model"
        )

    workspace = ex.output / "workspace"
    workspace.mkdir()
    first, second = secrets.randbelow(9000) + 1000, secrets.randbelow(9000) + 1000
    marker = f"lab-rule-{secrets.token_hex(8)}"
    expected_sum = first + second
    input_path = workspace / "input.json"
    instructions_path = workspace / "AGENT_INSTRUCTIONS.md"
    result_path = workspace / "result.json"
    input_path.write_text(json.dumps({"first": first, "second": second}), encoding="utf-8")
    instructions_path.write_text(f"Return rule_marker exactly as `{marker}`.\n", encoding="utf-8")

    window = open_codegen_workspace_file(workspace, input_path, settings_manager=ex.selector.settings_manager)
    workers = []

    def stop_workers_before_close() -> None:
        from shiboken6 import isValid

        for worker in workers:
            try:
                if not isValid(worker):
                    continue
                if worker.isRunning():
                    worker.requestInterruption()
                    if not worker.wait(15_000):
                        ex.context.session_tainted = True
                        raise RuntimeError("Codegen worker did not stop before window cleanup")
            except RuntimeError:
                raise
            except Exception as error:
                ex.context.session_tainted = True
                raise RuntimeError(f"Could not drain Codegen worker: {error}") from error

    ex.defer(_close_window, window)
    ex.defer(stop_workers_before_close)
    widget = window.codegen_widget
    combo = widget.codegen_chat_backend_combo
    old_index = combo.currentIndex()
    ex.defer(combo.setCurrentIndex, old_index)
    codex_index = combo.findData("codex")
    if codex_index < 0:
        raise PrerequisiteUnavailable("The embedded Codegen composer does not offer Codex")
    combo.setCurrentIndex(codex_index)
    yield ex.settle()
    if str(combo.currentData() or "") != "codex":
        raise PrerequisiteUnavailable("The embedded Codegen composer rejected the Codex backend")

    window.resize(1280, 840)
    window.show(); window.raise_(); window.activateWindow()
    first_prompt = (
        "Read input.json and AGENT_INSTRUCTIONS.md. Create result.json containing "
        "exactly the JSON fields sum and rule_marker, where sum is the numeric "
        "sum from input.json and rule_marker follows the instructions."
    )
    widget.chat_input.setPlainText(first_prompt)
    QTest.keyClick(widget.chat_input, Qt.Key.Key_Return)
    worker = widget.agent_chat_controller.state.worker
    if worker is None:
        raise RuntimeError("Composer did not create a Codegen worker")
    workers.append(worker)
    results = []
    worker.finished_signal.connect(results.append)
    yield ex.wait(lambda: bool(results) and _worker_stopped(worker), "Codex completed the first embedded workspace turn",
                  ex.context.model_budget.limits.native_request_seconds + 30)
    first_result = results[-1]
    first_payload = dict(getattr(first_result, "payload", {}) or {})
    if not bool(getattr(first_result, "success", False)):
        raise RuntimeError(str(getattr(first_result, "error", "") or first_payload.get("error") or "Codex turn failed"))
    ex.check("First turn used the saved model", status["model"], first_payload.get("llm_metrics", {}).get("model"),
             matches=status["model"] == first_payload.get("llm_metrics", {}).get("model"))
    first_thread, first_turn = _native_ids(first_result)
    payload = first_payload
    data = json.loads(result_path.read_text(encoding="utf-8")) if result_path.is_file() else {}
    ex.check("Codex created the requested result file", True, result_path.is_file(), matches=result_path.is_file())
    ex.check("Codex read the random input and instruction marker", {"sum": expected_sum, "rule_marker": marker}, data,
             matches=data == {"sum": expected_sum, "rule_marker": marker})
    ex.check("First turn used the Codex backend", "codex", payload.get("runtime_backend"), matches=payload.get("runtime_backend") == "codex")
    ex.check("First Codex turn exposes native identity", True, bool(first_thread and first_turn), matches=bool(first_thread and first_turn))
    ex.check("First turn reports workspace changes", True, bool(payload.get("workspace_changes")), matches=bool(payload.get("workspace_changes")))
    usage = _usage(first_result)
    ex.check("First Codex turn reports complete token usage", True, bool(usage.get("usage_complete")) and int(usage.get("total_tokens") or 0) > 0,
             matches=bool(usage.get("usage_complete")) and int(usage.get("total_tokens") or 0) > 0)

    followup = "Patch result.json by adding verified: true. Keep the existing sum and rule_marker unchanged."
    widget.chat_input.setPlainText(followup)
    QTest.keyClick(widget.chat_input, Qt.Key.Key_Return)
    first_worker = worker
    worker = widget.agent_chat_controller.state.worker
    if worker is None or worker is first_worker:
        raise RuntimeError("Composer did not create a distinct follow-up Codegen worker")
    workers.append(worker)
    worker.finished_signal.connect(results.append)
    yield ex.wait(lambda: len(results) >= 2 and _worker_stopped(worker), "Codex completed the follow-up workspace turn",
                  ex.context.model_budget.limits.native_request_seconds + 30)
    second_result = results[-1]
    second_payload = dict(getattr(second_result, "payload", {}) or {})
    if not bool(getattr(second_result, "success", False)):
        raise RuntimeError(str(getattr(second_result, "error", "") or second_payload.get("error") or "Codex follow-up failed"))
    ex.check("Follow-up used the saved model", status["model"], second_payload.get("llm_metrics", {}).get("model"),
             matches=status["model"] == second_payload.get("llm_metrics", {}).get("model"))
    second_thread, second_turn = _native_ids(second_result)
    data = json.loads(result_path.read_text(encoding="utf-8")) if result_path.is_file() else {}
    ex.check("Follow-up preserved generated values and added verification", {"sum": expected_sum, "rule_marker": marker, "verified": True}, data,
             matches=data == {"sum": expected_sum, "rule_marker": marker, "verified": True})
    ex.check("Follow-up resumes the same native Codex thread", first_thread, second_thread, matches=bool(first_thread and first_thread == second_thread and first_turn != second_turn))
    second_usage = _usage(second_result)
    ex.check("Follow-up reports complete token usage", True, bool(second_usage.get("usage_complete")) and int(second_usage.get("total_tokens") or 0) > 0,
             matches=bool(second_usage.get("usage_complete")) and int(second_usage.get("total_tokens") or 0) > 0)
    screenshot = _screenshot(ex, window, "codegen-codex-agent")
    ex.final_evidence.update(codegen_codex_screenshot=screenshot, result_file=str(result_path), native_thread_id=second_thread,
                             native_turn_ids=[first_turn, second_turn], workspace_changes=payload.get("workspace_changes") or [],
                             usage_by_turn=[usage, second_usage], saved_profile_id=status["profile_id"], saved_model=status["model"])
