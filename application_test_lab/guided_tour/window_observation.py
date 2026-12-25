"""Action-bound captures of the managed demonstration's current Qt windows."""
from __future__ import annotations

from datetime import datetime, timezone
import json

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from .io_utils import write_json
from .movie_io import PngWriter
from .window_capture import capture_window


class WindowObservation(QObject):
    ACTION_EVENTS = frozenset({
        "pointer_end", "click_end", "key_end", "scroll_end", "select",
        "typing_end", "drag_end", "region_reveal_end", "practice_action_end",
        "practice_compute_end", "practice_pointer_end", "action_complete",
        "scene_ready", "step_end", "profile_menu_confirmed", "choice_opened",
    })

    def __init__(self, execution, *, pixels, parent=None):
        super().__init__(parent or execution)
        self.execution = execution
        self.pixels = pixels
        self.root = execution.output / "window-observations"
        self.root.mkdir(parents=True, exist_ok=True)
        self.writer = PngWriter(self.root)
        self.error = ""
        self.closed = False
        self.sequence = 0
        self.action_sequence = 0

    def on_event(self, event, details=None):
        # No timer, debounce or coalescing: each completed action owns its
        # actual pixels before the generator advances to the next action.
        if self.closed or event not in self.ACTION_EVENTS:
            return
        record = self._action_record(event, details)
        try:
            self.sample(event, details=details, _record=record)
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            self._publish({**record, "state": "unavailable", "error": self.error})

    def _action_record(self, reason, details):
        ex = self.execution
        recording = getattr(ex, "recording", None) or getattr(ex, "annotation_recording", None)
        voice = getattr(ex, "demo_narration", None)
        busy = bool(voice is not None and voice.busy)
        expected = getattr(ex, "host", None)
        step = (details or {}).get("step", getattr(recording, "_trace_step", None))
        self.action_sequence += 1
        overlay = getattr(ex, 'overlay', None)
        def label_text(name):
            label = getattr(overlay, name, None)
            return label.text() if label is not None and isValid(label) else ''
        return {
            "action_id": self.action_sequence, "action": reason,
            "action_details": details or {},
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "active_seconds": ex.clock.elapsed(),
            "scenario_id": ex.scenario_id,
            "step": step, "phase": "scene" if step is not None else "between_scenes",
            "speech_text": (getattr(voice, "text", "") if busy
                            else getattr(recording, "_trace_narration", "") if step is not None else ""),
            "audio_busy": busy, "reason": reason,
            "display_text": {"title": label_text('title'), "caption": label_text('caption'),
                             "status": label_text('status')},
            "hints_visible": bool(overlay is not None and isValid(overlay) and overlay.isVisible()),
            "expected_host": type(expected).__name__ if expected is not None else "",
        }

    def _publish(self, record):
        # A missing/currently hidden window replaces latest.json too: an old
        # successful frame must never masquerade as the current scene.
        with (self.root / "observations.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        write_json(self.root / "latest.json", record)
        return record

    def _image(self, window):
        if self.sequence >= 3000:
            raise RuntimeError("Window observation frame limit exceeded")
        image = capture_window(window).image
        if image.isNull():
            raise RuntimeError("Empty demonstration window capture")
        name = f"frames/{self.sequence:06}.png"
        # Captured means detached pixels were queued; close() confirms that
        # every referenced PNG was persisted before writing a passed manifest.
        self.writer.submit(name, image.width(), image.height(), self.pixels(image))
        self.sequence += 1
        return name

    def sample(self, reason="action_complete", *, details=None, _record=None):
        if self.closed:
            return None
        record = dict(_record if _record is not None else self._action_record(reason, details))
        self.check()
        ex = self.execution
        expected = getattr(ex, "host", None)
        if (expected is None or not isValid(expected)
                or not expected.isVisible() or expected.isMinimized()):
            return self._publish({**record, "state": "unavailable",
                                  "error": "No visible current demonstration window"})
        # These APIs return only windows in this managed QApplication. An
        # unrelated foreground application (such as Codex) is never captured.
        popup = QApplication.activePopupWidget()
        # A tour can deliberately present a menu as its current surface. The
        # activeWindow API still points at its parent, so prefer that exact popup.
        active = QApplication.activeWindow()
        modal = QApplication.activeModalWidget()
        if modal is not None:
            # A modeless editor can be owned by the modal settings window.
            # QWidget.isAncestorOf stops at window boundaries; follow owners
            # so its actual active child wins without hiding an unrelated modal.
            owner = active
            while owner is not None and owner is not modal:
                owner = owner.parentWidget()
            if owner is None:
                active = modal
        if popup is expected.window():
            active = popup
        host = active if active is not None else expected
        if not isValid(host) or not host.isVisible() or host.isMinimized():
            return self._publish({**record, "state": "unavailable",
                                  "error": "Current managed window is hidden or minimized"})
        record.update(state="captured", host=type(host).__name__,
                      host_matches_expected=host is expected.window(),
                      window_id=int(host.winId()),
                      expected_window_id=int(expected.window().winId()),
                      host_object_name=host.objectName(),
                      app_active=active is not None, file=self._image(host),
                      window_only=True)
        if popup is not None and popup is not host and isValid(popup) and popup.isVisible():
            record["popup_file"] = self._image(popup)
        return self._publish(record)

    def check(self):
        if self.error or self.writer.error:
            raise RuntimeError(self.error or self.writer.error)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.writer.close()
        self.check()
        write_json(self.root / "manifest.json", {
            "status": "passed", "frame_count": self.sequence,
            "action_count": self.action_sequence, "window_only": True,
            "action_bound": True,
        })
