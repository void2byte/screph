"""View adjustments change only what they name, and everything comes back."""

from copy import deepcopy

import pytest
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QApplication, QDialog, QDockWidget, QGroupBox, QHBoxLayout, QMainWindow, QPushButton,
                               QTabWidget, QToolBar, QToolButton, QVBoxLayout, QWidget)

from application_plugins import view_adjustments as engine_module
from application_plugins import view_rules as rules
from application_plugins.settings_schema import VIEW_ADJUSTMENTS_KEY
from application_plugins.view_adjustments import (APPLIED, CLOSED, MISSING, OFF, REFUSED, REPLACED, DeliveredRecord,
                                                  ViewAdjustments)
from application_plugins.view_operations import AdjustmentRefused
from application_plugins.view_records import own_adjustment, valid_view_adjustments
from application_plugins.window_kinds import mark_window
from ui_common.context_picker.widget_lookup import find_action, find_tab, find_widget
from ui_common.context_picker.widget_names import action_path, tab_path, widget_path


class Settings:
    def __init__(self, *records):
        self.value = list(records)

    def get_setting(self, key, default=None, expected_type=None):
        return deepcopy(self.value) if key == VIEW_ADJUSTMENTS_KEY else default

    def apply_settings_patch(self, patch, expected):
        assert expected[VIEW_ADJUSTMENTS_KEY] == self.value and valid_view_adjustments(patch[VIEW_ADJUSTMENTS_KEY])
        self.value = deepcopy(patch[VIEW_ADJUSTMENTS_KEY])
        return True


class Window(QMainWindow):
    mode_changed = Signal(object)

    def __init__(self, qtbot, kind="selector"):
        super().__init__()
        qtbot.addWidget(self)
        self.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.body = QWidget(objectName="body")
        self.setCentralWidget(self.body)
        column = QVBoxLayout(self.body)
        self.panel = QWidget(objectName="panel")
        column.addWidget(self.panel)
        self.row = QHBoxLayout(self.panel)
        for name in ("alpha", "beta", "gamma"):
            button = QPushButton(name.title(), self.panel, objectName=name)
            self.row.addWidget(button, 1 if name == "beta" else 0)
            setattr(self, name, button)
        self.row.addStretch(3)
        self.tabs = QTabWidget(objectName="tabs")
        self.pages = [QWidget(objectName=name) for name in ("first", "second")]
        for page in self.pages:
            self.tabs.addTab(page, page.objectName())
        column.addWidget(self.tabs)
        self.bar = QToolBar("Tools", self, objectName="tools")
        self.addToolBar(self.bar)
        self.zoom = QAction("Zoom", self, objectName="zoom")
        self.grid = QAction("Grid", self, objectName="grid")
        self.bar.addActions([self.zoom, self.grid])
        self.box = QToolButton(objectName="box")
        self.bar.addWidget(self.box)
        self.menu = self.menuBar().addMenu("View")
        self.menu.setObjectName("viewMenu")
        self.ruler = QAction("&Ruler", self, objectName="ruler")
        self.menu.addAction(self.ruler)
        mark_window(self, kind, refresh_on=(self.mode_changed,))


def record(path, operation, value=None, target="widget", window="selector"):
    return {"window": window, "target": target, "path": path, "operation": operation, "value": value}


def settle():
    for _ in range(3):
        QApplication.processEvents()


@pytest.fixture
def make(qtbot, monkeypatch):
    monkeypatch.setattr(engine_module, "_running", None)
    made = []

    def build(*own, delivered=(), window=None, settings=None):
        window = window or Window(qtbot)
        settings = settings or Settings(*own)
        engine = ViewAdjustments(settings, delivered=lambda: tuple(DeliveredRecord(item, 214) for item in delivered))
        made.append(engine)
        window.show()
        engine.watch(window)
        settle()
        return window, engine, settings

    yield build
    for engine in made:
        QApplication.instance().removeEventFilter(engine)
        engine.deleteLater()


def own(path, operation, value=None, target="widget", **options):
    return own_adjustment(record(path, operation, value, target), **options)


