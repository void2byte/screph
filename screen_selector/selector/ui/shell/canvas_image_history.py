"""Each Canvas pane remembers the images it showed and can return to them.

The presenter keeps one ``CanvasImageHistory`` per pane and the pane's arrows
(``CanvasImageHistoryBar``). It observes what a pane shows: the Canvas source
image (shared by all panes) and the presentation assigned to the pane. A
recorded project change (markup, image edit, Undo) marks the images that were
on screen as "acted on"; the bold arrows skip between them.

Returning to an entry goes through the existing owners: a timeline frame is
shown by seeking Capture (exact ``SourceFrameRef`` mapping, as object source
navigation does), a presentation by the presentation controller, a recent
image outside the timeline by publishing its own unchanged ``CanvasImageSource``
again. The history never edits markup, frames or files and is not saved with
the project; a new document clears it.
"""

from __future__ import annotations

import logging
import time
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from shiboken6 import isValid

from screen_selector.selector.application.authoring.frame_scope import parse_source_frame_ref
from screen_selector.selector.domain.canvas_image_history import (
    CanvasImageHistory,
    ImageDisplay,
    ImageHistoryEntry,
    image_display_key,
)
from screen_selector.selector.ui.canvas.workspace.image_history_bar import (
    CanvasImageHistoryBar,
    ImageHistoryBarState,
    ImageHistoryMenuRow,
)

logger = logging.getLogger(__name__)

SOURCE_PRESENTATION_ID = "source"
THUMBNAIL_SIZE = (96, 60)  # drawn at 48×30 in the list, sharp on HiDPI
# Images outside the timeline cannot be found again by reference; the most
# recent ones are kept to show them again. Each holds a full-size image.
STANDALONE_SOURCE_LIMIT = 6
_BUSY_CAPTURE_STATES = {"starting", "recording", "paused", "stopping"}


