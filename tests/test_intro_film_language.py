"""Language preparation uses real Qt navigation, popup choice and retranslation."""
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QWidget, QHBoxLayout, QVBoxLayout, QListWidget, QStackedWidget, QLabel, QScrollArea

from application_test_lab.intro_film.language import FilmLanguageExecution, film_locale
from i18n.translation_manager import TranslationManager


class Settings:
    def __init__(self, language):
        self.language = language

    def get_setting(self, key, default=None):
        return self.language if key == "language" else default

    def set_setting(self, key, value):
        self.language = value
        return True


@pytest.fixture(params=[False, True], ids=["visible", "requires-scroll"])
def language_window(qtbot, request):
    manager = TranslationManager(Settings("ru_RU"))
    window = QWidget()
    qtbot.addWidget(window)
    window.translation_manager = manager
    window.nav_list = QListWidget()
    window.nav_list.addItems(["Home", "General Settings"])
    window.pages = QStackedWidget()
    window.pages.addWidget(QWidget())
    page = window.settings_tab = QWidget()
    layout = QVBoxLayout(page)
    if request.param:
        scroll = QScrollArea(page)
        scroll.setWidgetResizable(True)
        content = QWidget()
        scroll.setWidget(content)
        layout.addWidget(scroll)
        layout = QVBoxLayout(content)
        layout.addSpacing(650)
    page.language_label = QLabel()
    page.language_combo = manager.create_language_selection_widget(page, "combobox")
    layout.addWidget(page.language_label)
    layout.addWidget(page.language_combo)
    def translate(_=None):
        page.language_label.setText(QCoreApplication.translate("SettingsTab", "Язык интерфейса:"))
    manager.language_changed.connect(translate)
    translate()
    window.pages.addWidget(page)
    window.nav_list.currentRowChanged.connect(window.pages.setCurrentIndex)
    window._page_specs = [{"attr": "home"}, {"attr": "settings_tab"}]
    window._nav_items = [(window.nav_list.item(0), 0), (window.nav_list.item(1), 1)]
    layout = QHBoxLayout(window)
    layout.addWidget(window.nav_list)
    layout.addWidget(window.pages)
    window.resize(700, 350)
    window.show()
    yield window
    manager.cleanup()


@pytest.mark.parametrize("locale,label", [("en-US", "Interface language:"), ("ru-RU", "Язык интерфейса:"), ("zh-CN", "界面语言：")])
def test_actual_ui_choice_retains_requested_language(qtbot, tmp_path, language_window, locale, label):
    context = NS(application=NS(main_window=language_window), workspace_root=tmp_path)
    execution = FilmLanguageExecution(context, {"narration_locale": locale,
        "pointer_move_s": 0, "feedback_s": 0, "speed_percent": 200, "action_pause_percent": 50})
    failures, completed = [], []
    execution.failed.connect(lambda *args: failures.append(args))
    execution.completed.connect(completed.append)
    execution.start()
    qtbot.waitUntil(lambda: execution.done, timeout=15000)
    assert not failures, failures
    evidence = completed[0]
    assert evidence["language_before"] == "ru_RU"
    assert evidence["language_after"] == locale.replace("-", "_")
    assert evidence["interface_label"] == label
    assert evidence["ui_choice_performed"] and not evidence["recording_started"]
    assert Path(evidence["screenshot"]).is_file()
    assert language_window.translation_manager.current_language == evidence["language_after"]


def test_missing_catalog_fails_before_ui_choice(qtbot, tmp_path, language_window):
    language_window.translation_manager.translations_dir = str(tmp_path)
    context = NS(application=NS(main_window=language_window), workspace_root=tmp_path)
    execution = FilmLanguageExecution(context, {"narration_locale": "en-US"})
    with qtbot.waitSignal(execution.failed, timeout=2000) as failure:
        execution.start()
    assert "translation catalog unavailable" in failure.args[0]
    assert language_window.translation_manager.current_language == "ru_RU"


def test_cancel_before_first_ui_step_prevents_language_change(qtbot, tmp_path, language_window):
    context = NS(application=NS(main_window=language_window), workspace_root=tmp_path)
    execution = FilmLanguageExecution(context, {"narration_locale": "en-US"})
    execution.start()
    execution.cancel()
    QCoreApplication.processEvents()
    assert execution.done and not execution.timer.isActive()
    assert language_window.translation_manager.current_language == "ru_RU"


def test_film_rejects_mixed_route_languages():
    with pytest.raises(ValueError, match="one explicit supported locale"):
        film_locale(NS(parameters={"one": {"narration_locale": "en-US"},
                                   "two": {"narration_locale": "ru-RU"}}))
