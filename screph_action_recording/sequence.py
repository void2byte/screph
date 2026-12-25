"""Which frames an action recording takes and how each of them belongs to an action."""

from __future__ import annotations

from collections import OrderedDict, deque
from dataclasses import dataclass, field, replace
import logging

from .events import (
    UserActionEvent, is_command_modifier_key, is_enter_key, is_modifier_key, is_text_key,
    normalize_key_name,
)

logger = logging.getLogger(__name__)

_RING_SIZE = 3
_REUSABLE_FRAMES = 8
_WHEEL_PAUSE_MS = 300
# A picture composed this soon after a press cannot show the reaction to it yet.
_REACTION_MS = 12
_NEVER = -10**9


@dataclass(frozen=True)
class TakenFrame:
    """One picture of the recorded window or screen."""

    image: object
    metadata: dict = field(default_factory=dict)
    # Recording time at which this picture appeared on screen, when the source knows it.
    content_ms: int | None = None
    # Equal keys mean the same picture: it is stored once and referred to by every phase.
    key: object = None


@dataclass
class _Held:
    """A frame kept in memory until the recording knows what its event was."""

    frame: TakenFrame
    elapsed_ms: int

    @property
    def content_ms(self) -> int:
        content = self.frame.content_ms
        return self.elapsed_ms if content is None else min(content, self.elapsed_ms)


@dataclass
class _Press:
    event: UserActionEvent
    held: _Held | None
    elapsed_ms: int
    before: _Held | None


@dataclass
class _Scroll:
    """Notches of the wheel that follow each other are one action."""

    first: UserActionEvent
    last: UserActionEvent
    before: _Held | None
    delta: int
    notches: int


