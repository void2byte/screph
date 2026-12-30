from __future__ import annotations

import time
import gc
from pathlib import Path
import shutil
import weakref

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QLibraryInfo, QTranslator
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import (
    QApplication,
    QDialogButtonBox,
    QLineEdit,
    QPlainTextEdit,
    QWidget,
)
from shiboken6 import isValid

from settings_modules.settings_manager import SettingsManager
from i18n.translation_manager import TranslationManager


_APP = QApplication.instance() or QApplication([])


class _ProbeWidget(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.retranslate_count = 0
        self.last_text = ""
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.retranslate_count += 1
        self.last_text = QCoreApplication.translate(
            "ProjectLifecycleService",
            "Новый проект",
        )


def _wait_until(predicate, timeout_s: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        _APP.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    _APP.processEvents()
    return predicate()


def test_translation_manager_auto_reload_picks_up_external_language_change(
    tmp_path, monkeypatch,
):
    settings_path = tmp_path / "settings.json"

    writer_settings = SettingsManager(settings_file=str(settings_path))
    writer_settings.set_setting("language", "ru_RU")
    writer_settings.flush_pending_save()

    reader_settings = SettingsManager(settings_file=str(settings_path))
    manager = TranslationManager(reader_settings)
    widget = _ProbeWidget()
    manager.register_widget(widget)
    manager.enable_settings_auto_reload(parent=widget, interval_ms=50)

    def unexpected_write(*args):
        pytest.fail("A shared language reload must not write settings")

    monkeypatch.setattr(reader_settings, "set_setting", unexpected_write)

    try:
        widget.retranslate_ui()
        assert manager.get_current_language() == "ru_RU"
        assert widget.last_text == "Новый проект"

        writer_settings.set_setting("language", "en_US")
        writer_settings.flush_pending_save()

        updated = _wait_until(
            lambda: manager.get_current_language() == "en_US"
            and widget.last_text == "New project"
            and widget.retranslate_count >= 2
        )

        assert updated
    finally:
        manager.unregister_widget(widget)
        widget.deleteLater()
        _APP.processEvents()
        manager.cleanup()


def test_available_languages_preserves_region_codes_for_auto_catalogs(tmp_path):
    settings_path = tmp_path / "settings.json"
    translations_dir = tmp_path / "i18n"
    translations_dir.mkdir()
    (translations_dir / "ru_RU_auto.qm").write_bytes(b"")
    (translations_dir / "en_US_auto.qm").write_bytes(b"")
    (translations_dir / "zh_CN_auto.qm").write_bytes(b"")
    (translations_dir / "de_DE.qm").write_bytes(b"")

    manager = TranslationManager(SettingsManager(settings_file=str(settings_path)))
    manager.translations_dir = str(translations_dir)

    languages = dict(manager.get_available_languages())

    assert languages["English (US)"] == "en_US"
    assert languages["Русский (Россия)"] == "ru_RU"
    assert languages["中文 (简体)"] == "zh_CN"
    assert languages["Deutsch (Deutschland)"] == "de_DE"
    assert "Language (ru)" not in languages
    manager.cleanup()


class _Settings:
    def __init__(self):
        self.language = "ru_RU"
        self.persisted_language = self.language
        self.write_outcome = True
        self.writes = []
        self.changed = False

    def get_setting(self, key, default=None, **kwargs):
        assert key == "language"
        return self.language

    def set_setting(self, key, value):
        assert key == "language"
        self.writes.append(value)
        self.language = value
        if isinstance(self.write_outcome, Exception):
            raise self.write_outcome
        if self.write_outcome:
            self.persisted_language = value
        return self.write_outcome

    def reload_if_changed(self):
        changed, self.changed = self.changed, False
        return changed


@pytest.fixture
def manager():
    result = TranslationManager(_Settings())
    yield result
    result.cleanup()


def test_words_of_qt_itself_follow_the_language_of_the_program(manager, qtbot):
    Button = QDialogButtonBox.StandardButton
    box = QDialogButtonBox(Button.Ok | Button.Cancel | Button.Close | Button.Yes | Button.No)
    editable, read_only = QLineEdit("text"), QPlainTextEdit("text")
    read_only.setReadOnly(True)
    for widget in (box, editable, read_only):
        qtbot.addWidget(widget)

    def words():
        QApplication.processEvents()  # an open dialog changes with the language
        names = [box.button(button).text().replace("&", "")
                 for button in (Button.Cancel, Button.Close, Button.Yes, Button.No)]
        copies = []
        for field in (editable, read_only):
            menu = field.createStandardContextMenu()
            copies.append(next(
                action.text().split("\t")[0].replace("&", "") for action in menu.actions()
                if action.text().endswith("\tCtrl+C")))
            menu.deleteLater()
        return names, copies

    assert words() == (["Отмена", "Закрыть", "Да", "Нет"], ["Копировать", "Копировать"])
    assert manager.change_language("en_US", persist=False)
    assert words() == (["Cancel", "Close", "Yes", "No"], ["Copy", "Copy"])
    assert manager.change_language("zh_CN", persist=False)
    assert words() == (["取消", "关闭", "是(Y)", "否(N)"], ["复制(C)", "复制(C)"])


def test_the_linux_package_finds_the_words_of_qt_beside_the_program(manager, monkeypatch, tmp_path):
    qt_folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    shutil.copy(Path(qt_folder) / "qtbase_zh_CN.qm", tmp_path)
    monkeypatch.setattr(QLibraryInfo, "path", lambda *_which: str(tmp_path / "PySide6/Qt/translations"))
    monkeypatch.setattr(QCoreApplication, "applicationDirPath", lambda: str(tmp_path))

    assert manager.change_language("zh_CN", persist=False)
    assert QCoreApplication.translate("QPlatformTheme", "Cancel") == "取消"


def test_a_language_known_only_to_qt_is_not_offered_as_ours(manager):
    # Qt itself speaks German; the program does not.
    assert not manager.change_language("de_DE", persist=False)
    assert manager.current_language == "ru_RU"


def test_translation_manager_does_not_own_temporary_widget_lifetimes(manager):
    widget = _ProbeWidget()
    manager.register_widget(widget)
    combo = manager.create_language_selection_widget()
    menu = manager.create_language_selection_widget(widget_type="menu")
    refs = [weakref.ref(obj) for obj in (widget, combo, menu)]
    del widget, combo, menu
    gc.collect()

    assert all(item() is None for item in refs)
    assert manager.registered_widgets == []
    assert not manager._language_bindings
    assert manager.change_language("en_US")


def test_qt_deleted_widgets_and_bindings_are_not_called(manager, qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    probe = _ProbeWidget()
    probe.setParent(parent)
    manager.register_widget(probe)
    combo = manager.create_language_selection_widget(parent)
    menu = manager.create_language_selection_widget(parent, "menu")
    assert menu.findChild(QActionGroup).parent() is menu
    parent.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    assert all(not isValid(obj) for obj in (probe, combo, menu))
    assert manager.registered_widgets == []
    assert manager.change_language("en_US")


def test_cleanup_after_window_disconnected_language_signals(manager, qtbot):
    combo = manager.create_language_selection_widget()
    qtbot.addWidget(combo)
    original = combo.currentData()
    manager.language_changed.disconnect()

    manager.cleanup()
    manager.cleanup()
    manager.language_changed.emit("en_US")

    assert combo.currentData() == original
    assert not manager._language_bindings


@pytest.mark.parametrize("failure", [False, OSError("read-only settings")])
def test_persistence_failure_updates_all_ui_and_same_language_can_retry(
    manager, qtbot, failure,
):
    widget = _ProbeWidget()
    qtbot.addWidget(widget)
    manager.register_widget(widget)
    combo = manager.create_language_selection_widget(widget)
    menu = manager.create_language_selection_widget(widget, "menu")
    changed = []
    finished = []
    manager.language_changed.connect(changed.append)
    manager.language_change_finished.connect(finished.append)
    manager.settings_manager.write_outcome = failure
    combo.blockSignals(True)

    assert manager.change_language("en_US") is False
    result = manager.last_change_result
    assert result.applied is True and result.persisted is False
    assert result.active_language == "en_US" and result.error
    assert changed == ["en_US"] and finished == [result]
    assert widget.last_text == "New project"
    assert combo.currentData() == "en_US"
    assert combo.signalsBlocked()
    assert [action.data() for action in menu.actions() if action.isChecked()] == ["en_US"]
    assert manager.settings_manager.persisted_language == "ru_RU"

    manager.settings_manager.write_outcome = True
    assert manager.change_language("en_US")
    assert manager.last_change_result.persisted is True
    assert manager.settings_manager.persisted_language == "en_US"
    assert changed == ["en_US"]


def test_unavailable_language_restores_selector_without_fallback(manager, qtbot, monkeypatch):
    combo = manager.create_language_selection_widget()
    qtbot.addWidget(combo)
    monkeypatch.setattr(manager, "_create_translators", lambda code: [])
    combo.setCurrentIndex(combo.findData("zh_CN"))

    assert manager.current_language == "ru_RU"
    assert combo.currentData() == "ru_RU"
    assert manager.last_change_result.applied is False
    assert manager.settings_manager.writes == []
    assert QCoreApplication.translate("ProjectLifecycleService", "Новый проект") == "Новый проект"


def test_failed_translator_install_rolls_back_the_staged_set(manager, monkeypatch):
    old_translators = list(manager.translators)
    new_translators = manager._create_translators("en_US")
    assert new_translators
    new_translators.append(QTranslator())  # Qt rejects an empty catalog.
    monkeypatch.setattr(manager, "_create_translators", lambda code: new_translators)

    assert manager.change_language("en_US") is False
    assert manager.translators == old_translators
    assert manager.current_language == "ru_RU"
    assert manager.settings_manager.writes == []
    assert QCoreApplication.translate("ProjectLifecycleService", "Новый проект") == "Новый проект"


def test_corrupt_catalog_is_rejected_even_for_base_language(manager, tmp_path):
    (tmp_path / "en_US_auto.qm").write_bytes(b"not a translation catalog")
    manager.translations_dir = str(tmp_path)

    assert manager.change_language("en_US") is False
    assert manager.current_language == "ru_RU"
    assert manager.settings_manager.writes == []
    assert QCoreApplication.translate("ProjectLifecycleService", "Новый проект") == "Новый проект"


def test_reentrant_language_request_does_not_overwrite_the_active_transition(manager):
    nested_results = []
    manager.language_changed.connect(
        lambda _code: nested_results.append(manager.change_language("zh_CN"))
    )

    assert manager.change_language("en_US")
    assert nested_results == [False]
    assert manager.current_language == "en_US"
    assert manager.last_change_result.active_language == "en_US"
    assert manager.last_change_result.persisted is True


def test_reload_retries_a_failed_apply_without_a_second_file_change(manager, monkeypatch):
    reloader = manager.enable_settings_auto_reload()
    create_translators = manager._create_translators
    attempts = []

    def fail_once(code):
        attempts.append(code)
        if len(attempts) == 1:
            raise OSError("catalog temporarily unavailable")
        return create_translators(code)

    monkeypatch.setattr(manager, "_create_translators", fail_once)
    manager.settings_manager.language = "en_US"
    manager.settings_manager.changed = True
    reloader._poll()
    assert manager.current_language == "ru_RU"
    reloader._poll()
    assert manager.current_language == "en_US"
    assert attempts == ["en_US", "en_US"]
    assert manager.settings_manager.writes == []


def test_cleanup_stops_polling_and_delivery_before_deferred_deletion(manager, qtbot):
    widget = QWidget()
    qtbot.addWidget(widget)
    combo = manager.create_language_selection_widget(widget)
    reloader = manager.enable_settings_auto_reload(parent=widget)
    manager.cleanup()
    manager.cleanup()

    assert not reloader._timer.isActive()
    manager.settings_manager.changed = True
    manager.settings_manager.language = "en_US"
    reloader._poll()
    manager.language_changed.emit("en_US")
    assert manager.current_language == "ru_RU"
    assert combo.currentData() == "ru_RU"
    assert manager.change_language("en_US") is False
    assert manager.settings_manager.writes == []


def test_widget_unregistration_during_retranslation_does_not_skip_next(manager, qtbot):
    first, second = _ProbeWidget(), _ProbeWidget()
    qtbot.addWidget(first)
    qtbot.addWidget(second)
    manager.register_widget(first)
    manager.register_widget(second)
    first.retranslate_ui = lambda: manager.unregister_widget(first)

    assert manager.change_language("en_US")
    assert second.last_text == "New project"
    assert manager.registered_widgets == [second]
