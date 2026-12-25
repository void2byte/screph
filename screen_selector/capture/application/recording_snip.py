"""A running action recording as the place of a screen snip.

While user actions are recorded, Ctrl+Alt+S adds the picked picture to that recording, between the
actions it was taken between. A recording goes into the timeline of a Selector window or into a
folder of its own; the latter runs in a process of ``screph_action_recording`` and may show a window
of this or another machine.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import threading
import time
from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication, QObject, Signal
from PySide6.QtGui import QImage, QPixmap

logger = logging.getLogger(__name__)

FIND_TIMEOUT_S = 0.4


@dataclass(frozen=True)
class RunningRecording:
    """A recording that takes pictures now.

    ``snapshot`` of a recording in a folder may block and takes the picture as pixels; that of a
    timeline works on the GUI thread and takes a pixmap.
    """

    title: str
    machine: str  # empty for a window of this machine
    snapshot: object
    in_timeline: bool = False

    @property
    def label(self) -> str:
        return f"{self.title} · {self.machine}" if self.machine else self.title


def recordings_exist() -> bool:
    """Whether a recording into a folder may be running: a quick look without asking it."""
    from screph_action_recording.control import has_recordings

    return has_recordings()


def timeline_actions(window):
    """The controller that records actions into the timeline of this window now, or None."""
    capture = getattr(getattr(window, "screen_capture_widget", None), "controller", None)
    actions = getattr(capture, "action_sequence_controller", None)
    return actions if actions is not None and (actions.is_recording or actions.is_paused) else None


def find_recording(window=None, timeout: float = FIND_TIMEOUT_S) -> RunningRecording | None:
    """The recording that takes a snip now: into the timeline of this window, else into a folder.

    Of several recordings one of this machine comes first, then the newest. A recording that does
    not answer in time is left out: the snip must not wait for it.
    """
    actions = timeline_actions(window)
    if actions is not None:
        return RunningRecording(QCoreApplication.translate("RecordingSnip", "таймлайн проекта"), "",
                                actions.add_snapshot, in_timeline=True)
    if not recordings_exist():
        return None
    from screph_action_recording.control import active_recordings

    found: list = []
    search = threading.Thread(target=lambda: found.extend(active_recordings()), name="find-recording", daemon=True)
    search.start()
    search.join(timeout)
    if not found:
        return None
    recording = max(reversed(found), key=lambda item: item.last["machine"]["kind"] == "local")
    machine, source = recording.last["machine"], recording.last.get("window") or {}
    return RunningRecording(str(source.get("title") or source.get("process") or recording.folder.name),
                            "" if machine["kind"] == "local" else str(machine["name"]), recording.snapshot)


def recording_picture(image: QImage):
    """The pixels of an image in the form a recording takes."""
    image = image.convertToFormat(QImage.Format.Format_BGR888)
    return SimpleNamespace(width=image.width(), height=image.height(), stride=image.bytesPerLine(),
                           pixel_format="bgr8", pixels=bytes(image.constBits()))


class RecordingSnips(QObject):
    """Adds pictures to a recording without holding the interface."""

    finished = Signal(object, object, str)  # the recording, what it answered or None, and the error

    def add(self, recording: RunningRecording, image: QImage | None = None, context: dict | None = None,
            **details) -> None:
        """Add ``image`` with its capture ``context``, or a new frame of the recorded source."""
        context = dict(context or {})
        taken_ns = int(context.get("captured_at_ns") or 0)
        age_ms = max(0, (time.time_ns() - taken_ns) // 1_000_000) if taken_ns else 0
        if context.get("capture_target"):
            details["capture_target"] = context["capture_target"]
        if recording.in_timeline:
            pixmap = QPixmap.fromImage(image) if image is not None else None
            record = recording.snapshot(pixmap, metadata=context, age_ms=age_ms, **details)
            self.finished.emit(recording, record, "" if record is not None else QCoreApplication.translate(
                "RecordingSnip", "запись уже закончилась"))
            return
        picture = recording_picture(image) if image is not None else None

        def run():
            try:
                state, error = recording.snapshot(picture, age_ms=age_ms, **details), ""
            except Exception as exc:
                logger.exception("The recording did not take the snip")
                state, error = None, str(exc) or type(exc).__name__
            self.finished.emit(recording, state, error)

        threading.Thread(target=run, name="snip-to-recording", daemon=True).start()


def added_text(recording: RunningRecording, error: str = "") -> str:
    if error:
        return QCoreApplication.translate("RecordingSnip", "Снимок не добавлен в запись действий: {error}").format(
            error=error)
    return QCoreApplication.translate("RecordingSnip", "Снимок добавлен в запись действий: {recording}").format(
        recording=recording.label)