def states(engine):
    return [(row.state, row.reason) for row in engine.rows()]


# --- Lookup ------------------------------------------------------------------------------------------


def test_every_path_of_the_picker_leads_back_to_its_control(qtbot):
    window = Window(qtbot)
    assert find_widget(window, widget_path(window.beta)) is window.beta
    assert find_action(window, action_path(window.ruler, window.menu)) == (window.menu, window.ruler)
    assert find_action(window, action_path(window.zoom, window.bar)) == (window.bar, window.zoom)
    assert find_tab(window, tab_path(window.tabs, 1)) == (window.tabs, window.pages[1])


def test_lookup_never_guesses(qtbot):
    window = Window(qtbot)
    assert find_widget(window, "body/panel/missing") is None
    assert find_widget(window, "beta") is None  # the whole path must match
    QPushButton(window.panel, objectName="beta")
    assert find_widget(window, "body/panel/beta") is None  # two controls with one path
    unnamed = QToolButton(window.panel)
    assert find_widget(window, widget_path(unnamed)) is None  # a place is not a name
    copy = QAction("Copy", window, objectName="ruler")
    window.menu.addAction(copy)
    assert find_action(window, "viewMenu/ruler") is None


def test_lookup_stays_inside_the_window(qtbot):
    window = Window(qtbot)
    dialog = QDialog(window)
    QPushButton(dialog, objectName="inside")
    assert find_widget(window, "inside") is None
    dock = QDockWidget("Dock", window, objectName="dock")
    dock.setWidget(QPushButton(objectName="docked"))
    window.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
    path = widget_path(dock.widget())
    assert find_widget(window, path) is dock.widget()


# --- Operations and undo -----------------------------------------------------------------------------


def test_hide_and_give_back(make):
    window, engine, settings = make(own("body/panel/alpha", "hide", caption="Alpha"))
    assert window.alpha.isHidden() and window.alpha.isEnabled() and states(engine) == [(APPLIED, "")]
    engine.give_back(engine.rows()[0])
    assert not window.alpha.isHidden() and settings.value == [] and engine.rows() == ()


def test_what_already_was_so_belongs_to_the_owner(make, qtbot):
    window = Window(qtbot)
    window.alpha.hide()
    _window, engine, _settings = make(own("body/panel/alpha", "hide"), window=window)
    engine.give_back_all()
    assert window.alpha.isHidden()


def test_menu_tab_and_tool_bar_controls_are_hidden_through_their_owner(make):
    window, engine, _settings = make(
        own("viewMenu/ruler", "hide", target="action"), own("tabs_of_nothing/first", "hide", target="tab"),
        own("body/tabs/first", "hide", target="tab"), own("tools/box", "hide"))
    box = next(action for action in window.bar.actions() if window.bar.widgetForAction(action) is window.box)
    assert not window.ruler.isVisible() and not window.tabs.isTabVisible(0) and not box.isVisible()
    assert states(engine) == [(APPLIED, ""), (MISSING, ""), (APPLIED, ""), (APPLIED, "")]
    engine.give_back_all()
    assert window.ruler.isVisible() and window.tabs.isTabVisible(0) and box.isVisible()


def test_a_whole_menu_is_hidden_by_its_own_name(make):
    window, engine, _settings = make(own("viewMenu", "hide"))
    assert not window.menu.menuAction().isVisible()
    engine.give_back_all()
    assert window.menu.menuAction().isVisible()


def test_rename_keeps_ampersands_literal_and_remembers_the_original(make):
    window, engine, _settings = make(own("viewMenu/ruler", "rename", "Cut & paste", target="action"),
                                     own("body/panel/alpha", "rename", "First"))
    window.alpha.setAccessibleName("Alpha")
    assert window.ruler.text() == "Cut && paste" and window.alpha.text() == "First"
    assert [row.original for row in engine.rows()] == ["Ruler", "Alpha"]
    engine.give_back_all()
    assert window.ruler.text() == "&Ruler" and window.alpha.text() == "Alpha"


