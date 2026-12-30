"""The person goes over what an agent has made and changed on the Canvas: right, not so, next."""

from __future__ import annotations

import logging

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QToolButton

from screen_selector.cv.panel.processing_settings import binding_title
from screen_selector.selector.application.agent_region_review import (
    CONTENT, CREATED, GEOMETRY, PROCESSING, TEXT, awaits_review, change_author, changed_parts, confirm_regions,
    waiting_regions)
from screen_selector.selector.application.canvas_object_inventory import object_item, object_key
from screen_selector.selector.application.markup_crop_view import subject_bounds
from screen_selector.selector.domain.selection_subject import SelectionSubject, SelectionSubjectKind
from screen_selector.selector.integrations.context_feedback.snapshot import object_ref
from ui_common.context_picker.objects import object_owners
from ui_common.icons import themed_icon

from .agent_roster import agent_roster

logger = logging.getLogger(__name__)

SMALLEST_ON_SCREEN = 24  # pixels: a smaller object is brought closer
ROOM_AROUND = 1.5  # of its size on every side, when it is
A_POINT = 16  # pixels of the picture: the size of a feature which has none

ObjectKey = tuple[str, str]  # "element" or "feature" and its number


class _FreeRoom(QLabel):
    """One line that takes only the room which the buttons leave."""

    def __init__(self, parent) -> None:
        super().__init__(parent)
        self._full = ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def show_text(self, text: str) -> None:
        self._full = text
        self.setToolTip(text)
        self._fit()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        self.setText(self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, self.width()))


class ReviewBar(QFrame):
    """Over the picture while the review goes on."""

    language_changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("agentRegionReview")
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 3, 6, 3)
        row.setSpacing(4)
        self.about = _FreeRoom(self)
        self.right_button, self.wrong_button, self.image_button, self.next_button = (
            QPushButton(self) for _ in range(4))
        self.close_button = QToolButton(self)
        self.close_button.setIcon(themed_icon("close"))
        self.close_button.setAutoRaise(True)
        row.addWidget(self.about, 1)
        for button, name in ((self.right_button, "Right"), (self.wrong_button, "Wrong"),
                             (self.image_button, "Image"), (self.next_button, "Next"), (self.close_button, "Close")):
            button.setObjectName(f"agentRegionReview{name}")
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)  # a click leaves the keys to the Canvas
            row.addWidget(button)
        self.hide()
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.right_button.setText(self.tr("Верно"))
        self.right_button.setToolTip(self.tr("Всё верно, показать следующее (Enter)"))
        self.wrong_button.setText(self.tr("Не так…"))
        self.wrong_button.setToolTip(self.tr("Написать об этом агенту (N)"))
        self.image_button.setText(self.tr("Весь кадр верно"))
        self.image_button.setToolTip(self.tr("Принять всё, что агент сделал на этом кадре"))
        self.next_button.setText(self.tr("Дальше"))
        self.next_button.setToolTip(self.tr("Оставить непроверенным и показать следующее (Page Down)"))
        self.close_button.setToolTip(self.tr("Закончить проверку (Esc). Непроверенное останется отмеченным в проекте"))
        self.close_button.setAccessibleName(self.tr("Закончить проверку"))

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
            self.language_changed.emit()


