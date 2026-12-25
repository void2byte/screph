"""An interactive owner witnesses an externally launched successor. This module never starts a process."""

from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import asdict
from hashlib import file_digest
import json
import os
from pathlib import Path
from time import time, time_ns

from runtime.host_capture._interactive import require_console
from runtime.host_capture.protocol import number
from screph_process.windows_lineage import live_lineage
from screph_process.windows_process_identity import process_context

from .ledger import Ledger, journal_directory
from .process_contract import STOP
from .process_evidence import closed_process, exit_intent, verify_exit_decision
from .protocol import DESKTOP_RESOURCE, Refused, digest, hex_string, require, window_instance
from .session_plan import ExternalSuccessor
from .successor_image import ImageUpdate, pin
from .window_identity import create_document, initial_window, inspect_surface, read_document
from .window_plan import LauncherBinding


def _now():
    # Windows process creation time uses 100 ns units since 1601.
    return time_ns() // 100 + 116444736000000000


def _process(pid):
    require(number(pid, 1, 2**32 - 1), "session.invalid_pid")
    owner, target = process_context(), process_context(pid, include_image=True)
    require(target and target["running"] and target["user_sid"] == owner["user_sid"]
            and target["session_id"] == owner["session_id"], "session.process_gone")
    return target


def _image(process):
    path = Path(process["image"])
    require(path.is_absolute() and path.suffix.lower() == ".exe" and len(path.drive) == 2, "process.invalid_file")
    with path.open("rb") as stream:
        st = os.fstat(stream.fileno())
        checksum = file_digest(stream, "sha256").hexdigest()
    require(os.path.samestat(st, path.stat()) and _process(process["pid"]) == process, "process.program_changed")
    return digest(dict(device=st.st_dev, file=st.st_ino, sha256=checksum))


def _private(journal, name):
    require(hex_string(name, 32) or hex_string(name), "session.invalid_successor")
    path = journal / "external-successors" / name
    require(path.resolve() == path, "window.invalid_storage")
    return path


def _active(path):
    require(not (path / "STOP").exists(), "execution.stopped")


def prepare(journal, previous_run, launcher_pid, *, valid_for_s):
    """Pin both live identities and file contents before the original process leaves."""
    require(number(valid_for_s, 1, 3600), "session.invalid_duration")
    with closing(Ledger(journal, DESKTOP_RESOURCE)):
        old = read_document(initial_window(journal, previous_run))
        surface = inspect_surface(old["hwnd"])
        require(surface.stamp == old["stamp"] and surface.pid != launcher_pid
                and old["instance"] == window_instance(old["node"], old["slot"], surface.pid, surface.created_at),
                "session.wrong_predecessor")
        subject = read_document(journal / "window-subjects" / (old["instance"] + ".json"))
        require(subject == dict(subject=surface.subject), "session.subject_changed")
        previous, launcher = _process(surface.pid), _process(launcher_pid)
        require(previous["created_at"] == surface.created_at, "session.wrong_predecessor")
        anchor = dict(previous_run=previous_run, old=old, previous=previous, launcher=launcher,
                      application_image=_image(previous), launcher_image=_image(launcher),
                      prepared_at=_now(), expires_at=int(time()) + valid_for_s)
        require(inspect_surface(surface.hwnd, surface.pid) == surface, "window.target_changed")
        reference = digest(anchor)
        path = _private(journal, reference)
        path.mkdir(parents=True, exist_ok=True)
        create_document(path / "anchor.json", anchor)
        return dict(anchor_ref=reference)


def _recorded_anchor(journal, reference):
    path = _private(journal, reference)
    _active(path)
    anchor = read_document(path / "anchor.json")
    require(digest(anchor) == reference
            and read_document(initial_window(journal, anchor["previous_run"])) == anchor["old"],
            "session.anchor_changed")
    return anchor


