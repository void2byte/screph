"""One reviewed action on an assigned window, using the application's ordinary Runtime API.

This is a caller of WindowRun, never a second device, endpoint or input grant.
Run python -m runtime.host_execution.window_tool --help for the file-based CLI.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from runtime.portable_values import valid_code
from runtime.program.commands import Decision
from runtime.program.frames import FrameView
from runtime.program.history import RunHistory
from runtime.program.observations import ObservationStage
from runtime.program.session import Observation

from .application import WindowRun, describe_window
from .drag import check_area
from .protocol import Refused, require
from .window_actions import check_avoid
from .window_commands import WindowCommands
from .window_plan import (
    CLICK, CTRL_CLICK, DOUBLE_CLICK, DRAG, ESCAPE, HOTKEY, KEY, KEYBOARD, MANUAL_ACTIONS, MOVE, RIGHT_CLICK,
    SCROLL, TEXT, WindowDrag, WindowOperation, WindowPlan, check_ticks,
)

_COMMANDS = {
    CLICK: WindowCommands.click, CTRL_CLICK: WindowCommands.ctrl_click, RIGHT_CLICK: WindowCommands.right_click,
    DOUBLE_CLICK: WindowCommands.double_click, DRAG: WindowCommands.drag, MOVE: WindowCommands.move,
    SCROLL: WindowCommands.scroll, ESCAPE: WindowCommands.escape, KEY: WindowCommands.press_key,
    HOTKEY: WindowCommands.press_hotkey, TEXT: WindowCommands.type_text,
}
_VERSIONS = {"window_step": 2}


def _operation(action, slot, drag_ms):
    require(isinstance(action, str) and action in MANUAL_ACTIONS, "window.operation_denied")
    if MANUAL_ACTIONS[action] == DRAG:
        return WindowDrag("manual." + action, DRAG, slot, duration_ms=drag_ms)
    return WindowOperation("manual." + action, MANUAL_ACTIONS[action], slot)


def _named_keyboard(name, fields, slot):
    require(valid_code(name) and name not in MANUAL_ACTIONS and isinstance(fields, dict)
            and set(fields) in ({"key"}, {"key", "modifiers"}, {"text"}), "window.invalid_key")
    action = TEXT if "text" in fields else HOTKEY if "modifiers" in fields else KEY
    return WindowOperation.from_document(dict(name="manual." + name, action=action, element=slot, **fields))


def manual_plan(observation, *, backend, actions, keyboard=None, drag_ms=None):
    """Derive a proposal from a plain reader. The owner still approves the exact plan on the client."""
    require(type(observation) is WindowPlan and not observation.operations and not observation.verification
            and (actions or keyboard), "window.reader_required")
    require(keyboard is None or isinstance(keyboard, dict), "window.invalid_key")
    require(drag_ms is None or "drag" in actions, "window.invalid_drag_duration")
    ops = [_operation(action, observation.slot, 500 if drag_ms is None else drag_ms) for action in actions]
    ops.extend(_named_keyboard(k, v, observation.slot) for k, v in (keyboard or {}).items())
    return replace(observation, backend=backend, capabilities=tuple(ops))


def check_assignment(installation, plan, *, interactive):
    """Keep automatic actions, verification, focus and continuation out of manual input."""
    require(type(plan) is WindowPlan and not plan.verification, "window.invalid_plan")
    placement, route, spec, client = installation.select("input" if interactive else "observe")
    describe_window(placement, plan)
    require(spec == {key: getattr(plan, key) for key in ("pid", "created_at", "width", "height", "backend")},
            "window.assignment_changed")
    require(plan.manual == interactive, "window.operation_denied")
    return placement, route, client


def _slice(rect):
    x, y, w, h = rect
    return np.s_[y:y+h, x:x+w]


def _same(before, after, rect):
    region = _slice(rect)
    return np.array_equal(before.image[region], after.image[region])


def _guard(rect, plan):
    # Include the target and surrounding context even when input is aimed at a single pixel.
    x, y, w, h = check_area(rect, plan)
    left, top = max(x - 8, 0), max(y - 8, 0)
    return [left, top, min(plan.width, x+w+8) - left, min(plan.height, y+h+8) - top]


def validate_reply(reply, *, operations, bounds, command_id):
    """Validate before publishing a one-use answer and again against the live assignment."""
    after = command_id is not None
    fields = {"frame_id", "command_id"} if after else {"frame_id"}
    if set(reply) == fields | {"read"} and reply["read"] is True:
        return ()
    if after:
        require(set(reply) == fields | {"effect", "reason"} and valid_code(reply["reason"]),
                "window.invalid_confirmation")
        points = ("effect",)
    else:
        name = reply.get("action")
        require(valid_code(name) and "manual." + name in operations, "window.operation_denied")
        # Only named keyboard recipes can have a non-builtin manual name.
        action = MANUAL_ACTIONS.get(name, KEY)
        points = ("start", "end") if action == DRAG else ("anchor",) if action in KEYBOARD else ("area",)
        fields.update(("action", "reason", *points))
        if action == SCROLL:
            fields.add("ticks")
            check_ticks(reply.get("ticks"))
        if action == MOVE and "avoid" in reply:
            fields.add("avoid")
            check_avoid(reply["avoid"], bounds)
        require(set(reply) == fields and valid_code(reply["reason"]), "window.invalid_action")
    for key in points:
        check_area(reply[key], bounds)
    return points


def _action(plan, commands, reply, points):
    operation = next(op for op in plan.capabilities if op.name == "manual." + reply["action"])
    guards = [_guard(reply[key], plan) for key in points]
    arguments = {key: reply[key] for key in reply.keys() - {"frame_id", "action", "anchor"}}
    return _COMMANDS[operation.action](commands, operation.name, **arguments), guards


class _Frames:
    def __init__(self, run):
        self.run = run
        self.view = None

    def recognize(self, packet):
        view = FrameView(packet)
        self.run.identify_frame(view)
        self.view = view
        return Observation(view.frame_ref, {"xxh3_128": packet.pixel_checksum})

    def save(self, name):
        import cv2

        path = self.run.directory / (name + ".png")
        ok, data = cv2.imencode(".png", self.view.image)
        require(ok, "window.preview_failed")
        with path.open("xb") as stream:
            stream.write(data)
        return dict(image=str(path), **self.view.evidence())


def _observe(run, plan, frames, count):
    sequence = run.bind_observations(
        revision=plan.revision, stages=(ObservationStage("frame", frames.recognize, ("xxh3_128",)),),
        versions=_VERSIONS, context={"cycle": "window.observe"})
    images = []
    for index in range(count):
        # ObservationSequence checks STOP and requires a newer sample from this lease.
        step = sequence.sample(1, timeout=15)
        run.record("observe", step)
        require(step.status == "skipped" and step.reason == "observed", step.reason)
        run.checkpoint()
        images.append(frames.save("before" if not index else f"frame-{index + 1}"))
    return dict(status="observed", before=images[0], following=images[1:], command_id=None)


def _reply(request, preview, plan, *, command_id=None):
    data = request(preview, command_id)
    require(isinstance(data, dict) and data.get("frame_id") == preview["frame_id"],
            "window.review_frame_changed")
    if command_id is not None:
        require(data.get("command_id") == command_id, "window.review_command_changed")
    return data, validate_reply(data, operations=plan.operations, bounds=plan, command_id=command_id)


def _interactive(run, plan, frames, request):
    with RunHistory(run.directory / "history.sqlite3", run_id=run.run_id, versions=_VERSIONS,
                    fields=("xxh3_128", "element", "area", "start", "end", "ticks", "transfer")) as history:
        return _review_step(run, plan, frames, request, history)


def _review_step(run, plan, frames, request, history):
    program, commands = run.bind_program(
        revision=plan.revision, operations=plan.capabilities, recognize=frames.recognize,
        history=history, context={"cycle": "window.step"})
    reviewed = None
    while True:
        run.checkpoint()
        step = program.step(lambda _: Decision("observed"), confirm=lambda _: False, timeout=15,
                            after=reviewed.frame_ref if reviewed else None)
        run.record("preview", step)
        require(step.status == "skipped" and step.reason == "observed", step.reason)
        reviewed = frames.view
        preview = frames.save("preview-" + str(reviewed.sequence))
        reply, points = _reply(request, preview, plan)
        if points:
            break

    decision, guards = _action(plan, commands, reply, points)
    before = after = effect = None

    def decide(_):
        nonlocal before
        run.checkpoint()
        before = frames.view
        if not all(_same(reviewed, before, rect) for rect in guards):
            return Decision("window.context_changed")
        return decision

    def confirm(_):
        # The operator assessed the preceding preview. Check that the selected
        # visible change persists on a strictly newer, still valid source frame.
        return (not run.stopped() and effect is not None
                and frames.view.captured_at_ns > after.captured_at_ns
                and _same(after, frames.view, effect) and not _same(before, frames.view, effect))

    run.checkpoint()
    step = program.step(decide, confirm=confirm, timeout=15, after=reviewed.frame_ref)
    run.record("dispatch", step)
    if step.status in ("unknown", "accepted"):
        step = program.reconcile()
        run.record("reconcile", step)
    original = frames.save("before") if before is not None else None
    require(step.status == "completed", step.reason)
    command_id = step.command_id
    boundary = step.evidence.boundary_ns
    while True:
        run.checkpoint()
        step = program.verify(timeout=15)
        run.record("verify", step)
        require(step.status in ("unconfirmed", "confirmed"), step.reason)
        if step.status == "confirmed":
            return dict(status="confirmed", operation=decision.operation, command_id=command_id,
                        boundary_ns=boundary, preview=preview, guards=guards, before=original, after=shown,
                        confirmation=frames.save("confirmed"), effect=effect, reason=answer["reason"])
        after = frames.view
        shown = frames.save("after-" + str(after.sequence))
        answer, points = _reply(request, shown, plan, command_id=command_id)
        effect = None
        if not points:
            continue
        require(not _same(before, after, answer["effect"]), "window.effect_unchanged")
        effect = answer["effect"]


def run_window_step(run: WindowRun, route, plan, *, request=None, frame_count=1,
                    input_warning_timer=None, input_warning_ms=None):
    """Read a short series or handle one explicit manual assignment, never both."""
    try:
        require(type(plan) is WindowPlan and not plan.verification and plan.manual == bool(plan.operations)
                and (callable(request) if plan.operations else request is None), "window.invalid_plan")
        require(type(frame_count) is int and 1 <= frame_count
                and (frame_count == 1 or not plan.operations), "window.invalid_frame_count")
        with run.open(route, plan, markup_revision=plan.revision, input_warning_timer=input_warning_timer,
                      input_warning_ms=input_warning_ms):
            frames = _Frames(run)
            result = (_observe(run, plan, frames, frame_count) if request is None
                      else _interactive(run, plan, frames, request))
        run.complete(status=result["status"], result=result, receipt=dict(
            run_id=run.run_id, session_id=run.state["session_id"], release=plan.release,
            retry_permitted=False, **result))
    except (Exception, KeyboardInterrupt) as error:
        run.fail(error, reason="execution.stopped" if isinstance(error, KeyboardInterrupt) else None)
    return run.state