def test_the_screen_reader_follows_a_new_name(make, qtbot):
    window = Window(qtbot)
    window.alpha.setAccessibleName("Alpha")
    window.beta.setAccessibleName("Starts the beta")
    make(own("body/panel/alpha", "rename", "First"), own("body/panel/beta", "rename", "Second"), window=window)
    assert window.alpha.accessibleName() == "First" and window.beta.accessibleName() == "Starts the beta"


def test_undo_never_overwrites_a_newer_value_of_the_owner(make):
    window, engine, _settings = make(own("body/panel/alpha", "rename", "First"),
                                     own("body/panel/beta", "min_width", 300))
    window.alpha.setText("Busy")
    window.beta.setMinimumWidth(40)
    engine.give_back_all()
    assert window.alpha.text() == "Busy" and window.beta.minimumWidth() == 40


def test_min_width_beats_a_fixed_maximum_and_comes_back(make, qtbot):
    window = Window(qtbot)
    window.alpha.setFixedWidth(50)
    _window, engine, _settings = make(own("body/panel/alpha", "min_width", 200), window=window)
    settle()
    assert window.alpha.width() == 200
    engine.give_back_all()
    assert (window.alpha.minimumWidth(), window.alpha.maximumWidth()) == (50, 50)


# --- When adjustments are applied --------------------------------------------------------------------


def test_a_lazy_page_a_new_language_and_a_new_mode_get_the_adjustments(make):
    window, engine, _settings = make(own("body/panel/late", "hide"), own("body/panel/alpha", "rename", "First"),
                                     own("body/panel/beta", "hide"))
    assert states(engine)[0] == (MISSING, "")
    late = QPushButton("Late", window.panel, objectName="late")
    window.row.addWidget(late)
    late.show()
    window.beta.show()  # the owner shows the control again
    settle()
    assert late.isHidden() and window.beta.isHidden() and states(engine)[0] == (APPLIED, "")
    window.alpha.setText("Альфа")
    QApplication.sendEvent(window, QEvent(QEvent.Type.LanguageChange))
    settle()
    assert window.alpha.text() == "First" and engine.rows()[1].original == "Альфа"
    window.alpha.setText("Mode")
    window.mode_changed.emit(object())
    settle()
    assert window.alpha.text() == "First"
    engine.give_back_all()
    assert window.alpha.text() == "Mode"


def test_an_owner_that_insists_wins_and_the_window_does_not_flicker(make):
    window, engine, _settings = make(own("body/panel/alpha", "hide"))

    class Insistent(QObject):
        shows = 0

        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.Hide and self.shows < 50:
                self.shows += 1
                watched.show()
            return False

    owner = Insistent()
    window.alpha.installEventFilter(owner)
    window.alpha.show()
    for _ in range(30):
        settle()
    assert owner.shows < 10 and not window.alpha.isHidden()
    assert states(engine) == [(REFUSED, rules.MANAGED)]


def test_a_window_of_another_kind_and_a_closed_window_are_untouched(make, qtbot):
    window, engine, _settings = make(own("body/panel/alpha", "hide"), window=Window(qtbot, "code"))
    assert not window.alpha.isHidden() and states(engine) == [(CLOSED, "")]


def test_a_hidden_window_takes_the_last_adjustment_back_when_it_opens(make):
    window, engine, _settings = make(own("body/panel/alpha", "hide"))
    window.hide()
    engine.give_back_all()
    window.show()
    settle()
    assert window.alpha.isVisible() and not engine._filtering


def test_a_deleted_control_and_window_do_not_break_the_others(make):
    window, engine, _settings = make(own("body/panel/alpha", "hide"), own("body/panel/beta", "hide"))
    window.alpha.setParent(None)
    window.alpha.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    window.beta.show()
    settle()
    assert states(engine) == [(MISSING, ""), (APPLIED, "")]
    engine._forget(id(window), engine._windows[id(window)])
    assert states(engine) == [(CLOSED, ""), (CLOSED, "")]


