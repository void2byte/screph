#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Translation manager for the Screph application.
Provides centralized translation management for all GUI components.
"""

import logging
import os
import re
from dataclasses import dataclass
from typing import Any, List, Optional
from weakref import WeakSet, WeakValueDictionary, ref

from PySide6.QtCore import (QCoreApplication, QLibraryInfo, QObject,
                            QSignalBlocker, QThread, QTimer, QTranslator, Signal,
                            Slot)
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import QApplication, QComboBox, QMenu
from shiboken6 import isValid

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LanguageChangeResult:
    """Runtime application and persistence are separate outcomes.

    persisted=None means persistence was not requested (startup/shared settings).
    """

    requested_language: str
    active_language: str
    applied: bool
    persisted: bool | None
    error: str = ""


class _LanguageSelectionBinding(QObject):
    """Qt-owned receiver; manager signals must not retain temporary widgets."""

    def __init__(self, manager, widget, *, default_title: bool = False):
        super().__init__(widget)
        self._manager_ref = ref(manager)
        self._widget_ref = ref(widget)
        self._default_title = default_title
        self._closed = False
        if isinstance(widget, QComboBox):
            manager._populate_language_widget(widget)
            widget.currentIndexChanged.connect(self._select_index)
        else:
            group = QActionGroup(widget)
            group.setExclusive(True)
            manager._populate_language_widget(widget, group)
            group.triggered.connect(self._select_action)
            widget.aboutToShow.connect(self._sync_before_show)
        self._language_connection = manager.language_changed.connect(self.sync)
        self.sync(manager.current_language)

    def _request(self, language_code):
        manager = self._manager_ref()
        if self._closed or manager is None or not isValid(manager):
            return
        if language_code:
            from settings_modules.change_history import get_settings_history, user_settings_change

            settings_owner = manager.settings_manager
            settings_path = getattr(settings_owner, "settings_path", None)
            history = get_settings_history(settings_owner) if isinstance(settings_path, (str, os.PathLike)) else None
            with user_settings_change(label="language.select", history=history):
                manager.change_language(language_code)
        # A rejected request must not leave the selector showing another language.
        self.sync(manager.current_language)

    @Slot(int)
    def _select_index(self, index):
        widget = self._widget_ref()
        if widget is not None and isValid(widget):
            self._request(widget.itemData(index))

    @Slot(QAction)
    def _select_action(self, action):
        self._request(action.data())

    @Slot()
    def _sync_before_show(self):
        manager = self._manager_ref()
        if manager is not None and isValid(manager):
            self.sync(manager.current_language)

    @Slot(str)
    def sync(self, code):
        widget = self._widget_ref()
        if self._closed or widget is None or not isValid(widget):
            return
        if isinstance(widget, QComboBox):
            with QSignalBlocker(widget):
                widget.setCurrentIndex(widget.findData(code))
            label = QCoreApplication.translate(
                "TranslationManager", "Select interface language"
            )
            widget.setToolTip(label)
            widget.setAccessibleName(label)
        else:
            if self._default_title:
                widget.setTitle(QCoreApplication.translate("TranslationManager", "Language"))
            for action in widget.actions():
                with QSignalBlocker(action):
                    action.setChecked(action.data() == code)

    def close(self):
        if self._closed:
            return
        self._closed = True
        # Window teardown may already have disconnected this receiver. The
        # connection overload safely reports an absent connection without raising.
        QObject.disconnect(self._language_connection)


class _SettingsLanguageAutoReloader(QObject):
    """Polls the shared settings file and reapplies language changes locally."""

    def __init__(
        self,
        settings_manager: Any,
        translation_manager: "TranslationManager",
        *,
        interval_ms: int = 900,
        parent=None,
    ):
        super().__init__(parent)
        self._settings_manager = settings_manager
        self._translation_manager_ref = ref(translation_manager)
        self._pending_language = None
        self._closed = False
        self._timer = QTimer(self)
        self._timer.setInterval(max(250, int(interval_ms)))
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    @Slot()
    def _poll(self) -> None:
        manager = self._translation_manager_ref()
        if self._closed:
            return
        if manager is None or not isValid(manager):
            self.close()
            return
        try:
            if self._settings_manager.reload_if_changed():
                self._pending_language = str(
                    self._settings_manager.get_setting(
                        "language", manager.current_language, expected_type=str,
                    ) or manager.current_language
                ).strip()
            if self._pending_language:
                if manager.change_language(self._pending_language, persist=False):
                    self._pending_language = None
        except Exception as e:
            logger.debug("Language auto-reload poll failed: %s", e, exc_info=True)

    def close(self):
        self._closed = True
        self._pending_language = None
        self._timer.stop()


class TranslationManager(QObject):
    """Translation manager for the application"""

    language_changed = Signal(str)  # Signal that will be emitted on a language change
    language_change_finished = Signal(object)

    def __init__(self, settings_manager: Any, parent=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self.translators: List[QTranslator] = []
        self._registered_widgets = WeakValueDictionary()
        self._language_bindings = WeakSet()
        self._settings_auto_reloaders = WeakSet()
        self._closed = False
        self._changing_language = False
        self._language_initialized = False
        self.last_change_result: LanguageChangeResult | None = None

        # Load the language from the settings
        self.default_language = self.settings_manager.get_setting("language", "ru_RU")
        self.current_language = "en_US"

        self.translations_dir = self._get_translations_dir()
        logger.info(
            f"Translation manager initialized with translations dir: {self.translations_dir}"
        )
        logger.info(f"Default language set to: {self.default_language}")
        self.change_language(self.default_language, persist=False)

    def _get_translations_dir(self) -> str:
        """Gets the path to the translations directory"""
        # Get the path relative to the project root
        current_dir = os.path.dirname(os.path.abspath(__file__))
        return os.path.join(current_dir, "i18n")

    def get_available_languages(self) -> List[tuple]:
        """Gets the list of available languages by scanning the translations directory.

        Returns:
            List of tuples (language_name, language_code).
        """
        available_languages = [("English (US)", "en_US")]  # English is always available
        lang_codes = set()

        if os.path.exists(self.translations_dir):
            for file in os.listdir(self.translations_dir):
                if file.endswith(".qm"):
                    lang_code = os.path.splitext(file)[0]
                    if lang_code.endswith("_auto"):
                        lang_code = lang_code[:-5]

                    if lang_code != "en_US" and lang_code:
                        lang_codes.add(lang_code)

        language_names = {
            "ru_RU": "Русский (Россия)",
            "de_DE": "Deutsch (Deutschland)",
            "fr_FR": "Français (France)",
            "es_ES": "Español (España)",
            "it_IT": "Italiano (Italia)",
            "pt_BR": "Português (Brasil)",
            "zh_CN": "中文 (简体)",
            "ja_JP": "日本語 (日本)",
            "ko_KR": "한국어 (대한민국)",
        }

        for lang_code in sorted(list(lang_codes)):
            name = language_names.get(lang_code, f"Language ({lang_code})")
            available_languages.append((name, lang_code))

        return available_languages

    def change_language(self, language_code: str, *, persist: bool = True) -> bool:
        """Apply a language and optionally persist it.

        False may mean an applied session-only change when persistence failed;
        last_change_result distinguishes that from a rejected runtime change.
        """
        if self._changing_language:
            logger.warning("Reentrant language change rejected: %s", language_code)
            return False
        self._changing_language = True
        try:
            app = QApplication.instance()
            if self._closed or app is None:
                raise RuntimeError("Translation manager is closed or QApplication is absent")
            if QThread.currentThread() != app.thread():
                raise RuntimeError("Language changes must run on the GUI thread")
            if not isinstance(language_code, str) or not re.fullmatch(
                r"[a-z]{2,3}(?:_[A-Za-z0-9]{2,8})?", language_code
            ):
                raise ValueError("Invalid language code")

            changed = not self._language_initialized or language_code != self.current_language
            if changed:
                new_translators = self._create_translators(language_code)
                if not new_translators and language_code != "en_US":
                    raise RuntimeError(f"No translations available for {language_code}")
                installed = []
                removed = []
                try:
                    # Keep the old translators alive until the entire new set works.
                    for translator in new_translators:
                        if not app.installTranslator(translator):
                            raise RuntimeError("QApplication rejected a translator")
                        installed.append(translator)
                    for translator in self.translators:
                        if app.removeTranslator(translator):
                            removed.append(translator)
                except Exception:
                    for translator in installed:
                        app.removeTranslator(translator)
                    for translator in removed:
                        app.installTranslator(translator)
                    raise
                self.translators = new_translators
                self.current_language = language_code
                self._language_initialized = True

            persisted = None
            error = ""
            if persist:
                try:
                    persisted = bool(self.settings_manager.set_setting("language", language_code))
                    if not persisted:
                        error = "Language is applied for this session but could not be saved"
                except Exception as exc:
                    persisted = False
                    error = f"Language is applied for this session but could not be saved: {exc}"
                if error:
                    logger.error(error)

            self.last_change_result = LanguageChangeResult(
                language_code, self.current_language, True, persisted, error,
            )
            # Persistence failure must not suppress updates of the already-applied UI.
            if changed:
                self.language_changed.emit(language_code)
                self.update_registered_widgets()
            self.language_change_finished.emit(self.last_change_result)
            return persisted is not False
        except Exception as exc:
            logger.error("Error changing language to %s: %s", language_code, exc)
            self.last_change_result = LanguageChangeResult(
                language_code, self.current_language, False, None, str(exc),
            )
            self.language_change_finished.emit(self.last_change_result)
            return False
        finally:
            self._changing_language = False

    def _create_translators(self, language_code: str) -> List[QTranslator]:
        """Creates translators for the specified language

        Args:
            language_code: Language code

        Returns:
            List of created translators
        """
        translators = []

        # Priority: first try the automatically generated files
        auto_file = os.path.join(self.translations_dir, f"{language_code}_auto.qm")
        main_file = os.path.join(self.translations_dir, f"{language_code}.qm")

        # Load the automatically generated file, if it exists
        if os.path.exists(auto_file):
            translator = QTranslator()
            if translator.load(auto_file):
                translators.append(translator)
                logger.debug(f"Auto translation loaded: {auto_file}")
            else:
                raise RuntimeError(f"Failed to load auto translation: {auto_file}")
        # Otherwise load the main file
        elif os.path.exists(main_file):
            translator = QTranslator()
            if translator.load(main_file):
                translators.append(translator)
                logger.debug(f"Main translation loaded: {main_file}")
            else:
                raise RuntimeError(f"Failed to load main translation: {main_file}")

        # Qt's own words: standard buttons, menus of text fields. It is only an
        # addition to our catalog, and it goes first: a later translator wins.
        if translators:
            qt_words = QTranslator()
            folders = (
                QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath),
                # The Linux package keeps them here, not where Qt looks for them.
                QCoreApplication.applicationDirPath(),
            )
            if not any(qt_words.load(f"qtbase_{language_code}", folder) for folder in folders):
                logger.warning("Qt has no words for %s in %s", language_code, folders)
            elif not qt_words.isEmpty():  # Qt speaks English itself: that catalog is empty.
                translators.insert(0, qt_words)

        return translators

    def _remove_translators(self):
        """Removes all active translators"""
        app = QApplication.instance()
        if app:
            for translator in self.translators:
                app.removeTranslator(translator)

        self.translators.clear()
        logger.debug("All translators removed")

    def create_language_selection_widget(
        self, parent=None, widget_type="combobox", title=None
    ):
        """Create a selector whose signal receiver is owned by that selector."""
        if self._closed:
            raise RuntimeError("Translation manager is closed")
        if widget_type == "combobox":
            widget = QComboBox(parent)
            widget.setObjectName("interface_language_combo")
        elif widget_type == "menu":
            widget = QMenu(parent)
            widget.setObjectName("interface_language_menu")
            if title is not None:
                widget.setTitle(title)
        else:
            raise ValueError(f"Unsupported language selector: {widget_type}")
        binding = _LanguageSelectionBinding(self, widget, default_title=title is None)
        self._language_bindings.add(binding)
        return widget

    def _populate_language_widget(self, widget, action_group=None):
        """Fills the widget with the available languages."""
        available_languages = self.get_available_languages()
        current_language = self.get_current_language()

        if isinstance(widget, QComboBox):
            widget.clear()
            for lang_name, lang_code in available_languages:
                widget.addItem(f"🌐 {lang_name}", lang_code)
            current_index = widget.findData(current_language)
            if current_index >= 0:
                widget.setCurrentIndex(current_index)
        elif isinstance(widget, QMenu) and action_group:
            widget.clear()
            for lang_name, lang_code in available_languages:
                action = QAction(f"🌐 {lang_name}", widget)
                action.setData(lang_code)
                action.setCheckable(True)
                if lang_code == current_language:
                    action.setChecked(True)
                widget.addAction(action)
                action_group.addAction(action)

    def get_current_language(self) -> str:
        """Returns the current language"""
        return self.current_language

    def get_default_language(self) -> str:
        """Returns the default language"""
        return self.default_language

    @property
    def registered_widgets(self):
        """Live observers in registration order, excluding deleted Qt wrappers."""
        widgets = []
        for identity, widget in list(self._registered_widgets.items()):
            if isValid(widget):
                widgets.append(widget)
            else:
                self._registered_widgets.pop(identity, None)
        return widgets

    def register_widget(self, widget):
        """Observe a widget without becoming its lifetime owner."""
        if self._closed:
            raise RuntimeError("Translation manager is closed")
        if not isinstance(widget, QObject) or not isValid(widget):
            raise ValueError("A live QObject is required for translation registration")
        self._registered_widgets[id(widget)] = widget

    def unregister_widget(self, widget):
        self._registered_widgets.pop(id(widget), None)

    def update_registered_widgets(self):
        if self._closed:
            return
        # Callbacks may unregister/destroy other widgets during this pass.
        for widget in self.registered_widgets:
            if not isValid(widget) or self._registered_widgets.get(id(widget)) is not widget:
                continue
            try:
                retranslate = getattr(widget, "retranslate_ui", None)
                if retranslate is not None:
                    retranslate()
            except Exception:
                logger.exception("Error retranslating widget %s", type(widget).__name__)

    def cleanup(self):
        """Stop delivery immediately; deferred QObject deletion is only disposal."""
        if self._closed:
            return
        self._closed = True
        for reloader in list(self._settings_auto_reloaders):
            if isValid(reloader):
                reloader.close()
                reloader.deleteLater()
        self._settings_auto_reloaders.clear()
        for binding in list(self._language_bindings):
            if isValid(binding):
                binding.close()
        self._language_bindings.clear()
        self._remove_translators()
        self._registered_widgets.clear()
        logger.info("Translation manager cleaned up")

    def enable_settings_auto_reload(
        self, *, parent=None, interval_ms: int = 900,
    ) -> QObject:
        """Keep this process in sync without rewriting shared settings."""
        if self._closed:
            raise RuntimeError("Translation manager is closed")
        reloader = _SettingsLanguageAutoReloader(
            self.settings_manager, self, interval_ms=interval_ms,
            parent=parent if parent is not None else self,
        )
        self._settings_auto_reloaders.add(reloader)
        return reloader

# Global translation manager instance
_translation_manager: Optional[TranslationManager] = None


def get_translation_manager(
    settings_manager: Optional[Any] = None,
) -> TranslationManager:
    """Gets the global translation manager instance"""
    global _translation_manager
    if _translation_manager is None:
        if settings_manager is None:
            raise ValueError(
                "SettingsManager must be provided for the first call to get_translation_manager"
            )
        _translation_manager = TranslationManager(settings_manager)
    return _translation_manager


def cleanup_translation_manager():
    """Clears the global translation manager instance"""
    global _translation_manager
    if _translation_manager is not None:
        _translation_manager.cleanup()
        _translation_manager = None
