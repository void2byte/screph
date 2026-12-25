"""Host-only authority for commands in a verified Code delivery.

This is an integrity guard, not a filesystem sandbox or shell rollback promise.
The grant never belongs to the mailbox or model-visible context.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from threading import Lock

_LEASE_LOCK = Lock()
_LEASES = {}


class HandoffCommandIntegrityLease:
    """Local OpenHands authority which is never restored from SDK persistence."""
    def __init__(self, conversation, request):
        validate_handoff_command_grant(request)
        self.conversation, self.request = conversation, request
        self.failure = None
        self.closed = False
        with _LEASE_LOCK:
            if id(conversation) in _LEASES:
                raise ValueError("Handoff command lease is already owned")
            _LEASES[id(conversation)] = self

    def check(self):
        if self.closed:
            raise ValueError("Handoff command lease is closed")
        try:
            validate_handoff_command_grant(self.request)
        except Exception as exc:
            self.failure = exc
            raise

    def close(self):
        self.closed = True
        with _LEASE_LOCK:
            if _LEASES.get(id(self.conversation)) is self:
                del _LEASES[id(self.conversation)]


def command_integrity_guard(conversation):
    with _LEASE_LOCK:
        lease = _LEASES.get(id(conversation))
    if lease is None or lease.conversation is not conversation:
        raise ValueError("Verified Handoff command has no active host lease")
    return lease.check


@dataclass(frozen=True, slots=True)
class _HostHandoffCommandGrant:
    turn_id: str
    workspace: Path
    control_store: Path
    delivery_id: str
    task_id: str
    permission_mode: str
    source_canonical: Path
    canonical_sha256: str
    generation_id: str
    manifest_sha256: str
    source_dependency_contracts: tuple[tuple[Path, str, int], ...]


class HandoffIntegrityError(ValueError):
    code = "handoff_integrity_changed"


def fresh_handoff(request):
    from .workspace_context import CodegenWorkspaceContext
    handoff = request.project_handoff
    if not handoff:
        return None
    raw = handoff.to_dict() if callable(getattr(handoff, "to_dict", None)) else dict(handoff)
    try:
        return CodegenWorkspaceContext._validated_project_handoff(replace(request, project_handoff=raw))
    except Exception as exc:
        raise HandoffIntegrityError("Verified Code delivery no longer matches its owner contract") from exc


def grant_host_handoff_commands(request, *, captured_permission):
    """Called by the GUI builder, never by deserializing model/mailbox fields."""
    if not request.project_handoff or request.tool_policy != "full":
        return request
    if (not request.terminal_access_approved or request.permission_mode != captured_permission.mode):
        raise ValueError("Verified Handoff commands require current host approval")
    from ide_interaction.agent_handoff_v2.runtime_environment import RUNTIME_ENVIRONMENT_ROLE, RUNTIME_ENVIRONMENT_SCHEMA
    from ide_interaction.agent_handoff_v2.adapters.bundle_io import _read_bounded_regular
    from screen_selector.selector.persistence.project_location import safe_project_path
    import json
    handoff = fresh_handoff(request)
    transport = handoff["transport"]
    entries = [row for row in transport["resources"] if row["semantic_role"] == RUNTIME_ENVIRONMENT_ROLE]
    if len(entries) != 1:
        raise ValueError("Verified full Handoff requires its owner runtime environment")
    environment = json.loads(_read_bounded_regular(
        Path(handoff["transport_path"]).parent / entries[0]["path_ref"],
        limit=16_384, label="owner runtime environment"))
    task = handoff["task"]
    if (environment.get("schema") != RUNTIME_ENVIRONMENT_SCHEMA
            or environment["project_id"] != task["project_id"]
            or environment["generation_id"] != task["generation_id"]
            or environment["manifest_sha256_bytes"] != task["manifest_sha256_bytes"]):
        raise ValueError("Runtime environment differs from exact Handoff task")
    grant = _HostHandoffCommandGrant(
        turn_id=request.turn_id, workspace=safe_project_path(request.workspace_root or request.output_dir),
        control_store=safe_project_path(request.handoff_control_store_path),
        delivery_id=transport["delivery_id"], task_id=task["task_id"],
        permission_mode=captured_permission.mode,
        source_canonical=safe_project_path(environment["source_canonical"]["path"]),
        canonical_sha256=environment["source_canonical"]["sha256_bytes"],
        generation_id=task["generation_id"], manifest_sha256=task["manifest_sha256_bytes"],
        source_dependency_contracts=tuple((safe_project_path(row["path"]), row["sha256_bytes"], row["size_bytes"])
                                         for row in environment["source_dependency_contracts"]))
    granted = replace(request, handoff_command_grant=grant)
    validate_handoff_command_grant(granted)
    return granted


def validate_handoff_command_grant(request):
    if not request.project_handoff:
        return
    grant = request.handoff_command_grant
    if type(grant) is not _HostHandoffCommandGrant:
        raise ValueError("Verified Handoff commands require an owner-issued host grant")
    from screen_selector.selector.persistence.project_location import safe_project_path
    handoff = fresh_handoff(request)
    if (request.tool_policy != "full" or not request.terminal_access_approved
            or request.turn_id != grant.turn_id or request.permission_mode != grant.permission_mode
            or safe_project_path(request.workspace_root or request.output_dir) != grant.workspace
            or safe_project_path(request.handoff_control_store_path) != grant.control_store
            or handoff["transport"]["delivery_id"] != grant.delivery_id
            or handoff["task"]["task_id"] != grant.task_id):
        raise ValueError("Verified Handoff command grant belongs to a different owner request")
    from ide_interaction.agent_handoff_v2.snapshot.publisher import (
        CanonicalProjectRevision, load_current_generation, validate_published_generation,
    )
    try:
        safe_project_path(grant.source_canonical)
        revision = CanonicalProjectRevision.capture(grant.source_canonical)
        current = validate_published_generation(load_current_generation(grant.source_canonical))
        if (revision.sha256_bytes != grant.canonical_sha256
                or revision.project_id != handoff["task"]["project_id"]
                or current.manifest.canonical["sha256_bytes"] != grant.canonical_sha256
                or current.manifest.generation_id != grant.generation_id
                or current.manifest_sha256_bytes != grant.manifest_sha256):
            raise ValueError("Current project source differs from delivery")
        revision.assert_unchanged()
        from hashlib import sha256
        from ide_interaction.agent_handoff_v2.adapters.bundle_io import _read_bounded_regular
        for path, expected_hash, expected_size in grant.source_dependency_contracts:
            safe_project_path(path)
            data = _read_bounded_regular(path, limit=4 * 1024 * 1024, label="source dependency contract")
            if len(data) != expected_size or "sha256:" + sha256(data).hexdigest() != expected_hash:
                raise ValueError("Source dependency contract changed")
    except Exception as exc:
        raise HandoffIntegrityError("Current source publication no longer matches Code delivery") from exc
