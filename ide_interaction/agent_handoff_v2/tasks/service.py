"""Create one task and one delivery/outbox row for one accepted intent."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

from ..adapters.profiles import AdapterProfile
from ..capabilities import AgentCapability
from ..contracts import AgentTask, SelectionContext
from ..control_store import ControlStore, DeliveryRecord
from ..errors import (
    CapabilityMissingError,
    DuplicateSubmissionRiskError,
    InvalidContractError,
)
from ..ids import new_opaque_id
from ..readable_documents import READABLE_DOCUMENT_FORMAT
from ..snapshot import PublishedGeneration, validate_published_generation


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class TaskIntent:
    task: AgentTask
    delivery: DeliveryRecord
    unmet_execution_capabilities: tuple[AgentCapability, ...] = ()


class AgentTaskService:
    def __init__(self, control_store: ControlStore | None = None):
        self.control_store = control_store or ControlStore()

    def create(
        self,
        *,
        published: PublishedGeneration,
        profile: AdapterProfile,
        objective: str,
        target_id: str,
        primary_file: str,
        language: str,
        verification: Iterable[dict[str, Any]] = (),
        required_to_prepare: Iterable[AgentCapability] = (
            AgentCapability.RESOURCE_DELIVERY,
        ),
        required_to_execute: Iterable[AgentCapability] = (
            AgentCapability.WORKSPACE_READ,
            AgentCapability.WORKSPACE_WRITE,
        ),
        desired: Iterable[AgentCapability] = (
            AgentCapability.TURN_EVENTS,
            AgentCapability.DIFF_OBSERVE,
            AgentCapability.RESULT_RETURN,
        ),
        live_editor_context: dict[str, Any] | None = None,
        task_context: dict[str, Any] | None = None,
        projection_strategy_id: str = "indexed_bundle",
        destination_workspace: Path | None = None,
        write_allow_patterns: Iterable[str] = (),
        protected_input_paths: Iterable[str] = (),
        protected_input_patterns: Iterable[str] = (),
        exact_write_allow: bool = False,
        delivery_resource_ids: Iterable[str] = (),
        delivery_resources: tuple = (),
    ) -> TaskIntent:
        validate_published_generation(published)
        from ..project_files import delivery_file_plan
        delivery_id = new_opaque_id()
        bundle_root = Path(destination_workspace or published.root) / "screph_agent_handoff" / "v2" / "deliveries" / delivery_id
        project_files_contract, planned_refs, selected_project_files = delivery_file_plan(published, delivery_resources, bundle_root)
        from ..project_files import resolve_original_reference
        read_files = tuple(sorted({str(resolve_original_reference(project_files_contract, key)) for key in project_files_contract["refs"]} - set(selected_project_files)))
        required_prepare = tuple(required_to_prepare)
        required_execute = tuple(required_to_execute)
        desired_values = tuple(desired)
        verification_contract = tuple(dict(item) for item in verification)
        requested_write_allow = tuple(
            str(item).replace("\\", "/").strip()
            for item in write_allow_patterns
            if str(item).strip()
        )
        protected_inputs = tuple(sorted(set(protected_input_paths)))
        protected_patterns = tuple(sorted(set(protected_input_patterns)))
        # The host names its own files here, and a project may have «[1]» in its name.
        from ..coding_scope import _portable_file
        for pattern in protected_patterns:
            if not isinstance(pattern, str) or not pattern.endswith("/**"):
                raise InvalidContractError("protected input patterns must name exact subtrees")
            _portable_file(pattern[:-3], field_name="protected_input_patterns",
                           forbidden='*?<>"|')
        if any(not value or "\\" in value or value.startswith("/")
               or ":" in value or ".." in Path(value).parts
               or any(char in value for char in "*?") for value in protected_inputs):
            raise InvalidContractError("protected input paths must be exact workspace-relative files")
        normalized_delivery_resource_ids = tuple(
            sorted(str(value).strip() for value in delivery_resource_ids)
        )
        if (
            any(not value for value in normalized_delivery_resource_ids)
            or len(normalized_delivery_resource_ids)
            != len(set(normalized_delivery_resource_ids))
        ):
            raise InvalidContractError(
                "delivery resource identities must be non-empty and unique"
            )
        normalized_task_context: dict[str, Any] | None = None
        if task_context is not None:
            selection_context = SelectionContext.from_dict(task_context)
            if (
                selection_context.project_id != published.manifest.project_id
                or selection_context.base_generation["generation_id"]
                != published.manifest.generation_id
                or selection_context.base_generation[
                    "manifest_sha256_bytes"
                ]
                != published.manifest_sha256_bytes
            ):
                raise InvalidContractError(
                    "task selection context does not match base generation"
                )
            normalized_task_context = selection_context.to_dict()
        transport_available = set(profile.transport_capabilities)
        environment_available = set(profile.agent_environment_capabilities)
        unmet_prepare = tuple(
            capability
            for capability in required_prepare
            if capability not in transport_available
        )
        if unmet_prepare:
            raise CapabilityMissingError(
                "adapter cannot prepare this task: "
                + ", ".join(item.value for item in unmet_prepare)
            )
        intent_payload = {
            "project_file_sources": project_files_contract,
            "delivery_resources": [(item.resource_id, item.sha256_bytes, str(item.source_path or "")) for item in delivery_resources],
            "project_id": published.manifest.project_id,
            "generation_id": published.manifest.generation_id,
            "manifest_sha256_bytes": published.manifest_sha256_bytes,
            "adapter_profile_id": profile.profile_id,
            "adapter_profile_version": profile.version,
            "projection_strategy_id": str(projection_strategy_id),
            "readable_document_format": READABLE_DOCUMENT_FORMAT,
            "objective": str(objective or "").strip(),
            "target_id": str(target_id or "generic").strip() or "generic",
            "primary_file": str(primary_file or "").strip(),
            "language": str(language or "text").strip() or "text",
            "verification": [dict(item) for item in verification_contract],
            "required_to_prepare": [
                item.value for item in required_prepare
            ],
            "required_to_execute": [
                item.value for item in required_execute
            ],
            "desired": [item.value for item in desired_values],
            "live_editor_context": live_editor_context,
            "task_context": normalized_task_context,
            "destination_workspace": (
                str(Path(destination_workspace).resolve())
                if destination_workspace is not None
                else ""
            ),
            "write_allow_patterns": list(requested_write_allow),
            "protected_input_paths": list(protected_inputs),
            "protected_input_patterns": list(protected_patterns),
            "exact_write_allow": exact_write_allow,
            "delivery_resource_ids": list(normalized_delivery_resource_ids),
        }
        intent_key = hashlib.sha256(
            json.dumps(
                intent_payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
        reusable = self.control_store.reusable_intent(intent_key)
        if reusable is not None:
            existing_task, existing_delivery, unmet_values = reusable
            return TaskIntent(
                task=existing_task,
                delivery=existing_delivery,
                unmet_execution_capabilities=tuple(
                    AgentCapability(item) for item in unmet_values
                ),
            )
        guide_ids = [
            resource.resource_id
            for resource in published.manifest.resources
            if resource.semantic_role == "authoring_guide"
        ]
        normalized_primary = str(primary_file or "").strip()
        if (
            not normalized_primary
            or "\\" in normalized_primary
            or normalized_primary.startswith("/")
            or ":" in normalized_primary.split("/", 1)[0]
            or ".." in Path(normalized_primary).parts
        ):
            raise InvalidContractError("task primary_file must be workspace-relative")
        normalized_write_allow = requested_write_allow if exact_write_allow else tuple(
            dict.fromkeys(
                (
                    normalized_primary,
                    *(
                        requested_write_allow
                        or ("src/**", "tests/**")
                    ),
                )
            )
        )
        if exact_write_allow:
            if destination_workspace is None:
                raise InvalidContractError("exact write policy requires a destination workspace")
            from ..write_policy import WritePolicyEvaluator
            WritePolicyEvaluator.from_payload(
                workspace_root=destination_workspace,
                write_policy={"roots": ("workspace://",), "allow": normalized_write_allow,
                              "deny": (*protected_inputs, *protected_patterns)},
            ).assert_write_allowed(raw_path=normalized_primary,
                                   resolved_path=destination_workspace / normalized_primary)
        if any(
            pattern.startswith("/")
            or ":" in pattern.split("/", 1)[0]
            or ".." in Path(pattern).parts
            or pattern in {"*", "**", "**/*"}
            for pattern in normalized_write_allow
        ):
            raise InvalidContractError(
                "task write allow patterns must be scoped and portable"
            )
        task = AgentTask(
            task_id=new_opaque_id(),
            project_id=published.manifest.project_id,
            generation_id=published.manifest.generation_id,
            manifest_sha256_bytes=published.manifest_sha256_bytes,
            objective=str(objective or "").strip(),
            target={
                "target_id": str(target_id or "generic").strip() or "generic",
                "primary_file": normalized_primary,
                "language": str(language or "text").strip() or "text",
                "guide_resource_ids": guide_ids,
            },
            write_policy={
                "project_files": selected_project_files,
                **({"read_files": read_files} if read_files else {}),
                "roots": ("workspace://",),
                "allow": (
                    *normalized_write_allow,
                ),
                "deny": (
                    *protected_inputs,
                    *protected_patterns,
                    ".git/**",
                ),
                "enforcement_required": (
                    "adapter_or_sandbox"
                    if profile.write_enforcement
                    in {"enforced_by_host", "enforced_by_sandbox"}
                    else "manual_observation"
                ),
            },
            verification=verification_contract,
            capabilities={
                "required_to_prepare": tuple(
                    item.value for item in required_prepare
                ),
                "required_to_execute": tuple(
                    item.value for item in required_execute
                ),
                "desired": tuple(item.value for item in desired_values),
            },
            task_context=normalized_task_context,
            live_editor_context=(
                dict(live_editor_context)
                if live_editor_context is not None
                else None
            ),
            created_at=_utc_now(),
        )
        AgentTask.from_dict(task.to_dict())
        delivery_kwargs = {
            "task": task,
            "delivery_id": delivery_id,
            "adapter_profile_id": profile.profile_id,
            "adapter_profile_version": profile.version,
            "discovered_capabilities": tuple(
                item.value
                for item in (
                    *profile.transport_capabilities,
                    *profile.agent_environment_capabilities,
                )
            ),
            "unmet_capabilities": tuple(
                item.value
                for item in required_execute
                if item not in environment_available
            ),
            "materialization_plan": {
                "format": "selected_project_files_bundle",
                "generation_root": str(published.root.resolve()),
                "generation_id": published.manifest.generation_id,
                "projection_strategy_id": str(projection_strategy_id),
                "transport_capabilities": [
                    item.value for item in profile.transport_capabilities
                ],
                "agent_environment_capabilities": [
                    item.value
                    for item in profile.agent_environment_capabilities
                ],
                "host_enforced_guarantees": list(
                    profile.host_enforced_guarantees
                ),
                "observable_events": list(profile.observable_events),
                "visual_evidence_policy": "inspect_when_needed",
                "startup_resource_ids": [
                    item.resource_id
                    for item in published.manifest.resources
                    if item.availability == "startup"
                ],
                "on_demand_resource_ids": [
                    item.resource_id
                    for item in published.manifest.resources
                    if item.availability == "on_demand"
                ],
                "delivery_resource_ids": list(
                    normalized_delivery_resource_ids
                ),
            },
            "intent_key": intent_key,
        }
        try:
            delivery = self.control_store.create_task_and_delivery(
                **delivery_kwargs,
            )
        except DuplicateSubmissionRiskError:
            reusable = self.control_store.reusable_intent(intent_key)
            if reusable is None:
                raise
            existing_task, existing_delivery, unmet_values = reusable
            return TaskIntent(
                task=existing_task,
                delivery=existing_delivery,
                unmet_execution_capabilities=tuple(
                    AgentCapability(item) for item in unmet_values
                ),
            )
        return TaskIntent(
            task=task,
            delivery=delivery,
            unmet_execution_capabilities=tuple(
                item
                for item in required_execute
                if item not in environment_available
            ),
        )
