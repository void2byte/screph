"""Finite disposable recovery fixtures; no UI, model or transport simulation."""
from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

from ide_interaction.codegen.agent_core.workspace_tools import WorkspaceToolService
from ide_interaction.codegen.agent_core.workspace_recovery import WorkspaceChangeJournal

CASES = ("rollback-conflict", "completed-conflict", "crlf-control")
BASE_TEXT = "agent = 0\nuser = 0\n"
CRLF_TEXT = "agent = 0\r\nuser = 0\r\n"


def fingerprint(path: Path) -> dict:
    raw = path.read_bytes()
    return {"path": str(path), "size_bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest()}


def tool_call(service, journal=None, **arguments):
    result = service.execute({"tool": "file", **arguments})
    if journal is not None:
        journal.record_observation(tool_name="screph_file",
            observation=SimpleNamespace(is_error=result.is_error, **result.data))
    if result.is_error or not result.data.get("mutation_applied"):
        raise AssertionError(f"Recovery fixture operation failed: {result.error_code}: {result.text}")
    return result


def prepare_case(workspace: Path, case: str) -> tuple[dict, dict]:
    if case not in CASES:
        raise ValueError("Unknown recovery fixture")
    path = workspace / (case + ".py")
    initial = CRLF_TEXT if case == "crlf-control" else BASE_TEXT
    tool_call(WorkspaceToolService(workspace_root=workspace), command="create",
              path=path.name, file_text=initial)
    stages = {"initial": fingerprint(path)}
    service = WorkspaceToolService(workspace_root=workspace)
    journal = WorkspaceChangeJournal(workspace, request_id="recovery-" + case)
    tool_call(service, journal, command="str_replace", path=path.name,
              old_str="agent = 0", new_str="agent = 1")
    stages["first_tool_write"] = fingerprint(path)
    if case != "crlf-control":
        # The only deliberate external write, strictly inside this new workspace.
        path.write_bytes(b"agent = 1\nuser = 1\n")
        stages["external_write"] = fingerprint(path)
    tool_call(service, journal, command="str_replace", path=path.name,
              old_str="agent = 1", new_str="agent = 2")
    stages["last_tool_write"] = fingerprint(path)
    recovery = None
    if case == "rollback-conflict":
        result = journal.rollback()
        recovery = result.as_payload()
        changes = journal.rollback_payload(result)
        if result.success or result.restored_paths or result.conflicts != (str(path.resolve()),):
            raise AssertionError("Discontinuous rollback did not report the expected conflict")
        stages["after_rollback"] = fingerprint(path)
    else:
        changes = journal.applied_payload()
    expected = initial.replace("agent = 0", "agent = 2").encode("utf-8") if case == "crlf-control" else b"agent = 2\nuser = 1\n"
    if path.read_bytes() != expected:
        raise AssertionError("Fixture changed unexpected bytes")
    payload = {"request_id": journal.request_id, "workspace_changes": changes}
    data = {"case": case, "path": str(path), "stages": stages,
            "request_id": journal.request_id, "recovery": recovery,
            "expected_after_sha256": hashlib.sha256(expected).hexdigest(),
            "expected_restored_sha256": hashlib.sha256(initial.encode("utf-8")).hexdigest()}
    return payload, data
