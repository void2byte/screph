"""Session-scoped, read-only Qt selection for feedback context."""

from __future__ import annotations

from typing import Callable
from weakref import ref

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QCursor, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QDockWidget, QMenu, QTabWidget, QWidget

from .candidates import Candidate, CandidateRegistry, alive
from .contracts import MAX_OBSERVATIONS, MAX_SELECTION, Observation
from .presentation import PickerPanel
from ui_common.highlight_overlay import HighlightOverlay
from .providers import OwnerCandidate, ProviderRegistry
from .actions import ObservationActionRegistry
from .ui_actions import ui_snapshot, widget_actions


_MOUSE_EVENTS = {
    QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
    QEvent.Type.MouseButtonDblClick, QEvent.Type.MouseMove,
}
_BLOCKED_EVENTS = {
    QEvent.Type.Wheel, QEvent.Type.ContextMenu, QEvent.Type.Shortcut,
    QEvent.Type.ShortcutOverride, QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate,
    QEvent.Type.TouchEnd, QEvent.Type.TabletPress, QEvent.Type.TabletMove,
    QEvent.Type.TabletRelease,
}


class ContextPicker(QObject):
    """Captures safe widget metadata without dispatching the chosen action.

    Register owner surfaces and stable component IDs before `start()`. Unknown
    widgets receive a session ID, which is deliberately not a durable identity.
    """

    finished = Signal(object)
    cancelled = Signal()
    state_changed = Signal(str)
    capture_failed = Signal(str)

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._surfaces: dict[int, tuple[ref[QWidget], str, Callable[[], bool] | None]] = {}
        self._registry = CandidateRegistry()
        self._providers = ProviderRegistry()
        self.actions = ObservationActionRegistry()
        self._state = "idle"
        self._selected: dict[str, Observation] = {}
        self._candidates: tuple[Candidate | OwnerCandidate, ...] = ()
        self._candidate_index = 0
        self._selection_limit = MAX_OBSERVATIONS
        self._panel: PickerPanel | None = None
        self._primary_surface: ref[QWidget] | None = None
        self._overlays: list[HighlightOverlay] = []
        self._poll = QTimer(self)
        self._poll.setInterval(120)
        self._poll.timeout.connect(self._poll_hover)
        self._notice = ""

    @property
    def state(self) -> str:
        return self._state

    @property
    def observations(self) -> tuple[Observation, ...]:
        return tuple(self._selected.values())

    def register_surface(self, widget: QWidget, surface_id: str,
                         can_start: Callable[[], bool] | None = None) -> None:
        if not alive(widget) or not surface_id:
            raise ValueError("A live surface and nonempty ID are required")
        prior = self._surfaces.get(id(widget))
        self._surfaces[id(widget)] = (ref(widget), surface_id, can_start)
        if prior is None or prior[0]() is not widget:
            widget.destroyed.connect(self._surface_destroyed)

    def register_component(self, widget: QWidget, component_id: str,
                           label: str | None = None) -> None:
        if not alive(widget) or not component_id:
            raise ValueError("A live component and nonempty ID are required")
        self._registry.register_component(widget, component_id, label)

    def register_provider(self, window: QWidget, provider) -> None:
        if id(window) not in self._surfaces:
            raise ValueError("Register the window before its context provider")
        self._providers.register(window, provider)

    def has_provider(self, window: QWidget) -> bool:
        return self._providers.has_provider(window)

    def surface_id(self, window: QWidget) -> str:
        entry = self._surfaces.get(id(window))
        if entry is None or entry[0]() is not window or not alive(window):
            raise ValueError("The context surface is unavailable")
        return entry[1]

    def can_start_for(self, window: QWidget) -> bool:
        try:
            self.surface_id(window)
        except ValueError:
            return False
        return (self._state == "idle" and window.isVisible()
                and self._ready_for_selection(self._live_surfaces()))

    def capture_current(self, window: QWidget, references=None, *, max_observations: int = MAX_SELECTION):
        """Capture the explicit window's selection without changing work state.

        ``references`` name the objects of a menu instead, whatever is selected.
        """
        if self._state != "idle" or not self._ready_for_selection(self._live_surfaces()):
            raise ValueError("Finish the current gesture before capturing selection")
        entry = self._surfaces.get(id(window))
        if entry is None or entry[0]() is not window or not alive(window) or not window.isVisible():
            raise ValueError("The selection owner is unavailable")
        candidates = (self._providers.current(window, entry[1]) if references is None
                      else self._providers.named(window, entry[1], references))
        if not candidates or len(candidates) > max_observations:
            raise ValueError("The selected objects are unavailable or exceed the limit")
        # All-or-nothing: a stale target cannot silently remove one selected object.
        return tuple(self._snapshot(candidate) for candidate in candidates)

    def register_action(self, action: QAction, component_id: str,
                        label: str | None = None) -> None:
        if not alive(action) or not component_id:
            raise ValueError("A live action and nonempty ID are required")
        self._registry.register_action(action, component_id, label)

    def register_tab(self, tabs: QTabWidget, index: int, component_id: str,
                     label: str | None = None) -> None:
        if not alive(tabs) or not 0 <= index < tabs.count() or not component_id:
            raise ValueError("A live tab and nonempty ID are required")
        self._registry.register_tab(tabs, index, component_id, label)

    def start(self, *, max_observations: int = MAX_OBSERVATIONS,
              primary_surface: QWidget | None = None) -> bool:
        if self._state != "idle":
            return False
        if not 1 <= max_observations <= MAX_OBSERVATIONS:
            return False
        surfaces = self._live_surfaces()
        if not self._ready_for_selection(surfaces):
            return False
        app = QApplication.instance()
        assert isinstance(app, QApplication)
        self._registry.clear_session()
        self._selection_limit = max_observations
        self._selected.clear()
        self._candidates = ()
        self._candidate_index = 0
        self._notice = ""
        preferred = primary_surface if alive(primary_surface) else app.activeWindow()
        primary = next((widget for widget, _, _ in surfaces
                        if widget is preferred or (alive(preferred) and widget.isAncestorOf(preferred))),
                       surfaces[0][0])
        if isinstance(preferred, QDockWidget) and preferred.isFloating():
            primary = preferred
        self._primary_surface = ref(primary)
        overlay_parents = {id(widget): widget for widget, _, _ in surfaces}
        for widget, _, _ in surfaces:
            for dock in widget.findChildren(QDockWidget):
                if dock.isFloating() and dock.isVisible():
                    overlay_parents[id(dock)] = dock
        for widget in overlay_parents.values():
            overlay = HighlightOverlay(widget, object_name="contextPickerOverlay")
            self._overlays.append(overlay)
        self._panel = PickerPanel(primary)
        self._panel.done_requested.connect(self.finish)
        self._panel.cancel_requested.connect(self.cancel)
        self._panel.pause_requested.connect(self.suspend)
        self._panel.resume_requested.connect(self.resume)
        self._panel.candidate_requested.connect(self._choose_candidate)
        self._panel.toggle_requested.connect(self._toggle_current)
        self._panel.show()
        self._panel.raise_()
        app.installEventFilter(self)
        self._poll.start()
        self._set_state("selecting")
        self._update_panel()
        return True

    def finish(self) -> None:
        if self._state not in {"selecting", "suspended"}:
            return
        snapshots = self.observations
        self._end()
        self.finished.emit(snapshots)

    def cancel(self) -> None:
        if self._state == "idle":
            return
        self._end()
        self.cancelled.emit()

    def suspend(self) -> None:
        if self._state != "selecting":
            return
        self._poll.stop()
        self._candidates = ()
        self._clear_highlights()
        self._set_state("suspended")
        self._update_panel()

    def resume(self) -> bool:
        if self._state != "suspended":
            return False
        if not self._ready_for_selection(self._live_surfaces()):
            return False
        if not self._live_surfaces():
            self.cancel()
            return False
        self._set_state("selecting")
        self._poll.start()
        self._update_panel()
        return True

    def _ready_for_selection(self, surfaces: list[tuple[QWidget, str, Callable[[], bool] | None]]) -> bool:
        app = QApplication.instance()
        if not isinstance(app, QApplication) or not surfaces:
            return False
        if (app.mouseButtons() != Qt.MouseButton.NoButton or QWidget.mouseGrabber()
                or QWidget.keyboardGrabber() or app.activeModalWidget()):
            return False
        for _, _, guard in surfaces:
            if guard is not None:
                try:
                    if not guard():
                        return False
                except Exception:
                    return False
        return True

    def cleanup(self) -> None:
        if self._state != "idle":
            self._end()
        self._surfaces.clear()
        self._registry.clear()
        self._providers.clear()
        self.actions.clear()

    def _end(self) -> None:
        self._poll.stop()
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.removeEventFilter(self)
        if alive(self._panel):
            self._panel.hide()
            self._panel.deleteLater()
        self._panel = None
        self._primary_surface = None
        for overlay in self._overlays:
            if alive(overlay):
                overlay.hide()
                overlay.deleteLater()
        self._overlays.clear()
        self._candidates = ()
        self._candidate_index = 0
        self._selected.clear()
        self._notice = ""
        self._registry.clear_session()
        self._set_state("idle")

    def _set_state(self, state: str) -> None:
        if self._state != state:
            self._state = state
            self.state_changed.emit(state)

    def _surface_destroyed(self) -> None:
        if self._state != "idle" and (
                not self._live_surfaces()
                or self._primary_surface is None
                or not alive(self._primary_surface())):
            self.cancel()

    def _live_surfaces(self) -> list[tuple[QWidget, str, Callable[[], bool] | None]]:
        result = []
        for record in self._surfaces.values():
            widget = record[0]()
            if alive(widget) and widget.isVisible():
                result.append((widget, record[1], record[2]))
        return result

    def _registered_target(self, target: QObject) -> str | None:
        for root, surface_id, _ in self._live_surfaces():
            current: QObject | None = target
            depth = 0
            while alive(current) and depth < 64:
                if current is root:
                    return surface_id
                current = current.parent()
                depth += 1
        return None

    def _is_panel(self, target: QObject) -> bool:
        current: QObject | None = target
        while alive(current):
            if current is self._panel or current in self._overlays:
                return True
            current = current.parent()
        return False

    def eventFilter(self, target: QObject, event: QEvent) -> bool:
        if not isinstance(event, QEvent) or not isinstance(target, QObject):
            return False
        event_type = event.type()
        if event_type == QEvent.Type.ApplicationDeactivate and self._state == "selecting":
            self.suspend()
            return False
        if event_type == QEvent.Type.Close and id(target) in self._surfaces and self._state != "idle":
            self.cancel()
            return False
        if (event_type == QEvent.Type.Hide and self._state != "idle"
                and self._primary_surface is not None and self._primary_surface() is target):
            self.cancel()
            return False
        if event_type == QEvent.Type.Resize and isinstance(target, QWidget):
            for overlay in self._overlays:
                if alive(overlay) and overlay.parentWidget() is target:
                    overlay.setGeometry(target.rect())
            if alive(self._panel) and self._panel.parentWidget() is target:
                self._panel.set_presentation(len(self._selected), self._current_label(),
                                             self._state == "suspended")
            return False
        if self._state != "selecting" or self._is_panel(target):
            return False
        surface_id = self._registered_target(target)
        if surface_id is None:
            return False
        if event_type == QEvent.Type.InputMethod:
            # A composition may have started before selection. Preserve its
            # commit and stop intercepting before the owner receives it.
            self.suspend()
            return False
        app = QApplication.instance()
        if isinstance(app, QApplication):
            modal = app.activeModalWidget()
            if modal is not None:
                self.suspend()
                return False
        if event_type in _MOUSE_EVENTS:
            if isinstance(event, QMouseEvent):
                self._hover(event.globalPosition().toPoint(), surface_id,
                            target if isinstance(target, QWidget) else None)
            if event_type == QEvent.Type.MouseButtonPress and isinstance(event, QMouseEvent):
                if event.button() == Qt.MouseButton.LeftButton:
                    self._toggle_current()
                elif event.button() == Qt.MouseButton.RightButton and self._candidates:
                    # The popup grabs input so the hit list stays stable while
                    # the pointer travels from the object to the chooser.
                    self._panel.candidates.showPopup()
            event.accept()
            return True
        if event_type in _BLOCKED_EVENTS:
            event.accept()
            return True
        if event_type in {QEvent.Type.KeyPress, QEvent.Type.KeyRelease}:
            if event_type == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
                key = event.key()
                if key == Qt.Key.Key_Escape:
                    self.cancel()
                elif key in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
                    self.finish()
                elif key == Qt.Key.Key_Space:
                    self._toggle_current()
                elif key in {Qt.Key.Key_Tab, Qt.Key.Key_Down}:
                    self._cycle(1)
                elif key in {Qt.Key.Key_Backtab, Qt.Key.Key_Up}:
                    self._cycle(-1)
            event.accept()
            return True
        return False

    def _poll_hover(self) -> None:
        if self._state != "selecting":
            return
        point = QCursor.pos()
        widget = QApplication.widgetAt(point)
        if alive(widget) and not self._is_panel(widget):
            surface_id = self._registered_target(widget)
            if surface_id:
                self._hover(point, surface_id)

    def _hover(self, point: QPoint, surface_id: str,
               widget_hint: QWidget | None = None) -> None:
        if alive(self._panel) and self._panel.candidates.view().isVisible():
            return
        actual = QApplication.widgetAt(point)
        if (alive(actual) and self._registered_target(actual) == surface_id
                and not self._is_panel(actual)):
            hit = actual
        else:
            hit = widget_hint
        if not alive(hit) or self._registered_target(hit) != surface_id or self._is_panel(hit):
            return
        notice = ""
        try:
            owned = self._providers.at(point, surface_id, hit)
        except (ValueError, RuntimeError, TypeError, KeyError):
            owned = ()
            notice = self.tr("Object context unavailable. Only interface information can be selected here.")
        candidates = owned + self._registry.at(point, surface_id, hit)
        if candidates == self._candidates and notice == self._notice:
            # Refresh owner closures even when visible metadata stayed equal.
            self._candidates = candidates
            return
        prior = self._current_candidate()
        self._candidates = candidates
        self._notice = notice
        self._candidate_index = next((i for i, item in enumerate(candidates)
                                      if prior and item.identity == prior.identity), 0)
        self._update_highlights()
        self._update_panel()

    def _current_candidate(self) -> Candidate | OwnerCandidate | None:
        if self._candidates:
            return self._candidates[self._candidate_index % len(self._candidates)]
        return None

    def _current_label(self) -> str:
        candidate = self._current_candidate()
        if candidate is None:
            return ""
        return candidate.label

    def _cycle(self, step: int) -> None:
        if not self._candidates:
            widget = QApplication.widgetAt(QCursor.pos())
            if alive(widget):
                surface_id = self._registered_target(widget)
                if surface_id:
                    self._hover(QCursor.pos(), surface_id)
        if self._candidates:
            self._candidate_index = (self._candidate_index + step) % len(self._candidates)
            self._update_highlights()
            self._update_panel()

    def _choose_candidate(self, index: int) -> None:
        if self._state == "selecting" and 0 <= index < len(self._candidates):
            self._candidate_index = index
            self._notice = ""
            self._update_highlights()
            self._update_panel()

    def _toggle_current(self) -> None:
        if self._state != "selecting":
            return
        candidate = self._current_candidate()
        if candidate is None:
            return
        if candidate.identity in self._selected:
            del self._selected[candidate.identity]
        elif len(self._selected) < self._selection_limit:
            try:
                snapshot = self._snapshot(candidate)
            except (ValueError, RuntimeError, TypeError, KeyError):
                self._notice = self.tr("Object changed or became unavailable. Point to it again.")
                self.capture_failed.emit(self._notice)
                self._update_panel()
                return
            self._selected[candidate.identity] = snapshot
        self._notice = ""
        self._update_highlights()
        self._update_panel()

    def _snapshot(self, candidate):
        if isinstance(candidate, OwnerCandidate):
            observation = candidate.snapshot()
        else:
            observation = ui_snapshot(candidate)
        self.bind_observation_actions(observation, candidate)
        return observation

    def bind_observation_actions(self, observation, candidate=None):
        for window_ref, surface_id, _ in self._surfaces.values():
            window = window_ref()
            if surface_id != observation.surface_id or not alive(window):
                continue
            try:
                actions = (widget_actions(candidate, window) if isinstance(candidate, Candidate)
                           else self._providers.observation_actions(window, observation))
                self.actions.bind(observation, window, actions)
            except (ValueError, RuntimeError, TypeError, KeyError, AttributeError):
                # A missing action route must not discard an already frozen capture.
                pass
            return

    def check_observation_action(self, observation):
        _, window_ref, _ = self.actions.get(observation)
        window = window_ref()
        if self.surface_id(window) != observation.surface_id or not self.can_start_for(window):
            raise ValueError("Finish the current gesture before navigating or refreshing context")

    def accept_refresh(self, original, updated):
        self.actions.inherit(original, updated)
        if updated.target.kind != "ui":
            self.bind_observation_actions(updated)

    def _clear_highlights(self) -> None:
        for overlay in self._overlays:
            if alive(overlay):
                overlay.set_highlights(QRect(), ())

    def _update_highlights(self) -> None:
        candidate = self._current_candidate()
        for overlay in self._overlays:
            if not alive(overlay):
                continue
            parent = overlay.parentWidget()
            surface_id = self._registered_target(parent) if alive(parent) else None
            selected = tuple(QRect(int(item.rect.x), int(item.rect.y),
                                   int(item.rect.width), int(item.rect.height))
                             for item in self._selected.values() if item.surface_id == surface_id)
            hover = candidate.rect if candidate and candidate.surface_id == surface_id else QRect()
            overlay.set_highlights(hover, selected)
        if alive(self._panel):
            self._panel.raise_()

    def _update_panel(self) -> None:
        if alive(self._panel):
            candidate = self._current_label()
            if self._notice:
                candidate = self._notice
            if len(self._selected) >= self._selection_limit and self._current_candidate() is not None:
                candidate = self.tr("Selection limit reached")
            self._panel.set_candidates(tuple(item.label for item in self._candidates), self._candidate_index)
            self._panel.set_presentation(len(self._selected), candidate,
                                         self._state == "suspended")
