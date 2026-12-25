"""Finite owner routing with remembered work focus, independent of domain modules."""

from weakref import ref

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication, QMenu, QMenuBar

from .candidates import alive
from .providers import MAX_CANDIDATES

_WRITES_ABOUT_WORK = "screphWritesAboutWork"


def mark_writes_about_work(widget):
    """``widget`` may stand inside a window of work, like a chat: focus there leaves the objects chosen before."""
    widget.setProperty(_WRITES_ABOUT_WORK, True)


def _writes_about_work(widget):
    while widget is not None and not widget.property(_WRITES_ABOUT_WORK):
        widget = widget.parentWidget()
    return widget is not None


class CompositeProvider(QObject):
    def __init__(self, window, providers):
        super().__init__(window)
        self._window_ref = ref(window)
        self._providers = tuple(providers)
        self._focused = None
        QApplication.instance().focusChanged.connect(self._focus_changed)
        self._focus_changed(None, QApplication.focusWidget())

    def _focus_changed(self, _old, widget):
        window = self._window_ref()
        if not alive(window) or not alive(widget):
            return
        if isinstance(widget, (QMenu, QMenuBar)) or isinstance(widget.window(), QMenu):
            return
        if widget is not window and not window.isAncestorOf(widget) or _writes_about_work(widget):
            return
        # Changing to an unrelated work control clears the old owner. Opening
        # feedback menus/windows retains the last working focus, not every
        # historical selection in every subsystem.
        self._focused = None
        for provider in self._providers:
            if provider.owns_widget(widget):
                provider.remember_focus(widget)
                self._focused = provider
                return

    def targets_at(self, point, surface_id, widget):
        result = []
        for provider in self._providers:
            if provider.owns_widget(widget):
                result.extend(provider.targets_at(point, surface_id, widget))
        if len(result) > MAX_CANDIDATES:
            raise ValueError("Too many owner context candidates")
        return tuple(result)

    def current_targets(self, surface_id):
        return self._focused.current_targets(surface_id) if self._focused is not None else ()

    def named_target(self, reference, surface_id):
        for provider in self._providers:
            factory = getattr(provider, "named_target", None)
            if callable(factory) and (candidate := factory(reference, surface_id)) is not None:
                return candidate
        return None

    def observation_actions(self, observation):
        matches = []
        for provider in self._providers:
            factory = getattr(provider, "observation_actions", None)
            if callable(factory):
                actions = factory(observation)
                if actions is not None:
                    matches.append(actions)
        if len(matches) > 1:
            raise ValueError("Multiple owners claim this observation")
        return matches[0] if matches else None
