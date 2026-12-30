"""Visual survey of the composed Selector workspace for a UX review.

The scenario does not judge the interface. It walks the lower panel tabs and
the information panel tabs of the real Selector with a few objects on the
Canvas, saves a screenshot of every state and records facts a reviewer would
otherwise collect by hand: captions that do not fit, icon buttons without a
tooltip or an accessible name, captions in another language than the
interface, buttons much wider than their content, panels that scroll
sideways, and the structure of the menu bar. It changes only the window size
and the current tabs and restores both.
"""

from __future__ import annotations

import json
import re

from time import perf_counter

from PySide6.QtCore import QLocale, Qt
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractScrollArea,
    QApplication,
    QGroupBox,
    QLabel,
    QMenu,
    QTabBar,
    QWidget,
)

from shiboken6 import getCppPointer, isValid

from .workspace_layout import clipped_captions, workspace_facts

SCENARIO_ID = "selector.ux-survey"
WINDOW_SIZES = (("wide", 1600, 1000), ("laptop", 1366, 768))
# A button is reported when it is this much wider than its own size hint.
WIDE_BUTTON_FACTOR = 1.6
WIDE_BUTTON_EXTRA = 120
_LATIN_WORD = re.compile(r"[A-Za-z]{4,}")
_CYRILLIC = re.compile(r"[А-Яа-яЁё]")
# Product and format names that stay in Latin script in every language.
_KNOWN_LATIN = frozenset({
    "screph", "canvas", "code", "python", "opencv", "json", "yolo", "codex", "chatgpt", "openai",
    "ros", "onnx", "pytorch", "png", "jpeg", "roi", "mcp", "sam", "ocr", "vlm", "llm", "gpu", "cpu",
    "url", "http", "https", "windows", "linux", "arduino", "rgb", "fps",
})


def _visible(root, window, kinds):
    return [widget for widget in root.findChildren(QWidget)
            if isinstance(widget, kinds) and widget.isVisibleTo(window)]


def _owner_path(widget, root, depth=3):
    names = []
    parent = widget.parentWidget()
    while parent is not None and parent is not root and len(names) < depth:
        names.append(parent.objectName() or parent.metaObject().className())
        parent = parent.parentWidget()
    return " < ".join(names)


def unnamed_icon_buttons(root, window):
    """Buttons that show only an icon and explain it nowhere."""
    rows = []
    for button in _visible(root, window, QAbstractButton):
        if button.text().strip() or button.icon().isNull():
            continue
        if button.toolTip().strip() or button.accessibleName().strip():
            continue
        rows.append({"object": button.objectName(), "class": button.metaObject().className(),
                     "owner": _owner_path(button, root)})
    return rows


def foreign_captions(root, window, *, russian_interface):
    """Captions with Latin words in a Russian interface; product names are skipped."""
    if not russian_interface:
        return []
    seen, rows = set(), []
    for widget in _visible(root, window, (QLabel, QAbstractButton, QGroupBox, QTabBar)):
        if isinstance(widget, QTabBar):
            texts = [widget.tabText(index) for index in range(widget.count())]
        elif isinstance(widget, QGroupBox):
            texts = [widget.title()]
        else:
            texts = [widget.text()]
        for text in texts:
            plain = re.sub(r"<[^>]+>", " ", text).replace("&", "").strip()
            words = [word for word in _LATIN_WORD.findall(plain) if word.lower() not in _KNOWN_LATIN]
            if not words or plain in seen:
                continue
            seen.add(plain)
            rows.append({"text": plain[:120], "latin_words": words[:6],
                         "mixed": bool(_CYRILLIC.search(plain)), "class": widget.metaObject().className()})
    return rows


def wide_buttons(root, window):
    rows = []
    for button in _visible(root, window, QAbstractButton):
        hint = button.sizeHint().width()
        if hint > 0 and button.width() > max(hint * WIDE_BUTTON_FACTOR, hint + WIDE_BUTTON_EXTRA):
            rows.append({"object": button.objectName(), "text": button.text()[:60],
                         "width": button.width(), "hint": hint})
    return rows


def sideways_scrolls(root, window):
    rows = []
    for area in _visible(root, window, QAbstractScrollArea):
        bar = area.horizontalScrollBar()
        if bar.maximum() > 0:
            rows.append({"object": area.objectName(), "class": area.metaObject().className(),
                         "range": bar.maximum(), "viewport": area.viewport().width(),
                         "owner": _owner_path(area, root)})
    return rows


