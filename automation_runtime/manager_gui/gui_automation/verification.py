"""Compose input with an explicit observed postcondition in the final program."""

from dataclasses import dataclass
from enum import Enum
import math
import time
from uuid import uuid4

from screph_input.actuation import ActuationMode, gui_actuator_scope
from screph_input.session import GuiAutomationCancelled


class ActionStatus(str, Enum):
    SENT = "sent"
    CONFIRMED = "confirmed"
    UNCONFIRMED = "unconfirmed"
    NOT_PERFORMED = "not_performed"
    RECORDED = "recorded"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ActionResult:
    action_id: str
    status: ActionStatus
    elapsed_seconds: float
    observations: int = 0
    detail: str = ""

    @property
    def confirmed(self) -> bool:
        return self.status is ActionStatus.CONFIRMED

    def __bool__(self) -> bool:
        return self.confirmed


def run_verified_action(bot, action, postcondition=None, *, timeout=5.0, interval=0.1) -> ActionResult:
    """Run an action once, then observe; never repeat input on a missing ACK.

Callbacks are ordinary program code. An action returning False means that its
precondition was not met. A void action returning None is considered dispatched.
A transport exception is an unknown outcome, not permission to retry. Recorded
execution records the action and never claims to confirm real input.
"""
    timeout, interval = float(timeout), float(interval)
    if not math.isfinite(timeout) or timeout < 0 or not math.isfinite(interval) or interval <= 0:
        raise ValueError("Verification requires a finite nonnegative timeout and positive interval")
    if not callable(action) or (postcondition is not None and not callable(postcondition)):
        raise TypeError("Action and postcondition must be callables")
    action_id, start = str(uuid4()), time.monotonic()
    observations = 0

    def result(status, detail=""):
        return ActionResult(action_id, status, time.monotonic() - start, observations, detail)

    try:
        bot.session.raise_if_cancelled()
        if bot.actuation_mode is ActuationMode.DISABLED:
            return result(ActionStatus.NOT_PERFORMED, "Input is disabled")
        recorded_before = len(bot._actuator.records) if bot.actuation_mode is ActuationMode.RECORD else 0
        # A callback may use the same module-level functions as ordinary
        # generated code. Keep them on this controller's record/live owner.
        with gui_actuator_scope(bot._actuator):
            dispatched = action()
        if bot.actuation_mode is ActuationMode.RECORD:
            if len(bot._actuator.records) > recorded_before:
                return result(ActionStatus.RECORDED)
            return result(ActionStatus.NOT_PERFORMED, "No input was recorded")
        if dispatched is False:
            return result(ActionStatus.NOT_PERFORMED, "Action precondition was not met")
        bot.session.raise_if_cancelled()
        if postcondition is None:
            return result(ActionStatus.SENT)
        deadline = time.monotonic() + timeout
        while True:
            bot.session.raise_if_cancelled()
            observations += 1
            with gui_actuator_scope(bot._actuator):
                confirmed = postcondition()
            bot.session.raise_if_cancelled()
            if confirmed:
                return result(ActionStatus.CONFIRMED)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return result(ActionStatus.UNCONFIRMED, "Expected state was not observed before timeout")
            bot.wait(min(interval, remaining))
    except GuiAutomationCancelled as exc:
        return result(ActionStatus.CANCELLED, str(exc))
    except Exception as exc:
        return result(ActionStatus.UNKNOWN, str(exc))


def wait_click_and_verify_image(bot, template_name, expected_image, *, timeout=10.0,
                                verification_timeout=5.0, interval=0.1, **click_options):
    """Find/click once and confirm a caller-selected image using existing CV APIs."""
    from .core import wait_and_click_image

    return run_verified_action(
        bot,
        lambda: wait_and_click_image(bot, template_name, timeout=timeout,
                                     interval=interval, **click_options),
        lambda: bot.find_image(expected_image) is not None,
        timeout=verification_timeout,
        interval=interval,
    )
