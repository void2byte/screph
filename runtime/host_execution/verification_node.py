"""An interactive window owner's approval for one frame from the current or replacement process."""

from __future__ import annotations

import argparse
from contextlib import ExitStack, closing
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
from time import time

from runtime.host_capture.protocol import number

from .ledger import Ledger, journal_directory, observation_fence
from .protocol import Refused, require
from .window_identity import create_document, inspect_surface, read_document
from .window_plan import RESOURCE, VerificationRequest, WindowVerification, WindowPlan


@dataclass(frozen=True, slots=True)
class Approval(VerificationRequest):
    """Private file prepared locally by the owner. Never accepted by an execution channel."""

    expires_at: int
    hwnd: int
    pid: int
    created_at: int
    executable: str
    title: str
    instance: str
    stamp: str

    def __post_init__(self):
        VerificationRequest.__post_init__(self)
        require(number(self.hwnd, 1, 2**64 - 1) and number(self.pid, 1, 2**32 - 1) and number(self.created_at, 1)
                and isinstance(self.executable, str) and Path(self.executable).is_absolute()
                and isinstance(self.title, str) and self.title.strip() and number(self.expires_at, 1)
                and self.instance in ("current", "replacement")
                and isinstance(self.stamp, str) and re.fullmatch("[0-9a-f]{64}", self.stamp),
                "window.invalid_approval")


def _previous_gone(plan):
    from screph_process.windows_process_identity import process_context
    old = process_context(plan.pid)
    return old is None or old["created_at"] != plan.created_at or not old["running"]


def _directory(root, release):
    require(isinstance(release, str) and re.fullmatch(r"verify\.4\.[0-9a-f]{64}", release), "window.assignment")
    return root / "verifications" / release.split(".")[-1]


def observation_file(kit, release):
    """Multiple explicitly approved reader revisions may share an installation, never an input grant."""
    require(isinstance(release, str) and re.fullmatch(r"(?:observe\.4|resume\.observe\.2)\.[0-9a-f]{64}", release),
            "window.invalid_observation")
    return kit / "observations" / (release + ".json")


def approve_observation(kit, node, plan):
    require(isinstance(plan, WindowPlan) and plan.node == node and not plan.operations
            and not plan.verification, "window.invalid_observation")
    path = observation_file(kit, plan.release)
    path.parent.mkdir(exist_ok=True)
    require(path.parent.resolve() == path.parent, "window.invalid_storage")
    create_document(path, asdict(plan))


def approve_manual(kit, node, plan):
    """Keep the one-action assignment independent of the application's active plan and any pending review."""
    require(type(plan) is WindowPlan and plan.manual and plan.node == node, "window.invalid_manual_plan")
    create_document(kit / "manual-plan.json", asdict(plan))


def approved_plan(kit, journal, release):
    if release.startswith("verify."):
        record = read_document(_directory(journal, release) / "approval.json")
        plan = WindowPlan.from_document(record["plan"])
        hwnd = record["hwnd"]
        require(plan.verification and number(hwnd, 1, 2**64 - 1), "window.invalid_verification")
    elif release.startswith("manual."):
        plan = WindowPlan.read(kit / "manual-plan.json")
        require(plan.manual, "window.invalid_manual_plan")
        hwnd = None
    else:
        passive = release.startswith(("observe.", "resume.observe."))
        path = observation_file(kit, release) if passive else kit / "window-plan.json"
        plan, hwnd = WindowPlan.read(path), None
        require(bool(plan.operations) != passive, "window.plan_changed")
    require(plan.release == release, "window.plan_changed")
    return plan, hwnd


def _plan(old, approval, surface):
    require(approval.expires_at > time(), "window.stale_approval")
    if approval.instance == "current":
        require((approval.pid, approval.created_at) == (old.pid, old.created_at), "window.wrong_instance")
    else:
        require(approval.created_at > old.created_at, "window.stale_approval")
        require(_previous_gone(old), "window.previous_active")
    require((surface.hwnd, surface.pid, surface.created_at) == (approval.hwnd, approval.pid, approval.created_at)
            and surface.title == approval.title
            and surface.title.startswith(old.title_prefix) and surface.title[len(old.title_prefix):].strip()
            and os.path.normcase(surface.executable) == os.path.normcase(approval.executable), "window.wrong_target")
    require((surface.width, surface.height) == (old.width, old.height), "window.geometry")
    require(surface.stamp == approval.stamp, "window.target_changed")
    claim = WindowVerification(approval.client_id, approval.previous_run, old.release,
                               old.instance_id, surface.stamp, approval.expires_at, approval.instance)
    return WindowPlan(old.node, old.slot, surface.pid, surface.created_at, old.title_prefix, old.width,
                      old.height, approval.revision, None, (), claim)


