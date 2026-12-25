"""Click-only demonstration help uses the shared player without a live run."""

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QLabel
import pytest

from application_test_lab import context_help


class _FakePlayer(QObject):
    state_changed = Signal(bool, str)

    def __init__(self):
        super().__init__()
        self.busy = False
        self.message = ""
        self.starts = []
        self.stops = 0

    def start(self, scenario_ids, settings_manager):
        self.starts.append((scenario_ids, settings_manager))
        self.busy = True
        self.message = "Демонстрация запущена"
        self.state_changed.emit(True, self.message)

    def stop(self):
        self.stops += 1
        self.busy = False
        self.message = "Демонстрация остановлена"
        self.state_changed.emit(False, self.message)


def _button(qtbot, monkeypatch, topic="capture", *, missing=()):
    player = _FakePlayer()
    settings = object()
    calls = []

    def load_player():
        calls.append("player")
        return player

    monkeypatch.setattr(context_help, "_shared_player", load_player)
    monkeypatch.setattr(context_help, "_missing_assets", lambda: missing)
    button = context_help.DemoHelpButton(topic, settings)
    qtbot.addWidget(button)
    button.show()
    qtbot.waitUntil(button.isVisible)
    return button, player, settings, calls


def _click_link(qtbot, link):
    qtbot.mouseClick(link, Qt.MouseButton.LeftButton,
                     pos=QPoint(12, link.fontMetrics().height() // 2))


def test_native_button_click_closes_popup_without_reopening(qtbot, monkeypatch):
    button, player, _, calls = _button(qtbot, monkeypatch)
    # QWindow input exercises Qt's popup grab and outside-click replay, which
    # sending a mouse event directly to the button QWidget bypasses.
    window = button.window().windowHandle()
    position = button.mapTo(button.window(), button.rect().center())
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=position)
    qtbot.waitUntil(lambda: button._popup is not None and button._popup.isVisible())
    popup = button._popup
    outside = popup.mapFromGlobal(button.mapToGlobal(button.rect().center()))
    QTest.mouseClick(popup.windowHandle(), Qt.MouseButton.LeftButton, pos=outside)
    QCoreApplication.processEvents()
    assert not popup.isVisible()
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=position)
    qtbot.waitUntil(popup.isVisible)
    assert button._popup is popup and calls == ["player"]
    assert player.starts == []


@pytest.mark.parametrize("on_button", [True, False])
def test_dismissal_suppresses_replay_only_for_its_own_button(qtbot, monkeypatch, on_button):
    button, _, _, _ = _button(qtbot, monkeypatch)
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    popup = button._popup
    global_point = (button.mapToGlobal(button.rect().center()) if on_button else
                    popup.mapToGlobal(QPoint(-100, -100)))
    # Exercise the QWidget handler independently of the platform plugin;
    # WA_NoMouseReplay is the Qt/window-system handoff for the closing press.
    event = QMouseEvent(QEvent.Type.MouseButtonPress, popup.mapFromGlobal(global_point),
                        global_point, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier)
    QCoreApplication.sendEvent(popup, event)
    assert not popup.isVisible()
    assert popup.testAttribute(Qt.WidgetAttribute.WA_NoMouseReplay) is on_button


def test_help_opens_only_on_click_and_runs_exact_scenario(qtbot, monkeypatch):
    button, player, settings, calls = _button(qtbot, monkeypatch)
    assert button.objectName() == "demoHelp_capture"
    assert button.autoRaise()
    assert button.accessibleName()
    assert button.accessibleDescription()
    QTest.mouseMove(button)
    QCoreApplication.processEvents()
    assert button._popup is None and calls == []

    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    popup = button._popup
    assert popup.isVisible()
    assert calls == ["player"]
    assert "Источники и кадры" in popup.findChild(type(button._title), "demoHelpTitle").text()
    assert "Выберите окно" in button._description.text()
    first = popup.findChild(QLabel, "demoHelpPlay_demo.screen-capture")
    second = popup.findChild(QLabel, "demoHelpPlay_demo.video-import")
    assert first and second
    assert "Запись окна" in first.text()
    _click_link(qtbot, second)
    assert player.starts == [(('demo.video-import',), settings)]
    assert not popup.isVisible()
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert popup.isVisible()
    first = popup.findChild(QLabel, "demoHelpPlay_demo.screen-capture")
    second = popup.findChild(QLabel, "demoHelpPlay_demo.video-import")
    assert not first.isEnabled() and not second.isEnabled()
    assert button._stop_button.isVisible()
    qtbot.mouseClick(button._stop_button, Qt.MouseButton.LeftButton)
    assert player.stops == 1
    assert first.isEnabled() and second.isEnabled()


