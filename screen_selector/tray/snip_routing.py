"""Which Selector window takes a screen snip when several Screph instances run.

The global shortcut is observed passively, so every running instance sees the
same key press. One of them decides for all with this rule: the window the
user worked in during the last seconds takes the snip when its timeline has a
place for it; otherwise the user is asked. This module is the rule and the
description of a window; it has no Qt and no transport.
"""

from __future__ import annotations

from dataclasses import dataclass, field

RECENT_USE_SECONDS = 15.0
DIRECT, CHOOSE, OPEN = "direct", "choose", "open"
_TEXT_LIMIT, _LIST_LIMIT = 200, 5


def _text(value, limit=_TEXT_LIMIT) -> str:
    return " ".join(str(value or "").split())[:limit]


def _number(value, *, lowest=0.0):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value == value and value >= lowest else None


def _texts(value) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(text for text in (_text(item) for item in value[:_LIST_LIMIT]) if text)


@dataclass(frozen=True)
class SnipWindowState:
    """One Screph instance as a destination of a snip."""

    pid: int
    endpoint: str = ""  # the peer to ask; empty for the deciding process itself
    selector_open: bool = False
    project: str = ""  # the project's name; empty for an unsaved project
    project_location: str = ""  # the folder that tells same-named projects apart
    active: bool = False  # the Selector has the keyboard focus now
    seconds_since_use: float | None = None  # since the Selector lost the focus; None: never used
    frame_count: int = 0
    current_frame: int | None = None
    cursor_accent: str = ""  # "frame", "gap" or "" without a cursor
    cursor_gap: int | None = None
    snip_active: bool = False
    records_actions: bool = False  # user actions are being recorded into its timeline
    agent_in_use: bool = False
    agent_clients: tuple[str, ...] = field(default_factory=tuple)
    agent_objectives: tuple[str, ...] = field(default_factory=tuple)

    @property
    def timeline_ready(self) -> bool:
        """The timeline names a place: a timeline with frames always has a frame or a boundary chosen."""
        return self.frame_count > 0

    def used_within(self, seconds: float) -> bool:
        return self.active or (self.seconds_since_use is not None and self.seconds_since_use <= seconds)

    @property
    def use_rank(self) -> float:
        """Smaller is more recent; a window that was never used comes last."""
        if self.active:
            return -1.0
        return float("inf") if self.seconds_since_use is None else self.seconds_since_use

    def to_dict(self) -> dict:
        return {
            "pid": self.pid, "selector_open": self.selector_open, "project": self.project,
            "project_location": self.project_location, "active": self.active,
            "seconds_since_use": self.seconds_since_use, "frame_count": self.frame_count,
            "current_frame": self.current_frame, "cursor_accent": self.cursor_accent,
            "cursor_gap": self.cursor_gap, "snip_active": self.snip_active,
            "records_actions": self.records_actions,
            "agent_in_use": self.agent_in_use, "agent_clients": list(self.agent_clients),
            "agent_objectives": list(self.agent_objectives),
        }

    @classmethod
    def from_dict(cls, value, *, endpoint: str = "") -> "SnipWindowState | None":
        """A peer's answer, read defensively: another version or a broken peer gives ``None``."""
        if not isinstance(value, dict):
            return None
        pid, frames = value.get("pid"), value.get("frame_count", 0)
        if type(pid) is not int or pid <= 0 or type(frames) is not int or frames < 0:
            return None
        current, gap = value.get("current_frame"), value.get("cursor_gap")
        accent = value.get("cursor_accent")
        return cls(
            pid=pid, endpoint=str(endpoint), selector_open=value.get("selector_open") is True,
            project=_text(value.get("project")), project_location=_text(value.get("project_location")),
            active=value.get("active") is True, seconds_since_use=_number(value.get("seconds_since_use")),
            frame_count=frames,
            current_frame=current if type(current) is int and 0 <= current < max(1, frames) else None,
            cursor_accent=accent if accent in {"frame", "gap"} else "",
            cursor_gap=gap if type(gap) is int and 0 <= gap <= frames else None,
            snip_active=value.get("snip_active") is True,
            records_actions=value.get("records_actions") is True,
            agent_in_use=value.get("agent_in_use") is True,
            agent_clients=_texts(value.get("agent_clients")),
            agent_objectives=_texts(value.get("agent_objectives")),
        )


@dataclass(frozen=True)
class SnipRoute:
    kind: str  # DIRECT: ``target`` takes the snip; CHOOSE: ask the user; OPEN: no window is open
    target: SnipWindowState | None = None
    candidates: tuple[SnipWindowState, ...] = ()
    preferred: SnipWindowState | None = None  # the row the question starts on


def choose_snip_route(states, *, recent_seconds: float = RECENT_USE_SECONDS, recording: bool = False) -> SnipRoute:
    """Apply the rule to the open Selector windows of all instances.

    A window that records user actions into its timeline takes the snip. With
    ``recording`` such a recording runs in a folder of its own: every window
    can pass the snip on, so there is nothing to ask the user about.
    """
    windows = sorted((state for state in states if state.selector_open),
                     key=lambda state: (state.use_rank, state.pid))
    if not windows:
        return SnipRoute(OPEN)
    picking = next((state for state in windows if state.snip_active), None)
    if picking is not None:
        return SnipRoute(DIRECT, picking, tuple(windows), picking)  # the pick in progress keeps the keys
    recorder = next((state for state in windows if state.records_actions), None)
    if recorder is not None:
        return SnipRoute(DIRECT, recorder, tuple(windows), recorder)
    if len(windows) == 1 or recording:
        return SnipRoute(DIRECT, windows[0], tuple(windows), windows[0])
    recent = [state for state in windows if state.used_within(recent_seconds) and state.timeline_ready]
    if recent:
        return SnipRoute(DIRECT, recent[0], tuple(windows), recent[0])
    return SnipRoute(CHOOSE, None, tuple(windows), windows[0])


__all__ = ["CHOOSE", "DIRECT", "OPEN", "RECENT_USE_SECONDS", "SnipRoute", "SnipWindowState",
           "choose_snip_route"]