class SelectorCanvasImageHistory(QObject):
    """Image history and its arrows for every Canvas pane."""

    changed = Signal(str)  # pane id

    def __init__(self, main_window, *, clock=time.monotonic, wall_clock=time.time,
                 agent_acting=lambda: False) -> None:
        super().__init__(main_window)
        self._agent_acting = agent_acting   # who showed an image: the agent or the user
        self._window = main_window
        self._canvas = main_window.canvas_controller
        self._workspace = main_window.canvas_workspace
        self._clock = clock
        self._wall_clock = wall_clock
        self._histories: dict[str, CanvasImageHistory] = {}
        self._bars: dict[str, CanvasImageHistoryBar] = {}
        self._thumbnails: dict[tuple[str, int], QIcon] = {}
        self._standalone: OrderedDict[str, object] = OrderedDict()
        self._suppressed = False
        self._undo_position: tuple[int, int] | None = None
        self._connections: list[tuple[object, object]] = []
        self._connect(self._canvas.source_image_changed, self._source_changed)
        self._connect(self._canvas.project_data_loaded, self._document_changed)
        presentations = self._presentations()
        if presentations is not None:
            self._connect(presentations.assignment_changed, self._assignment_changed)
        undo = getattr(main_window, "project_undo_service", None)
        if undo is not None:
            self._connect(undo.state_changed, self._project_history_changed)
            self._undo_position = self._read_undo_position(undo)
        self._connect(self._workspace.pane_removed, self._pane_removed)
        self._workspace.register_pane_initializer(self, self._attach_pane)

    def _connect(self, signal, callback) -> None:
        signal.connect(callback)
        self._connections.append((signal, callback))

    def shutdown(self) -> None:
        for signal, callback in self._connections:
            try:
                signal.disconnect(callback)
            except (RuntimeError, TypeError):
                pass
        self._connections.clear()
        if isValid(self._workspace):
            self._workspace.unregister_pane_initializer(self)

    # -- reading -----------------------------------------------------------------------------

    def last_shown(self, *, include_agent: bool = True) -> dict[str, float]:
        """When each timeline frame was last on screen in any pane, by ``SourceFrameRef`` text.

        Monotonic seconds of this session, for ordering only. The project map puts the most
        recently viewed frame on top of its stacks from this, with no record of its own.
        A passing image (shown shorter than the dwell) is not in the history, so not here.
        ``include_agent=False`` leaves out images the agent showed.
        """
        shown: dict[str, float] = {}
        for history in self._histories.values():
            for entry in history.entries:
                frame = entry.display.frame_ref
                if not frame or (entry.by_agent and not include_agent):
                    continue
                if entry.shown_at > shown.get(frame, float("-inf")):
                    shown[frame] = entry.shown_at
        return shown

    def history(self, pane_id: str) -> CanvasImageHistory | None:
        return self._histories.get(str(pane_id))

    def bar(self, pane_id: str) -> CanvasImageHistoryBar | None:
        return self._bars.get(str(pane_id))

    def _presentations(self):
        return getattr(self._window, "canvas_presentation_controller", None)

    def _capture(self):
        return getattr(self._window, "screen_capture_widget", None)

    def _frame_manager(self):
        capture = self._capture()
        return getattr(getattr(getattr(capture, "controller", None), "model", None), "frame_manager", None)

    # -- panes -------------------------------------------------------------------------------

    def _attach_pane(self, pane) -> None:
        pane_id = pane.pane_id
        if pane_id in self._bars:
            return
        history = CanvasImageHistory()
        bar = CanvasImageHistoryBar(pane_id, lambda pane_id=pane_id: self.menu_rows(pane_id))
        bar.step_requested.connect(lambda direction, pane_id=pane_id: self.step(pane_id, direction))
        bar.jump_requested.connect(lambda direction, pane_id=pane_id: self.jump(pane_id, direction))
        bar.entry_requested.connect(lambda entry_id, pane_id=pane_id: self.go_to_entry(pane_id, entry_id))
        self._histories[pane_id] = history
        self._bars[pane_id] = bar
        pane.set_navigation_widget(bar)
        self._observe(pane_id)

    def _pane_removed(self, pane_id: str) -> None:
        pane_id = str(pane_id)
        self._histories.pop(pane_id, None)
        bar = self._bars.pop(pane_id, None)
        if bar is not None and isValid(bar):
            bar.deleteLater()
        for key in [key for key in self._thumbnails if key[0] == pane_id]:
            del self._thumbnails[key]
        self._prune_standalone()

    # -- observation -------------------------------------------------------------------------

    def _display(self, pane_id: str) -> ImageDisplay | None:
        source = getattr(self._canvas, "image_source", None)
        if source is None:
            return None
        key = image_display_key(source)
        if not key:
            return None
        metadata = getattr(getattr(source, "context", None), "metadata", None) or {}
        timeline = metadata.get("preview_timeline_context") or {}
        presentations = self._presentations()
        presentation_id = SOURCE_PRESENTATION_ID
        if presentations is not None:
            presentation_id = presentations.assignment(pane_id) or SOURCE_PRESENTATION_ID
        frame_index = timeline.get("frame_index")
        return ImageDisplay(
            image_key=key,
            presentation_id=presentation_id,
            frame_ref=str(getattr(source, "frame_ref", "") or ""),
            source_ref=str(getattr(source, "source_ref", "") or ""),
            timeline_id=str(timeline.get("timeline_id") or ""),
            frame_index=frame_index if type(frame_index) is int else None,
        )

    def _observe(self, pane_id: str) -> None:
        history = self._histories.get(pane_id)
        if history is None or self._suppressed:
            return
        display = self._display(pane_id)
        if display is None:
            return
        before = history.current
        changed = history.observe(display, now=self._clock(), wall_time=self._wall_clock(),
                                  by_agent=bool(self._agent_acting()))
        current = history.current
        if current is not None and (before is None or current.entry_id != before.entry_id):
            self._remember_image(pane_id, current)
        if changed:
            self._forget_dropped(pane_id)
            self._refresh(pane_id)

    def _source_changed(self, _source) -> None:
        for pane_id in tuple(self._histories):
            self._observe(pane_id)

    def _assignment_changed(self, pane_id: str, _presentation_id: str) -> None:
        self._observe(str(pane_id))

    def _document_changed(self, *_args) -> None:
        """A loaded or new project: the old frames belong to another document."""

        for pane_id, history in self._histories.items():
            history.clear()
            self._refresh(pane_id)
        self._thumbnails.clear()
        self._standalone.clear()
        undo = getattr(self._window, "project_undo_service", None)
        self._undo_position = self._read_undo_position(undo) if undo is not None else None
        for pane_id in tuple(self._histories):
            self._observe(pane_id)

    @staticmethod
    def _read_undo_position(undo) -> tuple[int, int] | None:
        stack = getattr(undo, "stack", None)
        if stack is None or not isValid(stack):
            return None
        # Not the stack's index and count: at its limit every new command drops the oldest
        # one and both numbers stand still, so later actions would no longer mark their image.
        return (id(stack), int(undo.navigation_revision))

    def _project_history_changed(self) -> None:
        undo = getattr(self._window, "project_undo_service", None)
        position = self._read_undo_position(undo) if undo is not None else None
        previous, self._undo_position = self._undo_position, position
        if position is None or previous is None or previous == position:
            return
        if previous[0] != position[0]:
            # A replaced history (another document) is not an action.
            return
        for pane_id, history in self._histories.items():
            if history.mark_acted():
                self._refresh(pane_id)

    # -- thumbnails and standalone images ----------------------------------------------------

    def _remember_image(self, pane_id: str, entry: ImageHistoryEntry) -> None:
        source = getattr(self._canvas, "image_source", None)
        if source is None or image_display_key(source) != entry.display.image_key:
            return
        image = getattr(source, "image", None)
        if image is not None and not image.isNull():
            width, height = THUMBNAIL_SIZE
            thumbnail = image.scaled(
                width, height, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
            self._thumbnails[(pane_id, entry.entry_id)] = QIcon(QPixmap.fromImage(thumbnail))
        if not entry.display.frame_ref:
            key = entry.display.image_key
            self._standalone[key] = source
            self._standalone.move_to_end(key)
            while len(self._standalone) > STANDALONE_SOURCE_LIMIT:
                self._standalone.popitem(last=False)

    def _forget_dropped(self, pane_id: str) -> None:
        history = self._histories.get(pane_id)
        alive = {entry.entry_id for entry in history.entries} if history is not None else set()
        for key in [key for key in self._thumbnails if key[0] == pane_id and key[1] not in alive]:
            del self._thumbnails[key]
        self._prune_standalone()

    def _prune_standalone(self) -> None:
        used = {
            entry.display.image_key
            for history in self._histories.values()
            for entry in history.entries
        }
        for key in [key for key in self._standalone if key not in used]:
            del self._standalone[key]

    # -- navigation --------------------------------------------------------------------------

    def reachable(self, entry: ImageHistoryEntry) -> bool:
        source = getattr(self._canvas, "image_source", None)
        if source is not None and image_display_key(source) == entry.display.image_key:
            return True
        if entry.display.frame_ref:
            return self._timeline_index(entry.display) is not None
        return entry.display.image_key in self._standalone

    def step(self, pane_id: str, direction: int) -> bool:
        history = self._histories.get(str(pane_id))
        if history is None:
            return False
        target = history.step_target(direction, reachable=self.reachable)
        return target is not None and self._go(str(pane_id), target)

    def jump(self, pane_id: str, direction: int) -> bool:
        history = self._histories.get(str(pane_id))
        if history is None:
            return False
        target = history.jump_target(direction, reachable=self.reachable)
        return target is not None and self._go(str(pane_id), target)

    def go_to_entry(self, pane_id: str, entry_id: int) -> bool:
        history = self._histories.get(str(pane_id))
        if history is None:
            return False
        index = history.index_of(int(entry_id))
        return index >= 0 and self._go(str(pane_id), index)

    def _go(self, pane_id: str, index: int) -> bool:
        history = self._histories[pane_id]
        entry = history.request(index)
        if history.cursor == index:
            self._refresh(pane_id)
            return True
        display = entry.display
        source = getattr(self._canvas, "image_source", None)
        same_image = source is not None and image_display_key(source) == display.image_key
        presentations = self._presentations()
        previous = presentations.assignment(pane_id) if presentations is not None else None
        reassigned = False
        if presentations is not None and previous != display.presentation_id:
            if presentations.spec(display.presentation_id) is not None:
                # Observed together with the image below, as one history step.
                self._suppressed = True
                try:
                    presentations.assign(pane_id, display.presentation_id)
                finally:
                    self._suppressed = False
                reassigned = True
        if same_image:
            self._observe(pane_id)
            if history.cursor != index:
                history.cancel_request()
                self._report(self.tr("Представления этого изображения больше нет."))
                self._refresh(pane_id)
                return False
            return True
        reason = self.show_image(display)
        if reason:
            history.cancel_request()
            if reassigned:
                # The image stayed, so its presentation stays too: a refused step back
                # must not leave the current image in the other entry's presentation.
                self._suppressed = True
                try:
                    presentations.assign(pane_id, previous)
                finally:
                    self._suppressed = False
            self._observe(pane_id)
            self._report(reason)
            return False
        # A timeline frame is published asynchronously; the request settles
        # when the pane reports that very image.
        self._refresh(pane_id)
        return True

    def standalone_images(self) -> tuple:
        """The recent images outside the timeline that can still be shown."""
        return tuple(self._standalone.values())

    def show_image(self, display: ImageDisplay) -> str:
        """Ask the owner to show ``display``'s image; a reason when it cannot."""

        if display.frame_ref:
            capture = self._capture()
            if capture is None:
                return self.tr("Таймлайн недоступен.")
            index = self._timeline_index(display)
            if index is None:
                return self.tr("Этого кадра больше нет в таймлайне.")
            state = capture.controller.recording_state()
            if state in _BUSY_CAPTURE_STATES or capture.is_media_import_pending():
                return self.tr("Дождитесь окончания записи или импорта, чтобы вернуться к кадру.")
            manager = self._frame_manager()
            if manager is not None and manager.current_frame == index:
                if not capture.show_current_frame():
                    return self.tr("Не удалось показать кадр.")
            else:
                capture.go_to_frame(index)
            return ""
        source = self._standalone.get(display.image_key)
        if source is None:
            return self.tr("Это изображение не из таймлайна и больше не хранится.")
        self._canvas.set_image_source(source)
        return ""

    def _mapping(self, manager):
        """The timeline mapping, built once per timeline revision."""

        key = (
            id(manager),
            getattr(manager, "timeline_id", None),
            getattr(manager, "timeline_revision", None),
            getattr(manager, "external_source_generation", None),
            manager.get_frame_count(),
        )
        cached = getattr(self, "_mapping_cache", None)
        if cached is not None and cached[0] == key:
            return cached[1]
        mapping = manager.timeline_mapping_service()
        self._mapping_cache = (key, mapping)
        return mapping

    def _timeline_index(self, display: ImageDisplay) -> int | None:
        manager = self._frame_manager()
        ref = parse_source_frame_ref(display.frame_ref)
        if manager is None or ref is None or not manager.get_frame_count():
            return None
        try:
            mapping = self._mapping(manager)
            if display.timeline_id == mapping.timeline_id and display.frame_index is not None:
                try:
                    placement = mapping.resolve_placement(display.frame_index)
                except (LookupError, ValueError):
                    placement = None
                if placement is not None and placement.source_frame_ref == ref:
                    return int(display.frame_index)
            placements = mapping.project_source_ref(ref)
        except (LookupError, ValueError, TypeError):
            return None
        if not placements:
            return None
        if display.frame_index is not None:
            for placement in placements:
                if placement.timeline_frame_index == display.frame_index:
                    return int(placement.timeline_frame_index)
        return int(placements[0].timeline_frame_index)

    def _report(self, text: str) -> None:
        status_bar = getattr(self._window, "statusBar", None)
        if callable(status_bar):
            status_bar().showMessage(text, 6000)

    # -- projection --------------------------------------------------------------------------

    def _refresh(self, pane_id: str) -> None:
        history = self._histories.get(pane_id)
        bar = self._bars.get(pane_id)
        if history is None or bar is None or not isValid(bar):
            return
        bar.set_state(ImageHistoryBarState(
            can_step_back=history.step_target(-1, reachable=self.reachable) is not None,
            can_step_forward=history.step_target(1, reachable=self.reachable) is not None,
            can_jump_back=history.jump_target(-1, reachable=self.reachable) is not None,
            can_jump_forward=history.jump_target(1, reachable=self.reachable) is not None,
            position=history.cursor + 1,
            count=len(history.entries),
        ))
        self.changed.emit(pane_id)

    def menu_rows(self, pane_id: str) -> tuple[ImageHistoryMenuRow, ...]:
        history = self._histories.get(str(pane_id))
        if history is None:
            return ()
        rows = []
        presentations = self._presentations()
        for index in range(len(history.entries) - 1, -1, -1):
            entry = history.entries[index]
            reachable = self.reachable(entry)
            caption = self._caption(entry.display, presentations)
            shown = time.strftime("%H:%M:%S", time.localtime(entry.wall_time))
            tooltip = [self.tr("Показано в {time}").format(time=shown)]
            if entry.acted:
                tooltip.append(self.tr("С изображением что-то делали"))
            if not reachable:
                tooltip.append(self.tr("Вернуться к этому изображению нельзя: его нет в таймлайне"))
            rows.append(ImageHistoryMenuRow(
                entry_id=entry.entry_id,
                text=f"{caption} · {shown}",
                tooltip="\n".join(tooltip),
                icon=self._thumbnails.get((str(pane_id), entry.entry_id)),
                current=index == history.cursor,
                acted=entry.acted,
                enabled=reachable,
            ))
        return tuple(rows)

    def _caption(self, display: ImageDisplay, presentations) -> str:
        if display.frame_ref:
            index = self._timeline_index(display)
            caption = (self.tr("Кадр {number}").format(number=index + 1) if index is not None
                       else self.tr("Кадр вне таймлайна"))
        elif display.source_ref and not display.source_ref.startswith(("memory:", "image:")):
            caption = Path(display.source_ref).name or display.source_ref
        else:
            caption = self.tr("Изображение")
        if display.presentation_id != SOURCE_PRESENTATION_ID:
            spec = presentations.spec(display.presentation_id) if presentations is not None else None
            caption += " · " + (str(getattr(spec, "label", "") or "") or display.presentation_id)
        return caption
