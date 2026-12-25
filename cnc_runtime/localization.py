"""Locale installation for the independent CNC application; no Screph settings."""
from pathlib import Path
from PySide6.QtCore import QLibraryInfo, QObject, QTranslator

LANGUAGES = ("ru_RU", "en_US", "zh_CN")


class RuntimeTranslations(QObject):
    """Own installed translators for the complete QApplication lifetime."""
    def __init__(self, app, language="ru_RU", *, catalog_directory=None):
        super().__init__(app)
        self.app = app
        self.directory = Path(catalog_directory) if catalog_directory else Path(__file__).parent / "assets" / "i18n"
        self.language = None
        self.translators = []
        self.set_language(language)

    def set_language(self, language):
        if language not in LANGUAGES:
            raise ValueError("Unsupported CNC interface language: " + str(language))
        if language == self.language:
            return
        candidates = []
        if language != "ru_RU":
            translator = QTranslator(self)
            path = self.directory / ("cnc_" + language + ".qm")
            if not translator.load(str(path)):
                translator.deleteLater()
                raise RuntimeError("CNC translation catalog is missing or invalid: " + str(path))
            candidates.append(translator)
        qt = QTranslator(self)
        if qt.load("qtbase_" + language, QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
            candidates.insert(0, qt)
        else:
            qt.deleteLater()
        previous = self.translators
        # All candidate catalogs are checked before the active language changes.
        for translator in previous:
            self.app.removeTranslator(translator)
        for translator in candidates:
            self.app.installTranslator(translator)
        self.translators = candidates
        self.language = language
        for translator in previous:
            translator.deleteLater()

    def close(self):
        for translator in self.translators:
            self.app.removeTranslator(translator)
            translator.deleteLater()
        self.translators = []
