"""A screen snip is a rectangle of one frozen desktop, in native pixels."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QColor, QEnterEvent, QGuiApplication, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QToolButton, QWidget

from screen_selector.capture.application.screen_snip import (
    SNIP_REGION, SNIP_SCREEN, SNIP_WINDOW, FrozenDesktop, SnipWindow, bounding_rect,
    desktop_screens, intersect,
)
from screph_capture.contracts import CaptureTargetUnavailableError, PhysicalRect
from screen_selector.capture.ui.screen_snip_overlay import MENU_HIDE_DELAY_MS, ScreenSnipOverlay
from screen_selector.selector.application import screenshot_service as screenshot_module
from tests.test_screenshot_service import FakeCapture, screenshot_service  # noqa: F401 - real service fixture


class _QtScreen:
    def __init__(self, name, geometry, ratio):
        self._name, self._geometry, self._ratio = name, geometry, ratio

    def name(self):
        return self._name

    def geometry(self):
        return QRect(self._geometry)

    def devicePixelRatio(self):
        return self._ratio


def _desktop(windows=()):
    """A 150 % laptop panel left of a 100 % monitor, as Windows reports them."""
    qt = [_QtScreen("DISPLAY1", QRect(0, 0, 1280, 720), 1.5), _QtScreen("DISPLAY2", QRect(1920, 0, 1600, 900), 1.0)]
    monitors = [SimpleNamespace(device_name="DISPLAY1", rect=PhysicalRect(0, 0, 1920, 1080), primary=True),
                SimpleNamespace(device_name="DISPLAY2", rect=PhysicalRect(1920, 0, 1600, 900), primary=False)]
    screens = desktop_screens(qt_screens=qt, monitors=monitors)
    rect = bounding_rect(screen.physical for screen in screens)
    image = QImage(rect.width, rect.height, QImage.Format.Format_RGB32)
    image.fill(QColor("#202020"))
    painter = QPainter(image)
    painter.fillRect(300, 150, 600, 450, QColor("#3070c0"))  # a window on the laptop panel
    painter.fillRect(2000, 100, 400, 300, QColor("#c07030"))  # a window on the monitor
    painter.end()
    return FrozenDesktop(image, rect, screens, tuple(windows), captured_at_ns=123)


def test_screens_map_qt_coordinates_to_native_pixels_per_screen(qapp):
    frozen = _desktop()
    laptop, monitor = frozen.screens
    assert (laptop.physical, monitor.physical) == (PhysicalRect(0, 0, 1920, 1080), PhysicalRect(1920, 0, 1600, 900))
    assert laptop.scale == (1.5, 1.5) and monitor.scale == (1.0, 1.0) and laptop.primary
    assert (laptop.device_name, monitor.device_name) == ("DISPLAY1", "DISPLAY2")
    assert frozen.rect == PhysicalRect(0, 0, 3520, 1080)
    assert laptop.to_physical(200, 100) == (300, 150)
    assert monitor.to_physical(2000, 100) == (2000, 100)
    assert laptop.to_logical(PhysicalRect(300, 150, 600, 450)).getRect() == (200.0, 100.0, 400.0, 300.0)
    # The part of the still shown on a screen covers exactly its Qt geometry.
    pixmap = frozen.screen_pixmap(laptop)
    assert (pixmap.width(), pixmap.height(), pixmap.devicePixelRatio()) == (1920, 1080, 1.5)
    # Qt may name a screen by its model: the monitor at the same origin is the same screen.
    named = desktop_screens(
        qt_screens=[_QtScreen("CVTE TV", QRect(1920, -48, 1280, 720), 1.5)],
        monitors=[SimpleNamespace(device_name="DISPLAY2", rect=PhysicalRect(1920, -48, 1920, 1080), primary=True)])
    assert named[0].physical == PhysicalRect(1920, -48, 1920, 1080) and named[0].primary
    assert (named[0].name, named[0].device_name) == ("CVTE TV", "DISPLAY2")
    # Without a native monitor the rectangle follows from Qt geometry and ratio.
    derived = desktop_screens(qt_screens=[_QtScreen("X", QRect(100, 50, 800, 600), 2.0)], monitors=())
    assert derived[0].physical == PhysicalRect(100, 50, 1600, 1200) and derived[0].device_name == ""


def test_region_window_and_screen_are_cut_in_the_scale_of_the_still(qapp):
    occluded = SnipWindow(2, "behind", 20, PhysicalRect(200, 100, 900, 700))
    top = SnipWindow(1, "front", 10, PhysicalRect(300, 150, 600, 450), "Chrome_WidgetWin_1")
    beyond = SnipWindow(3, "half outside", 30, PhysicalRect(3400, 800, 400, 400))
    frozen = _desktop((top, occluded, beyond))
    laptop, monitor = frozen.screens

    # A drag in Qt coordinates of the 150 % screen gives native pixels.
    region = frozen.select_region(laptop, QPointF(600, 400), QPointF(200, 100))
    assert region.mode == SNIP_REGION and region.rect == PhysicalRect(300, 150, 600, 450)
    image = frozen.crop(region.rect)
    assert (image.width(), image.height()) == (600, 450)
    assert QColor(image.pixel(0, 0)).name() == "#3070c0" == QColor(image.pixel(599, 449)).name()
    # A click is not a region, and a drag is kept on its own screen.
    assert frozen.select_region(laptop, QPointF(10, 10), QPointF(11, 11)) is None
    clamped = frozen.select_region(laptop, QPointF(1000, 600), QPointF(5000, 5000))
    assert clamped.rect == PhysicalRect(1500, 900, 420, 180)

    # The topmost window under the point wins; a window is cut to the desktop.
    assert frozen.window_at(400, 300) is top and frozen.window_at(250, 120) is occluded
    assert frozen.window_at(3000, 1000) is None
    window = frozen.select_window(top)
    assert window.mode == SNIP_WINDOW and window.rect == top.rect and window.window is top
    assert frozen.select_window(beyond).rect == PhysicalRect(3400, 800, 120, 280)
    screen = frozen.select_screen(monitor)
    assert screen.mode == SNIP_SCREEN and screen.rect == monitor.physical
    assert QColor(frozen.crop(screen.rect).pixel(80, 100)).name() == "#c07030"
    assert frozen.select_rect(PhysicalRect(-50, -50, 100, 100)).rect == PhysicalRect(0, 0, 50, 50)
    assert frozen.select_rect(PhysicalRect(9000, 0, 10, 10)) is None
    with pytest.raises(CaptureTargetUnavailableError):
        frozen.crop(PhysicalRect(9000, 0, 10, 10))
    assert intersect(top.rect, monitor.physical) is None

    context = frozen.capture_context(window)
    assert context["capture_provenance"] == "selector_snip" and context["capture_scope_mode"] == "snip_window"
    assert context["capture_origin"] == {"x": 300, "y": 150} and context["raw_size_px"] == {"w": 600, "h": 450}
    assert context["device_pixel_ratio"] == 1.0 and context["captured_at_ns"] == 123
    assert context["capture_target"]["window"] == {
        "title": "front", "class_name": "Chrome_WidgetWin_1", "process_id": 10}
    assert frozen.capture_context(screen)["capture_target"]["kind"] == "monitor"
    assert frozen.capture_context(screen)["capture_target"]["monitor_device_name"] == "DISPLAY2"


def test_global_escape_backend_resolves_without_a_replaced_function(monkeypatch):
    """The other tests replace this function, so its own imports are checked here."""
    from screen_selector.capture.ui import screen_snip_overlay as overlay_module
    from screph_process import platform_support

    monkeypatch.setattr(platform_support, "supports_global_hotkeys", lambda: False)
    assert overlay_module._global_keyboard() is None


@pytest.fixture
def overlay(qtbot, monkeypatch):
    """An overlay over the single screen Qt offers in tests."""
    from screen_selector.capture.ui import screen_snip_overlay as overlay_module

    # No real global keyboard hook in tests; a test that needs one installs a fake.
    monkeypatch.setattr(overlay_module, "_global_keyboard", lambda: None)
    qt_screen = QGuiApplication.primaryScreen()
    screens = desktop_screens(qt_screens=[qt_screen], monitors=())
    rect = bounding_rect(screen.physical for screen in screens)
    image = QImage(rect.width, rect.height, QImage.Format.Format_RGB32)
    image.fill(QColor("#404040"))
    origin = screens[0].physical
    window = SnipWindow(7, "Game", 99, PhysicalRect(origin.left + 100, origin.top + 80, 300, 200))
    frozen = FrozenDesktop(image, rect, screens, (window,))
    created = []

    def create(**options):
        item = ScreenSnipOverlay(frozen, **options)
        picks = []
        item.finished.connect(picks.append)
        item.show(qt_screens=[qt_screen], cursor_position=screens[0].logical.center())
        qtbot.waitExposed(item.surfaces[0])
        created.append(item)
        return item, item.surfaces[0], picks

    yield create, frozen, window
    for item in created:
        item.close()


def test_overlay_drag_takes_a_region_and_esc_or_right_click_cancels(overlay, qtbot):
    create, frozen, _window = overlay
    snip, surface, picks = create(destination_text="Снимок станет новым кадром")
    assert snip.mode == SNIP_REGION and surface.bar.buttons[SNIP_REGION].isChecked()
    assert surface.bar.menu.destination_label.text() == "Снимок станет новым кадром"
    assert surface.cursor().shape() == Qt.CursorShape.CrossCursor
    QTest.mousePress(surface, Qt.MouseButton.LeftButton, pos=QPoint(120, 300))
    QTest.mouseMove(surface, QPoint(260, 380))
    lit = surface.highlight()
    assert lit is not None and lit[0].getRect() == (120.0, 300.0, 140.0, 80.0)
    QTest.mouseRelease(surface, Qt.MouseButton.LeftButton, pos=QPoint(260, 380))
    assert len(picks) == 1 and picks[0].mode == SNIP_REGION
    screen = frozen.screens[0]
    left, top = screen.to_physical(screen.logical.x() + 120, screen.logical.y() + 300)
    right, bottom = screen.to_physical(screen.logical.x() + 260, screen.logical.y() + 380)
    assert picks[0].rect == PhysicalRect(left, top, right - left, bottom - top)
    assert snip.surfaces == []  # the overlay is gone after the pick

    snip, surface, picks = create()
    QTest.mouseClick(surface, Qt.MouseButton.LeftButton, pos=QPoint(200, 300))  # a click is no region
    assert picks == [] and snip.surfaces
    QTest.keyClick(surface, Qt.Key.Key_Escape)
    assert picks == [None]
    snip, surface, picks = create()
    QTest.mouseClick(surface, Qt.MouseButton.RightButton, pos=QPoint(200, 300))
    assert picks == [None]
    snip, surface, picks = create()
    surface.bar.show_menu()  # "Cancel" is an action of the menu
    qtbot.mouseClick(surface.bar.menu.cancel_button, Qt.MouseButton.LeftButton)
    assert picks == [None]


def test_global_esc_cancels_a_pick_whose_still_has_no_keyboard(overlay, qtbot, monkeypatch):
    """A snip started from another program may not get the keyboard; Esc still cancels it."""
    import threading

    from screen_selector.capture.ui import screen_snip_overlay as overlay_module

    class _Keyboard:
        def __init__(self):
            self.hotkeys, self.removed = {}, []

        def add_hotkey(self, key, callback, suppress):
            assert (key, suppress) == ("esc", False)  # observed, never swallowed
            handle = object()
            self.hotkeys[handle] = callback
            return handle

        def remove_hotkey(self, handle):
            self.removed.append(handle)
            self.hotkeys.pop(handle)

    backend = _Keyboard()
    monkeypatch.setattr(overlay_module, "_global_keyboard", lambda: backend)
    create, _frozen, _window = overlay
    snip, _surface, picks = create()
    (callback,) = backend.hotkeys.values()
    hook = threading.Thread(target=callback)  # the library calls back from its hook thread
    hook.start()
    hook.join()
    qtbot.waitUntil(lambda: picks == [None])
    assert snip.surfaces == [] and backend.hotkeys == {} and len(backend.removed) == 1

    snip, surface, picks = create()  # a pick ended otherwise releases the key as well
    QTest.keyClick(surface, Qt.Key.Key_Escape)
    assert picks == [None] and backend.hotkeys == {} and len(backend.removed) == 2


def test_overlay_picks_a_window_or_a_screen_by_mode(overlay, qtbot):
    create, frozen, window = overlay
    snip, surface, picks = create()
    modes = []
    snip.mode_changed.connect(modes.append)
    qtbot.mouseClick(surface.bar.buttons[SNIP_WINDOW], Qt.MouseButton.LeftButton)
    assert snip.mode == SNIP_WINDOW and modes == [SNIP_WINDOW]

    def fill(mode):  # the colour of the button face beside its icon
        return QColor(surface.bar.buttons[mode].grab().toImage().pixel(4, 4))

    def distance(first, second):
        return sum(abs(a - b) for a, b in zip(first.getRgb()[:3], second.getRgb()[:3]))

    chosen, other, accent = fill(SNIP_WINDOW), fill(SNIP_REGION), surface.bar.palette().highlight().color()
    # The chosen mode is tinted with the highlight colour, the others are not:
    # the mode reads at a glance on a bar that has no words.
    assert chosen != other == fill(SNIP_SCREEN) and distance(chosen, accent) < distance(other, accent)
    button = surface.bar.buttons[SNIP_WINDOW]
    assert button.text() == "" and button.accessibleName() == "Окно" and "клавиша 2" in button.toolTip()
    assert button.icon().name() == "compact-window"
    assert surface.cursor().shape() == Qt.CursorShape.PointingHandCursor
    screen = frozen.screens[0]
    inside = screen.to_logical(window.rect).center().toPoint() - screen.logical.topLeft()
    QTest.mouseMove(surface, inside)
    assert surface.highlight()[1] == window.rect
    QTest.mouseClick(surface, Qt.MouseButton.LeftButton, pos=QPoint(surface.width() - 5, surface.height() - 5))
    assert picks == []  # no window there
    QTest.mouseClick(surface, Qt.MouseButton.LeftButton, pos=inside)
    assert len(picks) == 1 and picks[0].mode == SNIP_WINDOW and picks[0].window is window

    snip, surface, picks = create(mode=SNIP_SCREEN)
    QTest.keyClick(surface, Qt.Key.Key_1)
    assert snip.mode == SNIP_REGION and surface.bar.buttons[SNIP_REGION].isChecked()
    QTest.keyClick(surface, Qt.Key.Key_3)
    QTest.mouseClick(surface, Qt.MouseButton.LeftButton, pos=QPoint(50, 300))
    assert picks[0].mode == SNIP_SCREEN and picks[0].rect == screen.physical


def _hover(widget, inside=True):
    event = QEnterEvent(QPointF(3, 3), QPointF(3, 3), QPointF(3, 3)) if inside else QEvent(QEvent.Type.Leave)
    QApplication.sendEvent(widget, event)


def test_bar_is_a_narrow_icon_row_and_the_rest_is_in_its_menu(overlay, qtbot):
    create, _frozen, _window = overlay
    snip, surface, picks = create(destination_text="Снимок станет новым кадром")
    bar, menu = surface.bar, surface.bar.menu
    # Only icons on the bar: the three modes and the handle of the menu.
    buttons = bar.findChildren(QToolButton)
    assert [button.objectName() for button in buttons] == [
        "screenSnipMode_region", "screenSnipMode_window", "screenSnipMode_screen", "screenSnipMore"]
    assert bar.findChildren(QLabel) == [] and all(button.text() == "" for button in buttons)
    assert all(button.accessibleName() and button.toolTip() and not button.icon().isNull() for button in buttons)
    assert {mode: button.icon().name() for mode, button in bar.buttons.items()} == {
        SNIP_REGION: "compact-select-area", SNIP_WINDOW: "compact-window", SNIP_SCREEN: "compact-monitor"}
    assert bar.height() <= 40 and bar.width() <= 180
    # The screen shows through the bar.
    shown = surface.grab().toImage()
    middle = bar.y() + bar.height() // 2
    through, beside = QColor(shown.pixel(bar.x() + 2, middle)), QColor(shown.pixel(bar.x() - 6, middle))
    assert through != beside and through != bar.palette().window().color()

    # The pointer on the handle opens the menu under the bar, by its right edge.
    assert not menu.isVisible()
    _hover(bar.more_button)
    assert menu.isVisible() and menu.y() > bar.geometry().bottom()
    assert menu.geometry().right() == bar.geometry().right() or menu.x() == 8
    assert menu.destination_label.text() == "Снимок станет новым кадром"
    assert menu.hint_label.text().startswith("Протяните мышью")
    assert {name: action.text() for name, action in menu.actions.items()} == {
        SNIP_REGION: "Область", SNIP_WINDOW: "Окно", SNIP_SCREEN: "Экран", "cancel": "Отмена"}
    assert [label.text() for label in menu.findChildren(QLabel, "screenSnipKey")] == ["1", "2", "3", "Esc"]
    assert menu.actions[SNIP_REGION].isChecked() and not menu.actions[SNIP_WINDOW].isChecked()
    # It stays while the pointer moves from the handle onto it and goes after the pointer leaves.
    _hover(bar.more_button, False)
    _hover(menu)
    qtbot.wait(MENU_HIDE_DELAY_MS + 150)
    assert menu.isVisible()
    _hover(menu, False)
    qtbot.waitUntil(lambda: not menu.isVisible(), timeout=3000)

    # A click on the handle keeps the menu open; an action in it switches the mode and closes it.
    qtbot.mouseClick(bar.more_button, Qt.MouseButton.LeftButton)
    _hover(bar.more_button, False)
    qtbot.wait(MENU_HIDE_DELAY_MS + 150)
    assert menu.isVisible()
    qtbot.mouseClick(menu.actions[SNIP_SCREEN], Qt.MouseButton.LeftButton)
    assert snip.mode == SNIP_SCREEN and not menu.isVisible()
    assert bar.buttons[SNIP_SCREEN].isChecked() and menu.actions[SNIP_SCREEN].isChecked()
    assert menu.hint_label.text().startswith("Щёлкните по нужному экрану")

    # F1 opens and closes it from the keyboard; the pick itself closes it.
    QTest.keyClick(surface, Qt.Key.Key_F1)
    assert menu.isVisible()
    QTest.keyClick(surface, Qt.Key.Key_F1)
    assert not menu.isVisible()
    QTest.keyClick(surface, Qt.Key.Key_1)
    QTest.keyClick(surface, Qt.Key.Key_F1)
    assert menu.isVisible() and snip.mode == SNIP_REGION
    QTest.mousePress(surface, Qt.MouseButton.LeftButton, pos=QPoint(120, 500))
    assert not menu.isVisible()
    QTest.mouseRelease(surface, Qt.MouseButton.LeftButton, pos=QPoint(120, 500))
    assert picks == []


def test_a_running_recording_takes_the_snip_until_the_user_changes_the_place(overlay, qtbot):
    create, _frozen, _window = overlay
    snip, surface, picks = create(destination_text="Снимок станет новым кадром", recording_text="Program · HP")
    bar, note = surface.bar, surface.bar.note
    assert snip.to_recording and note.isVisible() and note.y() > bar.geometry().bottom()
    assert "Program · HP" in note.label.text() and note.change_button.text() == "Сменить расположение"
    bar.show_menu()
    assert bar.menu.y() > note.geometry().bottom() and not bar.menu.destination_label.isVisible()
    bar.hide_menu()

    qtbot.mouseClick(note.change_button, Qt.MouseButton.LeftButton)
    assert not snip.to_recording and note.label.text() == "Снимок станет новым кадром"
    bar.show_menu()
    assert bar.menu.destination_label.isVisible()
    assert note.change_button.text() == "Вернуть в запись действий"
    qtbot.mouseClick(note.change_button, Qt.MouseButton.LeftButton)
    assert snip.to_recording and picks == []  # The buttons pick nothing.

    # The timeline that is being recorded offers no other place.
    _snip, surface, _picks = create(recording_text="таймлайн проекта", place_can_change=False)
    assert surface.bar.note.isVisible() and not surface.bar.note.change_button.isVisible()

    _snip, surface, _picks = create(destination_text="Снимок станет новым кадром")
    assert surface.bar.note is None


def test_window_mode_is_offered_only_when_the_still_knows_its_windows(overlay):
    _create, frozen, _window = overlay
    bare = ScreenSnipOverlay(FrozenDesktop(frozen.image, frozen.rect, frozen.screens, ()), mode=SNIP_WINDOW)
    assert bare.mode == SNIP_REGION and SNIP_WINDOW not in bare.available_modes
    bare.show(qt_screens=[QGuiApplication.primaryScreen()], cursor_position=frozen.screens[0].logical.center())
    assert not bare.surfaces[0].bar.buttons[SNIP_WINDOW].isEnabled()
    assert not bare.surfaces[0].bar.menu.actions[SNIP_WINDOW].isEnabled()
    assert bare.surfaces[0].bar.menu.actions[SNIP_SCREEN].isEnabled()
    bare.set_mode(SNIP_WINDOW)
    assert bare.mode == SNIP_REGION
    bare.close()


def test_desktop_still_goes_to_its_requester_and_keeps_windows_hidden(screenshot_service, qtbot):  # noqa: F811
    service, main, _settings, _target = screenshot_service
    other = QWidget()
    qtbot.addWidget(other)
    main.show()
    other.show()
    stills, frames = [], []
    service.screenshot_ready.connect(frames.append)
    rect = PhysicalRect(-2, 3, 2, 2)
    assert service.request_desktop_still(rect, lambda pixmap, context: stills.append((pixmap, context)))
    assert not main.isVisible() and not other.isVisible()
    assert not service.request_desktop_still(rect, lambda *_: None)  # one at a time
    qtbot.waitUntil(lambda: bool(stills))
    pixmap, context = stills[0]
    assert pixmap.size().width() == 2 and context["capture_target"]["kind"] == "monitor"
    assert FakeCapture.instances[0].target.target.rect == rect
    assert FakeCapture.instances[0].target.scope_mode == "desktop_still"
    # The still is not a timeline frame, and the windows wait for the overlay.
    assert frames == [] and not main.isVisible() and not other.isVisible()
    assert not service.is_screenshot_pending()
    service.release_desktop_still()
    assert main.isVisible() and other.isVisible()

    FakeCapture.failure = RuntimeError("backend failed")
    failures = []
    assert service.request_desktop_still(rect, lambda pixmap, message: failures.append((pixmap, message)))
    qtbot.waitUntil(lambda: bool(failures))
    assert failures == [(None, "backend failed")] and main.isVisible()

    FakeCapture.failure = None
    FakeCapture.delayed = True
    cancelled = []
    assert service.request_desktop_still(rect, lambda pixmap, message: cancelled.append(pixmap))
    service.cancel_pending_screenshot()
    assert cancelled == [None] and main.isVisible()
    assert screenshot_module.ScreenshotService.request_desktop_still.__doc__

def test_tool_labels_are_translated_in_the_contexts_the_code_uses(qapp):
    """A label is found only under the context its call resolves to at run time."""
    from pathlib import Path

    from PySide6.QtCore import QTranslator

    from screen_selector.capture.ui import screen_snip_overlay as overlay_module
    from screen_selector.selector.application.screen_snip_controller import ScreenSnipController
    from screen_selector.selector.application.snip_placement import SnipPlacementService

    # ``self.tr`` looks a string up under the class name.
    classes = (overlay_module._SnipBar, overlay_module._SnipMenu, overlay_module._SnipNote,
               overlay_module._SnipSurface, SnipPlacementService, ScreenSnipController)
    assert [item.staticMetaObject.className() for item in classes] == [
        "_SnipBar", "_SnipMenu", "_SnipNote", "_SnipSurface", "SnipPlacementService", "ScreenSnipController"]
    samples = (
        ("_SnipBar", "Выбрать окно целиком (клавиша 2)"), ("_SnipBar", "Действия и подсказка"),
        ("_SnipNote", "Сменить расположение"),
        ("_SnipNote", "Идёт запись действий: {recording}. Снимок встанет в неё по времени."),
        ("RecordingSnip", "Снимок добавлен в запись действий: {recording}"),
        ("_SnipMenu", "Отмена"), ("_SnipSurface", "Выбор области снимка экрана"),
        ("SnipPlacementService", "Снимок станет новым кадром между кадрами {left} и {right}."),
        ("SnipPlacementService", "Перенести разметку на расширенный кадр"),
        ("ScreenSnipController", "Снимок экрана уже выполняется."),
        ("AgentScreenSnip", "Сделать снимок экрана на таймлайн"),
        ("AgentActionCard", "Проверить состояние снимка экрана"),
        ("CaptureTimelineCommands", "Вставить кадр в таймлайн"),
        ("CaptureTimelineCommands", "Заменить изображение кадра"),
        ("TrayMenu", "Снимок экрана: область, окно или экран"),
        ("TrayShortcuts", "Снимок экрана: область, окно или экран"),
    )
    root = Path(__file__).resolve().parents[1] / "i18n"
    for locale in ("en_US", "zh_CN"):
        translator = QTranslator()
        assert translator.load(str(root / f"{locale}_auto.qm"))
        for context, source in samples:
            translated = translator.translate(context, source)
            assert translated and translated != source, (locale, context, source)
            assert not any("а" <= letter.lower() <= "я" for letter in translated), (locale, translated)
            assert translated.count("{") == source.count("{"), (locale, translated)
