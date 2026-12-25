"""Inspect one assigned window or review a single typed action via local files.

Run on the application machine. --profile selects one portable assignment.
--settings defaults to settings.json beside the profile. No remote shell.
"""

from __future__ import annotations

import argparse
from contextlib import ExitStack
import errno
from importlib.metadata import version
import json
from pathlib import Path
import re
import sys
import time
from types import SimpleNamespace
from uuid import uuid4

from runtime.filesystem.locking import exclusive_file_lock
from runtime.host_capture.protocol import CaptureError
from runtime.program.clients import SourceWorkspace
from runtime.program.placement import PlacementError

from .application import WindowRun, window_installation, write_window_plan
from .protocol import Refused, digest, hex_string, require
from .window_identity import create_document, read_document
from .window_plan import WindowPlan, plan_admission


def _emit(message):
    print(json.dumps(message, allow_nan=False), flush=True)


def _reserve(held, directory):
    path = directory / "scenario.lock"
    require(path.resolve() == path, "window.invalid_storage")
    try:
        held.enter_context(exclusive_file_lock(path))
        return True
    except OSError as error:
        if error.errno in (errno.EAGAIN, errno.EACCES):
            return False
        raise


def _wait(run, preview, command_id):
    run.checkpoint()
    name = "review-" + uuid4().hex
    prompt = run.directory / (name + ".json")
    answer = prompt.with_suffix(".reply")
    deadline = time.monotonic_ns() + 180_000_000_000
    record = dict(run_id=run.run_id, phase="after" if command_id else "before",
                  command_id=command_id, frame_id=preview["frame_id"], image=preview["image"],
                  frame_size=preview["frame_size"], deadline_ns=deadline, operations=run.state["operations"])
    create_document(prompt, record)
    _emit(dict(prompt=str(prompt), **record))
    while True:
        run.checkpoint()
        require(time.monotonic_ns() < deadline, "window.review_timeout")
        if answer.exists():
            return read_document(answer)
        time.sleep(.1)


def respond(prompt, data):
    """Reply exactly once. Bind to the displayed frame, never to a latest-file alias."""
    from .window_step import validate_reply

    require(re.fullmatch(r"review-[a-f0-9]{32}\.json", prompt.name) and isinstance(data, dict)
            and not {"frame_id", "command_id"}.intersection(data), "window.invalid_reply")
    record = read_document(prompt)
    status = json.loads((prompt.parent / "status.json").read_bytes())
    require(record["run_id"] == prompt.parent.name == status["run_id"]
            and status["terminal"] is False and not (prompt.parent / "STOP").exists(),
            "window.review_closed")
    reply = dict(data, frame_id=record["frame_id"])
    if record["command_id"]:
        reply["command_id"] = record["command_id"]
    width, height = record["frame_size"]
    validate_reply(reply, operations=record["operations"], bounds=SimpleNamespace(width=width, height=height),
                   command_id=record["command_id"])
    require(time.monotonic_ns() < record["deadline_ns"], "window.review_timeout")
    create_document(prompt.with_suffix(".reply"), reply)
    return dict(ok=True, status="submitted", run_id=record["run_id"], frame_id=record["frame_id"])


def _packages(stack, settings):
    root = Path(__file__).resolve().parents[2]
    if "screph_root" in settings:
        require(Path(settings["screph_root"]).resolve() == root, "window.wrong_runtime")
    packages = settings.get("runtime_packages")
    if packages is not None:
        directory = Path(packages)
        require(directory.is_absolute() and directory.is_dir() and directory.resolve() == directory,
                "window.invalid_packages")
        sys.path.insert(0, str(directory))
        stack.callback(sys.path.remove, str(directory))
    import zenoh

    pins = (root / "requirements/runtime_zenoh.txt").read_text(encoding="utf-8").splitlines()
    pin, = (line.split("==")[1] for line in pins if line.startswith("eclipse-zenoh=="))
    require(version("eclipse-zenoh") == pin and (packages is None or
            Path(zenoh.__file__).resolve().is_relative_to(directory)), "window.wrong_transport")


def review_window_attempt(runs, placement, route, plan, run_id):
    """Prove passive closure or fence a manual offer before any input grant was issued."""
    from .attempts import check_observation_result, check_result
    from .window_route import review_attempt

    require(hex_string(run_id, 32) and type(plan) is WindowPlan and not plan.verification
            and ((not plan.operations and placement.resource is None)
                 or (plan.manual and placement.resource == plan.resource)), "window.reader_required")
    directory = runs / run_id
    status = directory / "status.json"
    state = read_document(status)
    require(state.get("run_id") == run_id and state.get("scenario") == "window-step"
            and state.get("scope") == ("step" if plan.manual else "observe") and state.get("terminal") is True
            and state.get("ok") is False and state.get("operations") == list(plan.operations)
            and state.get("command_id") is None and state.get("capabilities") == [op.describe() for op in plan.capabilities]
            and state.get("release") == plan.release and state.get("placement") == placement.describe()
            and state.get("markup_revision") == plan.revision,
            "window.observation_changed")
    # Opening can fail before the caller learns the grant. An empty host log
    # alone is never evidence against a delayed admission on the owner.
    opening = "grant" not in state
    require(not plan.manual or opening, "window.manual_grant_started")
    if opening:
        require(state.get("events") == [] and not {"session_id", "source_id", "bound_source"}.intersection(state),
                "window.observation_changed")
    else:
        require(hex_string(state["grant"]) and isinstance(state.get("bound_source"), dict)
                and state["bound_source"].get("instance_id") == plan.instance_id, "window.observation_changed")
    admission = plan_admission(plan, run_id)
    result = review_attempt(route, run_id, plan, resolve=True, closure_only=not plan.manual)
    if plan.manual:
        check_result(admission, result)
        require(result["status"] == "refused" and result["grant"] is None and result["commands"] == [],
                "window.manual_grant_started")
    else:
        check_observation_result(admission, result)
    require((opening or result["grant"] == state["grant"]) and read_document(status) == state,
            "resume.release_unverified")
    proof = dict(run_id=run_id, release=plan.release, status_ref=digest(state), resolution=result,
                 input_authorized=False, retry_permitted=False)
    path = directory / ("manual-refusal.json" if plan.manual else "observation-release.json")
    if not path.exists():
        create_document(path, proof)
    require(read_document(path) == proof, "window.observation_changed")
    return dict(ok=True, run_id=run_id, receipt=str(path), input_authorized=False,
                retry_permitted=False, **result)