def _chain(journal, reference):
    anchor = _recorded_anchor(journal, reference)
    if "renewed_from" in anchor:
        source = _recorded_anchor(journal, anchor["renewed_from"])
        require(read_document(_private(journal, anchor["renewed_from"]) / "replacement.json") == dict(anchor_ref=reference)
                and "renewed_from" not in source and source["expires_at"] <= anchor["issued_at"]
                and anchor == dict(source, renewed_from=digest(source), renewed_exit=anchor["renewed_exit"],
                                   issued_at=anchor["issued_at"], expires_at=anchor["expires_at"])
                and 0 < anchor["expires_at"] - anchor["issued_at"] <= 3600, "session.anchor_changed")
    return anchor


def _anchor(journal, reference):
    anchor = _chain(journal, reference)
    require(time() < anchor["expires_at"], "session.anchor_changed")
    return anchor


def recheck_exit(journal, reference, grant, command_id, *, valid_for_s):
    """The owner can re-identify a live launcher for one interrupted exit. No renewal of a grant."""
    require(number(valid_for_s, 1, 3600) and hex_string(grant) and hex_string(command_id, 32),
            "session.invalid_duration")
    path = _private(journal, command_id)
    with Ledger.exit_witness(journal), Ledger.exit_review(journal, grant, command_id, settled=False) as record:
        _active(path)
        source = _recorded_anchor(journal, reference)
        require("renewed_from" not in source and source["expires_at"] <= time()
                and not (path / "armed.json").exists(), "session.anchor_changed")
        require(not (_private(journal, reference) / "replacement.json").exists(), "window.approval_used")
        _same_predecessor(source, record["origin"])
        ref = exit_intent(record, grant, command_id)
        _check_stop_time(source, record)
        _launcher(source)
        previous = source["previous"]
        current = process_context(previous["pid"])
        if current and current["running"] and current["created_at"] == previous["created_at"]:
            require(_process(previous["pid"]) == previous and _image(previous) == source["application_image"]
                    and inspect_surface(source["old"]["hwnd"]).stamp == source["old"]["stamp"],
                    "session.wrong_predecessor")
        issued = int(time())
        anchor = dict(source, renewed_from=reference, renewed_exit=ref, issued_at=issued,
                      expires_at=issued + valid_for_s)
        new_ref = digest(anchor)
        destination = _private(journal, new_ref)
        destination.mkdir(parents=True, exist_ok=True)
        _active(path)
        _active(_private(journal, reference))
        create_document(destination / "anchor.json", anchor)
        create_document(_private(journal, reference) / "replacement.json", dict(anchor_ref=new_ref))
        return dict(anchor_ref=new_ref)


def _check_stop_time(anchor, record):
    """An old prepare is evidence only for a stop that closed within its original term."""
    closed = record["closed_at_ns"]
    require(anchor["prepared_at"] < closed // 100 + 116444736000000000 and closed < anchor["expires_at"] * 10**9,
            "session.anchor_changed")


def _same_predecessor(anchor, origin):
    old = anchor["old"]
    require((origin["node"], origin["slot"], origin["instance_id"]) == (old["node"], old["slot"], old["instance"]),
            "session.wrong_predecessor")


def _gone(anchor):
    previous = anchor["previous"]
    check = process_context(previous["pid"])
    require(check is None or not check["running"] or check["created_at"] != previous["created_at"],
            "window.previous_active")


def _binding(anchor, origin, grant, command_id, *, review=None):
    old = anchor["old"]
    return LauncherBinding(old["node"], old["slot"], origin["client_id"], origin["run_id"], grant,
                           command_id, anchor["previous_run"], old["release"], old["instance"], exit_review=review)


def _exit(journal, anchor, grant, command_id):
    require("renewed_from" not in anchor, "session.exit_unverified")
    _, origin, after = closed_process(journal, grant, command_id, STOP)
    _same_predecessor(anchor, origin)
    require(after.previous_instance_id == anchor["old"]["instance"], "session.wrong_predecessor")
    _gone(anchor)
    return _binding(anchor, origin, grant, command_id)


