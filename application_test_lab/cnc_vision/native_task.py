"""Task-scoped native authoring through existing Screph Handoff/Code owners.

The ordinary saved-project preset permits src/ but cannot update this already
authored package's cncvision/ modules. The explicit user-authorized workspace
scope is supplied to AgentTaskService before immutable publication; no existing
delivery, permission policy, sandbox, budget or approval guard is modified.
"""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path


PROGRAM_ALLOW = (
    "main.py", "*.py", "*.json", "*.md", "*.txt", "*.png", "*.ini",
    "*.cmd", "*.sh", "cncvision/**", "src/**", "tests/**", "docs/**",
    "scripts/**", "assets/**", "examples/**",
)


def stage(*, workspace, canonical, settings, model, objective, checkpoint,
          cancelled, on_delta, timeout, allow=PROGRAM_ALLOW, primary="main.py"):
    from ide_interaction.agent_handoff_v2.adapters import (
        get_adapter_profile, load_and_validate_delivery_bundle, materialize_delivery_bundle,
    )
    from ide_interaction.agent_handoff_v2.control_store import ControlStore
    from ide_interaction.agent_handoff_v2.runtime_environment import build_runtime_environment_resource
    from ide_interaction.agent_handoff_v2.service import AgentHandoffPreparation
    from ide_interaction.agent_handoff_v2.snapshot import ensure_current_generation
    from ide_interaction.agent_handoff_v2.strategies import get_projection_strategy
    from ide_interaction.agent_handoff_v2.tasks import AgentTaskService
    from ide_interaction.agent_handoff_v2.verification import VerificationCommandResolver
    from ide_interaction.codex_context import build_codex_file_context
    from ide_interaction.codex_session import CodexSession, resolve_coding_route
    from llm.core.execution_policy import execution_policy_for_dispatch
    from runtime.dependencies import codex

    checkpoint()
    codex.probe(codex.selected_executable(settings))
    route = resolve_coding_route(settings, model)
    canonical = Path(canonical).resolve(strict=True)
    canonical_hash = sha256(canonical.read_bytes()).hexdigest()
    published = ensure_current_generation(canonical, guide_paths=())
    resource = build_runtime_environment_resource(canonical=canonical, published=published,
        workspace=workspace, settings_manager=settings)
    protected = tuple(Path(row["path"]).relative_to(workspace).as_posix()
        for row in json.loads(resource.data)["source_dependency_contracts"]
        if Path(row["path"]).is_relative_to(workspace))
    profile = get_adapter_profile("codex_cli_managed")
    strategy = get_projection_strategy("indexed_bundle")
    store = ControlStore()
    check = VerificationCommandResolver(settings_manager=settings).resolve(
        language="python", primary_file=primary, workspace=workspace)
    intent = AgentTaskService(store).create(published=published, profile=profile,
        objective=objective, target_id="python", primary_file=primary, language="python",
        verification=(check.contract,), projection_strategy_id=strategy.strategy_id,
        destination_workspace=workspace, write_allow_patterns=allow,
        protected_input_paths=protected, delivery_resource_ids=(resource.resource_id,))
    delivery_id = intent.delivery.delivery_id
    store.begin_materialization(delivery_id, workspace=workspace)
    try:
        bundle = materialize_delivery_bundle(workspace=workspace, delivery_id=delivery_id,
            task=intent.task, published=published, profile=profile, strategy=strategy,
            delivery_resources=(resource,))
        ready = store.publish_materialized_delivery(delivery_id, bundle_path=bundle.root)
    except Exception as exc:
        store.fail_materialization(delivery_id, error_code="materialization_failed", error_message=str(exc))
        raise
    preparation = AgentHandoffPreparation(published=published, intent=replace(intent, delivery=ready),
        profile=profile, bundle=bundle, control_store=store, projection_strategy_id=strategy.strategy_id)
    context = build_codex_file_context(preparation, workspace)
    execution_policy = execution_policy_for_dispatch()

    def admit():
        if execution_policy is None:
            return None
        admission = getattr(execution_policy, "admit_coding", None)
        if not callable(admission):
            execution_policy.require_metered_execution("native Codex coding")
        startup_bytes = sum((workspace / ref).stat().st_size for ref in context.initial_file_refs)
        return admission(model=route.model.id, prompt=context.prompt, startup_bytes=startup_bytes)

    def validate():
        checkpoint()
        _, task, _ = load_and_validate_delivery_bundle(transport_path=bundle.transport_path, workspace=workspace)
        if task != preparation.intent.task or sha256(canonical.read_bytes()).hexdigest() != canonical_hash:
            raise ValueError("Native authoring draft source changed")
        fresh = ensure_current_generation(canonical, guide_paths=())
        if fresh.manifest_sha256_bytes != published.manifest_sha256_bytes:
            raise ValueError("Native authoring publication changed")

    try:
        validate()
        session = CodexSession(workspace=workspace, settings=settings, model=route.model.id,
            route=route, preparation=preparation, claimed=None, prompt=context.prompt,
            before_turn=validate, admit_on_start=admit, cancelled=cancelled,
            on_delta=on_delta, timeout=timeout, approve=lambda _: False)
        session.stage()
        return session, bundle.transport_path
    except Exception:
        store.cancel_pending_delivery(delivery_id)
        raise
