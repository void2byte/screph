"""One screen snip from the hotkey to the timeline.

The desktop is frozen first, with Screph's own windows hidden, so the overlay
never photographs itself or the Selector. The user picks a region, a window or
a screen on that still. The picked pixels are placed by ``SnipPlacementService``
once the Selector has finished its startup, and the window is presented.

While user actions are recorded the snip goes into that recording instead,
unless the user asks for the usual place on the frozen screen.

An agent uses the same still and the same placement without the overlay:
``capture_target`` takes an explicit target instead of a pick. Its ``admit()`` is
called right before the project changes, perhaps long after the order, and raises
``SnipTargetError`` to refuse.
"""

from __future__ import annotations

import logging
import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage

from screen_selector.capture.application.recording_snip import (
    RecordingSnips, RunningRecording, added_text, find_recording, timeline_actions,
)
from screen_selector.capture.application.screen_snip import (
    SNIP_REGION, DesktopLayout, FrozenDesktop, SnipSelection, SnipTargetError, bounding_rect,
    desktop_screens, desktop_windows,
)
from screen_selector.capture.ui.screen_snip_overlay import ScreenSnipOverlay
from screen_selector.selector.application.snip_placement import (
    EXTEND_FRAME, SnipDestination, SnipPlacementError, SnipPlacementService,
)

logger = logging.getLogger(__name__)

STARTUP_WAIT_SECONDS = 60.0