def _late_exit(journal, anchor, grant, command_id, *, reviewed):
    """Observe the original birth under the owner locks. This operation never settles a command."""
    require(hex_string(grant) and hex_string(command_id, 32), "session.invalid_start")
    path = _private(journal, command_id)
    _active(path)
    require(not (path / "exit-action.json").exists(), "window.approval_used")
    with Ledger.exit_review(journal, grant, command_id, settled=reviewed) as record:
        origin = record["origin"]
        reference = exit_intent(record, grant, command_id)
        require(anchor.get("renewed_exit", reference) == reference, "session.exit_unverified")
        _same_predecessor(anchor, origin)
        _gone(anchor)
        source = anchor.get("renewed_from", digest(anchor))
        _check_stop_time(_recorded_anchor(journal, source), record)
        claim = dict(anchor=source, exit=reference, closed_at_ns=record["closed_at_ns"])
        file = path / "exit-witness.json"
        if not reviewed and not file.exists():
            path.mkdir(parents=True, exist_ok=True)
            now = time_ns()
            require(now >= record["closed_at_ns"] and now < anchor["expires_at"] * 10**9,
                    "session.anchor_changed")
            _active(path)
            create_document(file, dict(claim, observed_at_ns=now))
        evidence = read_document(file)
        observed = evidence.get("observed_at_ns")
        require(number(observed, record["closed_at_ns"], time_ns()) and evidence == dict(claim, observed_at_ns=observed),
                "session.exit_unverified")
        receiver = dict(command_id=command_id, node=origin["node"], resource=origin["resource"],
                        instance_id=origin["instance_id"], reference=digest(evidence), outcome="effect_confirmed")
        _active(path)
        if not reviewed:
            return receiver
        verify_exit_decision(record, receiver, grant, observed)
        return _binding(anchor, origin, grant, command_id, review=reference)


def witness_exit(journal, anchor_ref, grant, command_id):
    """Export a fact for a separate operator. Neither a time limit nor a dialog proves an exit."""
    with Ledger.exit_witness(journal):
        anchor = _anchor(journal, anchor_ref)
        _launcher(anchor)
        result = _late_exit(journal, anchor, grant, command_id, reviewed=False)
        require(_anchor(journal, anchor_ref) == anchor, "session.anchor_changed")
        return result


def _launcher(anchor):
    launcher = _process(anchor["launcher"]["pid"])
    require(launcher == anchor["launcher"] and _image(launcher) == anchor["launcher_image"],
            "session.launcher_changed")
    return launcher


def arm(journal, anchor_ref, grant, command_id, *, reviewed_exit=False, exit_run=None):
    """A later existing instance is insufficient. The new birth must follow this closed-exit check."""
    require(not (reviewed_exit and exit_run is not None), "session.invalid_exit")
    guard = Ledger.exit_witness(journal) if exit_run is not None else closing(Ledger(journal, DESKTOP_RESOURCE))
    with guard:
        anchor = _anchor(journal, anchor_ref)
        _launcher(anchor)
        path = _private(journal, command_id)
        path.mkdir(parents=True, exist_ok=True)
        _active(path)
        if exit_run is not None:
            from . import exit_node
            binding = exit_node.confirmed(journal, anchor, grant, command_id, exit_run, commit=True)
        elif reviewed_exit:
            binding = _late_exit(journal, anchor, grant, command_id, reviewed=True)
        else:
            binding = _exit(journal, anchor, grant, command_id)
        since = _now()
        require(since > anchor["prepared_at"] and time() < anchor["expires_at"], "session.anchor_changed")
        create_document(path / "armed.json", dict(binding=asdict(binding), anchor_ref=anchor_ref, since=since))
        return binding


def _bound_exit(journal, command_id, armed, anchor):
    grant = armed["binding"]["grant"]
    if armed["binding"]["exit_run"]:
        from . import exit_node
        binding = exit_node.confirmed(journal, anchor, grant, command_id, armed["binding"]["exit_run"], commit=False)
    elif armed["binding"]["exit_review"]:
        binding = _late_exit(journal, anchor, grant, command_id, reviewed=True)
    else:
        binding = _exit(journal, anchor, grant, command_id)
    require(digest(asdict(binding)) == digest(armed["binding"]) and anchor["prepared_at"] < armed["since"] <= _now(),
            "session.anchor_changed")
    return binding


