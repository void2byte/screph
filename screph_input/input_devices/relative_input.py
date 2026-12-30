"""Shared input behaviour and held-state ownership, independent of transport/GUI."""
from __future__ import annotations

from collections import deque
from collections.abc import Sequence
import logging
import math
import random
import threading
import time
import sys
from pathlib import Path
from typing import TYPE_CHECKING
from screph_input.mouse_tracks import MouseTrack
from screph_input.settings import ALL_MONITORS_ID, DEFAULT_MOUSE_MOVE_DURATION, InputEmulationSettingsError, load_input_emulation_settings
from .capabilities import MODIFIER_SETTLE_S, InputCapabilities, nonnegative_seconds, positive_factor
from .errors import InputCancelled, InputEmulationError
from .pause import InputMotionInterrupted
from .track_preparation import check_track_file, track_file_signature
from screph_input.input_devices import desktop
from .protocol import (
    FLAG_MOVE,
    FLAG_CLICK_LEFT,
    FLAG_CLICK_RIGHT,
    FLAG_SCROLL,
    FLAG_KEYPRESS,
    FLAG_KEYRELEASE,
    FLAG_MOUSEPRESS,
    FLAG_MOUSERELEASE,
    MOUSE_LEFT,
    MOUSE_RIGHT,
    MOUSE_MIDDLE,
    MOVE_PRECISION_PX,
    HID_REPORT_MAX_MOVE_STEP,
    MOTION_MIN_INTERVAL_SECONDS,
    FREE_MOVE_MIN_INTERVAL_SECONDS,
    CURSOR_STABLE_SECONDS,
    MOVE_SETTLE_TIMEOUT_SECONDS,
    MOVE_OBSERVATION_POLL_SECONDS,
)
from .motion import (
    RecordedDragPath,
    ScreenMotionPlan,
    _PreparedTrack,
    _PreparedTrackDatabase,
    _confined_plan,
    _constrain_commands,
    _contains,
    _group_fits,
    _load_tracks,
    _motion_profile,
    _narrow_remaining_reports,
    _shared_monitor,
    _prepare_track_database,
    _project_prepared_track,
    _transform_track_points,
    _commands_from_points,
    _clamp_int16,
)
from screph_input.track_paths import bundled_tracks_path

if TYPE_CHECKING:
    from .windows_mouse_settings import TrajectoryTuningData

logger = logging.getLogger("InputEmulation")


def load_settings() -> dict:
    try:
        from screph_input.timeout_profile import effective_settings
        return effective_settings(load_input_emulation_settings(allow_missing=False))
    except InputEmulationSettingsError as exc:
        raise InputEmulationError(str(exc)) from exc