class ScreenSnipController(QObject):
    """Owner of the snip session of one Selector window."""

    finished = Signal(object)  # the placement receipt, or None for a cancel or a failure
    state_changed = Signal()

    def __init__(self, main_window, parent: QObject | None = None) -> None:
        super().__init__(parent or main_window)
        self.main_window = main_window
        self.placement = SnipPlacementService(main_window, parent=self)
        self.placement.placed.connect(self._on_placed)
        self.placement.failed.connect(self._notify)
        self.mode = SNIP_REGION
        self.overlay: ScreenSnipOverlay | None = None
        self.last_error = ""
        self.last_error_code = ""
        # The outcome of the latest snip: an agent starts one and reads it here.
        self.snip_id = 0
        self.last_result: dict | None = None
        self._frozen: FrozenDesktop | None = None
        self._layout: DesktopLayout | None = None
        self._destination: SnipDestination | None = None
        self._exact = False
        self._admit = None
        self._picker = None
        self._present = None
        self._waiting: tuple[QImage, dict] | None = None
        self._waiting_layout: tuple[int, dict] | None = None  # a frame and the edit of its panel
        self._awaiting_markup = False
        self._recording: RunningRecording | None = None  # the recording this snip may go to
        self._adding = False
        self._recording_snips = RecordingSnips(self)
        self._recording_snips.finished.connect(self._on_added_to_recording)
        self._wait_deadline = 0.0
        self._wait_timer = QTimer(self)
        self._wait_timer.setInterval(50)
        self._wait_timer.timeout.connect(self._place_when_ready)

    @property
    def active(self) -> bool:
        return (self._layout is not None or self.overlay is not None or self._waiting is not None
                or self._waiting_layout is not None or self._awaiting_markup or self._adding)

    def _screenshots(self):
        return getattr(self.main_window, "screenshot_service", None)

    def _notify(self, message: str) -> None:
        if message:
            self.main_window.update_status_bar(message)

    def desktop_layout(self) -> DesktopLayout:
        """The screens and windows a snip can take now, in native pixels."""
        screens = desktop_screens()
        return DesktopLayout(bounding_rect(screen.physical for screen in screens), screens, desktop_windows())

    # -- start ---------------------------------------------------------------------------

    def start(self, *, present=None, destination: SnipDestination | None = None) -> bool:
        """Freeze the desktop and let the user pick a part of it.

        ``present(placed)`` is called once the pick is over: the launcher
        shows the Selector window there. Without ``destination`` the snip
        goes where the timeline cursor points.
        """
        return self._begin(picker=None, destination=destination, present=present)

    def capture_target(self, picker, *, destination: SnipDestination | None = None,
                       exact: bool = False, admit=None) -> bool:
        """Freeze the desktop and take what ``picker(frozen)`` selects, without an overlay.

        ``picker`` returns a ``SnipSelection`` or raises ``SnipTargetError`` or
        ``SnipPlacementError``. The result arrives through ``finished`` like a
        picked snip and stays in ``last_result`` under the new ``snip_id``.
        ``exact`` refuses a destination the timeline cannot honour as named.
        """
        started = self._begin(picker=picker, destination=destination, present=None, admit=admit)
        self._exact = bool(exact and started)
        return started

    def attach_image(self, image: QImage, context: dict | None, destination: SnipDestination, *,
                     exact: bool = True, admit=None) -> bool:
        """Put a ready image (a file or a cut of another frame) where a snip would go.

        No desktop still and no pick: the image is placed as soon as the project
        is ready, and the outcome arrives like a snip's, under a new ``snip_id``.
        """
        if self.active:
            self.last_error = self.tr("Снимок экрана уже выполняется.")
            return False
        if image is None or image.isNull():
            self.last_error = self.tr("Изображение пусто.")
            return False
        self.last_error = self.last_error_code = ""
        self._destination, self._exact, self._admit = destination, bool(exact), admit
        self._waiting = (image, dict(context or {}))
        self._wait_deadline = time.monotonic() + STARTUP_WAIT_SECONDS
        self.snip_id += 1
        self.state_changed.emit()
        self._place_when_ready()
        return True

    def edit_frame_layout(self, frame_index: int, edit: dict, *, admit=None) -> bool:
        """Rearrange the attached pieces of a frame's panel; the outcome arrives like a snip's.

        ``edit`` is what ``SnipPlacementService.edit_layout`` takes: move or
        remove one piece, repack all, or trim the empty margins.
        """
        if self.active:
            self.last_error = self.tr("Снимок экрана уже выполняется.")
            return False
        self.last_error = self.last_error_code = ""
        self._waiting_layout, self._admit = (int(frame_index), dict(edit)), admit
        self._wait_deadline = time.monotonic() + STARTUP_WAIT_SECONDS
        self.snip_id += 1
        self.state_changed.emit()
        self._place_when_ready()
        return True

    def edit_frame_layout_from_user(self, frame_index: int, edit) -> bool:
        """Menu command: rearrange the frame's panel and tell the user what happened."""
        edit = {"kind": edit} if isinstance(edit, str) else dict(edit)
        try:
            self.placement.check_layout_edit(int(frame_index), edit)
        except SnipPlacementError as error:
            self._notify(str(error))
            return False
        if not self.edit_frame_layout(int(frame_index), edit):
            self._notify(self.last_error)
            return False
        return True

    def attach_image_file_from_user(self, frame_index: int, side: str) -> bool:
        """Timeline menu command: pick an image file and attach it to the frame on ``side``."""
        from PySide6.QtWidgets import QFileDialog

        path, _filter = QFileDialog.getOpenFileName(
            self.main_window, self.tr("Изображение для кадра {number}").format(number=int(frame_index) + 1), "",
            self.tr("Изображения (*.png *.jpg *.jpeg *.bmp *.webp)"))
        if not path:
            return False
        try:
            image, context = self.placement.load_image_file(path)
            destination = SnipDestination(EXTEND_FRAME, frame_index=int(frame_index), side=str(side))
            self.placement.check(destination, (image.width(), image.height()), exact=True)
        except SnipPlacementError as error:
            self._notify(str(error))
            return False
        if not self.attach_image(image, context, destination, exact=True):
            self._notify(self.last_error)
            return False
        return True

    def _begin(self, *, picker, destination, present, admit=None) -> bool:
        if self.active:
            self.last_error = self.tr("Снимок экрана уже выполняется.")
            return False
        self.last_error = self.last_error_code = ""
        screenshots = self._screenshots()
        if screenshots is None:
            self.last_error = self.tr("Снимок экрана недоступен в этом окне.")
            self._notify(self.last_error)
            return False
        try:
            layout = self.desktop_layout()
        except Exception as error:
            self.last_error = str(error)
            self._notify(self.last_error)
            return False
        self._layout, self._picker, self._destination, self._present = layout, picker, destination, present
        self._admit = admit
        if not screenshots.request_desktop_still(layout.rect, self._on_still):
            self._layout = self._picker = self._present = None
            self.last_error = self.last_error or self.tr("Снимок экрана сейчас недоступен: идёт другой снимок.")
            return False
        self.snip_id += 1
        if picker is None:
            self._hold_recorded_input(True)
        self.state_changed.emit()
        return True

    def _hold_recorded_input(self, held: bool) -> None:
        """The clicks of a pick are not actions of a recording into this timeline."""
        actions = timeline_actions(self.main_window)
        if actions is not None:
            actions.hold_input(held)

    def _on_still(self, pixmap, context) -> None:
        layout, self._layout = self._layout, None
        if pixmap is None or layout is None:
            self._fail(str(context or self.tr("Не удалось снять экран.")))
            return
        try:
            self._frozen = FrozenDesktop(pixmap.toImage(), layout.rect, layout.screens, layout.windows,
                                         int(dict(context or {}).get("captured_at_ns") or time.time_ns()))
        except Exception as error:
            self._fail(str(error))
            return
        if self._picker is not None:
            picker, self._picker = self._picker, None
            try:
                selection = picker(self._frozen)
            except (SnipPlacementError, SnipTargetError) as error:
                self._fail(str(error), error.code)
                return
            self._on_picked(selection)
            return
        self._recording = recording = find_recording(self.main_window)
        self.overlay = ScreenSnipOverlay(
            self._frozen, mode=self.mode, destination_text=self._destination_text(),
            recording_text=recording.label if recording is not None else "",
            # A timeline that is being recorded takes no picture at its cursor.
            place_can_change=recording is None or not recording.in_timeline, parent=self)
        self.overlay.mode_changed.connect(lambda mode: setattr(self, "mode", mode))
        self.overlay.finished.connect(self._on_picked)
        self.overlay.show()
        self.state_changed.emit()

    def _destination_text(self) -> str:
        # Before the Selector has restored its project the timeline is not known yet.
        if getattr(getattr(self.main_window, "frame_service", None), "startup_pending", False):
            return ""
        return self.placement.describe(self._destination)

    def focus(self) -> None:
        """Bring a pick in progress back to the front."""
        if self.overlay is not None:
            self.overlay.activate()

    def cancel(self) -> None:
        if self.overlay is not None:
            self.overlay.cancel()
        elif self._layout is not None:
            screenshots = self._screenshots()
            if screenshots is not None:
                screenshots.cancel_pending_screenshot()
        elif self._waiting is not None or self._waiting_layout is not None:  # still waits for the project
            self._waiting = self._waiting_layout = None
            self._wait_timer.stop()
            self._finish(None)

    # -- pick ----------------------------------------------------------------------------

    def _release(self) -> None:
        screenshots = self._screenshots()
        if screenshots is not None:
            screenshots.release_desktop_still()

    def _on_picked(self, selection: SnipSelection | None) -> None:
        overlay, self.overlay = self.overlay, None
        to_recording = overlay is not None and overlay.to_recording
        if overlay is not None:
            overlay.deleteLater()
        frozen, self._frozen = self._frozen, None
        self._release()
        present, self._present = self._present, None
        image = context = None
        if selection is not None and frozen is not None:
            try:
                image, context = frozen.crop(selection.rect), frozen.capture_context(selection)
            except Exception as error:
                self.last_error = str(error)
                self._notify(self.last_error)
        if callable(present):
            present(image is not None and not to_recording)
        if image is None:
            self._finish(None)
            return
        if to_recording:
            self._destination = None
            self._adding = True
            self._recording_snips.add(self._recording, image, context, requested_by="screen_snip")
            return
        self._waiting = (image, context)
        self._wait_deadline = time.monotonic() + STARTUP_WAIT_SECONDS
        self._place_when_ready()

    def _ready(self) -> bool:
        frame_service = getattr(self.main_window, "frame_service", None)
        capture = getattr(self.main_window, "screen_capture_widget", None)
        pending_import = getattr(capture, "is_media_import_pending", None)
        return (not getattr(frame_service, "startup_pending", False)
                and not (callable(pending_import) and pending_import()))

    def _place_when_ready(self) -> None:
        if self._waiting is None and self._waiting_layout is None:
            self._wait_timer.stop()
            return
        if not self._ready():
            if time.monotonic() >= self._wait_deadline:
                self._waiting = self._waiting_layout = None
                self._wait_timer.stop()
                self._fail(self.tr("Проект не успел открыться: снимок не добавлен."))
            elif not self._wait_timer.isActive():
                self._wait_timer.start()
            return
        self._wait_timer.stop()
        admit = self._admit or (lambda: None)
        try:
            if self._waiting_layout is not None:
                (frame_index, edit), self._waiting_layout = self._waiting_layout, None
                admit()
                receipt = self.placement.edit_layout(frame_index, edit)
            else:
                (image, context), self._waiting = self._waiting, None
                destination, self._destination = self._destination, None
                exact, self._exact = self._exact, False
                admit()
                receipt = self.placement.place(image, context, destination, exact=exact)
        except (SnipPlacementError, SnipTargetError) as error:
            self._fail(str(error), error.code)
            return
        self._notify(self.placement.present(receipt))
        if receipt.get("markup") == "pending":
            # The grown frame is not on Canvas yet; its markup follows on publication.
            self._awaiting_markup = True
            self.state_changed.emit()
        else:
            self._finish(receipt)

    def _on_placed(self, receipt) -> None:
        if self._awaiting_markup and isinstance(receipt, dict):
            self._awaiting_markup = False
            self._finish(dict(receipt))

    def _on_added_to_recording(self, recording, state, error: str) -> None:
        self._adding = False
        self._recording = None
        if state is None:
            self._fail(added_text(recording, error), "snip.recording_failed")
            return
        self._notify(added_text(recording))
        self._finish({"frame_index": state["frame_index"]} if recording.in_timeline
                     else {"recording": state["folder"]})

    # -- end -----------------------------------------------------------------------------

    def _fail(self, message: str, code: str = "snip.capture_failed") -> None:
        self.last_error, self.last_error_code = message, code
        self._picker = None
        self._exact = False
        self._frozen = None
        self._release()
        present, self._present = self._present, None
        if callable(present):
            present(False)
        self._notify(message)
        self._finish(None)

    def _finish(self, receipt) -> None:
        self._hold_recorded_input(False)
        state = "completed" if receipt is not None else ("failed" if self.last_error else "cancelled")
        self.last_result = {"snip_id": self.snip_id, "state": state, "finished_at": time.monotonic()}
        if receipt is not None:
            self.last_result["receipt"] = dict(receipt)
        elif self.last_error:
            self.last_result.update(error_code=self.last_error_code, error=self.last_error)
        self.state_changed.emit()
        self.finished.emit(receipt)