class AgentRegionReview(QObject):
    """One per Selector. The marks themselves lie in the project."""

    changed = Signal()  # ``fresh`` or ``waiting``

    def __init__(self, main_window) -> None:
        super().__init__(main_window)
        self._window, self._canvas = main_window, main_window.canvas_controller
        self.waiting: frozenset[ObjectKey] = frozenset()
        self._known: frozenset[ObjectKey] = frozenset()  # what waited when the project was opened, or has been offered
        self._queue: tuple = ()   # of this review, in its order
        self._current: ObjectKey | None = None
        self._confirmed = 0
        self.bar = ReviewBar()
        main_window.canvas_workspace.primary_pane().add_row(self.bar)
        self.bar.right_button.clicked.connect(self.confirm)
        self.bar.wrong_button.clicked.connect(self.explain)
        self.bar.image_button.clicked.connect(self.confirm_image)
        self.bar.next_button.clicked.connect(self.next)
        self.bar.close_button.clicked.connect(self.stop)
        self.bar.language_changed.connect(self._present)
        self._reading = QTimer(self, singleShot=True, interval=150, timeout=self._read)
        for signal in (self._canvas.elements_changed_signal, self._canvas.features_changed_signal,
                       main_window.project_undo_service.state_changed):
            signal.connect(self._schedule)
        self._canvas.project_data_loaded.connect(self._project_loaded)
        self._canvas.selection_subject_changed.connect(self._selected)
        self._canvas.view.installEventFilter(self)
        self.changed.connect(agent_roster().review_changed)
        self._project_loaded()

    @property
    def fresh(self) -> frozenset[ObjectKey]:
        """Made or changed while the project is open, and nobody has begun to look at them."""
        return self.waiting - self._known

    @property
    def active(self) -> bool:
        return bool(self._queue)

    # -- what waits

    @Slot()
    def _schedule(self, *_args) -> None:
        if not self._reading.isActive():
            self._reading.start()

    @Slot()
    def _project_loaded(self, *_args) -> None:
        self.stop()
        self._read()
        self._known = self.waiting
        self.changed.emit()

    def _read(self) -> None:
        canvas = self._canvas
        waiting = frozenset(
            (kind, str(key)) for kind, items in (("element", canvas.elements_cache), ("feature", canvas.features_cache))
            for key, item in items.items() if awaits_review(item))
        if waiting != self.waiting:
            self.waiting = waiting
            self._known &= waiting  # the agent may change again what has been looked at
            self.changed.emit()
        self._present()

    # -- the review

    @Slot()
    def start(self) -> None:
        """What an agent has just made, otherwise everything that waits."""
        self._read()
        chosen = self.fresh or self.waiting
        capture = self._window.screen_capture_widget.controller.model.frame_manager
        self._queue = tuple(region for region in waiting_regions(
            self._canvas.elements_cache, capture.timeline_mapping_service(), self._canvas.features_cache)
            if region.key in chosen)
        self._known |= chosen
        self._current, self._confirmed = None, 0
        self.changed.emit()
        self.next()

    @Slot()
    def stop(self) -> None:
        self._queue, self._current = (), None
        self.bar.hide()

    @Slot()
    def next(self) -> None:
        self._step(1)

    def _step(self, direction: int) -> None:
        order = [region.key for region in self._queue]
        place = order.index(self._current) if self._current else -1 if direction > 0 else 0
        around = [order[(place + direction * step) % len(order)] for step in range(1, len(order) + 1)]
        following = next((key for key in around if key in self.waiting), None)
        if following is None:
            said = self.tr("Проверено: {count}").format(count=self._confirmed)
            self.stop()
            self._window.update_status_bar(said)
            return
        self._current = following
        self._present()
        try:
            object_owners().reveal(self._address())
        except (RuntimeError, ValueError):
            logger.warning("agent.region_review.not_shown", exc_info=True)
            self.bar.about.show_text(self.tr("Показать это на кадре не удалось. Нажмите «Дальше»."))

    @Slot()
    def confirm(self) -> None:
        self._confirm((self._current,))

    @Slot()
    def confirm_image(self) -> None:
        self._confirm(self._on_image())

    def _confirm(self, keys) -> None:
        self._confirmed += len(self.waiting.intersection(keys))
        confirm_regions(self._canvas, keys)
        self._read()
        self.next()

    @Slot()
    def explain(self) -> None:
        """The object stays in the queue: the agent is going to correct it."""
        if self._item() is not None:
            kind, identity = self._current
            self._window.agent_chat_tab.message([{"object_kind": kind, "id": identity}])

    def _item(self):
        return object_item(self._canvas, *self._current) if self._current is not None else None

    def _address(self):
        kind = self._current[0]
        return object_ref(self._canvas, kind, object_key(kind, self._item()))

    def _on_image(self) -> tuple[ObjectKey, ...]:
        image = next((region.image for region in self._queue if region.key == self._current), None)
        return tuple(region.key for region in self._queue if region.image == image and region.key in self.waiting)

    @Slot()
    def _present(self) -> None:
        if self._current is None:
            return
        item = self._item()
        left = sum(region.key in self.waiting for region in self._queue)
        about = self.tr("Объект удалён") if item is None else self._about(item)
        self.bar.about.show_text(self.tr("Осталось проверить: {count}").format(count=left) + " · " + about)
        self.bar.wrong_button.setEnabled(item is not None)
        self.bar.image_button.setVisible(len(self._on_image()) > 1)
        self.bar.show()

    def _about(self, item) -> str:
        """What it is, what the agent has done to it, and which agent."""
        try:
            ((_state, facts),) = object_owners().read([self._address()])
        except ValueError:  # the project has no identity yet
            facts = None
        name = facts.label if facts is not None else str(item.name or "")
        what = " — ".join(filter(None, (name, " ".join(str(item.description_human or "").split()))))
        if self._current not in self.waiting:
            return " · ".join((what, self.tr("проверено")))
        words = {CREATED: self.tr("создано"), GEOMETRY: self.tr("изменены границы"),
                 TEXT: self.tr("изменено описание"), CONTENT: self.tr("изменено содержание признака"),
                 PROCESSING: self._processing(item)}
        parts = ", ".join(words[part] for part in changed_parts(item) if part in words)
        return " · ".join(filter(None, (what, parts, change_author(item))))

    def _processing(self, item) -> str:
        binding = (item.properties or {}).get("cv_compute_binding")
        if not binding:
            return self.tr("убрана обработка")
        try:
            return self.tr("изменена обработка: {title}").format(title=binding_title(binding))
        except (KeyError, TypeError, ValueError):  # a method which this copy does not have
            return self.tr("изменена обработка")

    # -- the Canvas

    @Slot()
    def _selected(self, *_args) -> None:
        if self._current is None:
            return
        kind, identity = self._current
        if self._canvas.selection_subject != SelectionSubject(SelectionSubjectKind(kind), identity):
            return
        self._canvas.view.setFocus()
        bounds = subject_bounds(self._item())
        if not bounds:
            return
        left, top, right, bottom = bounds[0]
        width, height = right - left, bottom - top
        scale = float(self._canvas.view.scale_factor or 1.)
        if min(width, height) * scale < SMALLEST_ON_SCREEN:
            side = max(width, height, A_POINT) * ROOM_AROUND
            QTimer.singleShot(0, self, lambda: self._window.view_transform.focus_canvas_bounds(
                (left - side, top - side, width + 2 * side, height + 2 * side)))

    def eventFilter(self, watched, event) -> bool:
        if (self._current is not None and event.type() in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride)
                and not event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
                and not self._drawing() and (act := self._keys().get(event.key()))):
            event.accept()
            if event.type() == QEvent.Type.KeyPress and not event.isAutoRepeat():
                act()
            return True
        return super().eventFilter(watched, event)

    def _drawing(self) -> bool:
        """The keys belong to what the person has begun on the Canvas."""
        canvas = self._canvas
        return (canvas.region_draft_state()["cancel_available"] or canvas.magnetic_lasso_active()
                or canvas.element_controller.is_creating_polygon or canvas.feature_controller.is_creating_polygon
                or canvas.frame_action_state.vertex_edit_subject is not None)

    def _keys(self) -> dict:
        return {Qt.Key.Key_Return: self.confirm, Qt.Key.Key_Enter: self.confirm, Qt.Key.Key_N: self.explain,
                Qt.Key.Key_PageDown: self.next, Qt.Key.Key_PageUp: lambda: self._step(-1),
                Qt.Key.Key_Escape: self.stop}


__all__ = ["AgentRegionReview", "ReviewBar"]
