"""Native Windows Codex sessions using the existing immutable v2 handoff."""
from __future__ import annotations

from pathlib import Path

from .codex_context import build_codex_file_context

from ide_interaction.code_interaction import CodeInteractionBase
from runtime.dependencies import codex


class CodexCLIInteraction(CodeInteractionBase):
    mode = "codex_cli"
    display_name = "Codex в Screph / Codex Desktop"

    def __init__(self, settings_manager=None):
        super().__init__(settings_manager=settings_manager)
        self.last_request_path = None
        self.last_error_code = ""
        self.last_session = None
        self.last_presentation = ""

    def is_enabled(self) -> bool:
        return bool(self.settings_manager.get_setting("codex_cli.enabled", True))

    def open(self, workspace=None) -> bool:
        if workspace is None:
            raise ValueError("Select a code workspace before opening Codex.")
        from runtime.agent_hosts.codex.settings import use_desktop_ui
        if use_desktop_ui(self.settings_manager):
            self._check_workspace_admission(workspace)
            from .codex_desktop import check_desktop_admission
            check_desktop_admission(self.settings_manager)
            from runtime.agent_hosts.codex.desktop import open_workspace
            open_workspace(Path(workspace))
            self.last_presentation = "desktop"
            return True
        if not self.is_enabled():
            raise codex.CodexRuntimeError("Codex code tool is disabled.", "backend_disabled")
        from .codex_session import sessions
        resolved = Path(workspace).resolve(strict=True)
        if not any(session.workspace == resolved for session in sessions()):
            raise codex.CodexRuntimeError(
                "No Screph coding session exists for this workspace. Save the project "
                "with automatic Codex task preparation to start one.", "coding_session_missing")
        self.last_presentation = "custom"
        return True

    def resume(self, workspace: Path) -> bool:
        # The chosen UI owns its chat picker. Never treat a Screph native ID
        # from an isolated account home as a Desktop conversation ID.
        return self.open(workspace)

    def _check_workspace_admission(self, workspace):
        if not self.is_enabled():
            raise codex.CodexRuntimeError("Codex code tool is disabled.", "backend_disabled")
        resolved = Path(workspace).resolve(strict=True)
        if not resolved.is_dir():
            raise ValueError("Select an existing code workspace.")
        from .codex_session import sessions
        if any(session.workspace == resolved and not session.done for session in sessions()):
            raise codex.CodexRuntimeError("Codex is already working in this workspace", "coding_session_active")
        from ide_interaction.codegen.agent_runtime import list_codegen_instances
        if list_codegen_instances(clean_stale=False):
            raise codex.CodexRuntimeError("Close Screph Code before starting a native coding turn", "editor_session_active")

    def _send(self, *, workspace, project_json_path, guide_path=None,
              objective: str, task_context=None, delivery_resources=(), checkpoint=lambda: None,
              model=None, session_options=None, expected_presentation=None, auto_generate=True,
              coding_scope=None, project_file_policy: dict | None = None) -> Path:
        if type(auto_generate) is not bool:
            raise ValueError("auto_generate must be a host-selected boolean")
        from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
        from ide_interaction.agent_handoff_v2.receipts import export_delivery_receipt

        if workspace is None or project_json_path is None:
            raise ValueError("A saved project and code workspace are required.")
        self.last_presentation = ""
        self.last_request_path = None
        self._check_workspace_admission(workspace)
        from runtime.agent_hosts.codex.settings import use_desktop_ui
        desktop = use_desktop_ui(self.settings_manager)
        if expected_presentation is not None and expected_presentation != ("desktop" if desktop else "custom"):
            raise codex.CodexRuntimeError(
                "The selected Codex interface changed before this task was launched.", "coding_presentation_changed")
        checkpoint()
        if desktop:
            from .codex_desktop import send_desktop_task
            self.last_session = None
            if model or session_options:
                raise codex.CodexRuntimeError(
                    "Model selection and managed session callbacks require the Screph interface. "
                    "Turn off 'Use Codex Desktop UI'.", "desktop_session_options_unsupported")
            request = send_desktop_task(settings=self.settings_manager, workspace=workspace,
                project_json_path=project_json_path, guide_path=guide_path, objective=objective,
                task_context=task_context, delivery_resources=delivery_resources, checkpoint=checkpoint,
                coding_scope=coding_scope, project_file_policy=project_file_policy)
            self.last_presentation = "desktop"
            self.last_request_path = request
            return request
        from .codex_session import CodexSession, require_agents_allowed, resolve_coding_route
        if auto_generate:  # A draft contacts no agent.
            require_agents_allowed()
        # Check readiness before materializing a request. Rechecked under launch admission lock.
        checkpoint()
        codex.probe(codex.selected_executable(self.settings_manager))
        route = resolve_coding_route(self.settings_manager, model or "")
        model = route.model.id
        import hashlib
        canonical = Path(project_json_path).resolve(strict=True)
        canonical_sha = hashlib.sha256(canonical.read_bytes()).hexdigest()
        preparation = prepare_agent_handoff(
            workspace=Path(workspace), canonical_project_path=Path(project_json_path),
            guide_paths=None if guide_path is None else (Path(guide_path),),
            adapter_profile_id="codex_cli_managed", objective=objective,
            settings_manager=self.settings_manager, task_context=task_context,
            delivery_resources=tuple(delivery_resources),
            coding_scope=coding_scope, project_file_policy=project_file_policy,
        )
        store = preparation.control_store
        delivery_id = preparation.intent.delivery.delivery_id
        request = preparation.bundle.transport_path
        # claim_delivery revalidates the complete immutable bundle and prevents blind retries.
        claimed = (store.claim_delivery(delivery_id, lease_owner=f"codex_cli:{delivery_id}")
                   if auto_generate else None)
        ticket = None
        try:
            checkpoint()
            context = build_codex_file_context(preparation, Path(workspace))
            from llm.core.execution_policy import execution_policy_for_dispatch
            policy = execution_policy_for_dispatch()
            def admit_coding():
                if policy is None:
                    return None
                admit = getattr(policy, "admit_coding", None)
                if not callable(admit):
                    policy.require_metered_execution("native Codex coding")
                startup_bytes = sum((Path(workspace) / ref).stat().st_size for ref in context.initial_file_refs)
                return admit(model=model, prompt=context.prompt, startup_bytes=startup_bytes)
            def validate_before_turn():
                checkpoint()
                if coding_scope is not None:
                    coding_scope.revalidate()
                from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
                _transport, task, _startup = load_and_validate_delivery_bundle(
                    transport_path=request, workspace=Path(workspace))
                if task != preparation.intent.task or hashlib.sha256(canonical.read_bytes()).hexdigest() != canonical_sha:
                    raise ValueError("Code draft source changed; hand off the saved project again")
                from ide_interaction.agent_handoff_v2.snapshot import ensure_current_generation
                fresh = ensure_current_generation(canonical, guide_paths=None if guide_path is None else (Path(guide_path),),
                    project_file_policy=preparation.bundle.transport["project_file_policy"])
                if fresh.manifest_sha256_bytes != preparation.published.manifest_sha256_bytes:
                    raise ValueError("Code draft publication changed; hand off the saved project again")
            validate_before_turn()
            if claimed is not None:
                store.add_evidence(claimed=claimed, kind="bundle_materialized", producer="screph/codex-cli",
                                   strength="host", summary={"request_path": str(request), **context.evidence()})
            self.last_session = CodexSession(
                workspace=workspace, settings=self.settings_manager, model=model,
                preparation=preparation, claimed=claimed, prompt=context.prompt,
                ticket=ticket, route=route,
                before_turn=validate_before_turn, admit_on_start=admit_coding,
                **dict(session_options or {}),
            )
        except Exception as exc:
            try:
                if claimed is not None:
                    store.fail_attempt(claimed, error_code=getattr(exc, "code", "adapter_unavailable"),
                                       error_message=str(exc), retryable=False)
                else:
                    store.cancel_pending_delivery(delivery_id)
                export_delivery_receipt(store, delivery_id)
            finally:
                if ticket:
                    ticket.finish({"status": "failed", "error_code": getattr(exc, "code", "adapter_unavailable")})
            raise
        # The session owner records exact turn identity, completion, usage and
        # failures. It holds workspace admission through the whole coding turn.
        self.last_session.start() if auto_generate else self.last_session.stage()
        self.last_presentation = "custom"
        self.last_request_path = request
        return request

    def send_context(self, workspace, project_json_path, guide_path, *, project_file_policy: dict | None = None):
        return self._send(workspace=workspace, project_json_path=project_json_path, guide_path=guide_path, project_file_policy=project_file_policy,
                          objective="Inspect the supplied Screph project and use it as context for this task.")

    def send_generation_request(self, workspace, project_json_path, guide_path, *,
                                delivery_resources=(), objective: str | None = None, auto_generate: bool = True,
                                checkpoint=lambda: None, model=None, session_options=None,
                                expected_presentation=None, coding_scope=None, project_file_policy: dict | None = None):
        return self._send(workspace=workspace, project_json_path=project_json_path, guide_path=guide_path,
                          delivery_resources=tuple(delivery_resources), checkpoint=checkpoint,
                          model=model, session_options=session_options,
                          expected_presentation=expected_presentation,
                          coding_scope=coding_scope, project_file_policy=project_file_policy,
                          auto_generate=auto_generate,
                          objective=(str(objective or "").strip() or
                                     "Implement or update the project from this Screph snapshot. Report changes and checks."))

    def send_selection_request_v2(self, *, workspace, project_json_path, task_context, delivery_resources=(), checkpoint=lambda: None, project_file_policy: dict | None = None):
        return self._send(workspace=workspace, project_json_path=project_json_path,
                          task_context=task_context, delivery_resources=delivery_resources, checkpoint=checkpoint, project_file_policy=project_file_policy,
                          objective="Use task_context as a staged canvas selection and update the implementation. "
                                    "The staged selection does not replace canonical project data.")


class SaveAreaToCodexCLI:
    def __init__(self, settings_manager=None):
        self._interaction = CodexCLIInteraction(settings_manager)
        self.last_request_path = None
        self.last_error_code = ""

    @property
    def last_presentation(self):
        return self._interaction.last_presentation

    def send_selection_v2(self, *, canonical_project_path, workspace, task_context,
                          delivery_resources=(), after_bridge_start=False, checkpoint=lambda: None, project_file_policy: dict | None = None) -> bool:
        try:
            self.last_request_path = self._interaction.send_selection_request_v2(
                workspace=workspace, project_json_path=canonical_project_path,
                task_context=task_context, delivery_resources=delivery_resources, checkpoint=checkpoint, project_file_policy=project_file_policy)
            self.last_error_code = ""
            return True
        except Exception as exc:
            self.last_error_code = str(getattr(exc, "code", "") or "adapter_request_invalid")
            return False
