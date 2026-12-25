"""Temporary Selector navigation for receipt presentation, without domain edits."""
from __future__ import annotations

from PySide6.QtWidgets import QTabWidget, QWidget
from shiboken6 import isValid

from screen_selector.selector.domain.canvas_image_history import image_display_key


def _canvas_display(selector):
    """The image Canvas shows and its open views, to compare across a visit."""
    canvas = getattr(selector, "canvas_controller", None)
    workspace = getattr(selector, "canvas_workspace", None)
    panes = getattr(workspace, "panes", None)
    return (image_display_key(getattr(canvas, "image_source", None)),
            frozenset(pane.pane_id for pane in panes()) if callable(panes) else frozenset())


class SelectorActionNavigation:
    """Keep Selector's surface tabs and CV blocks in its owner.

    The height of the lower panel belongs to the person: a shown action never changes it.
    """

    def __init__(self, panel):
        self.panel = panel

    def reveal(self, widget, *, current, remember):
        selector = getattr(self.panel, "mw", None)
        tabs = getattr(selector, "capture_tabs", None)
        scopes = (self.panel, selector, tabs)
        if not any(isinstance(scope, QWidget) and isValid(scope)
                   and (scope is widget or scope.isAncestorOf(widget)) for scope in scopes):
            return current()
        # Execution-mode tabs are state, not temporary navigation.
        if isinstance(tabs, QTabWidget) and isValid(tabs):
            for index in range(tabs.count()):
                page = tabs.widget(index)
                if (page is widget or page.isAncestorOf(widget)) and tabs.isTabEnabled(index) and tabs.isTabVisible(index):
                    previous = tabs.currentWidget()
                    if page is not previous:
                        before = _canvas_display(selector)
                        remember(lambda tabs=tabs, page=page, previous=previous, before=before:
                                 self._restore_tab(tabs, page, previous, selector, before))
                        tabs.setCurrentWidget(page)
                        if not current():
                            return False
                    break
        from screen_selector.cv.panel.panel_block import PanelBlock

        ancestors = []
        node = widget.parentWidget()
        while node is not None:
            ancestors.append(node)
            node = node.parentWidget()
        for node in reversed(ancestors):
            if not current() or not isValid(node) or not isValid(widget):
                return False
            # A deliberately hidden or ineligible block remains hidden.
            if isinstance(node, PanelBlock) and node.display_mode() == "collapsed" and node.is_available():
                remember(lambda node=node: self._restore_block(node))
                node.set_display_mode("open")
                if not current():
                    return False
        return current()

    @staticmethod
    def _restore_tab(tabs, page, previous, selector, before):
        image, panes = before
        now_image, now_panes = _canvas_display(selector)
        if now_image != image or not now_panes <= panes:
            # These tabs own what Canvas shows: Learning returns its saved
            # image or opens a dataset sample, Sequences closes its frame pair.
            # The Canvas now shows the agent's work (another image, an added
            # view); switching back would replace it, so the page stays.
            return
        if isValid(tabs) and isValid(page) and isValid(previous) and tabs.currentWidget() is page:
            index = tabs.indexOf(previous)
            if index >= 0 and tabs.isTabEnabled(index) and tabs.isTabVisible(index):
                tabs.setCurrentWidget(previous)

    @staticmethod
    def _restore_block(node):
        if isValid(node) and node.display_mode() == "open":
            node.set_display_mode("collapsed")
