"""Local owner decision for one decommissioned exercise. Never exposed by a Runtime lane.

Run the owner module locally in the Windows window kit. An elevated administrator
installs one signed mandate. Only the interactive owner can use its read-only copy.
The retired receiver must belong to the fixed, disposable pointer exercise.
"""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from time import time, time_ns
from types import SimpleNamespace

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from runtime.host_capture.protocol import number, token
from runtime.host_execution.ledger import _review_transaction, journal_directory
from runtime.host_execution.liveness import StopReport
from runtime.host_execution.protocol import DESKTOP_RESOURCE, Refused, digest, hex_string, require
from runtime.host_execution.review_node import _snapshot, record_decision
from runtime.host_execution.review_policy import POLICY
from runtime.host_execution.window_identity import create_document

ROLE = "practice-retirement.json"
SCHEMA = "screph.practice.retirement.1"
TTL = 1800


def _check_acl(sd, account):
    """A signature made by the process requesting a decision cannot confer ownership."""
    import ntsecuritycon as nt
    import win32security as security

    sid = security.ConvertSidToStringSid
    acl = sd.GetSecurityDescriptorDacl()
    require(sid(sd.GetSecurityDescriptorOwner()) == "S-1-5-32-544"
            and sd.GetSecurityDescriptorControl()[0] & security.SE_DACL_PROTECTED
            and acl is not None and acl.GetAceCount() == 3, "retire.untrusted_role")
    expected = {"S-1-5-18": nt.FILE_ALL_ACCESS, "S-1-5-32-544": nt.FILE_ALL_ACCESS, account: nt.FILE_GENERIC_READ}
    for index in range(acl.GetAceCount()):
        (kind, flags), mask, trustee = acl.GetAce(index)
        require(kind == security.ACCESS_ALLOWED_ACE_TYPE and not flags and expected.pop(sid(trustee), None) == mask,
                "retire.untrusted_role")
    require(not expected, "retire.untrusted_role")


def _role_bytes(path):
    """Check the owner, ACL and contents on the same handle. Deny concurrent writes and deletion."""
    import win32api
    import win32con
    import win32file
    import win32security as security

    token_handle = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        require(not security.GetTokenInformation(token_handle, security.TokenElevation), "retire.use_normal_console")
        user = security.GetTokenInformation(token_handle, security.TokenUser)[0]
    finally:
        token_handle.Close()
    handle = win32file.CreateFile(str(path), win32file.GENERIC_READ, win32file.FILE_SHARE_READ, None,
                                  win32file.OPEN_EXISTING, win32file.FILE_FLAG_OPEN_REPARSE_POINT, None)
    try:
        info = win32file.GetFileInformationByHandle(handle)
        require(not info[0] & win32con.FILE_ATTRIBUTE_REPARSE_POINT and info[7] == 1, "retire.untrusted_role")
        sd = security.GetSecurityInfo(handle, security.SE_FILE_OBJECT,
                                      security.OWNER_SECURITY_INFORMATION | security.DACL_SECURITY_INFORMATION)
        _check_acl(sd, security.ConvertSidToStringSid(user))
        raw = win32file.ReadFile(handle, 4097)[1]
        require(0 < len(raw) <= 4096, "retire.invalid_assignment")
        return raw
    finally:
        handle.Close()


def _load(directory, authority):
    path = directory / ROLE
    require(not (directory / POLICY).exists() and path.is_file() and path.resolve() == path
            and path.stat().st_size <= 4096, "retire.assignment_required")
    raw = _role_bytes(path)
    require(sha256(raw).hexdigest() == authority, "retire.assignment_changed")
    role = json.loads(raw)
    require(set(role) == {"scope", "signature"} and hex_string(role["signature"], 128),
            "retire.invalid_assignment")
    scope = role["scope"]
    require(scope["schema"] == SCHEMA and hex_string(scope["public_key"])
            and scope["resource"] == DESKTOP_RESOURCE and token(scope["node"]) and token(scope["operator"])
            and all(hex_string(scope[k], 32) for k in ("run_id", "session_id", "step_id", "command_id", "lab"))
            and all(hex_string(scope[k]) for k in ("grant", "fingerprint", "binding", "receipt", "stop"))
            and number(scope["issued_at"]) and number(scope["expires_at"])
            and scope["issued_at"] <= time() < scope["expires_at"] <= scope["issued_at"] + TTL,
            "retire.invalid_assignment")
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(scope["public_key"])).verify(
            bytes.fromhex(role["signature"]), digest(scope).encode("ascii"))
    except InvalidSignature:
        raise Refused("retire.invalid_signature") from None
    return role