def interface_facts(root, window, *, russian_interface):
    return {
        "clipped_captions": clipped_captions(root, window),
        "unnamed_icon_buttons": unnamed_icon_buttons(root, window),
        "foreign_captions": foreign_captions(root, window, russian_interface=russian_interface),
        "wide_buttons": wide_buttons(root, window),
        "sideways_scrolls": sideways_scrolls(root, window),
    }


def _submenus(container):
    """Menus of a menu bar or a menu by the C++ address of their action.

    ``QAction.menu()`` is not used: in PySide 6.6 the wrapper of the menu it
    returns dies with the wrapper of the action, and every Python reference
    the application holds to that menu (``_selector_file_menu``) becomes
    invalid although the menu itself stays in the window.
    """
    return {getCppPointer(menu.menuAction())[0]: menu
            for menu in container.findChildren(QMenu, options=Qt.FindChildOption.FindDirectChildrenOnly)}


def menu_structure(menu_bar):
    """Titles, commands and shortcuts of the menu bar in their shown order."""
    def describe(menu, depth=0):
        rows, submenus = [], _submenus(menu)
        for action in menu.actions():
            if action.isSeparator():
                rows.append({"separator": True})
                continue
            row = {"text": action.text(), "shortcut": action.shortcut().toString(),
                   "enabled": action.isEnabled(), "checkable": action.isCheckable()}
            submenu = submenus.get(getCppPointer(action)[0])
            if submenu is not None and depth < 2:
                row["submenu"] = describe(submenu, depth + 1)
            rows.append(row)
        return rows

    menus = _submenus(menu_bar)
    structure = []
    for action in menu_bar.actions():
        if action.isSeparator():
            continue
        menu = menus.get(getCppPointer(action)[0])
        structure.append({"title": action.text(), "items": describe(menu) if menu is not None else []})
    return structure


def _tab_titles(tabs):
    return [tabs.tabText(index) for index in range(tabs.count())]


def _other_window_openers(ex):
    """Modeless windows a user reaches from the Selector; each opener is the public one."""
    selector = ex.selector

    def extensions():
        from application_plugins.launcher import open_plugin_manager
        return open_plugin_manager(selector, settings_manager=selector.settings_manager)

    def privacy():
        from data_privacy_center.launcher import open_data_privacy_center
        return open_data_privacy_center(selector)

    def agent():
        from ai_agent.ui.selector_integration import open_selector_agent_workspace
        ex.preserve_setting("ai_agent.enabled", True)
        return open_selector_agent_workspace(selector)

    return (("extensions", extensions), ("privacy", privacy), ("agent", agent))


def _survey_other_windows(ex, survey, russian, screenshots):
    windows = survey.setdefault("other_windows", [])
    for label, opener in _other_window_openers(ex):
        entry = {"window": label}
        windows.append(entry)
        try:
            window = opener()
        except Exception as error:  # the survey reports, it does not stop
            entry["error"] = f"{type(error).__name__}: {error}"[:300]
            continue
        if window is None or not isinstance(window, QWidget):
            entry["error"] = "the opener returned no window"
            continue
        ex.defer(_close_if_alive, window)
        yield ex.settle(1.2)
        entry.update(title=window.windowTitle(), size=[window.width(), window.height()],
                     minimum_hint=[window.minimumSizeHint().width(), window.minimumSizeHint().height()],
                     **interface_facts(window, window, russian_interface=russian))
        if screenshots:
            path = ex.output / f"survey-window-{label}.png"
            if window.grab().save(str(path)):
                entry["screenshot"] = str(path)
        _close_if_alive(window)
        yield ex.settle(0.4)


def _close_if_alive(window):
    # A window with WA_DeleteOnClose is gone after its first close.
    if isValid(window):
        window.close()