class ActionSequence:
    """Turns input events into actions and photographs each action before, during and after it.

    The owner supplies the ports and calls every method on one thread:

    * ``options()`` returns the current rules, an object with the fields of ``RecordingOptions``;
    * ``grab()`` returns a ``TakenFrame``, or None while there is nothing to photograph;
    * ``store(frame)`` keeps a frame and returns its index and storage state;
    * ``elapsed_ms()`` is the recording clock;
    * ``later(delay_ms, callback)`` runs the callback on the same thread after the delay.

    ``on_event`` and ``on_record`` receive the rows of ``action_events.jsonl`` and
    ``action_frame_index.jsonl``. They may add fields to a row before it is written.
    """

    def __init__(self, options, *, grab, store, elapsed_ms, later, on_event, on_record,
                 on_error=None, region=None):
        self._options = options
        self._take = grab
        self._store = store
        self._elapsed_ms = elapsed_ms
        self._later = later
        self._on_event = on_event
        self._on_record = on_record
        self._on_error = on_error or (lambda _stage, _error: None)
        self._region = region or frame_region
        self._generation = 0
        self._snapshots = 0
        self.reset()

    # Life cycle

    def reset(self) -> None:
        """Forget everything about the previous recording."""
        self.cancel_delayed()
        self._snapshots = 0
        self._last_action_frame_ms = _NEVER
        self._previous_after: dict | None = None
        self._stored: OrderedDict = OrderedDict()
        self.ring: deque[_Held] = deque(maxlen=_RING_SIZE)
        self._presses: dict[tuple[str, str], _Press] = {}
        self._scroll: _Scroll | None = None
        self._active_keys: set[str] = set()
        self._swallowed_keys: set[str] = set()
        self._clear_text()
        self._swallow_enter_up = False

    def cancel_delayed(self) -> None:
        """Drop the "after" frames that are still waiting for their moment."""
        self._generation += 1

    def flush(self, reason: str) -> None:
        """Write the actions that still wait for their continuation."""
        self._settle_scroll()
        self._flush_text(reason)
        self._settle_presses()

    def handle(self, event: UserActionEvent) -> None:
        if event.protected and self._command_held(event):
            event = replace(event, protected=False)
        try:
            if self._swallow(event) or self._handle_wheel(event):
                return
            self._settle_scroll()
            if self._handle_text(event) or self._handle_press(event):
                return
            self._settle_presses()
            self._record_action(event)
        finally:
            self._track_keys(event)

    def release_keys(self) -> None:
        """Forget which keys are held: their release may not be seen, for example after a pause."""
        self._active_keys.clear()
        self._swallowed_keys.clear()
        self._swallow_enter_up = False

    # Frames

    def ring_tick(self) -> None:
        """Read one more frame that may become the "before" frame of the next action."""
        try:
            held = self._grab()
        except Exception:
            logger.debug("Reading a before-frame failed", exc_info=True)
            return
        if held is not None:
            self.ring.append(held)

    def phase_frame(self, phase: str, event: UserActionEvent | None = None) -> dict | None:
        """Take a frame now and record it as this phase of the event."""
        try:
            held = self._grab()
        except Exception as exc:
            logger.exception("Taking a frame of an action failed")
            self._on_error("capture", exc)
            return None
        if held is None:
            return None
        return self._add_frame(
            held, phase=phase, event=event,
            event_type=event.type if event else phase,
            time_ms=event.time_ms if event else held.elapsed_ms,
        )

    def snapshot(self, frame: TakenFrame | None = None, *, time_ms: int | None = None,
                 event_type: str = "snapshot", **details) -> dict | None:
        """Add a frame the user asked for, at its own place between the actions."""
        self.flush("snapshot")
        try:
            held = self._grab() if frame is None else _Held(frame, self._elapsed_ms())
        except Exception as exc:
            logger.exception("Taking a requested frame failed")
            self._on_error("capture", exc)
            return None
        if held is None:
            return None
        self._snapshots += 1
        moment = held.elapsed_ms if time_ms is None else int(time_ms)
        event = UserActionEvent(
            event_id=f"snp_{self._snapshots:06d}", action_id=f"snp_{self._snapshots:06d}",
            type=event_type, time_ms=moment, time_seconds=round(moment / 1000, 3), source="request",
        )
        self._on_event({**event.to_dict(), **details})
        return self._add_frame(held, phase="snapshot", event=event, event_type=event_type,
                               time_ms=moment, source="screen_snapshot")

    def leave_out(self, event: UserActionEvent) -> None:
        """This key completes a command: neither it nor the keys held with it are an action."""
        self._track_keys(event)
        self.forget_combination()

    def forget_combination(self) -> None:
        """The keys held now belong to a command of the recorder, not to the recorded program."""
        names = set(self._active_keys)
        for kind, name in list(self._presses):
            if kind == "key" and name in names:
                del self._presses[(kind, name)]
        self._swallowed_keys |= names

    def _grab(self) -> _Held | None:
        frame = self._take()
        return None if frame is None else _Held(frame, self._elapsed_ms())

    def _quiet_grab(self) -> _Held | None:
        """A frame held for later: without it the action is still recorded."""
        try:
            return self._grab()
        except Exception:
            logger.debug("Taking a frame to hold failed", exc_info=True)
            return None

    def _add_frame(self, held: _Held, *, phase, event, event_type, time_ms, source="screen",
                   stage="capture", latency_ms=None, **extra) -> dict | None:
        frame = held.frame
        try:
            known = self._stored.get(frame.key) if frame.key is not None else None
            if known is None:
                index, state = self._store(frame)
                record = {"frame_index": index, "frame_id": f"frm_{index + 1:06d}"}
            else:
                record, state = dict(known), {}
            record.update({
                "action_id": event.action_id if event else "",
                "event_id": event.event_id if event else "",
                "phase": phase,
                "event_type": event_type,
                "time_ms": int(time_ms),
                "capture_elapsed_ms": int(held.elapsed_ms),
                "capture_latency_ms": (max(0, held.elapsed_ms - int(time_ms)) if event else 0)
                if latency_ms is None else latency_ms,
                "source": source,
                "storage_mode": "automatic",
                "physical_capture": known is None,
                **extra,
            })
            for name, key in (("path", "path"), ("disk_save_status", "status"),
                              ("disk_save_error", "error")):
                if state.get(key):
                    record[name] = state[key]
            region = self._region(frame.metadata)
            if region:
                record["region"] = region
                if event is not None and event.x is not None and event.y is not None:
                    record["pointer"] = {"x": event.x - region["x"], "y": event.y - region["y"]}
            if known is None and frame.key is not None:
                self._remember(frame.key, record)
            self._on_record(record)
            return record
        except Exception as exc:
            logger.exception("Storing a frame of an action failed")
            self._on_error(stage, exc)
            return None

    def _remember(self, key, record: dict) -> None:
        kept = {name: record[name] for name in ("frame_index", "frame_id", "path", "disk_save_status")
                if name in record}
        self._stored[key] = {**kept, **_derived_from(record)}
        while len(self._stored) > _REUSABLE_FRAMES:
            self._stored.popitem(last=False)

    # Actions

    def _record_action(self, event: UserActionEvent, *, payload: dict | None = None,
                       press: _Press | None = None) -> None:
        self._on_event(dict(payload or event.to_dict()))
        if not self._should_photograph(event):
            return
        self._add_before(event, press)
        self.phase_frame("action", event)
        delay_ms = max(0, int(self._options().capture_after_delay_ms))
        if not delay_ms:
            self._after(event, self._generation)
            return
        generation = self._generation
        self._later(delay_ms, lambda: self._after(event, generation))

    def _after(self, event: UserActionEvent, generation: int) -> None:
        if generation != self._generation:
            return
        record = self.phase_frame("after", event)
        if record is not None:
            self._previous_after = record

    def _should_photograph(self, event: UserActionEvent, *, elapsed_ms: int | None = None) -> bool:
        if not self._photographs(event):
            return False
        elapsed_ms = self._elapsed_ms() if elapsed_ms is None else int(elapsed_ms)
        gap = max(0, int(self._options().min_ms_between_action_frames))
        if elapsed_ms - self._last_action_frame_ms < gap:
            return False
        self._last_action_frame_ms = elapsed_ms
        return True

    def _photographs(self, event: UserActionEvent) -> bool:
        options = self._options()
        return bool({
            "mouse_button_down": options.capture_on_mouse_down,
            "mouse_button_up": options.capture_on_mouse_up,
            "mouse_click": options.capture_on_mouse_click,
            "key_down": options.capture_on_key_down,
            "key_up": options.capture_on_key_up,
            "key_click": options.capture_on_key_click,
        }.get(event.type, False))

    # The wheel

    def _handle_wheel(self, event: UserActionEvent) -> bool:
        if event.type != "mouse_wheel":
            return False
        delta, scroll = int(event.delta or 0), self._scroll
        if scroll is not None and (event.axis != scroll.first.axis or (delta > 0) != (scroll.delta > 0)):
            self._settle_scroll()
            scroll = None
        if scroll is not None:
            scroll.last, scroll.delta, scroll.notches = event, scroll.delta + delta, scroll.notches + 1
            return True
        self._flush_text("mouse_wheel", event)
        self._settle_presses()
        ring = self._options().capture_before_strategy == "ring_buffer"
        self._scroll = scroll = _Scroll(
            event, event, self._last_before(event.time_ms, self._quiet_grab()) if ring else None, delta, 1)
        self._later(_WHEEL_PAUSE_MS, lambda: self._check_scroll(scroll))
        return True

    def _check_scroll(self, scroll: _Scroll) -> None:
        if scroll is not self._scroll:
            return
        quiet_ms = self._elapsed_ms() - scroll.last.time_ms
        if quiet_ms >= _WHEEL_PAUSE_MS:
            self._settle_scroll()
        else:
            self._later(_WHEEL_PAUSE_MS - quiet_ms, lambda: self._check_scroll(scroll))

    def _settle_scroll(self) -> None:
        scroll, self._scroll = self._scroll, None
        if scroll is None:
            return
        event = replace(scroll.first, delta=scroll.delta)
        self._on_event({**event.to_dict(), "wheel_event_count": scroll.notches,
                        "time_range_ms": [scroll.first.time_ms, scroll.last.time_ms]})
        self._add_before(event, _Press(scroll.first, None, scroll.first.time_ms, scroll.before))
        self._after(event, self._generation)

    # The "before" frame

    def _add_before(self, event: UserActionEvent, press: _Press | None) -> None:
        strategy = self._options().capture_before_strategy
        if strategy == "previous_after":
            self._add_previous_after(event)
        elif strategy == "ring_buffer":
            pressed_ms = press.event.time_ms if press else event.time_ms
            held = press.before if press else self._last_before(pressed_ms)
            if held is None:
                self._add_previous_after(event, reason=self._missing_before_reason(pressed_ms))
                return
            self._add_frame(
                held, phase="before", event=event, event_type=event.type, time_ms=event.time_ms,
                source="screen_ring_buffer", latency_ms=0,
                ring_buffer_age_ms=max(0, int(pressed_ms) - held.elapsed_ms),
                ring_buffer_captured_elapsed_ms=held.elapsed_ms,
            )

    def _last_before(self, pressed_ms: int, candidate: _Held | None = None) -> _Held | None:
        """The newest picture that was on screen before the press.

        ``candidate`` is the frame taken in response to the press: the program usually needs a few
        frames to react, so it often still shows the state before the action.
        """
        if candidate is not None and candidate.content_ms <= pressed_ms + _REACTION_MS:
            return candidate
        eligible = [item for item in self.ring if item.content_ms <= pressed_ms]
        if not eligible:
            return None
        newest = eligible[-1]
        max_age_ms = max(0, int(self._options().ring_buffer_max_age_ms))
        if max_age_ms and pressed_ms - newest.elapsed_ms > max_age_ms:
            return None
        return newest

    def _missing_before_reason(self, pressed_ms: int) -> str:
        if not self.ring:
            return "ring_buffer_empty"
        max_age_ms = max(0, int(self._options().ring_buffer_max_age_ms))
        if max_age_ms and pressed_ms - self.ring[-1].elapsed_ms > max_age_ms:
            return "ring_buffer_stale"
        return "ring_buffer_no_eligible_frame"

    def _add_previous_after(self, event: UserActionEvent, *, reason: str = "") -> None:
        previous = self._previous_after
        if previous is None:
            return
        record = {
            **previous,
            "action_id": event.action_id,
            "event_id": event.event_id,
            "phase": "before",
            "event_type": event.type,
            "time_ms": event.time_ms,
            "capture_latency_ms": 0,
            "physical_capture": False,
            **_derived_from(previous),
        }
        record.pop("pointer", None)
        if reason:
            record["before_fallback_reason"] = reason
        self._on_record(record)

    # Clicks and key presses

    def _handle_press(self, event: UserActionEvent) -> bool:
        mouse = event.type in {"mouse_button_down", "mouse_button_up"}
        if not mouse and event.type not in {"key_down", "key_up"}:
            return False
        options = self._options()
        kind = "mouse" if mouse else "key"
        if not (options.classify_mouse_clicks if mouse else options.classify_key_clicks):
            self._settle_presses(only=kind)
            return False
        name = (str(event.button or "unknown").strip().lower() if mouse
                else normalize_key_name(event.key))
        if not name:
            return False
        key = (kind, name)

        if event.type.endswith("_down"):
            # Ctrl, Alt and Win wait together for the key that completes the combination.
            self._settle_presses(keep=key, keep_modifiers=not mouse and is_command_modifier_key(event.key))
            press = self._presses.pop(key, None)
            if press is not None:
                if not mouse and options.group_key_repeats and name in self._active_keys:
                    self._presses[key] = press
                    return True
                self._settle_press(press)
            self._presses[key] = self._hold_press(event)
            return True

        press = self._presses.pop(key, None)
        if press is None:
            return False
        duration_ms = max(0, int(event.time_ms) - int(press.event.time_ms))
        limit_ms = max(1, int(options.mouse_click_max_duration_ms if mouse
                              else options.key_click_max_duration_ms))
        if duration_ms > limit_ms:
            self._settle_press(press)
            return False
        click, payload = _click(press.event, event, "mouse_click" if mouse else "key_click", duration_ms)
        self._record_action(click, payload=payload, press=press)
        return True

    def _hold_press(self, event: UserActionEvent) -> _Press:
        # The "before" frame is chosen now: by the release the ring would already show the reaction.
        elapsed_ms = self._elapsed_ms()
        held = self._quiet_grab() if self._photographs(event) else None
        ring = self._options().capture_before_strategy == "ring_buffer"
        return _Press(event, held, elapsed_ms, self._last_before(event.time_ms, held) if ring else None)

    def _settle_presses(self, *, keep=None, keep_modifiers=False, only=None) -> None:
        """Presses that did not end as a short click are recorded as presses, in their order."""
        settled = [
            key for key, press in self._presses.items()
            if key != keep and (only is None or key[0] == only)
            and not (keep_modifiers and key[0] == "key" and is_command_modifier_key(press.event.key))
        ]
        presses = sorted((self._presses.pop(key) for key in settled), key=lambda p: int(p.event.time_ms))
        for press in presses:
            # Ctrl, Alt or Win of a combination is not an action of its own: no frames for it.
            self._settle_press(press, photograph=not is_command_modifier_key(press.event.key))

    def _settle_press(self, press: _Press, *, photograph: bool = True) -> None:
        event = press.event
        self._on_event(event.to_dict())
        if not photograph or not self._should_photograph(event, elapsed_ms=press.elapsed_ms):
            return
        self._add_before(event, press)
        if press.held is not None:
            self._add_frame(press.held, phase="action", event=event, event_type=event.type,
                            time_ms=event.time_ms, source="screen_deferred_press", stage="press")

    # Text

    def _handle_text(self, event: UserActionEvent) -> bool:
        pending = bool(self._text_events)
        typed = event.type == "key_down" and not self._command_held(event) and is_text_key(event.key)
        if pending and typed and event.protected != self._text_events[0].protected:
            self._flush_text("interrupted", event)
            pending = False
        if not self._options().group_text_input and not event.protected:
            if pending:
                self._flush_text("settings_disabled", event)
            return False

        if self._swallow_enter_up and event.type == "key_up" and is_enter_key(event.key):
            self._swallow_enter_up = False
            return True
        if event.type == "key_down" and is_enter_key(event.key):
            if not pending:
                return False
            self._flush_text("enter", event)
            self._swallow_enter_up = True
            return True
        if event.type in {"mouse_button_down", "mouse_button_up"}:
            if pending:
                self._flush_text("mouse_click", event)
            return False
        if event.type in {"key_down", "key_up"} and is_modifier_key(event.key):
            return pending
        if pending and event.type == "key_up":
            return True
        if typed:
            self._add_text_key(event)
            return True
        if pending:
            self._flush_text("interrupted", event)
        return False

    def _add_text_key(self, event: UserActionEvent) -> None:
        if self._options().group_key_repeats and normalize_key_name(event.key) in self._active_keys:
            return
        self._text_events.append(event)
        if len(self._text_events) == 1:
            self._text_before = (self._last_before(event.time_ms)
                                 if self._options().capture_before_strategy == "ring_buffer" else None)
            self._text_start = self._quiet_grab()
        elif len(self._text_events) == 2 and self._text_middle is None:
            self._text_middle = (event, self._quiet_grab())
        elif not self._text_middle_late:
            wait_ms = max(0, int(self._options().capture_state_change_delay_ms))
            if wait_ms and event.time_ms - self._text_events[0].time_ms >= wait_ms:
                held = self._quiet_grab()
                if held is not None:
                    self._text_middle, self._text_middle_late = (event, held), True

    def _flush_text(self, reason: str, commit: UserActionEvent | None = None) -> None:
        events = self._text_events
        if not events:
            return
        first, last, protected = events[0], events[-1], events[0].protected
        source_ids = [event.event_id for event in (*events, *([commit] if commit else ()))
                      if event.event_id]
        payload = {
            **first.to_dict(),
            "type": "text_input",
            "key": None,
            "time_range_ms": [int(first.time_ms), int((commit or last).time_ms)],
            "text_input_event_count": len(events),
            "text_input_commit_reason": reason or "unknown",
            "source_event_ids": source_ids,
        }
        payload.pop("modifiers", None)
        if protected:
            # The number of keys is the length of the password.
            del payload["text_input_event_count"], payload["source_event_ids"]
        if commit is not None:
            payload["commit_event_id"] = commit.event_id
            payload["commit_event_type"] = commit.type
        self._on_event(payload)

        plan = [("before", "start", first, self._text_before or self._text_start)]
        if self._text_middle is not None:
            plan.append(("action", "middle", *self._text_middle))
        plan.append(("after", "end", commit or last, self._quiet_grab()))
        details = {} if protected else {"text_input_event_count": len(events)}
        for phase, text_phase, moment, held in plan:
            if held is None:
                continue
            record = self._add_frame(
                held, phase=phase, event=first, event_type="text_input", time_ms=moment.time_ms,
                source="screen_deferred_text_input", stage="text", latency_ms=0,
                text_input_phase=text_phase, text_input_commit_reason=payload["text_input_commit_reason"],
                **details,
            )
            if record is not None:
                self._previous_after = record
        self._last_action_frame_ms = self._elapsed_ms()
        self._clear_text()

    def _clear_text(self) -> None:
        self._text_events: list[UserActionEvent] = []
        self._text_before: _Held | None = None
        self._text_start: _Held | None = None
        self._text_middle: tuple[UserActionEvent, _Held | None] | None = None
        self._text_middle_late = False

    @property
    def typing(self) -> bool:
        """Text is being typed and waits for its end."""
        return bool(self._text_events)

    # Keyboard state

    def _command_held(self, event: UserActionEvent) -> bool:
        """Whether a key pressed now is a command and not text."""
        if self._types_with_alt_gr():
            return False
        held = self._active_keys if event.modifiers is None else event.modifiers
        return any(is_command_modifier_key(name) for name in held)

    def _types_with_alt_gr(self) -> bool:
        """The right Alt of many layouts is reported together with Ctrl and types characters."""
        return {"rightalt", "leftctrl"} <= self._active_keys

    def _swallow(self, event: UserActionEvent) -> bool:
        name = normalize_key_name(event.key)
        if event.type not in {"key_down", "key_up"} or name not in self._swallowed_keys:
            return False
        if event.type == "key_up":
            self._swallowed_keys.discard(name)
            return True
        # The key was released unseen and is pressed again: it belongs to the program now.
        if name not in self._active_keys:
            self._swallowed_keys.discard(name)
            return False
        return True

    def _track_keys(self, event: UserActionEvent) -> None:
        name = normalize_key_name(event.key)
        if not name:
            return
        if event.type == "key_down":
            self._active_keys.add(name)
        elif event.type == "key_up":
            self._active_keys.discard(name)

    def held_keys(self) -> frozenset[str]:
        return frozenset(self._active_keys)


