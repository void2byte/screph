"""Live recording by input events: OS hooks, frames, action track and sidecars.

The recorded application is a separate target process (see
``action_capture_input.py``); OS input comes from another short-lived process.
Before each click the point is checked with ``WindowFromPoint``; keys are sent
only while the target is in the foreground. The capture region or followed
window is the target, so frames never contain other desktop content.
"""
from __future__ import annotations

import ctypes
import json
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import QProcess, QRect
from PySide6.QtWidgets import QApplication, QMessageBox

from application_test_lab.selector_readiness import selector_ready

from .cv_workflow_base import LiveCVWorkflowExecution

_GA_ROOT = 2
_HELPER = Path(__file__).with_name("action_capture_input.py")
_SCOPES = {"selected_region", "follow_active_window"}


class ActionSequenceCaptureExecution(LiveCVWorkflowExecution):
    def __init__(self, context, parent=None, parameters=None):
        super().__init__(context, image_id="capture-action-sequence", parent=parent)
        self.parameters = dict(parameters or {})
        self.capture = None
        self.target = None
        self.target_info = {}
        self.target_result = {}
        self._target_output = ""
        self._input_process = None
        self.original_settings = None
        self.captured_frames = 0
        self._signals_connected = False
        self._user32 = None

    def _frame_captured(self, _frame):
        self.captured_frames += 1

    # --- target process and input confined to it -------------------------
    def _api(self):
        if self._user32 is None:
            api = ctypes.WinDLL("user32", use_last_error=True)
            api.WindowFromPoint.argtypes = [wintypes.POINT]
            api.WindowFromPoint.restype = wintypes.HWND
            api.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
            api.GetAncestor.restype = wintypes.HWND
            self._user32 = api
        return self._user32

    def _target_lines(self):
        if self.target is not None:
            self._target_output += bytes(self.target.readAllStandardOutput()).decode("utf-8", "replace")
        rows = []
        for line in self._target_output.splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        return rows

    def _target_event(self, name):
        return next((row for row in self._target_lines() if row.get("event") == name), None)

    def _start_target(self, x, y):
        self.target = QProcess(self)
        self.target.start(sys.executable, ["-I", str(_HELPER), "target", str(x), str(y)])
        yield self._wait(lambda: self._target_event("ready") is not None,
                         "The action target process did not show its window", 20)
        self.target_info = self._target_event("ready")

    def _stop_target(self):
        if self.target is None:
            return
        self.target.write(b"quit\n")
        self.target.closeWriteChannel()
        yield self._wait(lambda: self.target.state() == QProcess.ProcessState.NotRunning,
                         "The action target process did not exit", 10)
        self.target_result = self._target_event("result") or {}

    def _target_hwnd(self) -> int:
        return int(self.target_info["hwnd"])

    def _owned_point(self, point) -> bool:
        api = self._api()
        window = api.WindowFromPoint(wintypes.POINT(*point))
        root = api.GetAncestor(window, _GA_ROOT) if window else None
        return bool(root) and int(root) == self._target_hwnd()

    def _send_input(self, *args):
        """Run the out-of-process input helper and wait for it without blocking Qt."""
        process = subprocess.Popen(
            [sys.executable, "-I", str(_HELPER), *map(str, args)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._input_process = process
        yield self._wait(lambda: process.poll() is not None, "The input helper did not finish", 10)
        self._input_process = None
        _out, err = process.communicate()
        if process.returncode not in {0, 3}:
            raise RuntimeError(f"The input helper failed ({process.returncode}): {err.strip()[:500]}")
        return process.returncode == 0

    def _click(self, control, label):
        point = tuple(self.target_info[control])
        if not self._owned_point(point):
            raise RuntimeError(f"Another window covers the action target ({label}); no input was sent")
        if not (yield from self._send_input("click", self._target_hwnd(), *point)):
            raise RuntimeError(f"The action target was covered at the {label} click; no click was sent")
        self.final_evidence["input_sent"].append({"kind": "click", "control": control, "target": label,
                                                  "point": list(point)})
        yield self._settle(0.45)

    def _keys(self, keys):
        sent = yield from self._send_input("keys", self._target_hwnd(), *keys)
        self.final_evidence["input_sent"].append(
            {"kind": "key", "keys": list(keys)} if sent
            else {"kind": "keys_skipped", "keys": list(keys), "reason": "target_not_foreground"})
        yield self._settle(0.2)

    # --- scenario ----------------------------------------------------------
    def _workflow(self):
        if sys.platform != "win32":
            from .journeys.base import PrerequisiteUnavailable
            raise PrerequisiteUnavailable("Recording by input events is a Windows feature")
        provider = str(self.parameters.get("provider") or "ll_hooks")
        windows_ui = bool(self.parameters.get("windows_ui", True))
        scope = str(self.parameters.get("capture_scope") or "selected_region")
        if scope not in _SCOPES:
            raise ValueError(f"Unsupported capture scope: {scope}")
        self.final_evidence.update(provider_requested=provider, windows_ui_requested=windows_ui,
                                   capture_scope=scope, input_sent=[])
        self.selector = self.context.ensure_selector()
        self.selector.show()
        yield self._wait(lambda: selector_ready(self.selector), "Selector startup did not finish", 45)
        self.selector.ensure_capture_ui(show=True)
        self.capture = self.selector.screen_capture_widget.controller
        action = self.capture.action_sequence_controller
        settings = self.capture.model.capture_settings
        self.original_settings = settings.get_settings_dict()
        settings.update_source_settings(source_type="screen")
        settings.update_capture_scope_settings(mode=scope)
        yield self._settle(0.3)

        # The recording strategy is chosen through the real source panel combo.
        ui = self.capture.view.ui_manager
        panel = ui.source_panel
        combo = panel.recording_strategy_combo if panel is not None else None
        if combo is None or not combo.isVisibleTo(panel):
            raise AssertionError("The source panel has no visible recording strategy choice for the screen")
        self._choose(combo, "action_sequence")
        yield self._settle(0.2)
        if settings.recording_strategy != "action_sequence":
            raise AssertionError("Choosing 'by input events' did not change the recording strategy")
        self.final_evidence["fps_editor_disabled"] = (
            not ui.fps_spinbox.isEnabled() if getattr(ui, "fps_spinbox", None) is not None else None
        )

        bar = ui.capture_bar
        transport = getattr(bar, "transport_bar", None)
        if transport is None:
            raise RuntimeError("Action capture scenario requires the advanced timeline controls")

        # Default provider is an explicit opt-in: Record must refuse without hooks.
        settings.update_user_action_logging_settings(provider="disabled")
        refusals = []

        def refused(message):
            refusals.append(message)

        action.error_occurred.connect(refused)
        try:
            transport.record_button.click()
        finally:
            action.error_occurred.disconnect(refused)
        # The owner reports the refusal as an acknowledgement message; this
        # scenario reads and closes exactly that message itself.
        notices = [widget for widget in QApplication.topLevelWidgets()
                   if isinstance(widget, QMessageBox) and widget.isVisible()
                   and any(text in widget.text() for text in refusals)]
        for notice in notices:
            notice.accept()
        self.final_evidence["disabled_provider_refusal"] = {
            "messages": refusals, "notice_shown": bool(notices),
            "state": action.recording_state,
        }
        if not refusals or action.recording_state != "stopped":
            raise AssertionError("Recording by input events started without a selected input provider")
        yield self._settle(0.2)

        settings.update_user_action_logging_settings(provider=provider)
        settings.update_automation_context_settings(enabled=True, capture_windows_ui=windows_ui)

        screen = self.selector.screen().availableGeometry()
        # Away from the corner where Windows shows notification toasts.
        yield from self._start_target(screen.center().x() - 180, screen.top() + 140)
        if scope == "selected_region":
            region = QRect(*self.target_info["frame_logical"])
            action.set_capture_region(region)
            self.capture.recording_controller.set_capture_region(region)
        else:
            # The followed window is the foreground one; a click makes it so.
            yield from self._click("edit", "line edit before recording")
        self.final_evidence["target_window"] = dict(self.target_info)

        self.capture.frame_captured.connect(self._frame_captured)
        self._signals_connected = True
        transport.record_button.click()
        yield self._wait(lambda: action.is_recording or action.recording_state == "stopped",
                         "Recording by input events did not leave the starting state", 20)
        if not action.is_recording:
            raise AssertionError("Recording by input events did not start from the Record button")
        diagnostics = action.get_action_sequence_stats()
        self.final_evidence["started"] = {
            "state": self.capture.recording_state(),
            "button_state": getattr(bar, "_recording_state", None),
            "backend": action.capture_backend_id,
            "event_stream": diagnostics.get("event_stream", {}),
            "output_dir": action.get_recording_output_dir(),
        }
        frames_at_start = self.capture.model.get_frame_count()

        yield from self._click("button", "button")
        yield from self._click("edit", "line edit")
        yield from self._keys(("a", "b"))
        yield self._settle(0.9)
        yield from self._keys(("enter",))
        yield self._settle(0.9)

        # Pause/resume through the same toggle button, then one more click.
        transport.record_button.click()
        yield self._wait(lambda: action.is_paused, "Record button did not pause recording by input events", 5)
        frames_paused = self.capture.model.get_frame_count()
        yield from self._click("button", "button while paused")
        self.final_evidence["paused_click_ignored"] = self.capture.model.get_frame_count() == frames_paused
        transport.record_button.click()
        yield self._wait(lambda: action.is_recording, "Record button did not resume recording", 5)
        yield from self._click("button", "button after resume")
        yield self._settle(0.8)
        live_stats = action.get_action_sequence_stats()

        transport.record_stop_button.click()
        yield self._wait(lambda: not self.capture.is_recording(), "Recording did not stop", 10)
        manager = self.capture.model.frame_manager
        yield self._wait(lambda: action.recording_state == "stopped" and not manager.storage_pending,
                         "Action recording storage did not settle", 30)
        yield from self._stop_target()
        yield self._settle(0.3)
        self._collect_evidence(action, frames_at_start, live_stats)
        # Show the tracks the way hovering does, then restore the hover policy.
        hover_enabled = bool(getattr(getattr(bar, "_hover_expansion", None), "enabled", False))
        bar.set_hover_expansion_enabled(False)
        yield self._settle(0.8)
        try:
            self.final_evidence["timeline_screenshot"] = self._grab(bar, "timeline-after-recording")
        finally:
            bar.set_hover_expansion_enabled(hover_enabled)
        self._check_evidence()

    def _grab(self, widget, name):
        path = self.output / f"{name}.png"
        if not widget.grab().save(str(path)):
            raise RuntimeError(f"Could not save {name}")
        return str(path)

    def _collect_evidence(self, action, frames_at_start, live_stats):
        manager = self.capture.model.frame_manager
        records = [record.to_dict() for record in self.capture.model.action_frame_index.records()]
        frame_count = manager.get_frame_count()
        output_dir = Path(action.get_recording_output_dir() or "")
        files = sorted(str(path.relative_to(output_dir)) for path in output_dir.rglob("*")
                       if path.is_file()) if output_dir.is_dir() else []
        events = []
        events_path = output_dir / "action_events.jsonl"
        if events_path.is_file():
            events = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines() if line]
        manifest_path = output_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
        bar = self.capture.view.ui_manager.capture_bar
        layer = getattr(bar, "track_layer", None)
        slices = list(getattr(layer, "_source_track_slices", []) or [])
        tracks = {
            str(getattr(item.descriptor, "track_id", "")): len(tuple(item.items or ()))
            for item in slices
        }
        first_frame = manager.get_frame(0) if frame_count else None
        self.final_evidence.update(
            frames_at_start=frames_at_start,
            frame_count=frame_count,
            frame_size=[first_frame.width(), first_frame.height()] if first_frame is not None else None,
            frames_written=sum(manager.get_frame_storage_state(index)["state"] == "written"
                               for index in range(frame_count)),
            frames_signalled=self.captured_frames,
            live_stats={key: value for key, value in live_stats.items() if key != "storage"},
            action_records=[{key: record.get(key) for key in (
                "action_id", "phase", "event_type", "frame_index", "physical_capture",
                "disk_save_status") if key in record} | {"has_uia": bool(record.get("uia") or record.get("windows_ui"))}
                for record in records],
            event_types=[event.get("type") for event in events],
            output_dir=str(output_dir),
            output_files=files,
            manifest_capture_scope=manifest.get("capture_scope", {}).get("mode"),
            manifest_action_count=manifest.get("action_count"),
            manifest_frame_count=manifest.get("frame_count"),
            manifest_event_stream=manifest.get("event_stream", {}),
            timeline_tracks=tracks,
            frame_context=getattr(self.capture.view.ui_manager, "_timeline_frame_context", ""),
            target_result=dict(self.target_result),
            final_state=self.capture.recording_state(),
            record_button_enabled=self.capture.view.ui_manager.capture_bar.transport_bar.record_button.isEnabled(),
            strategy_combo_enabled=self.capture.view.ui_manager.source_panel.recording_strategy_combo.isEnabled(),
        )

    def _check_evidence(self):
        evidence = self.final_evidence
        problems = []
        types = set(evidence["event_types"])
        if not types & {"mouse_click", "mouse_button_down", "mouse_button_up"}:
            problems.append("no mouse events were recorded")
        keys_sent = any(item["kind"] == "key" for item in evidence["input_sent"])
        if keys_sent and "text_input" not in types:
            problems.append("typed characters were not grouped into one text input action")
        if keys_sent and evidence["target_result"].get("text") != "ab":
            problems.append("the target application did not receive the typed text")
        clicks = [item for item in evidence["input_sent"] if item["kind"] == "click"]
        recorded_clicks = [item for item in clicks
                           if "paused" not in item["target"] and "before recording" not in item["target"]]
        if evidence["event_types"].count("mouse_click") != len(recorded_clicks):
            problems.append(f"{len(recorded_clicks)} clicks while recording, "
                            f"{evidence['event_types'].count('mouse_click')} recorded")
        button_clicks = sum(item["control"] == "button" for item in clicks)
        if evidence["target_result"].get("clicks") != button_clicks:
            problems.append("recording swallowed clicks meant for the application under the cursor")
        if evidence["frame_count"] < 3:
            problems.append(f"too few frames: {evidence['frame_count']}")
        if evidence["frames_written"] != evidence["frame_count"]:
            problems.append("not every frame was written to disk")
        phases = {record.get("phase") for record in evidence["action_records"]}
        if not {"action", "after"} <= phases:
            problems.append(f"action/after phases missing: {sorted(map(str, phases))}")
        for name in ("action_events.jsonl", "action_frame_index.jsonl", "manifest.json"):
            if name not in evidence["output_files"]:
                problems.append(f"sidecar {name} missing")
        if evidence["manifest_capture_scope"] != evidence["capture_scope"]:
            problems.append(f"manifest scope {evidence['manifest_capture_scope']!r}")
        if not evidence["timeline_tracks"].get("builtin.action_sequence"):
            problems.append("the timeline has no action track items")
        if not evidence["paused_click_ignored"]:
            problems.append("a click while paused added frames")
        if evidence["final_state"] != "idle" or not evidence["record_button_enabled"]:
            problems.append(f"controls not idle after stop: {evidence['final_state']}")
        if evidence["windows_ui_requested"] and not any(r["has_uia"] for r in evidence["action_records"]):
            problems.append("no action frame carries Windows UI context")
        if problems:
            raise AssertionError("; ".join(problems))

    def _cleanup(self):
        self.flow.close()
        process = self._input_process
        if process is not None and process.poll() is None:
            process.kill()
            process.wait(5)
        self._input_process = None
        if self.capture is not None:
            if self.capture.is_recording() or self.capture.is_paused():
                self.capture.stop_recording()
            if self._signals_connected:
                self.capture.frame_captured.disconnect(self._frame_captured)
                self._signals_connected = False
            if self.original_settings is not None:
                self.capture.model.capture_settings.load_from_dict(self.original_settings)
        if self.target is not None:
            if self.target.state() != QProcess.ProcessState.NotRunning:
                self.target.kill()
                self.target.waitForFinished(5000)
            self.target.deleteLater()
            self.target = None
