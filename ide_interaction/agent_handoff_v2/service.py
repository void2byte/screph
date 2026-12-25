"""High-level preparation boundary shared by every production adapter."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Iterable

from ide_interaction.codegen.target_files import resolve_codegen_target_profile

from .adapters import (
    AdapterProfile,
    DeliveryBundle,
    DeliveryResource,
    get_adapter_profile,
    load_and_validate_delivery_bundle,
    materialize_delivery_bundle,
)
from .capabilities import AgentCapability
from .control_store import ControlStore
from .snapshot import (
    PublishedGeneration,
    ensure_current_generation,
)
from .strategies import get_projection_strategy
from .tasks import AgentTaskService, TaskIntent
from .verification import VerificationCommandResolver
from .cv_resources import CV_INDEX_ROLE
from .domain_outputs import required_output_paths
from .coding_scope import CodingScope

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AgentHandoffPreparation:
    published: PublishedGeneration
    intent: TaskIntent
    profile: AdapterProfile
    bundle: DeliveryBundle
    control_store: ControlStore
    projection_strategy_id: str

    @property
    def composer_message(self) -> str:
        from .delivery_instructions import compose_message
        return compose_message(self)


def reconcile_incomplete_materializations(
    store: ControlStore,
    *,
    stale_after_seconds: int = 300,
) -> tuple[str, ...]:
    """Promote complete crash leftovers or fail stale incomplete reservations."""

    reconciled: list[str] = []
    stale_before = datetime.now(UTC) - timedelta(
        seconds=max(0, int(stale_after_seconds))
    )
    for row in store.incomplete_materializations():
        delivery_id = str(row["delivery_id"])
        try:
            updated_at = datetime.fromisoformat(
                str(row["updated_at"]).replace("Z", "+00:00")
            )
        except Exception:
            updated_at = datetime.min.replace(tzinfo=UTC)
        if updated_at > stale_before:
            continue
        try:
            plan = json.loads(str(row["materialization_plan_json"]))
            workspace_text = (
                str(plan.get("workspace") or "").strip()
                if isinstance(plan, dict)
                else ""
            )
            if not workspace_text:
                raise ValueError("materialization plan has no workspace")
            workspace = Path(workspace_text).resolve()
            bundle_root = (
                workspace / "screph_agent_handoff" / "v2" / "deliveries" / delivery_id
            )
            transport_path = bundle_root / "transport.json"
            transport, task, _attachments = load_and_validate_delivery_bundle(
                transport_path=transport_path,
                workspace=workspace,
            )
            if (
                task.task_id != str(row["task_id"])
                or transport.get("delivery_id") != delivery_id
                or transport.get("adapter_profile", {}).get("id")
                != str(row["adapter_profile_id"])
            ):
                raise ValueError("materialized bundle identity mismatch")
            if str(row["state"]) == "reserved":
                store.begin_materialization(
                    delivery_id,
                    workspace=workspace,
                )
            store.publish_materialized_delivery(
                delivery_id,
                bundle_path=bundle_root,
            )
            reconciled.append(delivery_id)
        except Exception as exc:
            store.fail_materialization(
                delivery_id,
                error_code="materialization_recovery_failed",
                error_message=str(exc),
            )
    return tuple(reconciled)


def prepare_agent_handoff(
    *,
    workspace: Path,
    canonical_project_path: Path,
    guide_paths: Iterable[Path] | None = None,
    adapter_profile_id: str,
    objective: str,
    settings_manager=None,
    control_store: ControlStore | None = None,
    projection_strategy_id: str | None = None,
    required_to_prepare: Iterable[AgentCapability] = (
        AgentCapability.RESOURCE_DELIVERY,
    ),
    task_context: dict | None = None,
    delivery_resources: Iterable[DeliveryResource] = (),
    coding_scope: CodingScope | None = None,
    project_file_policy: dict | None = None,
) -> AgentHandoffPreparation:
    if coding_scope is not None:
        if not isinstance(coding_scope, CodingScope):
            raise ValueError("coding_scope must be issued by the host")
        coding_scope.revalidate()
        from screen_selector.selector.persistence.project_location import safe_project_path
        workspace = safe_project_path(workspace)
        if workspace != coding_scope.workspace:
            raise ValueError("Handoff workspace does not match the host coding scope")
    else:
        workspace = Path(workspace).resolve()
    canonical = Path(canonical_project_path).resolve()
    guides = (
        tuple(Path(path).resolve() for path in guide_paths)
        if guide_paths is not None
        else ()
    )
    scoped_delivery_resources = tuple(delivery_resources)
    if project_file_policy is None:
        from ide_interaction.settings_access import IdeInteractionSettingsPayload
        project_file_policy = IdeInteractionSettingsPayload.load(
            settings_manager, context="prepare_agent_handoff.project_file_policy").project_file_policy
    published = ensure_current_generation(
        canonical,
        guide_paths=None if guide_paths is None else guides,
        project_file_policy=project_file_policy,
    )
    from .runtime_environment import build_runtime_environment_resource, RUNTIME_ENVIRONMENT_ROLE
    if any(item.semantic_role == RUNTIME_ENVIRONMENT_ROLE for item in scoped_delivery_resources):
        raise ValueError("Runtime environment is issued only by the Handoff owner")
    runtime_environment = build_runtime_environment_resource(
        canonical=canonical, published=published, workspace=workspace, settings_manager=settings_manager)
    scoped_delivery_resources = (*scoped_delivery_resources, runtime_environment)
    dependency_payload = json.loads(runtime_environment.data)
    dependency_resources = []
    for row in dependency_payload["source_dependency_contracts"]:
        source = Path(row["path"])
        resource = DeliveryResource.from_file(source_path=source,
            semantic_role="runtime_dependency_source", media_type="text/plain",
            entity_kind="runtime_dependency", entity_id=str(source), original_name=source.name,
            project_ref=source.relative_to(canonical.parent).as_posix() if source.is_relative_to(canonical.parent) else "")
        dependency_resources.append(resource)
    scoped_delivery_resources = (*scoped_delivery_resources, *dependency_resources)
    protected_input_paths = ()
    from .model_delivery import build_active_model_delivery_resources

    model_delivery_resources = build_active_model_delivery_resources(
        workspace=workspace,
        canonical_project_path=canonical,
    )
    if model_delivery_resources:
        if any(
            resource.semantic_role == "ml_model_deployment_index"
            for resource in scoped_delivery_resources
        ):
            raise ValueError(
                "delivery already contains a promoted-model deployment index"
            )
        scoped_delivery_resources = (
            *scoped_delivery_resources,
            *model_delivery_resources,
        )
    from screen_selector.selector.persistence.project_python_environment_adapter import (
        PROJECT_PYTHON_ENVIRONMENT_SEMANTIC_ROLE,
        load_project_python_environment,
    )

    python_environment = load_project_python_environment(canonical.parent)
    if python_environment is not None:
        if any(
            resource.semantic_role == PROJECT_PYTHON_ENVIRONMENT_SEMANTIC_ROLE
            for resource in scoped_delivery_resources
        ):
            raise ValueError(
                "delivery already contains a project Python environment contract"
            )
        scoped_delivery_resources = (
            *scoped_delivery_resources,
            DeliveryResource.from_file(source_path=python_environment.contract_path,
                semantic_role=PROJECT_PYTHON_ENVIRONMENT_SEMANTIC_ROLE, media_type="application/json",
                entity_kind="project", entity_id=published.manifest.project_id,
                original_name="python-environment.json", availability="startup", necessity="required",
                project_ref=python_environment.contract_path.relative_to(canonical.parent).as_posix()
                    if python_environment.contract_path.is_relative_to(canonical.parent) else ""),
        )
    if projection_strategy_id in (None, "simplified_documents"):
        from screen_selector.selector.persistence.agent_document_adapter import (
            AGENT_DOCUMENT_SEMANTIC_ROLE,
            ensure_agent_document_projection,
        )

        agent_documents = ensure_agent_document_projection(canonical)
        if agent_documents is not None and (
            (bool(agent_documents.profile["enabled"])
             and bool(agent_documents.profile["use_for_agent_handoff"]))
            or projection_strategy_id == "simplified_documents"
        ):
            if any(
                resource.semantic_role == AGENT_DOCUMENT_SEMANTIC_ROLE
                for resource in scoped_delivery_resources
            ):
                raise ValueError(
                    "delivery already contains an agent document projection"
                )
            project = agent_documents.context.get("project")
            project = project if isinstance(project, dict) else {}
            archive_resources = [
                DeliveryResource.from_bytes(
                    data=agent_documents.manifest_bytes,
                    semantic_role="agent_document_archive_manifest",
                    media_type="application/json",
                    entity_kind="project",
                    entity_id=str(
                        project.get("project_id") or published.manifest.project_id
                    ),
                    original_name="agent_document_archive_manifest.json",
                    availability="on_demand",
                    necessity="optional",
                )
            ]
            from screen_selector.selector.persistence.project_location import safe_project_path
            for source in agent_documents.archived_sources:
                if "canonical_project" in source.roles or source.required_for_cv_code:
                    continue
                if not source.original_refs:
                    raise ValueError("archived source has no original project reference")
                relative = source.original_refs[0]
                if Path(relative).is_absolute() or ".." in Path(relative).parts:
                    raise ValueError("archived source reference escapes project")
                original = safe_project_path(canonical.parent / relative)
                if not original.is_relative_to(canonical.parent):
                    raise ValueError("archived source reference escapes project")
                resource = DeliveryResource.from_file(source_path=original,
                    semantic_role="agent_document_source_archive", media_type=source.media_type,
                    entity_kind="agent_document_source", entity_id=source.source_id,
                    original_name=original.name, availability="on_demand", necessity="optional",
                    project_ref=relative)
                if resource.sha256_bytes != source.sha256_bytes:
                    raise ValueError("archived source differs from current original")
                archive_resources.append(resource)
            scoped_delivery_resources = (
                *scoped_delivery_resources,
                DeliveryResource.from_bytes(
                    data=agent_documents.context_bytes,
                    semantic_role=AGENT_DOCUMENT_SEMANTIC_ROLE,
                    media_type="application/json",
                    entity_kind="project",
                    entity_id=str(
                        project.get("project_id") or published.manifest.project_id
                    ),
                    original_name="agent_context.json",
                    availability="startup",
                    necessity="required",
                ),
                *archive_resources,
            )
            projection_strategy_id = "simplified_documents"
    from dataclasses import replace
    scoped_delivery_resources = tuple(
        replace(item, project_ref=item.source_path.relative_to(canonical.parent).as_posix())
        if item.source_path is not None and not item.project_ref and item.source_path.is_relative_to(canonical.parent)
        else item for item in scoped_delivery_resources)
    profile = get_adapter_profile(adapter_profile_id)
    if projection_strategy_id is None:
        from ide_interaction.settings_access import (
            IdeInteractionSettingsPayload,
        )

        projection_strategy_id = str(
            IdeInteractionSettingsPayload.load(
                settings_manager,
                context="prepare_agent_handoff.projection_strategy",
            ).default_projection_strategy
        )
    strategy = get_projection_strategy(projection_strategy_id)
    target = resolve_codegen_target_profile(
        settings_manager=settings_manager,
        project_json_path=canonical,
        output_dir=workspace,
        project_dir=canonical.parent,
        guide_paths=guides,
    )
    primary_file = target.primary_filename
    write_allow_patterns = (*target.write_allow_patterns,
                            *required_output_paths(scoped_delivery_resources))
    protected_input_patterns: tuple[str, ...] = ()
    if coding_scope is not None:
        coding_scope.revalidate()
        primary_file = coding_scope.primary_file
        if target.code_fence != "auto" and Path(primary_file).suffix != target.preferred_suffix:
            raise ValueError("coding scope primary_file disagrees with the selected target language")
        write_allow_patterns = coding_scope.write_allow_patterns
        for relative in required_output_paths(scoped_delivery_resources):
            coding_scope.assert_write_allowed(relative)
        from .project_file_policy import PROJECT_FILE_CATEGORIES
        copied_categories = set(published.manifest.project_files["policy"]["copy_categories"])
        copied_sources = ([canonical] if "project_document" in copied_categories else [])
        if "guides" in copied_categories:
            copied_sources.extend(guides)
        copied_sources.extend(canonical.parent / item.project_ref for item in published.manifest.resources
                              if item.project_ref and item.resource_id not in published.manifest.project_files["refs"])
        protected_input_paths = (*protected_input_paths, *(path.relative_to(workspace).as_posix()
                                for path in copied_sources if path.is_relative_to(workspace)))
        if copied_categories == set(PROJECT_FILE_CATEGORIES):
            artifact_ref = json.loads(published.canonical_path.read_text(encoding="utf-8")).get("artifact_root")
            if artifact_ref:
                artifact_root = safe_project_path(canonical.parent / artifact_ref)
                if not artifact_root.is_relative_to(canonical.parent):
                    raise ValueError("canonical artifact root escapes source project")
                if artifact_root.is_relative_to(workspace) and artifact_root != workspace:
                    protected_input_patterns = (artifact_root.relative_to(workspace).as_posix() + "/**",)
    store = control_store or ControlStore()
    reconcile_incomplete_materializations(store)
    task_service = AgentTaskService(store)
    verification = VerificationCommandResolver(
        settings_manager=settings_manager
    ).resolve(
        language=target.code_fence,
        primary_file=primary_file,
        workspace=workspace,
    )
    intent = task_service.create(
        published=published,
        profile=profile,
        objective=objective,
        target_id=target.mode,
        primary_file=primary_file,
        language=target.code_fence,
        verification=(verification.contract,),
        required_to_prepare=tuple(required_to_prepare),
        task_context=task_context,
        projection_strategy_id=strategy.strategy_id,
        destination_workspace=workspace,
        write_allow_patterns=write_allow_patterns,
        protected_input_paths=protected_input_paths,
        protected_input_patterns=protected_input_patterns,
        exact_write_allow=coding_scope is not None,
        delivery_resources=scoped_delivery_resources,
        delivery_resource_ids=(
            resource.resource_id for resource in scoped_delivery_resources
        ),
    )
    already_ready = intent.delivery.state in {
        "ready_for_dispatch",
        "leased",
        "materialized",
        "adapter_accepted",
        "prepared_for_user",
        "submitted",
        "running",
    }
    if not already_ready:
        store.begin_materialization(
            intent.delivery.delivery_id,
            workspace=workspace,
        )
    try:
        bundle = materialize_delivery_bundle(
            workspace=workspace,
            delivery_id=intent.delivery.delivery_id,
            task=intent.task,
            published=published,
            profile=profile,
            strategy=strategy,
            delivery_resources=scoped_delivery_resources,
        )
        ready_delivery = (
            intent.delivery
            if already_ready
            else store.publish_materialized_delivery(
                intent.delivery.delivery_id,
                bundle_path=bundle.root,
            )
        )
    except Exception as exc:
        if already_ready:
            store.invalidate_delivery_bundle(
                intent.delivery.delivery_id,
                error_code="bundle_integrity_failed",
                error_message=str(exc),
            )
        else:
            store.fail_materialization(
                intent.delivery.delivery_id,
                error_code="materialization_failed",
                error_message=str(exc),
            )
        raise
    intent = replace(intent, delivery=ready_delivery)
    preparation = AgentHandoffPreparation(
        published=published,
        intent=intent,
        profile=profile,
        bundle=bundle,
        control_store=store,
        projection_strategy_id=strategy.strategy_id,
    )
    if control_store is None:
        try:
            from ide_interaction.settings_access import (
                IdeInteractionSettingsPayload,
            )
            from .retention import (
                retention_policy_from_settings,
                schedule_background_retention,
            )

            retention_settings = IdeInteractionSettingsPayload.load(
                settings_manager,
                context="prepare_agent_handoff.background_retention",
            )
            if bool(retention_settings.retention_background_enabled):
                schedule_background_retention(
                    policy=retention_policy_from_settings(settings_manager),
                    control_store=store,
                )
        except Exception:
            # Retention is maintenance and cannot turn a committed handoff
            # preparation into a user-visible failure.
            logger.exception("Agent Handoff background retention was not scheduled")
    return preparation