# --- Own and received records ------------------------------------------------------------------------


def test_the_person_wins_over_a_received_adjustment_and_can_switch_it_off(make):
    window, engine, settings = make(own("body/panel/alpha", "rename", "Mine"), delivered=(
        record("body/panel/alpha", "rename", "Theirs"), record("body/panel/beta", "hide")))
    assert window.alpha.text() == "Mine" and window.beta.isHidden()
    assert [state for state, _ in states(engine)] == [APPLIED, REPLACED, APPLIED]
    assert [row.can_give_back for row in engine.rows()] == [True, False, True]
    engine.give_back(engine.rows()[2])
    assert not window.beta.isHidden() and engine.rows()[2].state == OFF
    engine.resume(engine.rows()[2])
    assert window.beta.isHidden()
    engine.give_back_all()
    assert window.alpha.text() == "Alpha" and not window.beta.isHidden()
    assert [row.state for row in engine.rows()] == [OFF, OFF]
    assert not any(item["enabled"] for item in settings.value)


def test_a_failed_save_changes_nothing(make):
    window, engine, settings = make()
    settings.apply_settings_patch = lambda *_: False
    with pytest.raises(OSError):
        engine.add(record("body/panel/alpha", "hide"))
    assert not window.alpha.isHidden() and engine.rows() == ()


# --- Refusals ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("path, operation, target, code", [
    ("codegen_stop_btn", "hide", "widget", rules.PROTECTED),
    ("bar/timelineStop", "hide", "widget", rules.PROTECTED),
    ("SelectorOpenProject", "rename", "action", rules.PROTECTED),
    ("SelectorSaveProject", "hide", "action", rules.PROTECTED),
    ("captureRecordButton", "hide", "widget", rules.PROTECTED),
    ("program_mode_header_combo", "hide", "widget", rules.PROTECTED),
    ("supportChatOpen", "hide", "widget", rules.PROTECTED),
    ("applicationPluginsAction", "hide", "action", rules.PROTECTED),
    ("feedbackMenu", "hide", "widget", rules.PROTECTED),
    ("timelinePlay", "min_width", "widget", rules.MANAGED),
    ("CanvasDeleteElement", "rename", "action", rules.WARNING_NAME),
    ("codegen_run_btn", "rename", "widget", rules.WARNING_NAME),
    ("codegen_stop_btn", "min_width", "widget", ""),
    ("CanvasDeleteElement", "hide", "action", ""),
    ("displayWindow", "rename", "widget", ""),  # the words are whole: "play" is not "display"
    ("branchPicker", "rename", "widget", ""),
])
def test_rules_by_name(path, operation, target, code):
    assert rules.refusal(record(path, operation, target=target)) == code


def test_the_settings_window_is_closed(make, qtbot):
    assert rules.refusal(record("anything", "hide", window="settings")) == rules.CLOSED_WINDOW
    assert not valid_view_adjustments([{**record("a", "hide", window="settings"), "enabled": True, "caption": ""}])
    window, engine, _settings = make(delivered=(record("body/panel/alpha", "hide", window="settings"),),
                                     window=Window(qtbot, "settings"))
    assert not window.alpha.isHidden() and states(engine) == [(REFUSED, rules.CLOSED_WINDOW)]


def test_a_panel_with_a_protected_control_cannot_disappear(make, qtbot):
    window = Window(qtbot)
    QPushButton(window.pages[0], objectName="saveProject")
    window.menu.addAction(QAction("Report", window, objectName="feedbackSend"))
    window.gamma.setProperty("riskAction", True)
    _window, engine, _settings = make(
        own("body/tabs/first", "hide", target="tab"), own("viewMenu", "hide"), own("body/panel", "hide"),
        own("body/panel/gamma", "rename", "Fine"), own("body/panel/gamma", "hide"),
        own("body", "hide"), own("tools", "hide"), window=window)
    assert states(engine) == [
        (REFUSED, rules.HOLDS_PROTECTED), (REFUSED, rules.HOLDS_PROTECTED), (REFUSED, rules.HOLDS_PROTECTED),
        (REFUSED, rules.WARNING_NAME), (REFUSED, rules.PROTECTED), (REFUSED, rules.WINDOW_PART),
        (REFUSED, rules.WINDOW_PART)]
    assert window.tabs.isTabVisible(0) and window.menu.menuAction().isVisible() and window.body.isVisible()


