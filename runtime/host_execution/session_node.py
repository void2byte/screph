"""One local, read-only qualification for a confirmed start or a retained surface. Never controls a process or an input device."""

from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
from time import monotonic, sleep, time

from runtime.host_capture.protocol import number

from .attempts import AttemptJournal, InitialBinding
from .ledger import Ledger, journal_directory
from .process_contract import START
from .process_evidence import closed_process
from .protocol import DESKTOP_RESOURCE, Refused, digest, hex_string, require, window_instance
from .session_plan import ExternalSuccessor, RetainedWindow, SessionRequest, SessionWindow
from .window_identity import Surface, create_document, initial_window, inspect_surface, read_document


def remember_start(journal, run, plan, surface):
    """Only the client knows the surface, even if the program crashes before the first receipt."""
    remember_subject(journal, plan, surface)
    path = initial_window(journal, run)
    require(path.parent.resolve() == path.parent, "window.invalid_storage")
    create_document(path, dict(node=plan.node, slot=plan.slot, instance=plan.instance_id, hwnd=surface.hwnd,
                               stamp=surface.stamp, release=plan.release))


def _retained(journal, start):
    record = read_document(initial_window(journal, start.window_run))
    log = AttemptJournal(journal, InitialBinding(start.window_run))
    require(log.path.is_file(), "session.start_missing")
    entries = log.entries()
    require(len(entries) == 1, "session.start_changed")
    entry = entries[0]
    require(entry.closed and entry.grant == start.grant and entry.resolution
            and entry.resolution["status"] == "released" and digest(entry.resolution) == start.resolution_ref
            and entry.admission.release == record["release"] == start.release
            and (record["node"], record["slot"], record["instance"]) == (start.node, start.slot, start.instance_id),
            "session.start_changed")
    return record


def _selector(journal, start):
    if isinstance(start, RetainedWindow):
        record = _retained(journal, start)
        surface = inspect_surface(record["hwnd"])
        require(surface.stamp == record["stamp"], "window.target_changed")
        return surface.pid, surface.created_at
    if isinstance(start, ExternalSuccessor):
        from .successor_node import select_instance

        return select_instance(journal, start)
    identity, origin, after = closed_process(journal, start.grant, start.command_id, START)
    require(origin["run_id"] == start.process_run
            and origin["client_id"] == start.client_id and origin["node"] == start.node
            and origin["slot"] == start.slot
            and after.instance_id == start.instance_id == window_instance(start.node, start.slot, *identity)
            and after.previous_instance_id == start.previous_instance_id, "session.start_changed")
    return identity


def _subject_path(journal, instance):
    return journal / "window-subjects" / (instance + ".json")


