"""Versioned cooperative-control state for one GUI automation process.

The file is a local cancellation channel alongside execution-control
acknowledgements. Automation Manager owns the writer; the typed GUI session
consumes a stop request.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional

GUI_CONTROL_STATE_ROLE = "gui_automation_control_state"
GUI_CONTROL_STATE_VERSION = 1
MAX_GUI_CONTROL_STATE_BYTES = 16_384

logger = logging.getLogger("gui_automation.control_state")


class GuiControlStateError(ValueError):
    """The cooperative-control file is malformed or belongs to another run."""


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise GuiControlStateError(f"{field} must be a non-empty string")
    return value.strip()


def _non_negative_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise GuiControlStateError(f"{field} must be a non-negative integer")
    return value


@dataclass(frozen=True, slots=True)
class GuiInputControlState:
    run_id: str
    session_id: str
    revision: int
    stop_requested: bool
    paused: bool
    speed_factor: float
    updated_at_ns: int
    role: str = GUI_CONTROL_STATE_ROLE
    version: int = GUI_CONTROL_STATE_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "run_id", _required_text(self.run_id, "run_id"))
        object.__setattr__(
            self,
            "session_id",
            _required_text(self.session_id, "session_id"),
        )
        object.__setattr__(
            self,
            "revision",
            _non_negative_int(self.revision, "revision"),
        )
        object.__setattr__(
            self,
            "updated_at_ns",
            _non_negative_int(self.updated_at_ns, "updated_at_ns"),
        )
        if not isinstance(self.stop_requested, bool):
            raise GuiControlStateError("stop_requested must be a boolean")
        if not isinstance(self.paused, bool):
            raise GuiControlStateError("paused must be a boolean")
        speed = float(self.speed_factor)
        if not math.isfinite(speed) or speed <= 0:
            raise GuiControlStateError("speed_factor must be finite and positive")
        object.__setattr__(self, "speed_factor", speed)
        normalized_role = _required_text(self.role, "json_role")
        object.__setattr__(self, "role", normalized_role)
        if normalized_role != GUI_CONTROL_STATE_ROLE:
            raise GuiControlStateError(f"unsupported control-state role: {self.role!r}")
        if isinstance(self.version, bool) or not isinstance(self.version, int):
            raise GuiControlStateError("version must be an integer")
        if self.version != GUI_CONTROL_STATE_VERSION:
            raise GuiControlStateError(
                f"unsupported control-state version: {self.version!r}"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "json_role": self.role,
            "version": self.version,
            "run_id": self.run_id,
            "session_id": self.session_id,
            "revision": self.revision,
            "stop_requested": self.stop_requested,
            "paused": self.paused,
            "speed_factor": self.speed_factor,
            "updated_at_ns": self.updated_at_ns,
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "GuiInputControlState":
        if not isinstance(value, Mapping):
            raise GuiControlStateError("control state must be a JSON object")
        try:
            return cls(
                role=value["json_role"],
                version=value["version"],
                run_id=value["run_id"],
                session_id=value["session_id"],
                revision=value["revision"],
                stop_requested=value["stop_requested"],
                paused=value["paused"],
                speed_factor=value["speed_factor"],
                updated_at_ns=value["updated_at_ns"],
            )
        except KeyError as exc:
            raise GuiControlStateError(
                f"control state is missing {exc.args[0]!r}"
            ) from exc


class GuiControlStateReader:
    """Read and cache a control file addressed to one exact run/session."""

    def __init__(
        self,
        path: Path,
        *,
        run_id: str,
        session_id: str,
    ):
        self.path = Path(path).expanduser().resolve(strict=False)
        self.run_id = _required_text(run_id, "run_id")
        self.session_id = _required_text(session_id, "session_id")
        self._signature: Optional[tuple[int, int, int, int]] = None
        self._state: Optional[GuiInputControlState] = None
        self._reported_bad_signature: Optional[tuple[int, int, int, int]] = None
        self._lock = threading.RLock()

    @classmethod
    def from_environment(cls) -> Optional["GuiControlStateReader"]:
        raw_path = os.getenv("AM_CONTROL_FILE", "").strip()
        run_id = os.getenv("AM_GUI_RUN_ID", "").strip()
        session_id = os.getenv("AM_GUI_SESSION_ID", "").strip()
        if not raw_path or not run_id or not session_id:
            return None
        return cls(Path(raw_path), run_id=run_id, session_id=session_id)

    def read(self) -> Optional[GuiInputControlState]:
        try:
            stat = self.path.stat()
        except OSError:
            with self._lock:
                return self._state
        signature = (
            stat.st_mtime_ns,
            stat.st_ctime_ns,
            stat.st_size,
            stat.st_ino,
        )
        with self._lock:
            if signature == self._signature:
                return self._state
        if stat.st_size < 1 or stat.st_size > MAX_GUI_CONTROL_STATE_BYTES:
            raise GuiControlStateError(
                f"control state size is outside 1..{MAX_GUI_CONTROL_STATE_BYTES} bytes"
            )
        try:
            raw = self.path.read_bytes()
        except OSError as exc:
            raise GuiControlStateError(f"cannot read control state: {exc}") from exc
        if len(raw) > MAX_GUI_CONTROL_STATE_BYTES:
            raise GuiControlStateError("control state grew beyond the size limit")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise GuiControlStateError(f"invalid control-state JSON: {exc}") from exc
        state = GuiInputControlState.from_mapping(payload)
        if state.run_id != self.run_id or state.session_id != self.session_id:
            raise GuiControlStateError(
                "control state belongs to another GUI run or session"
            )
        with self._lock:
            previous = self._state
            if previous is not None and state.revision < previous.revision:
                raise GuiControlStateError("control-state revision moved backwards")
            if (
                previous is not None
                and state.revision == previous.revision
                and state != previous
            ):
                raise GuiControlStateError(
                    "control state changed without a new revision"
                )
            self._signature = signature
            self._state = state
            self._reported_bad_signature = None
            return state

    def stop_requested(self) -> bool:
        try:
            state = self.read()
        except GuiControlStateError as exc:
            try:
                stat = self.path.stat()
                signature = (
                    stat.st_mtime_ns,
                    stat.st_ctime_ns,
                    stat.st_size,
                    stat.st_ino,
                )
            except OSError:
                signature = None
            with self._lock:
                if signature != self._reported_bad_signature:
                    logger.warning("Ignoring invalid GUI control state: %s", exc)
                    self._reported_bad_signature = signature
                state = self._state
        return bool(state and state.stop_requested)


__all__ = [
    "GUI_CONTROL_STATE_ROLE",
    "GUI_CONTROL_STATE_VERSION",
    "MAX_GUI_CONTROL_STATE_BYTES",
    "GuiControlStateError",
    "GuiControlStateReader",
    "GuiInputControlState",
]
