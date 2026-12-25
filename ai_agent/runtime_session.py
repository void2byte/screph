"""Value identity of a Workbench attachment. This is evidence, never a live port."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class RuntimeAttachmentRef:
    session_id: str
    target_instance_id: str
    owner_id: str
    attachment_generation: int

    @classmethod
    def from_metadata(cls, metadata: Mapping) -> RuntimeAttachmentRef:
        if not isinstance(metadata, Mapping):
            raise ValueError("runtime.workbench.context_mismatch")
        identifiers = (
            metadata.get("runtime_workbench_session_id"),
            metadata.get("runtime_workbench_target_instance_id"),
            metadata.get("runtime_workbench_owner_id"),
        )
        generation = metadata.get("runtime_workbench_attachment_generation")
        if (metadata.get("runtime_workbench") is not True
                or not all(isinstance(value, str) and value for value in identifiers)
                or type(generation) is not int or generation < 0):
            raise ValueError("runtime.workbench.context_mismatch")
        return cls(*identifiers, generation)

    @classmethod
    def from_context(cls, payload: Mapping) -> RuntimeAttachmentRef | None:
        metadata = payload.get("metadata") or {}
        if payload.get("source") != "runtime_workbench" and not (
                isinstance(metadata, Mapping) and metadata.get("runtime_workbench") is True):
            return None
        return cls.from_metadata(metadata)


def history_scope(metadata: Mapping) -> dict:
    """Partition explicitly selectable chats, not tool access or task continuation."""
    ref = RuntimeAttachmentRef.from_metadata(metadata)
    project = metadata.get("runtime_workbench_project_id")
    if not project:
        # Two unrelated projectless runs may use identical target/session IDs.
        return {"owner_id": ref.owner_id}
    return {"project_id": project, "target_instance_id": ref.target_instance_id,
            "program_mode": metadata["runtime_workbench_program_mode"]}


def same_history_scope(current: Mapping, candidate: Mapping) -> bool:
    """Do not match independent Runtime windows on an empty project path."""
    if "runtime_workbench" not in (current.get("surface"), candidate.get("surface")):
        return True
    return (current.get("surface") == candidate.get("surface")
            and bool(current.get("runtime_history"))
            and current["runtime_history"] == candidate.get("runtime_history"))