def remember_subject(journal, plan, surface, *, existing=False):
    """Pin one subject per process. A change of approval or of run directory cannot replace it."""
    require((surface.pid, surface.created_at) == (plan.pid, plan.created_at)
            and surface.title.startswith(plan.title_prefix) and surface.title[len(plan.title_prefix):].strip(),
            "session.wrong_instance")
    path = _subject_path(journal, plan.instance_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    require(path.parent.resolve() == path.parent, "window.invalid_storage")
    record = dict(subject=surface.subject)
    if not path.exists():
        require(not existing, "session.subject_missing")
        try:
            create_document(path, record)
        except Refused as exc:
            if exc.code != "window.approval_used":
                raise
    require(read_document(path) == record, "session.subject_changed")


def _match(journal, request, surface, identity):
    require((surface.pid, surface.created_at) == identity, "session.wrong_instance")
    require((surface.width, surface.height) == (request.width, request.height), "window.geometry")
    require(surface.title.startswith(request.title_prefix) and surface.title[len(request.title_prefix):].strip(),
            "window.wrong_target")
    if isinstance(request.start, RetainedWindow):
        record = _retained(journal, request.start)
        require((surface.hwnd, surface.stamp) == (record["hwnd"], record["stamp"]), "window.target_changed")
        previous = request.start.instance_id
    else:
        previous = request.start.previous_instance_id
    if previous:
        from .successor_node import match_subject
        path = _subject_path(journal, previous)
        require(path.is_file(), "session.subject_missing")
        match_subject(journal, request.start, surface, read_document(path)["subject"])


def _windows(pid, birth):
    """Filter by the locally recorded process before inspecting any title or geometry."""
    import win32gui
    import win32process
    from screph_process.windows_process_identity import process_context

    process = process_context(pid)
    require(process and process["running"] and process["created_at"] == birth, "session.process_gone")
    choices = []

    def consider(hwnd, _):
        if (win32process.GetWindowThreadProcessId(hwnd)[1] == pid and win32gui.IsWindowVisible(hwnd)
                and not win32gui.IsIconic(hwnd)):
            choices.append(hwnd)
        return True

    win32gui.EnumWindows(consider, None)
    return choices


@dataclass(frozen=True, slots=True)
class Draft:
    request: SessionRequest
    surface: Surface
    expires_at: int
    max_frames: int

    def __post_init__(self):
        require(isinstance(self.request, SessionRequest) and isinstance(self.surface, Surface)
                and number(self.expires_at, 1) and number(self.max_frames, 1, 120), "session.invalid_draft")

    @classmethod
    def read(cls, row):
        try:
            return cls(**dict(row, request=SessionRequest.read(row["request"]), surface=Surface(**row["surface"])))
        except (KeyError, TypeError, ValueError):
            raise Refused("session.invalid_draft") from None


def prepare(journal, request, *, valid_for_s, max_frames, wait_s, stopped, hwnd=None):
    """A bounded local wait never grants a right. An ambiguous selection requires owner review."""
    require(isinstance(request, SessionRequest) and number(valid_for_s, 1, 3600)
            and number(max_frames, 1, 120) and number(wait_s, 0, 600)
            and (hwnd is None or number(hwnd, 1, 2**64 - 1)), "session.invalid_request")
    deadline = monotonic() + wait_s
    identity = _selector(journal, request.start)
    while True:
        require(not stopped(), "execution.stopped")
        if isinstance(request.start, RetainedWindow):
            windows = [_retained(journal, request.start)["hwnd"]]
            require(hwnd in (None, windows[0]), "window.target_changed")
        else:
            windows = _windows(*identity)
        if hwnd is not None:
            windows = [v for v in windows if v == hwnd]
        require(len(windows) <= 1, "session.ambiguous_window")
        if windows:
            surface = inspect_surface(windows[0], identity[0])
            if (surface.title.startswith(request.title_prefix) and surface.title[len(request.title_prefix):].strip()
                    and (surface.width, surface.height) == (request.width, request.height)):
                _match(journal, request, surface, identity)
                require(not stopped(), "execution.stopped")
                return Draft(request, surface, int(time()) + valid_for_s, max_frames)
        remaining = deadline - monotonic()
        require(remaining > 0, "session.window_timeout")
        sleep(min(.1, remaining))


def _directory(journal, release):
    require(isinstance(release, str) and re.fullmatch(r"session\.2\.[0-9a-f]{64}", release), "window.assignment")
    return journal / "session-windows" / release.split(".")[-1]


def issue(journal, draft):
    request, surface = draft.request, draft.surface
    start = request.start
    plan = SessionWindow(start.node, start.slot, surface.pid, surface.created_at, request.title_prefix,
                         request.width, request.height, request.revision, None, (), start=start, stamp=surface.stamp,
                         expires_at=draft.expires_at, max_frames=draft.max_frames)
    with closing(Ledger(journal, DESKTOP_RESOURCE)), closing(Ledger(journal, plan.resource)):
        require(time() < draft.expires_at <= time() + 3600, "window.stale_approval")
        _match(journal, request, surface, _selector(journal, start))
        check_surface(plan, surface.hwnd)
        directory = _directory(journal, plan.release)
        directory.mkdir(parents=True, exist_ok=True)
        require(directory.resolve() == directory, "window.invalid_storage")
        create_document(directory / "approval.json", dict(plan=asdict(plan), hwnd=surface.hwnd))
    return plan


def approved(journal, release):
    record = read_document(_directory(journal, release) / "approval.json")
    plan = SessionWindow.from_document(record["plan"])
    require(plan.release == release and number(record["hwnd"], 1, 2**64 - 1), "window.plan_changed")
    return plan, record["hwnd"]


def check_surface(plan, hwnd):
    require(time() < plan.expires_at, "window.approval_expired")
    surface = inspect_surface(hwnd, plan.pid)
    require(surface.stamp == plan.stamp, "window.target_changed")
    return surface


def _qualification(journal, run_id):
    require(hex_string(run_id, 32), "session.invalid_run")
    return journal / "window-qualifications" / (run_id + ".json")


def record_qualification(journal, plan, surface):
    """Only the witness of the final frame can bind a future continuation to this exact surface."""
    require(surface.stamp == plan.stamp, "window.target_changed")
    used = read_document(_directory(journal, plan.release) / "used.json")
    path = _qualification(journal, used.get("run_id"))
    path.parent.mkdir(parents=True, exist_ok=True)
    require(path.parent.resolve() == path.parent, "window.invalid_storage")
    remember_subject(journal, plan, surface)
    if isinstance(plan.start, ExternalSuccessor):
        from .preparation_node import seal

        seal(journal, plan.start, used["run_id"])
    create_document(path, dict(instance_id=plan.instance_id, hwnd=surface.hwnd, stamp=surface.stamp))


def resumed_surface(journal, plan):
    path = _qualification(journal, plan.resume.session_run)
    require(path.is_file(), "resume.qualification_missing")
    witness = read_document(path)
    require(witness.get("instance_id") == plan.instance_id and number(witness.get("hwnd"), 1, 2**64 - 1),
            "resume.wrong_session")
    surface = inspect_surface(witness["hwnd"], plan.pid)
    require(surface.stamp == witness.get("stamp") and (surface.width, surface.height) == (plan.width, plan.height),
            "window.target_changed")
    remember_subject(journal, plan, surface, existing=True)
    return surface


def consume(owner, journal, plan, hwnd, run_id):
    """Called under the observation lease. Hold the desktop interlock until the last frame is checked."""
    owner.enter_context(closing(Ledger(journal, DESKTOP_RESOURCE)))
    _match(journal, plan.request, check_surface(plan, hwnd), _selector(journal, plan.start))
    if isinstance(plan.start, ExternalSuccessor):
        from .preparation_node import check_unsealed

        check_unsealed(journal, plan.start)
    create_document(_directory(journal, plan.release) / "used.json", dict(run_id=run_id))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_subparsers(dest="action", required=True)
    draft = actions.add_parser("prepare", allow_abbrev=False)
    draft.add_argument("--request", type=Path, required=True)
    draft.add_argument("--hwnd", type=lambda raw: int(raw, 0))
    draft.add_argument("--wait-s", type=int, default=30)
    draft.add_argument("--valid-for-s", type=int, required=True)
    draft.add_argument("--max-frames", type=int, required=True)
    confirm = actions.add_parser("approve", allow_abbrev=False)
    confirm.add_argument("--draft", type=Path, required=True)
    for action in (draft, confirm):
        action.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        require(args.output.parent.is_dir() and not args.output.exists(), "window.invalid_storage")
        journal = journal_directory()
        if args.action == "prepare":
            request = args.request.absolute()
            value = prepare(journal, SessionRequest.read(read_document(request)), hwnd=args.hwnd,
                            wait_s=args.wait_s, valid_for_s=args.valid_for_s, max_frames=args.max_frames,
                            stopped=(request.parent / "STOP").exists)
            result = dict(authorized=False, **value.request.start.reference())
        else:
            body = args.draft.absolute()
            require(not (body.parent / "STOP").exists(), "execution.stopped")
            value = issue(journal, Draft.read(read_document(body)))
            result = dict(authorized=True, release=value.release, **value.start.reference())
        create_document(args.output, asdict(value))
        print(json.dumps(dict(ok=True, operations=[], max_frames=value.max_frames,
                              expires_at=value.expires_at, **result)))
        return 0
    except Exception as exc:
        reason = exc.code if isinstance(exc, Refused) else "session.approval_failed"
        print(json.dumps(dict(ok=False, reason=reason, retry_permitted=False)))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