def ux_survey(ex):
    selector = ex.selector
    from i18n.translation_manager import get_translation_manager

    language = str(get_translation_manager(selector.settings_manager).current_language or "")
    russian = language.lower().startswith("ru") if language else (
        QLocale().language() == QLocale.Language.Russian)
    tabs = selector.capture_tabs
    info = selector.info_panel_widget
    ex.defer(selector.resize, selector.size())
    ex.defer(tabs.setCurrentIndex, tabs.currentIndex())
    ex.defer(info.tabs.setCurrentIndex, info.tabs.currentIndex())
    ex.defer(info.element_tree_tabs.setCurrentIndex, info.element_tree_tabs.currentIndex())

    # A few objects of every kind, so that the tree, the graph and the
    # dataset list show their ordinary rows instead of an empty state.
    ex.scene.add("ordinary", (40, 40, 260, 160), name="Кнопка «Сохранить»", publish=False)
    ex.scene.add("ordinary", (300, 40, 600, 300), name="Панель результата", publish=False)
    ex.scene.add("feature", (60, 200, 220, 320), name="Признак: значок", publish=False)
    ex.scene.add("dataset", (320, 60, 420, 140), name="Образец класса", publish=False)
    ex.scene.publish()
    yield ex.settle(0.6)

    survey = ex.final_evidence
    survey["language"] = str(language)
    survey["menus"] = menu_structure(selector.menuBar())
    survey["lower_tabs"] = _tab_titles(tabs)
    survey["info_tabs"] = _tab_titles(info.tabs)
    survey["element_tabs"] = _tab_titles(info.element_tree_tabs)
    states = survey.setdefault("states", [])
    screenshots = ex.parameters.get("screenshots", True)

    def record(label, root, switch_ms=None):
        state = {"state": label, "window": [selector.width(), selector.height()],
                 **interface_facts(root, selector, russian_interface=russian)}
        if switch_ms is not None:
            # How long the tab switch itself kept the interface from responding.
            state["switch_ms"] = round(switch_ms, 1)
        if screenshots:
            state["screenshot"] = ex.screenshot("survey-" + label)
        states.append(state)

    for size_label, width, height in WINDOW_SIZES:
        selector.resize(width, height)
        tabs.setCurrentIndex(0)
        info.tabs.setCurrentIndex(0)
        yield ex.settle(0.7)
        facts = workspace_facts(selector)
        survey.setdefault("workspace", {})[size_label] = {
            key: facts[key] for key in ("window", "window_minimum_hint", "canvas_viewport", "canvas_share",
                                        "tools_dock", "info_dock", "capture_dock", "commands_shown", "status_hint")}
        record(f"{size_label}-tools", selector.tools_dock)
        for index in range(tabs.count()):
            started = perf_counter()
            tabs.setCurrentIndex(index)
            QApplication.processEvents()
            switch_ms = (perf_counter() - started) * 1000
            yield ex.settle(0.9)
            record(f"{size_label}-lower-{index}", selector.capture_dock, switch_ms)
        tabs.setCurrentIndex(0)
        for index in range(info.tabs.count()):
            info.tabs.setCurrentIndex(index)
            yield ex.settle(0.5)
            if info.tabs.currentWidget() is info.elements_tab:
                for inner in range(info.element_tree_tabs.count()):
                    info.element_tree_tabs.setCurrentIndex(inner)
                    yield ex.settle(0.5)
                    record(f"{size_label}-info-{index}-{inner}", selector.info_dock)
            else:
                record(f"{size_label}-info-{index}", selector.info_dock)
        info.tabs.setCurrentIndex(0)
        info.element_tree_tabs.setCurrentIndex(0)

    if ex.parameters.get("other_windows", True):
        yield from _survey_other_windows(ex, survey, russian, screenshots)

    totals = {key: sum(len(state[key]) for state in states)
              for key in ("clipped_captions", "unnamed_icon_buttons", "foreign_captions",
                          "wide_buttons", "sideways_scrolls")}
    survey["totals"] = totals
    (ex.output / "ux-survey.json").write_text(
        json.dumps(survey, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    expected_states = len(WINDOW_SIZES) * (
        1 + tabs.count() + info.tabs.count() - 1 + info.element_tree_tabs.count())
    ex.check("Survey recorded every lower and information tab at each size",
             expected_states, len(states), matches=len(states) == expected_states)
    # Leave the application focus where a user's click would leave it.
    focus = QApplication.focusWidget()
    survey["focus_class"] = None if focus is None else focus.metaObject().className()


def create_execution(context, parameters, parent=None):
    from .base import LiveJourneyExecution
    return LiveJourneyExecution(context, scenario_id=SCENARIO_ID, parameters=parameters,
                                journey=ux_survey, parent=parent)