def test_a_control_without_a_caption_is_not_renamed(make):
    _window, engine, _settings = make(own("tools/box", "rename", "Box"))
    assert states(engine) == [(REFUSED, rules.NO_CAPTION)]


def test_a_button_that_shows_only_an_icon_is_not_renamed(make, qtbot):
    from PySide6.QtGui import QIcon, QPixmap

    window = Window(qtbot)
    pixmap = QPixmap(8, 8)
    pixmap.fill(Qt.GlobalColor.red)
    window.box.setText("Box")
    window.box.setIcon(QIcon(pixmap))
    _window, engine, _settings = make(own("tools/box", "rename", "Chest"), window=window)
    assert states(engine) == [(REFUSED, rules.NO_CAPTION)]
    window.box.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    engine.refresh()
    assert window.box.text() == "Chest"


def test_one_pass_walks_through_the_window_once(make, monkeypatch):
    window, engine, _settings = make(*(own(f"body/absent{index}", "hide") for index in range(20)))
    walks = []
    monkeypatch.setattr(Window, "findChildren", lambda *args: walks.append(1) or QMainWindow.findChildren(*args),
                        raising=False)
    engine.refresh()
    assert len(walks) == 1


def test_add_refuses_before_it_saves(make):
    _window, engine, settings = make()
    with pytest.raises(AdjustmentRefused):
        engine.add(record("body/panel/saveProject", "hide"))
    assert settings.value == []


# --- Settings and start ------------------------------------------------------------------------------


@pytest.mark.parametrize("change", [
    {"operation": "delete"}, {"path": "body/QToolButton[2]"}, {"enabled": 1}, {"caption": "x" * 161},
    {"window": "unknown window"}, {"value": 5}, {"extra": 1}, {"operation": "min_width", "value": 5000},
])
def test_a_damaged_record_is_not_accepted(change):
    assert not valid_view_adjustments([{**own("body/panel/alpha", "hide"), **change}])


def test_records_are_unique_and_limited():
    one = own("body/panel/alpha", "rename", "First")
    assert valid_view_adjustments([one])
    assert not valid_view_adjustments([one, own("body/panel/alpha", "rename", "Second")])
    assert valid_view_adjustments([own(f"a{index}", "hide") for index in range(64)])
    assert not valid_view_adjustments([own(f"a{index}", "hide") for index in range(65)])


def test_the_setting_belongs_to_the_registry():
    from settings_modules.settings_registry import build_settings_registry

    assert build_settings_registry().get(VIEW_ADJUSTMENTS_KEY).default_factory() == []


def test_a_window_starts_the_engine_only_for_records(qtbot, monkeypatch):
    monkeypatch.setattr(engine_module, "_running", None)

    def forbidden(*_args, **_options):
        raise AssertionError("the engine started without adjustments")

    monkeypatch.setattr(engine_module, "ViewAdjustments", forbidden)
    window = Window(qtbot)
    mark_window(window, "code", Settings())

    class Broken:
        def get_setting(self, *_args):
            raise OSError("damaged")

    mark_window(window, "code", Broken())
    assert not engine_module.running()


def test_a_marked_window_is_adjusted_when_it_opens(qtbot, monkeypatch):
    monkeypatch.setattr(engine_module, "_running", None)
    window = Window(qtbot, "code")
    mark_window(window, "code", Settings(own_adjustment(record("body/panel/alpha", "hide", window="code"))))
    engine = engine_module._running
    assert engine is not None and not window.alpha.isHidden()
    window.show()
    settle()
    assert window.alpha.isHidden()
    QApplication.instance().removeEventFilter(engine)
    engine.deleteLater()