def _click(press: UserActionEvent, release: UserActionEvent, event_type: str, duration_ms: int):
    click = UserActionEvent(
        event_id=press.event_id, action_id=press.action_id, type=event_type,
        time_ms=release.time_ms, time_seconds=release.time_seconds,
        source=release.source or press.source,
        button=release.button or press.button, key=release.key or press.key,
        x=release.x if release.x is not None else press.x,
        y=release.y if release.y is not None else press.y,
        origin=press.origin, protected=press.protected,
    )
    return click, {
        **click.to_dict(),
        "duration_ms": int(duration_ms),
        "press_event_id": press.event_id,
        "release_event_id": release.event_id,
        "press_event_type": press.type,
        "release_event_type": release.type,
        "source_event_ids": [item for item in (press.event_id, release.event_id) if item],
    }


def _derived_from(record: dict) -> dict:
    return {
        "derived_from_frame_index": record.get("frame_index"),
        "derived_from_frame_id": record.get("frame_id", ""),
        "derived_from_action_id": record.get("action_id", ""),
        "derived_from_event_id": record.get("event_id", ""),
        "derived_from_phase": record.get("phase", ""),
    }


def frame_region(metadata: dict) -> dict:
    """The physical screen rectangle a frame shows."""
    target = metadata.get("capture_target") or {}
    rect = target.get("rect") or {}
    if target.get("coordinate_space") != "screen_physical_px" or not rect:
        return {}
    return {"x": int(rect["x"]), "y": int(rect["y"]), "width": int(rect["w"]), "height": int(rect["h"])}