def execute(args):
    with ExitStack() as stack:
        settings = json.loads((args.settings or args.profile.with_name("settings.json")).read_bytes())
        _packages(stack, settings)
        from .window_step import check_assignment, manual_plan, run_window_step

        installation = window_installation(read_document(args.profile.absolute()), settings["runtime"])
        plan = WindowPlan.read(args.plan.absolute())
        if args.mode == "prepare":
            keyboard = read_document(args.keyboard.absolute()) if args.keyboard else None
            plan = manual_plan(plan, backend=installation.spec["backend"], actions=args.allow,
                               keyboard=keyboard, drag_ms=args.drag_ms)
        interactive = args.mode in ("prepare", "step") or (args.mode == "review" and plan.manual)
        placement, route, client = check_assignment(installation, plan, interactive=interactive)
        if args.mode == "prepare":
            return dict(ok=True, status="prepared", installed=False,
                        **write_window_plan(args.output, placement, plan))
        runs = args.runs or args.profile.parent / "window-runs"
        workspace = SourceWorkspace.reserve(client, program="window-step", run_root=runs,
                                            hold_lock=lambda directory: _reserve(stack, directory))
        if args.mode == "review":
            return review_window_attempt(workspace.runs, placement, route, plan, args.run_id)
        run = WindowRun(workspace.runs, placement, scenario="window-step", scope=args.mode)
        _emit(run.paths())
        request = None if args.mode == "observe" else lambda preview, command: _wait(run, preview, command)
        options = {}
        if args.mode == "step":
            from .window_route import warning_options
            timer = {"on": True, "off": False, None: None}[args.input_warning_timer]
            options = warning_options(timer, args.input_warning_ms)
        state = run_window_step(run, route, plan, request=request, **options,
                                frame_count=args.frames if args.mode == "observe" else 1)
        result = {k: state[k] for k in ("ok", "run_id", "terminal", "status", "cleanup_complete",
                                       "revoked", "reason", "review", "result", "input_warning_ms") if k in state}
        if state["ok"]:
            result["receipt"] = str(run.receipt)
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_subparsers(dest="mode", required=True)
    for mode, help_text in (("observe", "save fresh PNGs from one session without an executor"),
                            ("review", "verify passive closure or fence a failed manual opening by run ID"),
                            ("prepare", "propose manual actions for the owner, using an observation plan"),
                            ("step", "review, issue once and confirm an approved manual action")):
        command = modes.add_parser(mode, help=help_text, allow_abbrev=False)
        command.add_argument("--profile", required=True, type=Path)
        command.add_argument("--settings", type=Path)
        command.add_argument("--plan", required=True, type=Path)
        if mode == "prepare":
            command.add_argument("--allow", nargs="+", default=[],
                                 help="click right_click double_click ctrl_click move drag scroll escape")
            command.add_argument("--keyboard", type=Path, help="private named key, chord or literal assignments")
            command.add_argument("--drag-ms", type=int, help="nominal drag motion in ms (default 500)")
            command.add_argument("--output", type=Path, required=True)
        else:
            command.add_argument("--runs", type=Path)
            if mode == "observe":
                command.add_argument("--frames", type=int, default=1, help="number of fresh frames in this read-only session")
            elif mode == "review":
                command.add_argument("--run-id", required=True)
            elif mode == "step":
                command.add_argument("--input-warning-timer", choices=("on", "off"))
                command.add_argument("--input-warning-ms", type=int, help="countdown duration in ms (1–60000)")
    reply = modes.add_parser("reply", help="answer a specific local review prompt once", allow_abbrev=False)
    reply.add_argument("prompt", type=Path)
    reply.add_argument("json", help="action, effect or read object")
    args = parser.parse_args(argv)
    try:
        result = (respond(args.prompt.absolute(), json.loads(args.json)) if args.mode == "reply"
                  else execute(args))
    except (PlacementError, Refused, CaptureError) as error:
        result = dict(ok=False, reason=error.code)
    except (OSError, KeyError, TypeError, ValueError, ImportError):
        result = dict(ok=False, reason="window.invalid_configuration")
    _emit(result)
    return 0 if result["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
