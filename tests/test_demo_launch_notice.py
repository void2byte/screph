from __future__ import annotations

from PySide6.QtCore import QObject, QEvent, Signal
from PySide6.QtTest import QTest
from PySide6.QtCore import Qt

from application_test_lab.launch_notice import LaunchNotice, LaunchNoticeEntry
from application_test_lab.launch_notice_content import (
    CURRENT_SPEECH, ISOLATED_SPEECH, MIXED_SPEECH, speech_for_modes,
)
from application_test_lab.launch_notice_preferences import LaunchNoticePreferences
from application_test_lab.demonstration_speech import russian_speech_text


class FakeAudio(QObject):
    finished = Signal()
    failed = Signal(str)
    instances = []

    def __init__(self, parent=None):
        super().__init__(parent)
        self.busy = False
        self.error = ""
        self.stopped = False
        self.path = None
        self.instances.append(self)

    def play(self, path):
        self.path = path
        self.busy = True

    def stop(self):
        self.stopped = True
        self.busy = False

    def complete(self):
        self.busy = False
        self.finished.emit()


def _audio(monkeypatch):
    FakeAudio.instances.clear()
    monkeypatch.setattr("application_test_lab.launch_notice.narration_asset", lambda text, **_options: text)
    monkeypatch.setattr("application_test_lab.launch_notice.AudioDescription", FakeAudio)


def test_notice_english_speech_uses_explicit_locale(qtbot, monkeypatch):
    from application_test_lab.narration_locales import localized_text
    _audio(monkeypatch)
    requests = []
    monkeypatch.setattr("application_test_lab.launch_notice.narration_asset",
                        lambda text, **options: requests.append((text, options["locale"])) or text)
    dialog = LaunchNotice([LaunchNoticeEntry("Settings", "current")], narration_locale="en-US")
    qtbot.addWidget(dialog)
    dialog.open()
    qtbot.waitUntil(lambda: bool(requests))
    assert requests == [(localized_text(CURRENT_SPEECH, "en-US"), "en-US")]


def test_notice_auto_proceeds_after_spoken_explanation(qtbot, monkeypatch):
    _audio(monkeypatch)
    dialog = LaunchNotice([LaunchNoticeEntry("Настройки", "current", "Просмотр")])
    qtbot.addWidget(dialog)
    proceeded = []
    cancelled = []
    dialog.proceed_requested.connect(lambda: proceeded.append(True))
    dialog.cancel_requested.connect(lambda: cancelled.append(True))

    dialog.open()
    qtbot.waitUntil(lambda: bool(FakeAudio.instances))
    voice = FakeAudio.instances[0]
    assert voice.path == russian_speech_text(CURRENT_SPEECH)
    assert proceeded == []
    voice.complete()

    assert proceeded == [True]
    assert cancelled == []
    assert voice.stopped
    assert not dialog.isVisible()


def test_notice_mixed_batch_is_plain_text_and_continue_skips_speech(qtbot, monkeypatch):
    _audio(monkeypatch)
    dialog = LaunchNotice([
        LaunchNoticeEntry("<b>Настройки</b>", "current", "Текущая работа"),
        LaunchNoticeEntry("Canvas", "isolated", "Учебные данные"),
    ])
    qtbot.addWidget(dialog)
    proceeded = []
    dialog.proceed_requested.connect(lambda: proceeded.append(True))
    dialog.open()
    qtbot.waitUntil(lambda: bool(FakeAudio.instances))
    voice = FakeAudio.instances[0]
    assert voice.path == russian_speech_text(MIXED_SPEECH)
    assert dialog._groups["current"].findChildren(type(dialog.summary))[0].textFormat() == Qt.TextFormat.PlainText
    assert "<b>Настройки</b>" in dialog._groups["current"].findChildren(type(dialog.summary))[0].text()
    QTest.mouseClick(dialog.continue_button, Qt.MouseButton.LeftButton)
    voice.complete()  # Late completion must not launch a second time.
    assert proceeded == [True]
    assert voice.stopped


def test_notice_cancel_stops_audio_and_does_not_proceed(qtbot, monkeypatch):
    _audio(monkeypatch)
    dialog = LaunchNotice([LaunchNoticeEntry("Canvas", "isolated")])
    qtbot.addWidget(dialog)
    proceeded = []
    cancelled = []
    dialog.proceed_requested.connect(lambda: proceeded.append(True))
    dialog.cancel_requested.connect(lambda: cancelled.append(True))
    dialog.open()
    qtbot.waitUntil(lambda: bool(FakeAudio.instances))
    voice = FakeAudio.instances[0]
    assert voice.path == russian_speech_text(ISOLATED_SPEECH)
    QTest.mouseClick(dialog.cancel_button, Qt.MouseButton.LeftButton)
    voice.complete()
    assert cancelled == [True]
    assert proceeded == []
    assert voice.stopped


