"""On-demand local playback. The Codex dictation transport does not read a message verbatim."""

from PySide6.QtCore import QLocale, QObject, Signal, Slot


class CompanionSpeech(QObject):
    unavailable = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self._engine = None

    def _create(self):
        try:
            from PySide6.QtTextToSpeech import QTextToSpeech
        except ImportError:
            return None
        # Do not let Qt choose a mock plug-in or an arbitrary third-party service.
        available = QTextToSpeech.availableEngines()
        for name in ("sapi", "winrt", "darwin", "macos", "flite", "speechd"):
            if name in available:
                engine = QTextToSpeech(name, self)
                if engine.state() != QTextToSpeech.State.Error:
                    engine.errorOccurred.connect(self._error)
                    return engine
                engine.deleteLater()
        return None

    def _error(self, *_):
        self.unavailable.emit(self.tr("Не удалось прочитать ответ вслух. Проверьте голос в настройках системы."))

    def say(self, text):
        self.stop()
        if not text.strip():
            return
        if self._engine is None:
            self._engine = self._create()
        engine = self._engine
        if engine is None:
            self.unavailable.emit(self.tr("Локальная озвучка недоступна. Установите голос в настройках системы."))
            return
        language = QLocale.Language.Russian if any("а" <= c <= "я" for c in text.lower()) else QLocale().language()
        if engine.locale().language() != language:
            locale = next((loc for loc in engine.availableLocales() if loc.language() == language), None)
            if locale is not None:
                engine.setLocale(locale)
        engine.say(text)

    @Slot()
    def stop(self):
        if self._engine is not None:
            self._engine.stop()