def _neutral(lab):
    """No capture, actuator, held-key release, focus change or impersonation."""
    import win32api
    import win32con
    import win32gui
    import win32service
    from runtime.host_capture._interactive import require_console
    from screph_input.input_devices import desktop

    require_console(os.getpid())
    # GetAsyncKeyState also returns zero on an inaccessible (e.g. locked) desktop.
    active = win32service.OpenInputDesktop(0, False, win32con.DESKTOP_READOBJECTS)
    try:
        current = win32service.GetThreadDesktop(win32api.GetCurrentThreadId())
        require(win32service.GetUserObjectInformation(active, win32con.UOI_NAME)
                == win32service.GetUserObjectInformation(current, win32con.UOI_NAME), "retire.inactive_desktop")
    finally:
        active.CloseDesktop()
    # The receiver creates a top-level window of this class even during preparation.
    require(not win32gui.FindWindow("ScrephLabReceiver", None), "retire.receiver_present")
    root = Path(os.environ["LOCALAPPDATA"]) / "Temp" / ("Screph-Stop-" + lab)
    try:
        root.lstat()
    except FileNotFoundError:
        pass
    else:
        raise Refused("retire.stand_present")
    foreground = desktop.foreground_identity()
    activity = desktop.input_activity()
    require(foreground and not activity[1] and not desktop.focus_controls_held()
            and desktop.idle_seconds() >= 5, "retire.desktop_busy")
    return foreground, activity


def _eligible(row, scope):
    origin = row["origin"]
    require(not row["blockers"] and row["owner_closed_at_ns"] and origin and not row["decision"]
            and row["fingerprint"] == scope["fingerprint"] and "confirmation" not in row
            and all(origin[k] == scope[k] for k in ("node", "resource", "run_id", "session_id", "step_id", "binding"))
            and origin["instance_id"] == scope["binding"] and origin["slot"] == "practice"
            and origin["operation"] == "practice.activate" and not origin["condition_required"]
            and origin["release"] == "practice.transfer.2.activate-and-drag", "retire.ineligible")
    receipt = row["receipt"]
    evidence = receipt["evidence"]
    require(receipt["id"] == scope["command_id"] and receipt["status"] == "completed"
            and evidence["phase"] == "returned" and evidence["release"] == "confirmed"
            and evidence["code"] == "execution.returned" and number(evidence["boundary_ns"], 1)
            and digest(receipt) == scope["receipt"] and digest(row["stop_report"]) == scope["stop"],
            "retire.evidence_changed")
    stop = StopReport.read(row["stop_report"], scope["grant"])
    require(stop.command_id == receipt["id"] and stop.reason == "execution.finished"
            and stop.cancellation == "returned" and stop.release == "confirmed"
            and stop.release_observed_ns <= evidence["boundary_ns"] <= stop.signal_ns, "retire.stop_unconfirmed")


def retire(authority, *, node):
    directory = journal_directory()
    role = _load(directory, authority)
    scope = role["scope"]
    require(scope["node"] == node, "retire.wrong_node")
    owner = SimpleNamespace(node=scope["node"], resource=DESKTOP_RESOURCE)
    ref = {k: scope[k] for k in ("grant", "command_id")}
    with _review_transaction(directory, owner.resource) as db:
        row = _snapshot(db, owner, ref)
        if row["settled"]:
            saved = row["decision"]
            require(saved and saved.get("authority") == authority and saved.get("mandate") == role
                    and saved.get("disposition") == "retired", "retire.conflict")
        else:
            _eligible(row, scope)
            require(_snapshot(db, owner, {}) == row, "retire.ambiguous")
            neutral = _neutral(scope["lab"])
            evidence = dict(kind="retirement", instance_id=scope["binding"], receiver_absent=True, neutral=True)
            request = dict(**ref, fingerprint=row["fingerprint"], revision=row["revision"], outcome="unknown",
                           reason="practice.receiver_retired", evidence=evidence)
            saved = dict(operator=scope["operator"], authority=authority, decided_at_ns=time_ns(),
                         disposition="retired", mandate=role, request=request)
            record_decision(db, row, saved)
            require(_neutral(scope["lab"]) == neutral, "retire.desktop_changed")
        require(_load(directory, authority) == role, "retire.assignment_changed")
        result = _snapshot(db, owner, ref)
        require(result["settled"] and result["decision"] == saved and result["receipt"] == row["receipt"]
                and saved["request"]["outcome"] == "unknown", "retire.conflict")
        return dict(command_id=ref["command_id"], disposition="retired", outcome="unknown",
                    receipt_unchanged=True, decision=digest(saved), neutral=True, receiver_absent=True,
                    committed_now=not row["settled"], pending=_snapshot(db, owner, {}) is not None)


def main():
    from runtime.host_execution.window_service import check_owner

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--access", required=True, type=Path)
    parser.add_argument("--authority", required=True)
    parser.add_argument("--result", required=True, type=Path)
    args = parser.parse_args()
    require(args.result.is_absolute() and not args.result.exists(), "retire.result_exists")
    try:
        owner = check_owner(args.access)
        summary = retire(args.authority, node=owner.binding.node)
    except Exception as error:
        create_document(args.result, dict(status="refused", reason=getattr(error, "code", "retire.unavailable")))
        return 1
    create_document(args.result, dict(status="recorded", **summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