def test_a_group_box_is_renamed_by_its_title(make, qtbot):
    window = Window(qtbot)
    group = QGroupBox("Old", window.panel, objectName="group")
    window.row.addWidget(group)
    _window, engine, _settings = make(own("body/panel/group", "rename", "New"), window=window)
    assert group.title() == "New"
    engine.give_back_all()
    assert group.title() == "Old"


# --- Choosing a control ------------------------------------------------------------------------------


def picked(window, qtbot):
    from application_plugins.view_chooser import AdjustmentDialog

    qtbot.waitUntil(lambda: window.findChild(AdjustmentDialog) is not None, timeout=3000)
    return window.findChild(AdjustmentDialog)


def test_point_at_a_control_and_rename_it(make, qtbot):
    from PySide6.QtTest import QTest
    from application_plugins.view_chooser import choose_control

    window, engine, settings = make()
    pressed = []
    window.alpha.clicked.connect(lambda: pressed.append(1))
    assert choose_control(window, engine) and not choose_control(window, engine)
    QTest.mouseClick(window.alpha, Qt.MouseButton.LeftButton)
    dialog = picked(window, qtbot)
    assert pressed == [] and "Alpha" in dialog.title.text() and not dialog.isModal()
    dialog.options["rename"].setChecked(True)
    dialog.name_edit.setText("   ")
    dialog.apply_button.click()
    assert settings.value == [] and dialog.isVisible()
    dialog.name_edit.setText("First")
    dialog.apply_button.click()
    assert window.alpha.text() == "First" and settings.value[0]["caption"] == "Alpha"
    assert choose_control(window, engine)  # the previous choice has ended
    window._view_picker.cancel()
    assert window._view_picker is None


def test_a_command_of_a_tool_bar_is_chosen_by_its_own_name(make, qtbot):
    from PySide6.QtTest import QTest
    from application_plugins.view_chooser import choose_control

    window, engine, settings = make()
    assert choose_control(window, engine)
    QTest.mouseClick(window.bar.widgetForAction(window.zoom), Qt.MouseButton.LeftButton)
    dialog = picked(window, qtbot)
    dialog.options["hide"].setChecked(True)
    dialog.apply_button.click()
    assert not window.zoom.isVisible()
    assert (settings.value[0]["target"], settings.value[0]["path"]) == ("action", "tools/zoom")


def test_the_dialog_explains_what_is_not_possible(make, qtbot):
    from application_plugins.view_chooser import AdjustmentDialog

    window = Window(qtbot)
    QPushButton("Delete", window.panel, objectName="deleteAll")
    QPushButton("Save", window.panel, objectName="saveAll")
    _window, engine, settings = make(window=window)
    allowed = {}
    for name in ("deleteAll", "saveAll", "QPushButton[1]"):
        dialog = AdjustmentDialog(window, engine, "widget", f"body/panel/{name}")
        allowed[name] = [operation for operation, option in dialog.options.items() if option.isEnabled()]
        assert all(bool(dialog.reasons[operation].text()) == (not option.isEnabled() and not option.isHidden())
                   for operation, option in dialog.options.items())
    assert allowed == {"deleteAll": ["hide", "min_width"], "saveAll": ["min_width"], "QPushButton[1]": []}
    assert dialog.apply_button.isHidden() and dialog.options["hide"].isHidden()  # only the explanation is left
    assert settings.value == [] and window.alpha.text() == "Alpha"


def test_the_settings_window_offers_no_choice(make, qtbot):
    from application_plugins.view_chooser import choose_control

    window, engine, _settings = make(window=Window(qtbot, "settings"))
    assert not choose_control(window, engine)


