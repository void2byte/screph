from PySide6.QtWidgets import QApplication

from optional_features.codegen import clear_codegen_optional_feature_cache
from settings_modules.settings_manager import SettingsManager
from i18n.translation_manager import cleanup_translation_manager, get_translation_manager


_APP = QApplication.instance() or QApplication([])


def _process_events():
    _APP.processEvents()


def test_llm_settings_tab_omits_codegen_model_when_disabled(monkeypatch, tmp_path):
    from gui.llm_settings_tab import LLMSettingsTab

    monkeypatch.setenv("SCREPH_CODEGEN_ENABLED", "false")
    clear_codegen_optional_feature_cache()
    settings_manager = SettingsManager(str(tmp_path / "settings.json"))
    get_translation_manager(settings_manager)

    tab = LLMSettingsTab(settings_manager)
    try:
        assert tab._codegen_enabled is False
        assert tab.codegen_task_model_combo is None
        assert "codegen" not in tab._task_model_combos
        assert "codegen" not in tab._task_model_labels
    finally:
        tab.deleteLater()
        _process_events()
        cleanup_translation_manager()
        clear_codegen_optional_feature_cache()


def test_logging_settings_tab_hides_codegen_controls_when_disabled(
    monkeypatch, tmp_path
):
    from gui.logging_settings_tab import LoggingSettingsTab

    monkeypatch.setenv("SCREPH_CODEGEN_ENABLED", "false")
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    clear_codegen_optional_feature_cache()
    SettingsManager._instance = None
    cleanup_translation_manager()
    settings_manager = SettingsManager.instance()
    get_translation_manager(settings_manager)

    tab = LoggingSettingsTab(settings_manager)
    try:
        assert tab._codegen_enabled is False
        assert "CODEGEN_LOGGING" not in tab._flag_checks
        assert tab.level_group.isHidden()
    finally:
        tab.deleteLater()
        _process_events()
        cleanup_translation_manager()
        clear_codegen_optional_feature_cache()


def test_search_index_omits_codegen_entries_when_disabled(monkeypatch):
    from gui.search.index import SettingsSearchIndex

    monkeypatch.setenv("SCREPH_CODEGEN_ENABLED", "false")
    clear_codegen_optional_feature_cache()

    try:
        index = SettingsSearchIndex()
        source_texts = {entry.source_text for entry in index._entries}

        assert "Интеграция Screph Code" not in source_texts
        assert "Папка проектов:" not in source_texts
        assert "LiteLLM base URL:" not in source_texts
        assert "Модель для Screph Code (генерация кода)" not in source_texts
    finally:
        clear_codegen_optional_feature_cache()


def test_docs_hide_codegen_sections_when_disabled(monkeypatch):
    import gui.docs.data as docs_data

    monkeypatch.setenv("SCREPH_CODEGEN_ENABLED", "false")
    clear_codegen_optional_feature_cache()
    docs_data.reload_doc_pages()

    try:
        page = docs_data.get_doc_page("user_manual")
        anchors = {section.anchor for section in page.sections}
        normalized_page, normalized_anchor = docs_data.normalize_doc_target(
            "user_manual",
            "codegen-context",
        )

        assert normalized_page == "user_manual"
        assert normalized_anchor is None
        assert "codegen-context" not in anchors
        assert "codegen-window" not in anchors
        assert 'id="codegen-context"' not in page.html
    finally:
        docs_data.reload_doc_pages()
        clear_codegen_optional_feature_cache()