def test_notice_window_close_cancels_once(qtbot, monkeypatch):
    _audio(monkeypatch)
    dialog = LaunchNotice([LaunchNoticeEntry("Canvas", "isolated")])
    qtbot.addWidget(dialog)
    cancelled = []
    dialog.cancel_requested.connect(lambda: cancelled.append(True))
    dialog.open()
    qtbot.waitUntil(lambda: bool(FakeAudio.instances))
    voice = FakeAudio.instances[0]
    dialog.close()
    voice.complete()
    assert cancelled == [True]
    assert voice.stopped


def test_missing_audio_shows_error_and_waits_for_continue(qtbot, monkeypatch):
    monkeypatch.setattr("application_test_lab.launch_notice.narration_asset",
                        lambda _text, **_options: (_ for _ in ()).throw(RuntimeError("clip missing")))
    dialog = LaunchNotice([LaunchNoticeEntry("Настройки", "current")])
    qtbot.addWidget(dialog)
    proceeded = []
    dialog.proceed_requested.connect(lambda: proceeded.append(True))
    dialog.open()
    qtbot.waitUntil(dialog.status.isVisible)
    assert "clip missing" in dialog.status.text()
    assert proceeded == []
    dialog.changeEvent(QEvent(QEvent.Type.LanguageChange))
    assert dialog.continue_button.text() == "Продолжить"
    QTest.mouseClick(dialog.continue_button, Qt.MouseButton.LeftButton)
    assert proceeded == [True]


def test_notice_rejects_invalid_modes():
    assert speech_for_modes({"current", "isolated"}) == MIXED_SPEECH
    try:
        LaunchNotice([LaunchNoticeEntry("Unsupported", "other")])
    except ValueError:
        pass
    else:
        raise AssertionError("Unsupported mode was accepted")


def test_notice_count_persists_across_instances_and_stops_after_four(tmp_path):
    path = tmp_path / "launch_notice.json"
    for _ in range(4):
        preferences = LaunchNoticePreferences(path)
        assert preferences.should_show()
        preferences.record_shown()
    preferences = LaunchNoticePreferences(path)
    assert not preferences.should_show()
    preferences.record_shown()
    assert not LaunchNoticePreferences(path).should_show()


def test_notice_count_corruption_and_write_failure_do_not_block_playback(tmp_path, caplog, monkeypatch):
    path = tmp_path / "launch_notice.json"
    path.write_text("not JSON", encoding="utf-8")
    preferences = LaunchNoticePreferences(path)
    assert preferences.should_show()
    assert "Could not read" in caplog.text

    def fail(_document):
        raise OSError("read-only store")

    monkeypatch.setattr(preferences.store, "save", fail)
    preferences.record_shown()
    assert "Could not save" in caplog.text


def test_silent_notice_uses_no_audio_and_waits_for_continue(qtbot, monkeypatch):
    _audio(monkeypatch)
    asset_requests = []
    monkeypatch.setattr("application_test_lab.launch_notice.narration_asset",
                        lambda text, **_options: asset_requests.append(text))
    dialog = LaunchNotice([LaunchNoticeEntry("Навыки агентов", "isolated")], narration_enabled=False)
    qtbot.addWidget(dialog)
    proceeded = []
    dialog.proceed_requested.connect(lambda: proceeded.append(True))
    dialog.open()
    qtbot.waitUntil(dialog.isVisible)
    dialog.changeEvent(QEvent(QEvent.Type.LanguageChange))
    assert "без озвучки" in dialog.summary.text()
    assert "Продолжить" in dialog.summary.text()
    assert FakeAudio.instances == [] and asset_requests == [] and proceeded == []
    QTest.mouseClick(dialog.continue_button, Qt.MouseButton.LeftButton)
    assert proceeded == [True] and not dialog.isVisible()
    assert FakeAudio.instances == [] and asset_requests == []


def test_silent_notice_cancel_does_not_proceed(qtbot, monkeypatch):
    _audio(monkeypatch)
    dialog = LaunchNotice([LaunchNoticeEntry("Навыки агентов", "isolated")], narration_enabled=False)
    qtbot.addWidget(dialog)
    proceeded = []
    cancelled = []
    dialog.proceed_requested.connect(lambda: proceeded.append(True))
    dialog.cancel_requested.connect(lambda: cancelled.append(True))
    dialog.open()
    qtbot.waitUntil(dialog.isVisible)
    QTest.mouseClick(dialog.cancel_button, Qt.MouseButton.LeftButton)
    assert cancelled == [True] and proceeded == [] and FakeAudio.instances == []