def child_deadline(journal, path, armed):
    """A later check only authorizes the already witnessed child. Never extend the launcher's term."""
    _active(path)
    anchor = _chain(journal, armed["anchor_ref"])
    renewed = path / "successor-check.json"
    if not renewed.exists():
        require(time() < anchor["expires_at"], "session.anchor_changed")
        return anchor["expires_at"]
    check = read_document(renewed)
    observed = read_document(path / "observed.json")
    require(observed["armed"] == armed and check["successor_ref"] == digest(observed)
            and (observed.get("update") or anchor["expires_at"] <= check["issued_at"])
            and check["issued_at"] <= time() < check["expires_at"]
            and 0 < check["expires_at"] - check["issued_at"] <= 3600, "session.anchor_changed")
    return check["expires_at"]


def _witness(armed, actions, anchor, pid, *, update=None):
    target = _process(pid)
    require(max(armed["since"], actions.get("trigger", {}).get("started_at", 0))
            < target["created_at"] <= _now(), "session.preexisting_process")
    require(target["created_at"] < (anchor["expires_at"] + 11644473600) * 10_000_000,
            "session.late_birth")
    if update is None:
        require(_image(target) == anchor["application_image"], "process.program_changed")
    launcher = _launcher(anchor)
    chain = live_lineage(target, launcher)
    require(chain and len(chain) > 1 and _process(pid) == target
            and _process(launcher["pid"]) == launcher, "session.launcher_unproved")
    proof = dict(armed=armed, target=target, chain=chain, actions=actions)
    if update is not None:
        require("trigger" in actions, "session.launcher_unconfirmed")
        proof["update"] = pin(anchor, target, update)
        require(_image(target) == proof["update"]["image"] and _launcher(anchor) == launcher
                and live_lineage(target, launcher) == chain and _process(pid) == target,
                "session.successor_changed")
    return proof


def recheck_successor(journal, command_id, pid, *, valid_for_s, update=None):
    """One bounded re-identification of an existing child after a settled trigger. No new trigger."""
    from .launcher_node import checked_actions, used_actions
    from .preparation_node import checked

    require(number(valid_for_s, 1, 3600), "session.invalid_duration")
    path = _private(journal, command_id)
    _active(path)
    armed = read_document(path / "armed.json")
    anchor = _chain(journal, armed["anchor_ref"])
    require(update is not None or anchor["expires_at"] <= time(), "session.anchor_changed")
    record = path / "observed.json"
    if record.exists():
        checked(journal, path, resolve=True)
    actions = checked_actions(journal, path)
    with closing(Ledger(journal, DESKTOP_RESOURCE)):
        _active(path)
        require(not (path / "qualified.json").exists() and not (path / "successor-check.json").exists(),
                "window.approval_used")
        require(actions == used_actions(path) and "trigger" in actions
                and read_document(path / "armed.json") == armed, "session.launcher_changed")
        _bound_exit(journal, command_id, armed, anchor)
        proof = _witness(armed, actions, anchor, pid, update=update)
        if record.exists():
            require(digest(read_document(record)) == digest(proof), "session.successor_changed")
        else:
            create_document(record, proof)
        _active(path)
        issued = int(time())
        require(_chain(journal, armed["anchor_ref"]) == anchor and (update is not None or issued >= anchor["expires_at"])
                and not (path / "qualified.json").exists(), "session.anchor_changed")
        create_document(path / "successor-check.json", dict(successor_ref=digest(proof), issued_at=issued,
                                                             expires_at=issued + valid_for_s))
        return checked(journal, path, resolve=False)


def scope(journal, command_id, *, child=False):
    path = _private(journal, command_id)
    _active(path)
    armed = read_document(path / "armed.json")
    if child:
        child_deadline(journal, path, armed)
        anchor = _chain(journal, armed["anchor_ref"])
    else:
        anchor = _anchor(journal, armed["anchor_ref"])
    return path, anchor, _bound_exit(journal, command_id, armed, anchor), armed


def observe(journal, command_id, pid):
    """Select exactly one local child. An interrupted export may reread that same proof."""
    from .launcher_node import checked_actions, used_actions
    from .preparation_node import checked

    path = _private(journal, command_id)
    actions = checked_actions(journal, path)
    observed = checked(journal, path, resolve=True) if (path / "observed.json").is_file() else None
    with closing(Ledger(journal, DESKTOP_RESOURCE)):
        path, anchor, binding, armed = scope(journal, command_id, child=observed is not None)
        require(actions == used_actions(path), "session.launcher_changed")
        record = path / "observed.json"
        if record.exists():
            require(observed is not None, "session.successor_changed")
            require(select_instance(journal, observed)[0] == pid, "session.wrong_instance")
            return observed
        proof = _witness(armed, actions, anchor, pid)
        _active(path)
        require(time() < anchor["expires_at"], "session.anchor_changed")
        create_document(record, proof)
        return _record(record)