def test_the_list_shows_every_adjustment_and_gives_it_back(make, qtbot):
    from PySide6.QtWidgets import QLabel
    from application_plugins.view_page import ViewPage

    window, engine, settings = make(
        own("body/panel/alpha", "rename", "<b>First</b>"), own("body/gone", "hide", caption="Gone"),
        delivered=(record("body/panel/beta", "hide"),))
    page = ViewPage(engine=engine)
    qtbot.addWidget(page)
    page.show()

    def buttons():
        return page.list.widget().findChildren(QPushButton)

    texts = [label.text() for label in page.list.widget().findChildren(QLabel)]
    assert all(label.textFormat() == Qt.TextFormat.PlainText for label in page.findChildren(QLabel))
    assert texts[0] == "Alpha" and "<b>First</b>" in texts[1]
    assert texts[2] == "Gone" and "не найдено в этой версии" in texts[3]
    assert texts[4] == "Beta" and "214" in texts[5]
    assert [button.accessibleName() for button in buttons()] == ["Вернуть: Alpha", "Вернуть: Gone", "Вернуть: Beta"]
    buttons()[0].click()
    assert window.alpha.text() == "Alpha" and len(buttons()) == 2
    settings.apply_settings_patch, save = lambda *_: False, settings.apply_settings_patch
    buttons()[0].click()
    assert not page.status.isHidden() and len(buttons()) == 2
    settings.apply_settings_patch = save
    page.all_button.click()
    assert not window.beta.isHidden() and page.status.isHidden() and not page.all_button.isEnabled()
    buttons()[0].click()  # the received adjustment can be applied again
    assert window.beta.isHidden()


def test_the_window_menu_offers_the_choice_only_where_it_is_open(qtbot, monkeypatch, tmp_path):
    from gui.feedback import composition
    from gui.feedback.workspace import FeedbackWorkspace

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(engine_module, "_running", None)
    window, settings_window = Window(qtbot), Window(qtbot, "settings")
    workspace = FeedbackWorkspace(Settings(), parent=window)
    monkeypatch.setattr(composition, "get_feedback_workspace", lambda _settings: workspace)
    try:
        for item, surface in ((window, "selector"), (settings_window, "settings")):
            composition.install_feedback(item, workspace.settings_manager, surface_id=surface)
        assert not settings_window._feedback_binding.view_action.isVisible()
        action = window._feedback_binding.view_action
        assert action.isVisible() and action in window._feedback_binding.menu.actions()
        window.show()
        status = window.statusBar()
        action.trigger()
        assert window._view_picker is not None and not status.currentMessage()
        window._view_picker.cancel()
        assert workspace.begin(window)  # the other picker of the same window is at work
        action.trigger()
        assert window._view_picker is None and status.currentMessage()
    finally:
        workspace.cleanup()
        engine_module._running.deleteLater()


def test_the_application_filter_ignores_foreign_wrappers():
    from PySide6.QtGui import QStandardItem

    assert ViewAdjustments.eventFilter(object(), QStandardItem(), QEvent(QEvent.Type.Show)) is False
    assert ViewAdjustments.eventFilter(object(), QObject(), QStandardItem()) is False


def test_the_project_map_has_its_kind(qtbot):
    from application_plugins.window_kinds import window_kind
    from runtime.workbench.ui.project_map import ProjectMapWindow

    window = ProjectMapWindow()
    qtbot.addWidget(window)
    assert window_kind(window) == "project_map" and window.objectName() == "runtimeProjectMap"


def test_every_state_and_reason_has_words(qapp):
    from application_plugins import view_texts as texts
    from application_plugins.view_adjustments import AdjustmentRow
    from application_plugins.window_kinds import WINDOW_KINDS
    from runtime.program_changes.documents import VIEW_OPERATIONS

    codes = {value for name, value in vars(rules).items() if name.isupper() and isinstance(value, str)
             and not name.startswith("_")}
    assert codes == set(texts._REASONS) and set(WINDOW_KINDS) == set(texts._WINDOWS)
    assert set(VIEW_OPERATIONS) == set(texts._OPERATIONS)
    for state in (APPLIED, CLOSED, MISSING, REFUSED, REPLACED, OFF):
        row = AdjustmentRow(record("a", "rename", "{0} {x}"), 7, state, rules.MANAGED, "")
        assert "{}" not in texts.state_text(row) and "{0} {x}" in texts.operation_text(row.record)
