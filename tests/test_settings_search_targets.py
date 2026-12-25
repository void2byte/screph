"""Exact search navigation must reveal the field without changing its state."""
from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTranslator
from PySide6.QtWidgets import QLineEdit, QLabel, QScrollArea, QTabWidget, QVBoxLayout, QWidget

from gui.search.index import SearchEntry, SettingsSearchIndex
from gui.search.navigation import SearchHighlight, resolve_target, reveal_target
from gui.ui_helpers import CollapsibleSection


class ExampleSettings(QWidget):
    pass


def entry(source="Target"):
    return SearchEntry(source, "", 6, "Page", "Page > Tab",
                       target_contexts=("ExampleSettings",))


def test_reveal_nested_tab_collapsed_section_and_scroll(qtbot):
    root = ExampleSettings()
    qtbot.addWidget(root)
    layout = QVBoxLayout(root)
    tabs = QTabWidget(root)
    layout.addWidget(tabs)
    tabs.addTab(QWidget(), "First")
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    page = QWidget()
    content = QVBoxLayout(page)
    spacer = QWidget()
    spacer.setMinimumHeight(900)
    content.addWidget(spacer)
    section = CollapsibleSection("Section", expanded=False)
    target = QLabel("Target")
    target.setStyleSheet("font-weight: bold;")
    section.container_layout.addWidget(target)
    content.addWidget(section)
    scroll.setWidget(page)
    tabs.addTab(scroll, "Second")
    root.resize(420, 280)
    root.show()
    assert resolve_target(root, entry()) is target
    reveal_target(target)
    qtbot.waitUntil(lambda: bool(target.findChildren(SearchHighlight)))
    assert tabs.currentWidget() is scroll
    assert section.is_expanded()
    assert scroll.verticalScrollBar().value() > 0
    assert target.isVisible()
    assert target.styleSheet() == "font-weight: bold;"
    highlight = target.findChild(SearchHighlight)
    highlight._timer.start(1)
    qtbot.waitUntil(lambda: not target.findChildren(SearchHighlight))
    assert target.styleSheet() == "font-weight: bold;"


def test_ambiguous_or_missing_targets_do_not_pick_first(qtbot):
    root = ExampleSettings()
    qtbot.addWidget(root)
    layout = QVBoxLayout(root)
    layout.addWidget(QLabel("Target"))
    layout.addWidget(QLabel("Target"))
    assert resolve_target(root, entry()) is None
    assert resolve_target(root, entry("Missing")) is None


def test_target_identity_survives_translated_labels(qtbot):
    class Translator(QTranslator):
        def isEmpty(self):
            return False

        def translate(self, context, source, disambiguation=None, n=-1):
            return "Translated field" if (context, source) == ("ExampleSettings", "Target") else ""

    root = ExampleSettings()
    qtbot.addWidget(root)
    target = QLabel("Translated field", root)
    translator = Translator()
    QCoreApplication.installTranslator(translator)
    try:
        assert resolve_target(root, entry()) is target
    finally:
        QCoreApplication.removeTranslator(translator)


def test_lazy_owner_is_materialized_before_resolution(qtbot):
    class SamModelsTab(QWidget):
        pass

    class CVSettingsTab(QWidget):
        def ensure_settings_subpage(self, attr):
            assert attr == "models_tab"
            self.owner = SamModelsTab(self)
            self.target = QLabel("Target", self.owner)

    root = CVSettingsTab()
    qtbot.addWidget(root)
    result = entry()
    result.target_contexts = ("SamModelsTab",)
    assert resolve_target(root, result) is root.target


def test_destroying_target_cancels_pending_reveal(qtbot):
    root = ExampleSettings()
    qtbot.addWidget(root)
    target = QLabel("Target", root)
    reveal_target(target)
    target.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QCoreApplication.processEvents()


def test_real_magnifier_field_uses_generated_identity_and_nested_navigation(qtbot):
    from settings_modules.tabs.ui_settings_tab import UISettingsTab

    class Settings:
        def get_setting(self, key, default=None, expected_type=None):
            return default

    root = QTabWidget()
    qtbot.addWidget(root)
    root.addTab(QWidget(), "Other")
    page = UISettingsTab(Settings())
    root.addTab(page, "Interface")
    result = next(result for result in SettingsSearchIndex().search("Относительный зум:")
                  if result.entry.source_text == "Относительный зум:")
    assert result.entry.target_contexts == ("UISettingsTab",)
    before = page.get_settings()
    target = resolve_target(root, result.entry)
    assert target is page.magnifier_relative_zoom_spin
    root.resize(500, 280)
    root.show()
    reveal_target(target)
    qtbot.waitUntil(lambda: bool(target.findChildren(SearchHighlight)))
    assert root.currentWidget() is page
    assert target.isVisible()
    assert page.findChild(QScrollArea).verticalScrollBar().value() > 0
    assert page.get_settings() == before


def test_composite_tooltip_resolves_declared_child_not_container(qtbot):
    root = ExampleSettings()
    qtbot.addWidget(root)
    root.setToolTip("Target")
    field = QLineEdit(root)
    field.setToolTip("Target")
    assert resolve_target(root, entry()) is field


def test_index_excludes_runtime_templates_and_notification_messages():
    index = SettingsSearchIndex()
    assert all("{" not in result.entry.source_text for result in index.search("{", max_results=10000))
    assert not any(result.entry.source_text == "Не удалось удалить моделей: {}"
                   for result in index.search("Не удалось удалить моделей"))