class RelativeInputEmulator:
    """Common actions; a concrete transport implements connection and reports."""

    capabilities = InputCapabilities()
    free_move_max_step = HID_REPORT_MAX_MOVE_STEP

    def __init__(self) -> None:
        self._settings_snapshot: dict | None = None
        self._cancel_event: threading.Event | None = None
        self._tracks: tuple[MouseTrack, ...] | None = None
        self._prepared_database: _PreparedTrackDatabase | None = None
        self._mouse_tracks_file = ""
        self._mouse_tracks_signature: tuple | None = None
        self._active_monitor_id = ALL_MONITORS_ID
        self._mouse_speed_factor = DEFAULT_MOUSE_MOVE_DURATION
        self._typing_speed_factor = 1.0
        self._replay_timeout_multiplier = 1.0
        self.last_movement_diagnostic = None
        self._movement_diagnostic = None
        self.movement_diagnostic_sequence = 0
        self._movement_diagnostics = deque(maxlen=16)
        self._runtime_settings_signature: tuple[str, float, float] | None = None
        self._windows_mouse_tuning: TrajectoryTuningData | None = None
        self._last_windows_mouse_warning_signature: tuple | None = None
        self._pressed_keys: set[int] = set()
        self._pressed_mouse_buttons: set[int] = set()

    def configure(self, settings: dict, *, cancel_event: threading.Event) -> None:
        self._settings_snapshot = dict(settings)
        self._cancel_event = cancel_event

    def _settings(self) -> dict:
        return dict(self._settings_snapshot) if self._settings_snapshot is not None else load_settings()

    def _check_cancelled(self) -> None:
        if self._cancel_event is not None and self._cancel_event.is_set():
            raise InputCancelled("Input operation was cancelled")
        from .emergency import check_input_dispatch
        check_input_dispatch()

    def _check_transport_command(self, flag: int) -> None:
        """For transports that check dispatch immediately before the native write."""
        if flag == FLAG_MOVE:
            # Stateless motion needs cancellation here and one full check at the write.
            self._checkpoint()
        elif flag not in (FLAG_KEYRELEASE, FLAG_MOUSERELEASE):
            # Keep the early guard before changes to held state. Releases must remain possible.
            self._check_cancelled()

    def _checkpoint(self) -> None:
        """Cooperative stop point between effects; no native presentation probe.

        Every effect is still admitted by the full dispatch check at its own
        boundary (_send_command or the transport write). Repeating that probe
        at each wait and observation of one trajectory sample only added
        several inter-process round trips per report.
        """
        if self._cancel_event is not None and self._cancel_event.is_set():
            raise InputCancelled("Input operation was cancelled")
        from .emergency import check_input_admission
        check_input_admission()

    def _wait(self, seconds: float) -> None:
        self._checkpoint()
        from .emergency import input_safety_coordinator
        input_safety_coordinator().wait(seconds, cancel_event=self._cancel_event)

    def validate_key(self, key: int | str) -> None:
        self._key_code(key)

    def validate_button(self, button: str) -> None:
        self.capabilities.require_button(button)

    def validate_target(self, x: int, y: int) -> None:
        self._apply_runtime_settings(self._settings())
        self._validate_global_target((x, y))

    def set_active_monitor(self, monitor_id: str) -> None:
        if not isinstance(monitor_id, str) or not monitor_id.strip():
            raise InputEmulationError(
                "Monitor selection must be a stable desktop display name or 'all', "
                f"got {monitor_id!r}"
            )
        monitor_id = monitor_id.strip()
        if monitor_id == ALL_MONITORS_ID:
            self._active_monitor_id = ALL_MONITORS_ID
            logger.info("Input input target guard set to the full virtual desktop")
            return

        monitors = self.list_monitors()
        monitor = next(
            (
                item
                for item in monitors
                if desktop.monitor_identity(str(item["id"])) == desktop.monitor_identity(monitor_id)
            ),
            None,
        )
        if monitor is None:
            raise InputEmulationError(
                f"Configured Input monitor is unavailable: {monitor_id!r}; "
                f"available={[item['id'] for item in monitors]!r}"
            )
        self._active_monitor_id = str(monitor["id"])
        logger.info(
            "Input input target guard set to monitor %s rect=%s",
            self._active_monitor_id,
            monitor["rect"],
        )

    def list_monitors(self) -> list[dict]:
        return desktop.list_monitors()

    def get_cursor_position(self) -> tuple[int, int]:
        return desktop.cursor_position()

    def move_to(self, x: int, y: int, *, avoid=None) -> bool:
        from .emergency import input_safety_coordinator
        from .thread_priority import input_pacing_priority
        if avoid is not None:
            from .mouse_operations import parse_avoid_areas
            avoid = parse_avoid_areas(avoid)
        with input_safety_coordinator().pause.cursor_motion(), input_pacing_priority():
            self.initialize()
            target = (int(x), int(y))
            self._validate_global_target(target)
            start = self.get_cursor_position()
            self._check_cancelled()
            if self._cursor_is_close(start, target, MOVE_PRECISION_PX):
                return True
            self._prepare_windows_movement()
            # Pointer preparation may take time; anchor the recorded path in the
            # position observed after it, as for every real movement.
            start = self.get_cursor_position()
            self._check_cancelled()
            delta = (target[0] - start[0], target[1] - start[1])
            commands = (self._commands_for_delta(delta, start, avoid=avoid) if avoid
                        else self._commands_for_delta(delta, start))
            return self._run_pointer_path(commands, start, target)

    def _run_pointer_path(self, commands, start, target) -> bool:
        """Settle once after the entire path, including any endpoint corrections."""
        self._send_movement_commands(commands, start)
        self._finish_movement(target)
        self._wait(random.uniform(.070, .100))
        return True

    def _finish_movement(self, target: tuple[int, int], *, replay_deadline=None) -> bool:
        if self._wait_for_cursor(
            target,
            timeout=(MOVE_SETTLE_TIMEOUT_SECONDS if replay_deadline is None else
                     max(0, min(MOVE_SETTLE_TIMEOUT_SECONDS, replay_deadline - time.perf_counter()))),
            precision=MOVE_PRECISION_PX,
            raise_on_timeout=False,
        ):
            return True

        # Correct only the observed residual, one small report at a time.
        # Do not queue a fast residual batch based on an acceleration estimate.
        deadline = time.perf_counter() + 5.0
        if replay_deadline is not None:
            deadline = min(deadline, replay_deadline)
        while time.perf_counter() < deadline:
            self._checkpoint()
            current = self.get_cursor_position()
            self._require_recorded_corridor(current, target)
            if self._cursor_is_close(current, target, MOVE_PRECISION_PX):
                if self._wait_for_cursor(target, timeout=min(MOVE_SETTLE_TIMEOUT_SECONDS, deadline - time.perf_counter()), raise_on_timeout=False):
                    return True
                continue
            remaining = (target[0] - current[0], target[1] - current[1])
            # A two-count tail oscillates around the target at gain2. One
            # count converges within the existing one-pixel arrival tolerance.
            step = tuple(max(-1, min(1, value)) if abs(value) > MOVE_PRECISION_PX else 0
                         for value in remaining)
            sent_at = time.perf_counter()
            self._send_replay_report(x=step[0], y=step[1])
            # The ACK can precede desktop delivery, including for the final correction.
            self._wait(0.01)
            self._observe_movement(current, sent_at, deadline, step, target)

        current = self.get_cursor_position()
        tuning = self.get_windows_mouse_tuning() if sys.platform == "win32" else None
        reasons = tuning.blocking_reasons + tuning.warnings if tuning else ()
        detail = f"; Windows mouse settings: {'; '.join(reasons)}" if reasons else ""
        raise InputEmulationError(
            "Input cursor movement did not reach target after corrections: "
            f"target={target}, current={current}{detail}"
        )

    def prepare_drag_path(self, x: int, y: int, duration: float) -> RecordedDragPath:
        """Plan once before mouse-down; reject every sampled desktop gap."""
        self._check_cancelled()
        duration = nonnegative_seconds(duration, "drag duration")
        target = (int(x), int(y))
        monitors = self.list_monitors()
        destination = self._validate_global_target(target, monitors=monitors)
        self._prepare_windows_movement()
        start = self.get_cursor_position()
        self._validate_global_target(start, monitors=monitors)
        commands = self._commands_for_delta((target[0] - start[0], target[1] - start[1]),
                                            start, duration_seconds=duration)
        rects = tuple(item['rect'] for item in monitors)
        confined = destination
        if len(rects) > 1 and self._active_monitor_id == ALL_MONITORS_ID:
            confined = _shared_monitor(start, target, rects)
        if confined is not None:
            plan = _confined_plan(commands, start, confined, rects)
        else:
            # A held path must cross directly, without a detour through monitor portals.
            plan = ScreenMotionPlan(tuple(commands), (), rects)
        point = list(start)
        for dx, dy, _delay in plan.commands:
            self._checkpoint()  # Planning only; the press and every report are admitted in full.
            if confined is None:
                # Only a crossing can span a gap. Use one layout for the entire path.
                steps = max(abs(dx), abs(dy))
                for index in range(1, steps + 1):
                    self._validate_global_target((point[0] + round(dx * index / steps),
                                                  point[1] + round(dy * index / steps)), monitors=monitors)
            point[0] += dx
            point[1] += dy
        if tuple(point) != target:
            raise InputEmulationError("Recorded drag path does not reach its requested endpoint")
        return RecordedDragPath(start, target, plan)

    def validate_drag_layout(self, path: RecordedDragPath) -> None:
        """Recheck after the caller's late guard, while the button is still up."""
        monitors = self.list_monitors()
        if tuple(item['rect'] for item in monitors) != path.screen_plan.monitor_rects:
            raise InputEmulationError("Physical monitor layout changed before drag")
        self._validate_global_target(path.start, monitors=monitors)
        self._validate_global_target(path.end, monitors=monitors)

    def replay_drag_path(self, path: RecordedDragPath) -> bool:
        """Replay under the existing action ticket; never reopen or replan."""
        from .emergency import input_safety_coordinator
        from .thread_priority import input_pacing_priority
        with input_safety_coordinator().pause.cursor_motion(), input_pacing_priority():
            self._check_cancelled()
            current = self.get_cursor_position()
            if not self._cursor_is_close(current, path.start):
                raise InputEmulationError(
                    f"Input cursor moved away before drag replay: target={path.start}, current={current}"
                )
            return self._run_pointer_path(path.screen_plan, path.start, path.end)

    def _prepare_windows_movement(self) -> None:
        if sys.platform != "win32":
            return
        from .windows_mouse_settings import (
            WindowsMouseSettingsError, build_trajectory_tuning_data, ensure_pointer_acceleration_disabled,
        )
        self._check_cancelled()
        try:
            snapshot = ensure_pointer_acceleration_disabled()
        except WindowsMouseSettingsError as exc:
            raise InputEmulationError(f"Cannot prepare Windows pointer for input: {exc}") from exc
        self._windows_mouse_tuning = build_trajectory_tuning_data(snapshot)

    def click(self, x: int = 0, y: int = 0) -> bool:
        self.move_to(x, y)
        self._send_command(FLAG_CLICK_LEFT)
        return True

    def right_click(self, x: int = 0, y: int = 0) -> bool:
        self.move_to(x, y)
        self._send_command(FLAG_CLICK_RIGHT)
        return True

    def mouse_press(self, button: int | str) -> bool:
        button_code = self._hid_mouse_button(button)
        self.initialize()
        self._pressed_mouse_buttons.add(button_code)
        self._send_command(FLAG_MOUSEPRESS, key=button_code)
        return True

    def mouse_release(self, button: int | str) -> bool:
        button_code = self._hid_mouse_button(button)
        if button_code not in self._pressed_mouse_buttons:
            return True
        self._send_command(FLAG_MOUSERELEASE, key=button_code)
        self._pressed_mouse_buttons.discard(button_code)
        return True

    def mouse_down(self, button: int | str) -> bool:
        return self.mouse_press(button)

    def mouse_up(self, button: int | str) -> bool:
        return self.mouse_release(button)

    def mouse_scroll(self, amount: int) -> bool:
        self.initialize()
        self._send_command(FLAG_SCROLL, y=_clamp_int16(int(amount)))
        return True

    def scroll(self, vertical: int = 0, horizontal: int = 0) -> bool:
        if horizontal:
            raise InputEmulationError("Input sketch does not support horizontal scroll")
        return self.mouse_scroll(vertical)

    def key_down(self, key: int | str) -> bool:
        key_code = self._key_code(key)
        self.initialize()
        # A failed ACK can follow a successfully delivered report. Remember the
        # attempted down before sending, so cleanup still attempts its release.
        self._pressed_keys.add(key_code)
        self._send_command(FLAG_KEYPRESS, key=key_code)
        return True

    def key_up(self, key: int | str) -> bool:
        key_code = self._key_code(key)
        if key_code not in self._pressed_keys:
            return True
        self._send_command(FLAG_KEYRELEASE, key=key_code)
        self._pressed_keys.discard(key_code)
        return True

    def key_press_with_delay(self, key: int | str, delay_ms: int = 100) -> bool:
        delay = nonnegative_seconds(delay_ms, "key delay") / 1000.0
        self.validate_key(key)
        try:
            self.key_down(key)
            self._wait(delay)
        finally:
            self.key_up(key)
        return True

    def send_shortcut(self, modifier: str | list[str], key: str) -> bool:
        modifiers = modifier if isinstance(modifier, list) else [modifier]
        return self._send_key_chord(key, modifiers)

    def hotkey(self, key1: int | str, key2: int | str) -> bool:
        return self._send_key_chord(key2, [key1])

    def multi_hotkey(self, key: int | str, modifiers: list[int | str]) -> bool:
        return self._send_key_chord(key, modifiers)

    def set_mouse_speed_factor(self, factor: float) -> None:
        factor = positive_factor(factor)
        if self._tracks is not None:
            self._prepare_mouse_tracks(factor)
        self._mouse_speed_factor = factor

    def set_typing_speed_factor(self, factor: float) -> None:
        factor = positive_factor(factor)
        self._typing_speed_factor = max(0.1, min(float(factor), 5.0))

    def get_typing_speed_factor(self) -> float:
        return self._typing_speed_factor

    def validate_text(self, text: str) -> None:
        for index, char in enumerate(text):
            try:
                self._key_code(char)
            except InputEmulationError as exc:
                raise InputEmulationError(
                    f"Text contains a character unsupported by Input HID at "
                    f"index {index}: {char!r}. Only printable ASCII is supported; "
                    "the resulting glyphs depend on the active keyboard layout."
                ) from exc

    def refresh_windows_mouse_tuning(
        self,
        max_step: tuple[int, int] | None = None,
        *,
        log_warnings: bool = False,
    ) -> TrajectoryTuningData | None:
        if sys.platform != "win32":
            # Linux pointer acceleration remains desktop-owned; the existing
            # observed cursor correction loop qualifies movement independently.
            return None
        from .windows_mouse_settings import (
            WindowsMouseSettingsError,
            build_trajectory_tuning_data,
            read_current_settings,
        )

        try:
            snapshot = read_current_settings()
        except WindowsMouseSettingsError as exc:
            raise InputEmulationError(
                f"Cannot inspect Windows mouse settings for Input movement: {exc}"
            ) from exc

        tuning = build_trajectory_tuning_data(snapshot, max_step=max_step)
        self._windows_mouse_tuning = tuning
        if log_warnings and not tuning.safe_for_direct_relative_arduino:
            signature = (
                snapshot.signature(),
                bool(tuning.max_step_triggers_acceleration),
            )
            if signature != self._last_windows_mouse_warning_signature:
                self._last_windows_mouse_warning_signature = signature
                logger.warning(
                    "Windows mouse settings can distort Input HID trajectories: %s",
                    "; ".join(tuning.blocking_reasons + tuning.warnings),
                )
        return tuning

    def get_windows_mouse_tuning(self) -> TrajectoryTuningData | None:
        if self._windows_mouse_tuning is None:
            return self.refresh_windows_mouse_tuning()
        return self._windows_mouse_tuning

    def _apply_runtime_settings(self, settings: dict) -> None:
        from screph_input.timeout_profile import effective_multiplier
        self._replay_timeout_multiplier = float(effective_multiplier(settings.get("replay_timeout_multiplier", 1.0)))
        tracks_file = settings.get("mouse_tracks_file", "")
        tracks_path = Path(tracks_file) if tracks_file else bundled_tracks_path()
        self._mouse_tracks_file = tracks_file
        try:
            tracks_signature = track_file_signature(tracks_path)
        except OSError as exc:
            self._invalidate_mouse_tracks()
            raise InputEmulationError(
                f"Mouse track file is unavailable: {tracks_path}: {exc}"
            ) from exc
        if tracks_signature != self._mouse_tracks_signature:
            self._invalidate_mouse_tracks()
            # Load personal sets before opening or reusing a device. A bad set
            # must not leave cached trajectories active or dispatch any input.
            if tracks_file:
                self._read_mouse_tracks(tracks_path, tracks_signature)
            self._mouse_tracks_signature = tracks_signature
        monitor_id = str(settings.get("active_monitor", ALL_MONITORS_ID)).strip()
        mouse_factor = float(settings.get("mouse_move_duration", DEFAULT_MOUSE_MOVE_DURATION))
        typing_factor = float(settings.get("typing_speed", 1.0))
        signature = (monitor_id, mouse_factor, typing_factor)
        if signature == self._runtime_settings_signature:
            if self._tracks is not None:
                self._prepare_mouse_tracks(self._mouse_speed_factor)
            return

        self.set_active_monitor(monitor_id)
        self.set_mouse_speed_factor(mouse_factor)
        self.set_typing_speed_factor(typing_factor)
        self._runtime_settings_signature = signature
        logger.info(
            "Applied input library settings: monitor=%s mouse_factor=%s "
            "typing_factor=%s",
            monitor_id,
            mouse_factor,
            typing_factor,
        )

    def _validate_global_target(self, target: tuple[int, int], *, monitors=None) -> tuple[int, int, int, int]:
        """Return the physical rectangle that admits this point under the current selection."""
        if monitors is None:
            monitors = self.list_monitors()
        if not monitors:
            raise InputEmulationError(
                "Desktop did not report any monitor for input"
            )

        if self._active_monitor_id == ALL_MONITORS_ID:
            eligible = monitors
        else:
            eligible = [
                item
                for item in monitors
                if desktop.monitor_identity(str(item["id"]))
                == desktop.monitor_identity(self._active_monitor_id)
            ]
            if not eligible:
                raise InputEmulationError(
                    "Configured Input monitor disappeared before input: "
                    f"{self._active_monitor_id!r}; "
                    f"available={[item['id'] for item in monitors]!r}"
                )

        for monitor in eligible:
            if _contains(monitor["rect"], target):
                return monitor["rect"]

        if self._active_monitor_id == ALL_MONITORS_ID:
            raise InputEmulationError(
                "Input target is outside all connected monitors or lies "
                f"in a virtual-desktop gap: target={target}, "
                f"monitors={[(item['id'], item['rect']) for item in monitors]!r}"
            )
        raise InputEmulationError(
            "Input target is outside the selected monitor: "
            f"target={target}, monitor={eligible[0]['id']!r}, "
            f"rect={eligible[0]['rect']!r}"
        )

    def adopt_mouse_tracks(self, signature: tuple, database: _PreparedTrackDatabase) -> None:
        """Seed a new device only. The action rechecks its own file and speed before use."""
        if self._tracks is None:
            self._mouse_tracks_signature = signature
            self._tracks = database.source
            self._prepared_database = database

    def _invalidate_mouse_tracks(self) -> None:
        self._mouse_tracks_signature = None
        self._tracks = None
        self._prepared_database = None

    def _read_mouse_tracks(self, path: Path, signature: tuple) -> None:
        tracks = tuple(_load_tracks(path))
        check_track_file(signature)
        self._tracks = tracks

    def _load_mouse_tracks(self) -> None:
        if self._tracks is None:
            path = Path(self._mouse_tracks_file) if self._mouse_tracks_file else bundled_tracks_path()
            try:
                signature = track_file_signature(path)
            except OSError as exc:
                raise InputEmulationError(f"Mouse track file is unavailable: {path}: {exc}") from exc
            self._read_mouse_tracks(path, signature)
            self._mouse_tracks_signature = signature
        self._prepare_mouse_tracks(self._mouse_speed_factor)

    def _prepare_mouse_tracks(self, factor: float) -> _PreparedTrackDatabase:
        source = self._tracks
        if source is None:
            raise InputEmulationError("Mouse track set is unavailable")
        if not isinstance(source, tuple):
            source = self._tracks = tuple(source)
        database = self._prepared_database
        if database is None or database.source is not source or database.factor != factor:
            database = _prepare_track_database(source, factor)
            self._prepared_database = database
        return database

    def _commands_for_delta(
        self,
        delta: tuple[int, int],
        current_position: tuple[int, int],
        *, duration_seconds: float | None = None, avoid=(),
    ) -> list[tuple[int, int, float]] | ScreenMotionPlan:
        distance = math.hypot(delta[0], delta[1])
        if distance == 0:
            return []
        if avoid:
            from .avoidance import plan_avoiding
            if self._tracks is None:
                self._load_mouse_tracks()
            database = self._prepare_mouse_tracks(self._mouse_speed_factor)
            target = current_position[0] + delta[0], current_position[1] + delta[1]
            commands = plan_avoiding(database, current_position, target, avoid,
                                     tuple(item['rect'] for item in self.list_monitors()))
        else:
            commands = self._recorded_commands(delta, distance, duration_seconds)
            if duration_seconds is None:
                commands = _constrain_commands(commands, current_position, max_step=self.free_move_max_step)
        reports = commands.commands if isinstance(commands, ScreenMotionPlan) else commands
        if reports:
            max_step = tuple(max(abs(row[axis]) for row in reports) for axis in (0, 1))
            self.refresh_windows_mouse_tuning(max_step=max_step, log_warnings=True)
        return commands

    def _recorded_commands(self, delta, distance, duration_seconds):
        prepared = self._select_prepared_track(distance)
        duration_factor = _motion_profile().duration_factor
        if duration_seconds is None and duration_factor == 1.0:
            return _project_prepared_track(prepared, delta, max_step=self.free_move_max_step)
        # Retime just the selected recording. The prepared database belongs to the device settings.
        track = prepared.source
        relative_points = _transform_track_points(track, delta)
        relative_points[-1] = delta
        time_factor = self._mouse_speed_factor * duration_factor
        if duration_seconds is not None:
            # Zero requests the fastest paced drag curve, never a report burst.
            nominal_ms = max(duration_seconds * 1000, MOTION_MIN_INTERVAL_SECONDS * 1000)
            time_factor = time_factor * nominal_ms / track.duration_ms
        return _commands_from_points(relative_points, track.times, time_factor=time_factor,
                                     explicit_drag=duration_seconds is not None, max_step=self.free_move_max_step,
                                     recorded_clock=track.recorded_clock)

    def _select_prepared_track(self, distance: float) -> _PreparedTrack:
        if self._tracks is None:
            self._load_mouse_tracks()
        database = self._prepare_mouse_tracks(self._mouse_speed_factor)
        return database.select(distance, _motion_profile())

    def _check_motion_pause(self):
        from .emergency import input_safety_coordinator
        if input_safety_coordinator().pause.requested.is_set():
            raise InputMotionInterrupted("Input movement interrupted by operator pause")

    def _observe_movement(self, before, dispatched_at, replay_deadline, step, waypoint):
        """One MOVE in flight; an ACK alone does not establish cursor delivery."""
        if self._movement_diagnostic is not None:
            self._movement_diagnostic['last_observation'] = dict(
                before=list(before), step=list(step), waypoint=list(waypoint))
        observation_deadline = dispatched_at + MOVE_SETTLE_TIMEOUT_SECONDS
        observing = time.perf_counter()
        while True:
            self._checkpoint()
            self._check_motion_pause()
            now = time.perf_counter()
            if now >= replay_deadline:
                raise InputEmulationError("Input recorded trajectory replay deadline exceeded")
            # The observer can be scheduled after the settle deadline even
            # though the acknowledged MOVE has already reached the desktop.
            current = self.get_cursor_position()
            if self._movement_diagnostic is not None:
                self._movement_diagnostic['last_observed_cursor'] = list(current)
            if current != before:
                diagnostic = self._movement_diagnostic
                if diagnostic is not None:
                    observed = time.perf_counter()
                    # The next scheduled waypoint can be the first observation.
                    # Separate the cost of polling from this upper bound on delivery.
                    diagnostic["observations"] += 1
                    diagnostic["observation_s"] += observed - observing
                    diagnostic["dispatch_to_observed_s"] += observed - dispatched_at
                    diagnostic["dispatch_to_observed_max_s"] = max(
                        diagnostic["dispatch_to_observed_max_s"], observed - dispatched_at)
                return current
            if now >= observation_deadline:
                raise InputEmulationError(
                    "Input cursor did not respond to acknowledged movement; command will not be repeated; "
                    f"before={before}, step={step}, waypoint={waypoint}, current={current}, "
                    f"monitors={[(item['id'], item['rect']) for item in self.list_monitors()]!r}"
                )
            # The report normally reaches the desktop within a millisecond of
            # its ACK; a coarse poll here stalled every late sample by 5 ms.
            if self._movement_diagnostic is not None:
                self._movement_diagnostic["observation_waits"] += 1
            self._wait(min(MOVE_OBSERVATION_POLL_SECONDS, observation_deadline - now, replay_deadline - now))

    def _send_movement_commands(
        self, commands: Sequence[tuple[int, int, float]] | ScreenMotionPlan, start_position: tuple[int, int],
    ) -> None:
        rows = commands.commands if isinstance(commands, ScreenMotionPlan) else commands
        started = time.perf_counter()
        diagnostic = dict(start=list(start_position), expanded_commands=len(rows),
            nominal_s=sum(row[2] for row in rows) / 1000.0,
            multiplier=self._replay_timeout_multiplier,
            budget_s=self._movement_budget(rows, self._replay_timeout_multiplier),
            reports_attempted=0, reports_acknowledged=0, command_ack_total_s=0.0,
            observations=0, observation_s=0.0, observation_waits=0,
            dispatch_to_observed_s=0.0, dispatch_to_observed_max_s=0.0,
            command_ack_max_s=0.0, joined_samples=0, report_gap_max_s=0.0,
            report_gaps_over_20ms=0, status="running")
        self._movement_diagnostic = diagnostic
        totals = getattr(getattr(self, "transport", None), "move_totals", None)
        totals_before = dict(totals) if isinstance(totals, dict) else None
        try:
            if isinstance(commands, ScreenMotionPlan):
                self._execute_screen_plan(commands, start_position)
            else:
                self._replay_movement_commands(commands, start_position)
            diagnostic["status"] = "replayed"
        except BaseException as error:
            diagnostic["status"] = "failed"
            diagnostic["error_type"] = type(error).__name__
            diagnostic["error"] = str(error)[:240]
            raise
        finally:
            diagnostic["elapsed_s"] = time.perf_counter() - started
            if totals_before is not None:
                # Where each exchange of this movement spent its time.
                diagnostic["transport"] = {
                    name: round(value - totals_before.get(name, 0), 6)
                    for name, value in totals.items()}
            self.last_movement_diagnostic = dict(diagnostic)
            self.movement_diagnostic_sequence += 1
            self.last_movement_diagnostic['sequence'] = self.movement_diagnostic_sequence
            self._movement_diagnostics.append(self.last_movement_diagnostic)
            self._movement_diagnostic = None
            logger.info("Input recorded replay diagnostic: %s", diagnostic)

    def recent_movement_diagnostics(self, since_sequence):
        """Bounded, memory-only evidence for the current action's journal."""
        records = [dict(item) for item in self._movement_diagnostics if item['sequence'] > since_sequence]
        return dict(records=records,
                    truncated=self.movement_diagnostic_sequence - since_sequence > len(records))

    def _send_replay_report(self, *, x, y):
        """Observe the existing synchronous command/ACK; never add a retry."""
        diagnostic = self._movement_diagnostic
        started = time.perf_counter()
        if diagnostic is not None:
            diagnostic["reports_attempted"] += 1
        try:
            result = self._send_command(FLAG_MOVE, x=x, y=y)
            if diagnostic is not None:
                diagnostic["reports_acknowledged"] += 1
            return result
        finally:
            if diagnostic is not None:
                elapsed = time.perf_counter() - started
                diagnostic["command_ack_total_s"] += elapsed
                diagnostic["command_ack_max_s"] = max(diagnostic["command_ack_max_s"], elapsed)

    @staticmethod
    def _movement_budget(commands, multiplier=1.0):
        # Dispatch pacing can be faster than delayed cursor delivery. Preserve
        # the qualified 18ms/report allowance without allowing catch-up bursts.
        nominal = sum(row[2] for row in commands) / 1000.0
        from screph_input.timeout_profile import effective_multiplier
        multiplier = effective_multiplier(multiplier)
        # A direct step can require two reports if feedback shows pointer
        # scaling. Reserve those slots up front; never reset a live deadline.
        slots = len(commands) + sum(abs(dx) > HID_REPORT_MAX_MOVE_STEP or abs(dy) > HID_REPORT_MAX_MOVE_STEP
                                    for dx, dy, _ in commands)
        return multiplier * max(1.0, 3 * nominal + .25, .018 * slots + .25)

    def _execute_screen_plan(self, plan: ScreenMotionPlan, start_position):
        deadline = time.perf_counter() + self._movement_budget(plan.commands, self._replay_timeout_multiplier)
        offset, anchor = 0, start_position

        def require_layout():
            self._checkpoint()
            self._check_motion_pause()
            if time.perf_counter() >= deadline:
                raise InputEmulationError('Input recorded trajectory replay deadline exceeded')
            if tuple(item['rect'] for item in self.list_monitors()) != plan.monitor_rects:
                raise InputEmulationError('Physical monitor layout changed during Input movement')

        require_layout()
        for transition in plan.transitions:
            self._replay_movement_commands(plan.commands[offset:transition.first_command], anchor,
                                           replay_deadline=deadline, monitor_rect=transition.source_rect)
            self._finish_movement(transition.source, replay_deadline=deadline)
            require_layout()
            current = self.get_cursor_position()
            if not _contains(transition.source_rect, current):
                raise InputEmulationError(f'Input cursor left source monitor before transition: current={current}')
            axis = 0 if transition.source[0] != transition.destination[0] else 1
            # Preserve the fresh orthogonal coordinate. Correcting it in the
            # crossing report can return a gained pointer to a sticky corner.
            while not _contains(transition.destination_rect, current):
                require_layout()
                error = transition.destination[axis] - current[axis]
                step = [0, 0]
                step[axis] = max(-HID_REPORT_MAX_MOVE_STEP, min(HID_REPORT_MAX_MOVE_STEP, error))
                projected = list(current)
                projected[axis] = transition.destination[axis]
                if not _contains(transition.destination_rect, projected) or not step[axis]:
                    raise InputEmulationError(f'Input monitor transition left its shared edge: current={current}')
                self._wait(MOTION_MIN_INTERVAL_SECONDS)
                require_layout()
                before = current
                sent_at = time.perf_counter()
                self._send_replay_report(x=step[0], y=step[1])
                current = self._observe_movement(before, sent_at, deadline, tuple(step), tuple(projected))
                self._require_recorded_corridor(current, transition.destination)
            offset, anchor = transition.after_command, transition.destination
        monitor = plan.transitions[-1].destination_rect if plan.transitions else plan.confined_monitor
        self._replay_movement_commands(plan.commands[offset:], anchor, replay_deadline=deadline, monitor_rect=monitor)
        require_layout()

    def _replay_movement_commands(self, commands, start_position, *, replay_deadline=None, monitor_rect=None):
        # Recorded positions are physical waypoints, not relative HID counts:
        # Windows can apply monitor-dependent gain even at speed10/EPP-off.
        # Follow the same sampled path using observed position, without a DPI
        # scale guess, calibration input or catch-up bursts. Samples are joined
        # only when already overdue, by the planner's own one-pixel rule.
        deadline = last_dispatch = time.perf_counter()
        last_report = None
        if replay_deadline is None:
            replay_deadline = deadline + self._movement_budget(commands, self._replay_timeout_multiplier)
        waypoint = list(start_position)
        pending = None
        diagnostic = self._movement_diagnostic
        index, count = 0, len(commands)
        wide = self.free_move_max_step > HID_REPORT_MAX_MOVE_STEP and any(
            max(abs(x), abs(y)) > HID_REPORT_MAX_MOVE_STEP for x, y, _ in commands)
        while index < count:
            dx, dy, delay_ms = commands[index]
            index += 1
            self._checkpoint()
            self._check_motion_pause()
            remaining = replay_deadline - time.perf_counter()
            if remaining <= 0:
                raise InputEmulationError("Input recorded trajectory replay deadline exceeded")
            deadline += delay_ms / 1000.0
            # Only accelerated free moves can request sub-3 ms intervals.
            # Keep the original pacing after a late ACK on drags and edges.
            interval = (FREE_MOVE_MIN_INTERVAL_SECONDS if delay_ms < MOTION_MIN_INTERVAL_SECONDS * 1000
                        else MOTION_MIN_INTERVAL_SECONDS)
            due = max(deadline, last_dispatch + interval)
            self._wait(min(remaining, max(0.0, due - time.perf_counter())))
            self._checkpoint()
            if time.perf_counter() >= replay_deadline:
                raise InputEmulationError("Input recorded trajectory replay deadline exceeded")
            current = (self.get_cursor_position() if pending is None else
                       self._observe_movement(*pending[:2], replay_deadline, *pending[2:]))
            if monitor_rect is not None and not _contains(monitor_rect, current):
                # An operator who carries the pointer to another monitor has taken
                # it over: that is the corridor's pause, as on a single monitor.
                # Only a pointer still beside its waypoint left the leg by itself.
                self._require_recorded_corridor(current, waypoint)
                raise InputEmulationError(f'Input cursor left recorded leg monitor: current={current}, monitor={monitor_rect}')
            if wide and pending is not None:
                before, _, sent, _ = pending
                if current != (before[0] + sent[0], before[1] + sent[1]):
                    # Preserve the corridor and the original deadline. Do not
                    # infer gain or retry the already observed command.
                    self._require_recorded_corridor(current, waypoint)
                    commands = _narrow_remaining_reports(commands, index - 1)
                    index, count = 1, len(commands)
                    dx, dy, _ = commands[0]
                    wide = False
                    if diagnostic is not None:
                        diagnostic["narrowed_reports"] = count
            pending = None
            origin = (waypoint[0], waypoint[1])
            waypoint[0] += dx
            waypoint[1] += dy
            if (index < count and deadline + commands[index][2] / 1000.0 <= time.perf_counter()
                    and not self._near_monitor_edge(waypoint, monitor_rect)):
                # The transport delivers a report slower than the recording's
                # clock. Samples whose own time has already passed join this
                # report while the planner's own grouping rule holds: one
                # bounded step, every joined point within a pixel of it. The
                # curve and its clock are kept; nothing is sent as a burst and
                # no sample is taken before its recorded time.
                index, deadline = self._join_overdue_samples(
                    commands, index, deadline, origin, waypoint, monitor_rect)
            # The physical corridor stays fixed even for larger direct reports.
            self._require_recorded_corridor(current, waypoint)
            last_dispatch = time.perf_counter()
            # A point within the public one-pixel arrival tolerance needs no
            # report. An isolated one-count reversal can be absorbed by the
            # OS fractional pointer state: do not create an unobservable
            # report or guess when it was delivered. Every recorded point
            # retains its timing and observation, including stationary points.
            if self._cursor_is_close(current, waypoint, MOVE_PRECISION_PX):
                continue
            error = tuple(wanted - actual for wanted, actual in zip(waypoint, current))
            # Only a planned large step can expand the normal correction limit.
            # A late sample, residual or held movement cannot do so.
            limit = min(self.free_move_max_step, max(HID_REPORT_MAX_MOVE_STEP, abs(dx), abs(dy)))
            step = tuple(max(-limit, min(limit, value)) for value in error)
            if monitor_rect is not None:
                constrained = list(step)
                for axis in (0, 1):
                    if abs(error[axis]) <= MOVE_PRECISION_PX:
                        constrained[axis] = 0
                    elif ((step[axis] < 0 and waypoint[axis] - monitor_rect[axis] <= 2 * HID_REPORT_MAX_MOVE_STEP) or
                          (step[axis] > 0 and monitor_rect[axis + 2] - 1 - waypoint[axis] <= 2 * HID_REPORT_MAX_MOVE_STEP)):
                        # At a monitor edge use the smallest observable
                        # residual correction, rather than a gain estimate.
                        constrained[axis] = -1 if step[axis] < 0 else 1
                step = tuple(constrained)
            if diagnostic is not None and last_report is not None:
                gap = last_dispatch - last_report
                diagnostic["report_gap_max_s"] = max(diagnostic["report_gap_max_s"], gap)
                if gap > 0.02:
                    diagnostic["report_gaps_over_20ms"] += 1
            last_report = last_dispatch
            self._send_replay_report(x=_clamp_int16(step[0]), y=_clamp_int16(step[1]))
            pending = (current, last_dispatch, step, tuple(waypoint))
        if pending is not None:
            current = self._observe_movement(*pending[:2], replay_deadline, *pending[2:])
            self._require_recorded_corridor(current, waypoint)
            if monitor_rect is not None and not _contains(monitor_rect, current):
                raise InputEmulationError(f'Input cursor left recorded leg monitor: current={current}, monitor={monitor_rect}')

    @staticmethod
    def _near_monitor_edge(waypoint, monitor_rect):
        # Edge samples are corrected one count at a time; keep them unjoined.
        if monitor_rect is None:
            return False
        band = 2 * HID_REPORT_MAX_MOVE_STEP
        return any(waypoint[axis] - monitor_rect[axis] <= band or
                   monitor_rect[axis + 2] - 1 - waypoint[axis] <= band for axis in (0, 1))

    def _join_overdue_samples(self, commands, index, deadline, origin, waypoint, monitor_rect=None):
        """Advance over samples already due; return the new index and clock."""
        now = time.perf_counter()
        points = [origin, (waypoint[0], waypoint[1])]
        count = len(commands)
        joined = 0
        while index < count:
            dx, dy, delay_ms = commands[index]
            next_deadline = deadline + delay_ms / 1000.0
            if next_deadline > now:
                break
            points.append((waypoint[0] + dx, waypoint[1] + dy))
            if (not _group_fits(points, 0, len(points) - 1, max_step=HID_REPORT_MAX_MOVE_STEP)
                    or self._near_monitor_edge(points[-1], monitor_rect)):
                break
            waypoint[0] += dx
            waypoint[1] += dy
            deadline = next_deadline
            index += 1
            joined += 1
        if joined and self._movement_diagnostic is not None:
            self._movement_diagnostic["joined_samples"] += joined
        return index, deadline

    def _require_recorded_corridor(self, current, waypoint):
        self._check_motion_pause()
        deviation = max(abs(wanted - actual) for wanted, actual in zip(waypoint, current))
        if deviation > 2 * HID_REPORT_MAX_MOVE_STEP:
            from .emergency import input_safety_coordinator
            input_safety_coordinator().pause.request("cursor_interference")
            raise InputMotionInterrupted(
                f"Input cursor diverged from recorded trajectory: waypoint={tuple(waypoint)}, current={current}; paused"
            )


    def _send_key_chord(
        self,
        key: int | str,
        modifiers: list[int | str],
    ) -> bool:
        # In a chord, a letter names its physical key; modifiers are explicit.
        # Arduino Keyboard.press(uppercase ASCII) otherwise adds an implicit
        # Shift, turning e.g. Alt+P into Alt+Shift+P. Numeric protocol codes and
        # single-key/text entry retain their original interpretation.
        if isinstance(key, str) and len(key) == 1 and "A" <= key <= "Z":
            key = key.lower()
        self.validate_key(key)
        for item in modifiers:
            self.validate_key(item)
        pressed_modifiers: list[int | str] = []
        operation_error: BaseException | None = None
        try:
            for item in modifiers:
                pressed_modifiers.append(item)
                self.key_down(item)
                self._wait(MODIFIER_SETTLE_S)
            self.key_press_with_delay(key, 60)
        except BaseException as exc:
            operation_error = exc
        finally:
            release_failures: list[str] = []
            for item in reversed(pressed_modifiers):
                try:
                    self.key_up(item)
                except Exception as exc:
                    release_failures.append(f"{item!r}: {exc}")

        if release_failures:
            message = "Failed to release Input shortcut modifiers: " + "; ".join(
                release_failures
            )
            if operation_error is not None:
                logger.error("%s; original operation also failed", message)
            else:
                raise InputEmulationError(message)
        if operation_error is not None:
            raise operation_error
        return True

    def _wait_for_cursor(
        self,
        target: tuple[int, int],
        timeout: float = 5.0,
        precision: int = MOVE_PRECISION_PX,
        raise_on_timeout: bool = True,
    ) -> bool:
        deadline = time.perf_counter() + timeout
        stable_since = None
        previous = None
        while time.perf_counter() < deadline:
            self._checkpoint()
            current = self.get_cursor_position()
            self._require_recorded_corridor(current, target)
            if self._cursor_is_close(current, target, precision):
                now = time.perf_counter()
                if current != previous or stable_since is None:
                    stable_since = now
                elif now - stable_since >= CURSOR_STABLE_SECONDS:
                    return True
            else:
                stable_since = None
            previous = current
            self._wait(0.01)
        current = self.get_cursor_position()
        if not raise_on_timeout:
            return False
        raise InputEmulationError(
            f"Input cursor movement did not reach target: target={target}, current={current}"
        )

    @staticmethod
    def _cursor_is_close(
        current: tuple[int, int],
        target: tuple[int, int],
        precision: int = MOVE_PRECISION_PX,
    ) -> bool:
        return (
            abs(current[0] - target[0]) <= precision
            and abs(current[1] - target[1]) <= precision
        )

    @staticmethod
    def _hid_mouse_button(button: int | str) -> int:
        if isinstance(button, str):
            button = {"left": 0, "right": 1, "middle": 2}.get(button.lower(), -1)
        mapping = {0: MOUSE_LEFT, 1: MOUSE_RIGHT, 2: MOUSE_MIDDLE}
        if button not in mapping:
            raise InputEmulationError(f"Unsupported mouse button: {button!r}")
        return mapping[button]

    @staticmethod
    def _key_code(key: int | str) -> int:
        if isinstance(key, int):
            if not 0 <= key <= 255:
                raise InputEmulationError(
                    f"Input HID key code must be in range 0..255: {key}"
                )
            return key
        if key == "\b":
            return 178
        if key in ("\r", "\n"):
            return 176
        if key == "\t":
            return 179
        if len(key) == 1:
            code = ord(key)
            if 32 <= code <= 126:
                return code
            raise InputEmulationError(
                f"Input HID supports printable ASCII only, got {key!r}"
            )
        keys = {
            "ctrl": 128,
            "control": 128,
            "shift": 129,
            "alt": 130,
            "win": 131,
            "windows": 131,
            "enter": 176,
            "return": 176,
            "esc": 177,
            "escape": 177,
            "backspace": 178,
            "tab": 179,
            "space": 32,
            "up": 218,
            "down": 217,
            "left": 216,
            "right": 215,
            "insert": 209,
            "delete": 212,
            "home": 210,
            "end": 213,
            "pageup": 211,
            "pagedown": 214,
            "capslock": 193,
            "f1": 194,
            "f2": 195,
            "f3": 196,
            "f4": 197,
            "f5": 198,
            "f6": 199,
            "f7": 200,
            "f8": 201,
            "f9": 202,
            "f10": 203,
            "f11": 204,
            "f12": 205,
        }
        lowered = key.lower()
        if lowered not in keys:
            raise InputEmulationError(f"Unsupported key name: {key!r}")
        return keys[lowered]

    def _convert_to_key_code(self, key: int | str) -> int:
        return self._key_code(key)

    def move_relative(self, dx: int, dy: int, *, avoid=None) -> bool:
        self._check_cancelled()
        x, y = self.get_cursor_position()
        return self.move_to(x + dx, y + dy, avoid=avoid)

    def initialize(self, *args, **kwargs):
        raise NotImplementedError

    def cleanup(self, *args, **kwargs):
        raise NotImplementedError

    def stop_input(self, *args, **kwargs):
        raise NotImplementedError

    def _send_command(self, *args, **kwargs):
        raise NotImplementedError
