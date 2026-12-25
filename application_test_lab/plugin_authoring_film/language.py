"""Select the film locale in the managed profile before any recording starts."""
from hashlib import sha256
from pathlib import Path

from PySide6.QtCore import Qt, QTranslator
from PySide6.QtTest import QTest


def prepare_language(ex):
    from ..intro_film.language import UI_LANGUAGES, LABELS
    locale = ex.parameters.get("narration_locale", "ru-RU")
    language = UI_LANGUAGES[locale]
    window = ex.context.application.main_window
    manager = window.translation_manager
    catalog = Path(manager.translations_dir) / f"{language}_auto.qm"
    translator = QTranslator()
    if not catalog.is_file() or not translator.load(str(catalog)):
        raise RuntimeError("Film translation catalog is unavailable: " + catalog.name)
    original_visible = window.isVisible()
    window.showNormal()
    window.raise_()
    window.activateWindow()
    page_index = next(i for i, spec in enumerate(window._page_specs) if spec["attr"] == "settings_tab")
    row = next(i for i, (_, page) in enumerate(window._nav_items) if page == page_index)
    nav = window.nav_list
    item = nav.item(row)
    nav.scrollToItem(item)
    yield ex.wait(lambda: not nav.visualItemRect(item).isEmpty(), "General Settings navigation is ready", 10)
    QTest.mouseClick(nav.viewport(), Qt.MouseButton.LeftButton, pos=nav.visualItemRect(item).center())
    page = window.settings_tab
    yield ex.wait(lambda: window.pages.currentWidget() is page and page.language_combo.isVisible(),
                  "General Settings opened before film recording", 10)
    combo = page.language_combo
    target = combo.findData(language)
    if target < 0:
        raise RuntimeError("Requested language is absent from the real language selector")
    combo.setFocus()
    QTest.keyClick(combo, Qt.Key.Key_Home)
    for _ in range(target):
        QTest.keyClick(combo, Qt.Key.Key_Down)
    QTest.keyClick(combo, Qt.Key.Key_Tab)
    yield ex.wait(lambda: manager.current_language == language and combo.currentData() == language,
                  "Requested interface language was applied", 10)
    if page.language_label.text() != LABELS[language] or manager.settings_manager.get_setting("language") != language:
        raise AssertionError("The real language selection did not retranslate and persist")
    screenshot = ex.output / "language-selected.png"
    if not window.grab().save(str(screenshot)):
        raise RuntimeError("Could not preserve interface language evidence")
    ex.final_evidence["language_preparation"] = {"locale": locale, "language": language,
        "label": page.language_label.text(), "ui_choice_performed": True, "recording_started": False,
        "catalog_sha256": sha256(catalog.read_bytes()).hexdigest(), "screenshot": str(screenshot)}
    if not original_visible:
        window.hide()
    ex.selector.show()
    ex.selector.raise_()
    ex.selector.activateWindow()