def prepare(kit, journal, request, *, hwnd, instance, valid_for_s):
    """Draft one exact owner selection. No enumeration, acquisition, approval or output to the host."""
    require(isinstance(request, VerificationRequest) and number(hwnd, 1, 2**64 - 1)
            and instance in ("current", "replacement") and number(valid_for_s, 1), "window.invalid_request")
    old, _ = approved_plan(kit, journal, request.previous_release)
    surface = inspect_surface(hwnd)
    draft = Approval(**asdict(request), instance=instance, expires_at=int(time()) + valid_for_s,
                     hwnd=hwnd, pid=surface.pid, created_at=surface.created_at, executable=surface.executable,
                     title=surface.title, stamp=surface.stamp)
    _plan(old, draft, surface)
    return draft


def _desktop(journal, approval):
    # A passive incident can require evidence precisely when input is unavailable.
    # A change of process or a command-bearing predecessor still needs full settlement.
    if approval.instance == "current" and approval.previous_release.startswith(("observe.4.", "resume.observe.2.")):
        return observation_fence(journal)
    return closing(Ledger(journal, RESOURCE))


def issue(kit, journal, approval):
    """Reread the selected surface under the resource lock. The private draft itself grants no read."""
    require(isinstance(approval, Approval), "window.invalid_approval")
    old, _ = approved_plan(kit, journal, approval.previous_release)
    with ExitStack() as owner:
        owner.enter_context(_desktop(journal, approval))
        if old.resource != RESOURCE:
            owner.enter_context(closing(Ledger(journal, old.resource)))
        plan = _plan(old, approval, inspect_surface(approval.hwnd, approval.pid))
        check_surface(plan, approval.hwnd)
        directory = _directory(journal, plan.release)
        directory.mkdir(parents=True, exist_ok=True)
        require(directory.resolve() == directory, "window.invalid_storage")
        create_document(directory / "approval.json", dict(plan=asdict(plan), hwnd=approval.hwnd))
    return plan


def check_surface(plan, hwnd):
    require(plan.verification.expires_at > time(), "window.approval_expired")
    require(inspect_surface(hwnd, plan.pid).stamp == plan.verification.stamp, "window.target_changed")


def consume(owner, journal, plan, hwnd, run_id):
    """Called under the observation lease. Reserve before capture and never undo a reservation."""
    require(plan.verification and plan.verification.previous_run != run_id, "window.invalid_verification")
    owner.enter_context(_desktop(journal, plan.verification))
    check_surface(plan, hwnd)
    create_document(_directory(journal, plan.release) / "used.json", dict(run_id=run_id, release=plan.release))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_subparsers(dest="action", required=True)
    draft = actions.add_parser("prepare", allow_abbrev=False, help="Record a private draft without granting access")
    draft.add_argument("--request", type=Path, required=True)
    draft.add_argument("--hwnd", type=lambda raw: int(raw, 0), required=True)
    draft.add_argument("--instance", choices=("current", "replacement"), required=True)
    draft.add_argument("--valid-for-s", type=int, required=True)
    approve = actions.add_parser("approve", allow_abbrev=False, help="Issue a one-use check after owner review")
    approve.add_argument("--draft", type=Path, required=True)
    for action in (draft, approve):
        action.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        require(args.output.parent.is_dir(), "window.invalid_storage")
        require(not args.output.exists(), "window.plan_exists")
        kit, journal = Path(__file__).resolve().parents[2], journal_directory()
        if args.action == "prepare":
            request = VerificationRequest.from_document(read_document(args.request.absolute()))
            approval = prepare(kit, journal, request, hwnd=args.hwnd, instance=args.instance,
                               valid_for_s=args.valid_for_s)
            create_document(args.output, asdict(approval))
            report = dict(authorized=False, previous_run=request.previous_run, instance=args.instance,
                          expires_at=approval.expires_at)
        else:
            approval = Approval(**read_document(args.draft.absolute()))
            plan = issue(kit, journal, approval)
            create_document(args.output, asdict(plan))
            report = dict(authorized=True, release=plan.release, previous_run=approval.previous_run,
                          instance=approval.instance, instance_id=plan.instance_id, expires_at=approval.expires_at)
    except Exception as exc:
        print(json.dumps(dict(ok=False, reason=exc.code if isinstance(exc, Refused) else "window.approval_failed")))
        return 2
    print(json.dumps(dict(ok=True, action=args.action, operations=[], **report)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