def test_start_releases_context_popup_before_live_route_selection(qtbot, monkeypatch, qapp):
    button, player, _, _ = _button(qtbot, monkeypatch)
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    observed = []
    original = player.start

    def start(ids, settings):
        observed.append(qapp.activePopupWidget())
        original(ids, settings)

    player.start = start
    button._start("demo.video-import")
    assert observed == [None]


def test_shared_busy_and_missing_assets_block_start(qtbot, monkeypatch):
    missing = ["application_test_lab/fixtures/narration/ru-RU/manifest.json"]
    button, player, _, _ = _button(qtbot, monkeypatch, "canvas", missing=missing)
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    link = button._popup.findChild(QLabel, "demoHelpPlay_demo.canvas-project")
    assert not link.isEnabled()
    assert "не установлены" in button._status.text()
    button._start("demo.canvas-project")
    assert player.starts == []

    monkeypatch.setattr(context_help, "_missing_assets", lambda: ())
    button._popup.hide()
    player.busy = True
    player.message = "Другой показ"
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert button._popup.isVisible()
    link = button._popup.findChild(QLabel, "demoHelpPlay_demo.canvas-project")
    assert not link.isEnabled()
    assert button._stop_button.isVisible()
    button._start("demo.canvas-project")
    assert player.starts == []
    qtbot.mouseClick(button._stop_button, Qt.MouseButton.LeftButton)
    assert link.isEnabled()


def test_escape_reopen_keyboard_and_language_change(qtbot, monkeypatch):
    button, player, settings, calls = _button(qtbot, monkeypatch, "overview")
    button.setFocus()
    QTest.keyClick(button, Qt.Key.Key_Space)
    popup = button._popup
    assert popup.isVisible()
    QTest.keyClick(popup, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: not popup.isVisible())
    assert player.starts == []
    QTest.keyClick(button, Qt.Key.Key_Space)
    assert popup.isVisible()
    assert calls == ["player"]
    QCoreApplication.sendEvent(button, QEvent(QEvent.Type.LanguageChange))
    link = popup.findChild(QLabel, "demoHelpPlay_demo.program-overview")
    assert link is not None
    assert "Посмотреть демонстрацию" in link.text()
    link.setFocus()
    QTest.keyClick(link, Qt.Key.Key_Return)
    assert player.starts == [(('demo.program-overview',), settings)]


def test_long_topics_wrap_inside_popup_and_screen(qtbot, monkeypatch):
    for topic in ("code", "connections", "agent-skills"):
        button, _, _, _ = _button(qtbot, monkeypatch, topic)
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        popup = button._popup
        available = popup.screen().availableGeometry()
        frame = popup.frameGeometry()
        assert available.contains(frame)
        for widget in (button._title, button._description,
                       *(button._links.itemAt(i).widget() for i in range(button._links.count()))):
            assert popup.rect().contains(widget.mapTo(popup, widget.rect().bottomRight()))
            assert widget.height() >= widget.heightForWidth(widget.width())
        button._popup.hide()


def test_help_topic_scenarios_exist_in_demonstration_catalog():
    from application_test_lab.demonstrations import DEMONSTRATIONS
    from application_test_lab.help_topics import _TOPICS

    known = {demo.scenario_id for demo in DEMONSTRATIONS}
    assert _TOPICS
    assert all(topic.scenario_ids and set(topic.scenario_ids) <= known for topic in _TOPICS)


def test_feedback_help_starts_only_the_feedback_demonstration(qtbot, monkeypatch):
    button, player, settings, _ = _button(qtbot, monkeypatch, "feedback")
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    link = button._popup.findChild(QLabel, "demoHelpPlay_demo.context-feedback")
    assert link is not None
    assert "Правый клик" in button._description.text()
    _click_link(qtbot, link)
    assert player.starts == [(('demo.context-feedback',), settings)]


def test_active_block_updates_open_popup_without_another_player(qtbot, monkeypatch):
    button, player, settings, calls = _button(qtbot, monkeypatch, "recording")
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    popup = button._popup
    button.set_topic("video")
    assert button._popup is popup and calls == ["player"]
    assert "Выбор кадра видео" in button.toolTip()
    assert button.accessibleName() == button.toolTip()
    assert button._links.count() == 1
    link = button._links.itemAt(0).widget()
    assert link.scenario_id == "demo.video-import"
    _click_link(qtbot, link)
    assert player.starts == [(('demo.video-import',), settings)]
    button.hide()
    assert not popup.isVisible()


def test_every_existing_demo_has_a_contextual_entry():
    from application_test_lab.demonstrations import DEMONSTRATIONS
    from application_test_lab.help_topics import _TOPICS
    assert {demo.scenario_id for demo in DEMONSTRATIONS} <= {
        scenario for topic in _TOPICS for scenario in topic.scenario_ids}