def _record(path):
    proof = read_document(path)
    binding = proof["armed"]["binding"]
    target, actions = proof["target"], proof["actions"]
    instance = window_instance(binding["node"], binding["slot"], target["pid"], target["created_at"])
    return ExternalSuccessor(**binding, instance_id=instance, successor_ref=digest(proof),
                             focus_run=actions.get("focus", {}).get("run_id"),
                             trigger_refusals=actions.get("trigger", {}).get("trigger_refusals", ()),
                             trigger_run=actions.get("trigger", {}).get("run_id"), preparations=())


def select_instance(journal, start):
    """Check the same live successor again at preparation, approval and admission."""
    from .preparation_node import checked

    path, anchor, _, armed = scope(journal, start.command_id, child=True)
    record = path / "observed.json"
    proof = read_document(record)
    require(checked(journal, path, resolve=False) == start and digest(proof) == start.successor_ref
            and proof["armed"] == armed,
            "session.successor_changed")
    target = proof["target"]
    expected = proof["update"]["image"] if "update" in proof else anchor["application_image"]
    require(_process(target["pid"]) == target and _image(target) == expected,
            "session.successor_changed")
    return target["pid"], target["created_at"]


def match_subject(journal, start, surface, subject):
    if surface.subject == subject:
        return
    from .successor_image import match_subject as check_alias

    require(isinstance(start, ExternalSuccessor), "session.subject_changed")
    path = _private(journal, start.command_id)
    proof = read_document(path / "observed.json")
    require(digest(proof) == start.successor_ref, "session.successor_changed")
    check_alias(surface, proof, _chain(journal, proof["armed"]["anchor_ref"]), subject)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_subparsers(dest="action", required=True)
    before = actions.add_parser("prepare", allow_abbrev=False)
    before.add_argument("--previous-run", required=True)
    before.add_argument("--launcher-pid", type=int, required=True)
    before.add_argument("--valid-for-s", type=int, required=True)
    ready = actions.add_parser("arm", allow_abbrev=False)
    result_kind = ready.add_mutually_exclusive_group()
    result_kind.add_argument("--reviewed-exit", action="store_true")
    result_kind.add_argument("--exit-run")
    confirm = actions.add_parser("approve-exit", allow_abbrev=False)
    confirm.add_argument("--after-rejection", help="Run whose closed admission expired before any movement")
    confirm.add_argument("--hwnd", type=lambda value: int(value, 0), required=True)
    confirm.add_argument("--area", nargs=4, type=int, required=True)
    for field in ("title-prefix", "revision", "operation", "element", "backend"):
        confirm.add_argument("--" + field, required=True)
    witness = actions.add_parser("witness-exit", allow_abbrev=False)
    recheck = actions.add_parser("recheck-exit", allow_abbrev=False)
    recheck.add_argument("--valid-for-s", type=int, required=True)
    for subcommand in (ready, witness, recheck, confirm):
        subcommand.add_argument("--anchor", type=Path, required=True)
        subcommand.add_argument("--grant", required=True)
    approve = actions.add_parser("approve", allow_abbrev=False)
    approve.add_argument("--after-rejection", help="Last trigger run proved rejected before movement")
    window = actions.add_parser("approve-window", allow_abbrev=False)
    for subcommand in (approve, window):
        subcommand.add_argument("--hwnd", type=lambda value: int(value, 0), required=True)
        subcommand.add_argument("--title-prefix", required=True)
        subcommand.add_argument("--revision", required=True)
        purpose = subcommand.add_mutually_exclusive_group(required=True)
        if subcommand is window:
            purpose.add_argument("--observe", action="store_true")
        purpose.add_argument("--focus", action="store_true")
        purpose.add_argument("--operation")
        subcommand.add_argument("--backend")
        subcommand.add_argument("--element")
    child = actions.add_parser("observe", allow_abbrev=False)
    child.add_argument("--pid", type=int, required=True)
    renew = actions.add_parser("recheck-successor", allow_abbrev=False)
    update = actions.add_parser("accept-update", allow_abbrev=False)
    update.add_argument("--sha256", type=str.lower, required=True)
    update.add_argument("--signer-sha256", type=str.lower, required=True)
    for p in (renew, update):
        p.add_argument("--pid", type=int, required=True)
        p.add_argument("--valid-for-s", type=int, required=True)
    for p in (ready, witness, recheck, confirm, approve, window, child, renew, update):
        p.add_argument("--command-id", required=True)
    for p in (before, witness, recheck, confirm, approve, window, child, renew, update):
        p.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        require_console(os.getpid())
        journal = journal_directory()
        if args.action != "arm":
            output = args.output.absolute()
            require(output.parent.is_dir() and output.resolve() == output and not output.exists(),
                    "window.invalid_storage")
        if args.action == "prepare":
            value = prepare(journal, args.previous_run, args.launcher_pid, valid_for_s=args.valid_for_s)
            create_document(output, value)
            result = dict(operations=[], previous_run=args.previous_run)
        elif args.action == "recheck-exit":
            ref = read_document(args.anchor.absolute())
            value = recheck_exit(journal, ref["anchor_ref"], args.grant, args.command_id, valid_for_s=args.valid_for_s)
            create_document(output, value)
            result = dict(operations=[], command_id=args.command_id, retry_permitted=False)
        elif args.action == "witness-exit":
            ref = read_document(args.anchor.absolute())
            receiver = witness_exit(journal, ref["anchor_ref"], args.grant, args.command_id)
            create_document(output, receiver)
            result = dict(operations=[], command_id=args.command_id, settled=False, retry_permitted=False)
        elif args.action == "approve-exit":
            from . import exit_node
            ref = read_document(args.anchor.absolute())
            plan = exit_node.approve(journal, ref["anchor_ref"], args.grant, args.command_id, hwnd=args.hwnd,
                                     title_prefix=args.title_prefix, revision=args.revision, operation=args.operation,
                                     element=args.element, backend=args.backend, area=args.area,
                                     after_rejection=args.after_rejection)
            create_document(output, asdict(plan))
            result = dict(operations=plan.operations, release=plan.release, stop_run=plan.request.stop_run)
        elif args.action == "arm":
            ref = read_document(args.anchor.absolute())
            binding = arm(journal, ref["anchor_ref"], args.grant, args.command_id,
                          reviewed_exit=args.reviewed_exit, exit_run=args.exit_run)
            result = dict(operations=[], stop_run=binding.stop_run)
        elif args.action in ("approve", "approve-window"):
            from . import launcher_node, preparation_node

            fields = dict(hwnd=args.hwnd, title_prefix=args.title_prefix, revision=args.revision,
                          focus=args.focus, operation=args.operation, element=args.element, backend=args.backend)
            if args.action == "approve":
                plan = launcher_node.approve(journal, args.command_id, after_rejection=args.after_rejection, **fields)
            else:
                plan = preparation_node.approve(journal, args.command_id, observe=args.observe, **fields)
            create_document(output, asdict(plan))
            binding = plan.launcher if args.action == "approve" else plan.successor
            result = dict(operations=plan.operations, release=plan.release, stop_run=binding.stop_run)
        else:
            if args.action == "observe":
                start = observe(journal, args.command_id, args.pid)
            else:
                replacement = (ImageUpdate(args.sha256, args.signer_sha256)
                               if args.action == "accept-update" else None)
                start = recheck_successor(journal, args.command_id, args.pid, valid_for_s=args.valid_for_s,
                                          update=replacement)
            create_document(output, asdict(start))
            result = dict(operations=[], **start.reference())
        print(json.dumps(dict(ok=True, action=args.action, **result)))
        return 0
    except Exception as exc:
        reason = exc.code if isinstance(exc, Refused) else "session.successor_unverified"
        print(json.dumps(dict(ok=False, reason=reason, retry_permitted=False)))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
