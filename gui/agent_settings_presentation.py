"""Temporary Settings navigation, limited to explicitly owned page containers."""

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QScrollArea, QStackedWidget, QTabWidget, QWidget
from shiboken6 import isValid

from gui.ui_helpers import CollapsibleSection


def _path(window, target):
    if not isinstance(target, QWidget) or not isValid(target) or not isValid(window):
        return None
    ancestors = []
    node = target
    while node is not window:
        if node is None:
            return None
        ancestors.append(node)
        node = node.parentWidget()
    pages = tuple(getattr(window, "_page_widgets", ()))
    specs = tuple(getattr(window, "_page_specs", ()))
    page = next(((i, widget) for i, widget in enumerate(pages)
                 if i < len(specs) and widget in ancestors
                 and isinstance(widget, QWidget) and isValid(widget)), None)
    if page is None:
        return None
    navigable = {page[1]}
    tabs, sections = [], []
    for child in ancestors:
        parent = child.parentWidget()
        if isinstance(parent, QStackedWidget):
            if parent is getattr(window, "pages", None) and child is page[1]:
                continue
            owner = parent.parentWidget()
            if not isinstance(owner, QTabWidget):
                # Provider/runtime stacks encode a semantic choice, not navigation.
                if parent.currentWidget() is not child:
                    return None
                continue
            index = owner.indexOf(child)
            if index < 0 or not owner.isTabEnabled(index) or not owner.isTabVisible(index):
                return None
            navigable.add(child)
            tabs.append((owner, index))
        if isinstance(parent, CollapsibleSection) and child is parent._container:
            navigable.add(child)
            sections.append(parent)
    if any(widget.isHidden() and widget not in navigable for widget in ancestors):
        return None
    return page[0], ancestors, list(reversed(tabs)), list(reversed(sections))


def can_reveal_control(window, target):
    """Hidden semantic/provider controls must use a truthful receipt instead."""
    return _path(window, target) is not None


def _finish_previous(window):
    restore = getattr(window, "_agent_settings_navigation_restore", None)
    if callable(restore):
        restore()


def reveal_control(window, target):
    # A multi-key receipt can visit several pages. Finish the previous local
    # transaction before the next cue so its observers do not mistake Agent
    # navigation for the user's choice. The controller's cleanup is idempotent.
    _finish_previous(window)
    path = _path(window, target)
    if path is None:
        return False
    page_index, ancestors, tabs, sections = path
    window_visible = window.isVisible()
    actions, connections = [], []
    touched = [False]
    restored = [False]

    def select_page(index):
        # Native navigation owns the page projection. Temporary feedback must
        # not persist last_settings_page or invoke account/provider handlers.
        with QSignalBlocker(window.nav_list):
            window._select_page_index(index)

    def change(owner, signal, read, write, installed):
        previous = read()
        own_signal = [previous != installed]

        def observe(value):
            if own_signal[0] and value == installed:
                own_signal[0] = False
            else:
                touched[0] = True

        signal.connect(observe)
        connections.append((owner, signal, observe))
        if previous != installed:
            actions.append((owner, read, write, previous, installed))
            write(installed)

    def restore():
        if restored[0]:
            return
        restored[0] = True
        if getattr(window, "_agent_settings_navigation_restore", None) is restore:
            window._agent_settings_navigation_restore = None
        for owner, signal, observe in connections:
            if isValid(owner):
                signal.disconnect(observe)
        if touched[0] or not isValid(window) or getattr(window, "_cleanup_started", False):
            return
        for owner, read, write, previous, installed in reversed(actions):
            if isValid(owner) and read() == installed:
                write(previous)
        if not window_visible and isValid(window):
            window.hide()

    try:
        window.show()
        change(window.pages, window.pages.currentChanged,
               window.pages.currentIndex, select_page, page_index)
        for tab, index in tabs:
            if touched[0] or not isValid(tab):
                break
            change(tab, tab.currentChanged, tab.currentIndex, tab.setCurrentIndex, index)
        for section in sections:
            if touched[0] or not isValid(section):
                break
            change(section, section._toggle_btn.toggled, section.is_expanded,
                   section.set_expanded, True)
        for ancestor in reversed(ancestors):
            if touched[0] or not isValid(ancestor) or not isValid(target):
                break
            if isinstance(ancestor, QScrollArea):
                ancestor.ensureWidgetVisible(target, 16, 16)
        if not isValid(target) or not target.isVisible():
            restore()
            return False
        window._agent_settings_navigation_restore = restore
        return restore
    except Exception:
        restore()
        raise


def reveal_receipt(window, target):
    if target.objectName() != "agentSettingsReceipt":
        return reveal_control(window, target)
    _finish_previous(window)
    visible, target_visible = window.isVisible(), target.isVisible()
    window.show()
    target.show()

    def restore():
        if isValid(target):
            target.setVisible(target_visible)
        if isValid(window) and not visible:
            window.hide()
    return restore
