"""One exact, bounded command approval in the current managed Code tool lease."""

from hashlib import sha256
import json
from time import monotonic, sleep
from PySide6.QtCore import QCoreApplication

from ..agent_ide import AgentIdeActionRequest, AgentIdeActionRequestStore, AgentIdeActionResolution
from .workspace_tools import WorkspaceToolResult, _resolve_path, DEFAULT_COMMAND_TIMEOUT_SECONDS

COMMAND_CONFIRMATION_KIND = "screph.code.command_confirmation"
COMMAND_CONFIRMATION_PROGRESS = "Command confirmation pending: "
CONFIRMATION_SECONDS = 300


def confirm_command(owner, arguments):
    request = owner.request
    if not (request.action_request_store_path and request.session_id and request.conversation_id):
        return WorkspaceToolResult("Command confirmation requires the owned action request store.",
            is_error=True, error_code="command_confirmation_unavailable")
    cwd = _resolve_path(owner.workspace.workspace_root, arguments.get("cwd"), default_to_root=True)
    payload = {"command": arguments["command"], "cwd": str(cwd),
        "timeout_seconds": float(arguments.get("timeout_seconds") or DEFAULT_COMMAND_TIMEOUT_SECONDS),
        "workspace": str(owner.workspace.workspace_root), "turn_id": request.turn_id,
        "permission_mode": request.permission_mode}
    digest = sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    payload["command_digest"] = digest
    proposal = AgentIdeActionRequest.create(session_id=request.session_id,
        conversation_id=request.conversation_id, target="user", kind="approval",
        title=QCoreApplication.translate('CodegenCommandConfirmation', "Подтвердить команду Screph Code"), action_kind=COMMAND_CONFIRMATION_KIND,
        prompt=QCoreApplication.translate('CodegenCommandConfirmation', "Команда: {command}\nРабочий каталог: {cwd}\nТайм-аут: {timeout}\nSHA-256: {digest}").format(
            command=payload["command"], cwd=payload["cwd"], timeout=payload["timeout_seconds"], digest=digest),
        payload=payload, requires_confirmation=True)
    store = AgentIdeActionRequestStore(request.action_request_store_path)
    store.submit(proposal)
    if owner.on_progress:
        owner.on_progress(COMMAND_CONFIRMATION_PROGRESS + proposal.request_id)
    deadline = monotonic() + CONFIRMATION_SECONDS
    failure = "command_confirmation_timeout"
    while monotonic() < deadline:
        if owner.cancelled():
            failure = "command_cancelled"
            break
        current = store.get(proposal.request_id)
        if current.request != proposal:
            return WorkspaceToolResult("Command approval identity changed.", is_error=True,
                error_code="command_confirmation_mismatch")
        if current.status != "pending":
            if (current.status == "resolved" and current.resolution is not None
                    and current.resolution.responder == "user"):
                owner._require_open()
                # Approval is consumed only by this one tool invocation, before launch.
                if proposal.request_id in owner._consumed_command_approvals:
                    return WorkspaceToolResult("Command approval was already consumed.", is_error=True,
                        error_code="command_confirmation_consumed")
                owner._consumed_command_approvals.add(proposal.request_id)
                from .handoff_command_authority import validate_handoff_command_grant
                validate_handoff_command_grant(request)
                return owner.workspace.execute({"tool": "command", "command": payload["command"],
                    "cwd": payload["cwd"], "timeout_seconds": payload["timeout_seconds"]})
            return WorkspaceToolResult("Command was not approved by the user.", is_error=True,
                error_code="command_confirmation_declined")
        sleep(0.05)
    current = store.get(proposal.request_id)
    if current.request == proposal and current.status == "pending":
        store.resolve(AgentIdeActionResolution.create(request_id=proposal.request_id, status="cancelled",
            responder="screph", message=failure))
    return WorkspaceToolResult("Command did not execute: " + failure, is_error=True, error_code=failure)
