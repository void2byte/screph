"""Real native agent delivery for the existing image/Run and inspect oracle."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import threading
from llm.core.errors import LLMCancelledError
from concurrent.futures import TimeoutError as FutureTimeoutError

from ide_interaction.codex_cli import CodexCLIInteraction
from runtime.agent_hosts.codex.settings import USE_DESKTOP_KEY, use_desktop_ui
from llm.core.chatgpt import get_chatgpt_service
from llm.core.profiles import LLMProfileService
from screen_selector.selector.persistence.project_location import resolve_code_project_location


class NativeAuthoringAgent:
    def __init__(self, execution):
        self.execution = execution
        self.adapter = CodexCLIInteraction(execution.selector.settings_manager)
        self._closed = threading.Event()
        self._original_desktop_ui = use_desktop_ui(execution.selector.settings_manager)
        if execution.selector.settings_manager.set_setting(USE_DESKTOP_KEY, False) is False:
            raise RuntimeError("Cannot select the managed interface for native authoring qualification")

    def cancelled(self):
        return self._closed.is_set() or self.execution.cancel_requested

    def checkpoint(self):
        if self.cancelled():
            raise LLMCancelledError()

    def start(self):
        self.checkpoint()
        ex = self.execution
        settings = ex.selector.settings_manager
        profiles = [p for p in LLMProfileService(settings).list_profiles() if p.enabled and p.kind == "chatgpt"]
        if len(profiles) != 1:
            raise ValueError("Select one ChatGPT profile for native authoring qualification")
        model = profiles[0].model
        account = get_chatgpt_service(settings).require_account(cancelled=self.cancelled)
        if not model or not any(item.id == model and "image" in item.modalities for item in account.models):
            raise ValueError("Select an available ChatGPT model with image input for native authoring qualification")
        ex.context.model_budget.observe_account(account)
        if not account.usage_available:
            raise ValueError("ChatGPT included/credit usage is denied or unavailable; no coding turn was submitted")
        location = resolve_code_project_location(ex.descriptor)
        return self.adapter._send(workspace=location.workspace_root, project_json_path=location.canonical_path,
            checkpoint=self.checkpoint,
            guide_path=ex.project_root / "AGENT_INSTRUCTIONS.md", model=model,
            objective=("Implement main.py for AGENT_TASK.md and TEST_CONTRACT.md. "
                "The visual references are images/original.png and ../template.png: inspect both directly "
                "with image tools, grouping the two views and independent small file reads when possible. "
                "search-plan.json names the two CV modules; TEST_CONTRACT.md documents their public API. "
                "Read those pipeline.py interfaces and relevant project fields, then write the program. "
                "The host already verified the reference images and delivered CV files. Resolving their "
                "historical SHA references or auditing archives is outside this test task. "
                "Leave program execution and the submission receipt to the host."),
            session_options={"cancelled": self.cancelled, "approve": lambda _: False,
                             "timeout": ex.context.model_budget.limits.native_request_seconds})

    @property
    def done(self):
        return self.adapter.last_session is not None and self.adapter.last_session.done

    def publish(self):
        state = self._collect_evidence()
        if state["status"] != "completed":
            raise RuntimeError(f"Native coding turn failed: {state['error_code']} / {state['status']}")
        submission = self.execution.submission
        if submission.script.is_symlink() or not submission.script.is_file() or submission.script.stat().st_size > 1024*1024:
            raise ValueError("Native Codex did not produce the bounded program")
        digest = "sha256:" + hashlib.sha256(submission.script.read_bytes()).hexdigest()
        temporary = submission.receipt.with_suffix(".tmp")
        temporary.write_text(json.dumps({"format": "screph.test-lab-agent-submission.v1",
            "request_id": submission.request_id, "script": submission.script.name, "sha256": digest}), encoding="utf-8")
        temporary.replace(submission.receipt)

    def _collect_evidence(self):
        state = self.adapter.last_session.snapshot()
        evidence = {key: state[key] for key in ("status", "model", "thread_id", "turn_id", "usage", "changes", "error_code", "tool_count", "sandbox", "workspace_check")}
        self.execution.final_evidence["native_session"] = evidence
        (self.execution.output / "native-agent.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
        return state

    def close(self):
        self._closed.set()
        if self.adapter.last_session:
            self.adapter.last_session.stop()
        future = getattr(self.execution, "native_future", None)
        if future is not None:
            try:
                future.result(timeout=5)
            except FutureTimeoutError:
                if not future.done():
                    raise RuntimeError("Native authoring startup did not stop before restoring settings")
            except Exception:
                pass  # The workflow already reports the startup error.
        session = self.adapter.last_session
        if session:
            session.stop()
            session.join(5)
            if not session.done:
                raise RuntimeError("Native authoring session did not stop")
            self._collect_evidence()
        if self.execution.selector.settings_manager.set_setting(USE_DESKTOP_KEY, self._original_desktop_ui) is False:
            raise RuntimeError("Could not restore the Codex interface preference")
