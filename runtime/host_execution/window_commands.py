"""Typed application decisions for an assigned window. No capture, device or transport access."""

from __future__ import annotations

from runtime.program.commands import Decision

from .drag import check_area
from .protocol import require
from .window_actions import avoid_fields, check_avoid
from .window_plan import (
    CLICK, CTRL_CLICK, DOUBLE_CLICK, DRAG, ESCAPE, FOCUS, HOTKEY, KEY, MOVE, RIGHT_CLICK, SCROLL, TEXT,
    ExitWindow, WindowOperation, WindowPlan, check_ticks,
)


def check_window_assignment(plan: WindowPlan, link, run_id):
    """Both read-only and command runs require an exact lease for this private plan."""
    plan.check_binding(link.binding)
    grant = link.executor.grant
    require(grant.run == link.run_id == run_id and grant.binding == link.binding.digest
            and grant.release == plan.release and grant.resource == plan.resource
            and grant.operations == plan.operations and grant.conditions == plan.conditions,
            "window.assignment_changed")


class WindowCommands:
    """Bind the intended operations once. Only ProgramSession can dispatch a decision."""

    def __init__(self, plan: WindowPlan, link, *, revision: str, operations: tuple[WindowOperation, ...]):
        check_window_assignment(plan, link, link.run_id)
        require(bool(operations) and plan.revision == revision and plan.permitted == operations,
                "window.assignment_changed")
        self._binding = link.binding
        self._exit = plan if isinstance(plan, ExitWindow) else None
        self._operations = {op.name: op for op in operations}

    def _decision(self, name, action, reason, **fields):
        op = self._operations.get(name)
        require(op is not None and op.action == action, "window.operation_denied")
        avoid = check_avoid(fields.pop("avoid", None), self._binding)
        arguments = dict(element=op.element, **fields, **avoid_fields(avoid))
        if self._exit:
            self._exit.check_arguments(arguments)
        # Reuse the node's geometry rules. The node independently rechecks at dispatch.
        for field, value in fields.items():
            if field == "ticks":
                check_ticks(value)
            else:
                check_area(value, self._binding)
        return Decision(reason, op.name, arguments)

    def click(self, name: str, area, *, reason: str) -> Decision:
        return self._decision(name, CLICK, reason, area=list(area))

    def right_click(self, name: str, area, *, reason: str) -> Decision:
        return self._decision(name, RIGHT_CLICK, reason, area=list(area))

    def ctrl_click(self, name: str, area, *, reason: str) -> Decision:
        return self._decision(name, CTRL_CLICK, reason, area=list(area))

    def double_click(self, name: str, area, *, reason: str) -> Decision:
        return self._decision(name, DOUBLE_CLICK, reason, area=list(area))

    def move(self, name: str, area, *, reason: str, avoid=None) -> Decision:
        return self._decision(name, MOVE, reason, area=list(area), avoid=avoid)

    def scroll(self, name: str, area, ticks: int, *, reason: str) -> Decision:
        return self._decision(name, SCROLL, reason, area=list(area), ticks=ticks)

    def drag(self, name: str, start, end, *, reason: str) -> Decision:
        return self._decision(name, DRAG, reason, start=list(start), end=list(end))

    def focus(self, *, reason: str) -> Decision:
        return self._decision(FOCUS, FOCUS, reason)

    def escape(self, name: str, *, reason: str) -> Decision:
        return self._decision(name, ESCAPE, reason)

    def press_key(self, name: str, *, reason: str) -> Decision:
        return self._decision(name, KEY, reason)

    def press_hotkey(self, name: str, *, reason: str) -> Decision:
        return self._decision(name, HOTKEY, reason)

    def type_text(self, name: str, *, reason: str) -> Decision:
        return self._decision(name, TEXT, reason)
