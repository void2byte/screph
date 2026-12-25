from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, QTranslator

import pytest
from PySide6.QtWidgets import QApplication

from ide_interaction.code_interaction import CodeInteractionManager, create_backend
from optional_features.pro_agent import ProAgentError
from optional_features.codegen import (
    clear_codegen_optional_feature_cache,
    create_codegen_backend,
    is_codegen_mode_available,
    list_codegen_instances,
    request_codegen_shutdown,
    terminate_codegen_instances,
)


pytestmark = pytest.mark.usefixtures("qapp")


class DummySignal:
    def connect(self, *_args, **_kwargs):
        return None


class DummyTranslationManager:
    def __init__(self):
        self.language_changed = DummySignal()


class DummySettingsManager:
    def __init__(self, initial: dict[str, object] | None = None):
        self.values = dict(initial or {})

    def get_setting(self, key, default=None, expected_type=None):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value
        return True

    def update_settings(self, payload):
        self.values.update(payload)

    def reload_if_changed(self):
        return False


def _process_events():
    QApplication.processEvents()


@contextmanager
def _installed_ide_catalog(application, language):
    """Own only this translator; keep any ambient application's catalog intact."""
    context, source = "IdeInteractionTab", "Передача проекта агентам"
    previous_text = QCoreApplication.translate(context, source)
    translator = QTranslator()
    path = Path(__file__).resolve().parents[1] / "i18n" / f"{language}_auto.qm"
    assert translator.load(str(path)), f"Cannot load test catalog: {path}"
    assert application.installTranslator(translator)
    try:
        application.processEvents()
        yield translator
    finally:
        # Dispose of test-owned widgets before posting another LanguageChange.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        application.removeTranslator(translator)
        application.processEvents()
        assert QCoreApplication.translate(context, source) == previous_text


@pytest.fixture
def russian_ide_ui(qapp):
    # DummyTranslationManager replaces signal wiring, not QApplication's
    # process-global QTranslator stack. Text assertions need an explicit catalog.
    with _installed_ide_catalog(qapp, "ru_RU"):
        yield


def test_codegen_disabled_capability_cannot_report_a_successful_stop(monkeypatch):
    monkeypatch.setenv("SCREPH_CODEGEN_ENABLED", "false")
    clear_codegen_optional_feature_cache()

    try:
        assert is_codegen_mode_available() is False
        assert create_codegen_backend() is None
        assert create_backend("codegen") is None
        assert list_codegen_instances() == []

        with pytest.raises(ProAgentError):
            request_codegen_shutdown(reason="update")
        with pytest.raises(ProAgentError):
            terminate_codegen_instances([101, 202])
    finally:
        clear_codegen_optional_feature_cache()


def test_code_interaction_manager_preserves_disabled_codegen_selection(monkeypatch):
    monkeypatch.setenv("SCREPH_CODEGEN_ENABLED", "false")
    clear_codegen_optional_feature_cache()

    settings = DummySettingsManager({"code.mode": "codegen"})
    manager = CodeInteractionManager(settings_manager=settings)

    try:
        backend = manager.get_backend()

        assert backend is None
        assert settings.get_setting("code.mode") == "codegen"
    finally:
        clear_codegen_optional_feature_cache()


def test_ide_interaction_tab_preserves_codegen_mode_when_disabled(monkeypatch):
    import gui.base_tab as base_tab_module
    import gui.ide_interaction_tab as ide_tab_module

    monkeypatch.setenv("SCREPH_CODEGEN_ENABLED", "false")
    clear_codegen_optional_feature_cache()

    settings = DummySettingsManager({"code.mode": "codegen"})
    monkeypatch.setattr(
        base_tab_module,
        "get_translation_manager",
        lambda *_args, **_kwargs: DummyTranslationManager(),
    )

    widget = ide_tab_module.IdeInteractionTab(settings)
    try:
        assert widget.code_mode_combo.findData("codegen") != -1
        assert widget.code_mode == "codegen"
        assert settings.get_setting("code.mode") == "codegen"
    finally:
        widget.deleteLater()
        _process_events()
        clear_codegen_optional_feature_cache()


def test_save_profile_preserves_codegen_mode_when_temporarily_disabled(monkeypatch):
    import screen_selector.selector.application.save_profile_service as profile_module

    monkeypatch.setenv("SCREPH_CODEGEN_ENABLED", "false")
    clear_codegen_optional_feature_cache()

    try:
        options = profile_module.iter_code_tool_options()
        assert ("Screph Code", "codegen") in options
        assert profile_module.get_default_save_profile().code_tool_mode == "codegen"
        payload = profile_module.save_profile_to_dict(
            profile_module.get_default_save_profile()
        )
        payload["code_tool_mode"] = "codegen"
        profile = profile_module.normalize_save_profile(payload)
        assert profile.code_tool_mode == "codegen"
        assert profile_module.is_default_save_profile(profile) is True
    finally:
        clear_codegen_optional_feature_cache()


def test_code_interaction_manager_uses_code_mode_settings_boundary():
    source = Path("ide_interaction/code_interaction.py").read_text(encoding="utf-8")

    assert "get_setting(" not in source
    assert "set_setting(" not in source


def test_widgets_show_codegen_mode_when_available(monkeypatch):
    import gui.base_tab as base_tab_module
    import gui.ide_interaction_tab as ide_tab_module
    import screen_selector.selector.application.save_profile_service as profile_module
    from screen_selector.selector.ui.dialogs.save_settings_dialog import (
        SaveSettingsDialog,
    )

    settings = DummySettingsManager({"code.mode": "pearai"})
    monkeypatch.setattr(
        base_tab_module,
        "get_translation_manager",
        lambda *_args, **_kwargs: DummyTranslationManager(),
    )
    monkeypatch.setattr(ide_tab_module, "is_codegen_mode_available", lambda: True)

    widget = ide_tab_module.IdeInteractionTab(settings)
    dialog = SaveSettingsDialog()
    try:
        assert widget.code_mode_combo.findData("codegen") != -1
        assert dialog.code_tool_combo.findData("codegen") != -1
    finally:
        widget.deleteLater()
        dialog.deleteLater()
        _process_events()


@pytest.mark.usefixtures("russian_ide_ui")
def test_ide_interaction_tab_explains_fixed_agent_handoff_v2(monkeypatch):
    import gui.base_tab as base_tab_module
    import gui.ide_interaction_tab as ide_tab_module

    settings = DummySettingsManager({"code.mode": "codex_vscode"})
    monkeypatch.setattr(
        base_tab_module,
        "get_translation_manager",
        lambda *_args, **_kwargs: DummyTranslationManager(),
    )

    widget = ide_tab_module.IdeInteractionTab(settings)
    try:
        assert "передача проекта" in widget.agent_handoff_group.title().lower()
        assert "отдельную копию" in widget.agent_handoff_info.popup.browser.toPlainText()
        assert not widget.agent_handoff_info.popup.isVisible()
        assert widget.agent_handoff_info.accessibleName()
        assert not hasattr(widget, "agent_handoff_variant_combo")
        assert "agent_handoff.default_variant" not in settings.values
    finally:
        widget.deleteLater()
        _process_events()


@pytest.mark.usefixtures("russian_ide_ui")
def test_roi_codex_target_keeps_its_settings_visible_independently_of_code_editor(
    monkeypatch,
):
    import gui.base_tab as base_tab_module
    import gui.ide_interaction_tab as ide_tab_module

    settings = DummySettingsManager(
        {
            "code.mode": "pearai",
            "ide.selected_ide": "codex_vscode",
        }
    )
    monkeypatch.setattr(
        base_tab_module,
        "get_translation_manager",
        lambda *_args, **_kwargs: DummyTranslationManager(),
    )

    widget = ide_tab_module.IdeInteractionTab(settings)
    try:
        assert widget.code_mode_combo.currentData() == "pearai"
        assert widget.ide_combo.currentData() == "codex_vscode"
        assert widget.codex_vscode_group.isHidden() is False
        assert widget.pearai_group.isHidden() is False
        assert "Проверка редактора кода" in widget.test_group.title()
        assert "редактор кода" in widget.test_send_button.text()

        widget.ide_combo.setCurrentIndex(widget.ide_combo.findData("trae"))
        _process_events()

        assert widget.codex_vscode_group.isHidden() is True
        assert widget.pearai_group.isHidden() is False
    finally:
        widget.deleteLater()
        _process_events()


@pytest.mark.usefixtures("russian_ide_ui")
def test_codex_vscode_readiness_controls_follow_selected_strategy(monkeypatch):
    import gui.base_tab as base_tab_module
    import gui.ide_interaction_tab as ide_tab_module

    settings = DummySettingsManager(
        {
            "code.mode": "codex_vscode",
            "codex_vscode.readiness_strategy": "fixed_delay",
        }
    )
    monkeypatch.setattr(
        base_tab_module,
        "get_translation_manager",
        lambda *_args, **_kwargs: DummyTranslationManager(),
    )

    widget = ide_tab_module.IdeInteractionTab(settings)
    try:
        assert not widget.codex_vscode_fixed_delay_label.isHidden()
        assert not widget.codex_vscode_fixed_delay_control.isHidden()
        assert not hasattr(widget, "codex_vscode_uia_timeout_label")
        assert not hasattr(widget, "codex_vscode_cdp_port_label")
        assert not hasattr(widget, "codex_vscode_require_readiness_checkbox")
        assert not hasattr(widget, "codex_vscode_readiness_combo")
        assert not hasattr(widget, "codex_vscode_auto_send_checkbox")
        tooltip = widget.codex_vscode_fixed_delay_control.toolTip()
        assert "pending request" in tooltip
        assert "пользователем" in tooltip
        assert not widget.codex_vscode_test_countdown_label.isHidden()
        assert (
            "Пауза после Prepare:"
            in widget.codex_vscode_test_countdown_label.text()
        )
    finally:
        widget.deleteLater()
        _process_events()


@pytest.mark.usefixtures("russian_ide_ui")
def test_codex_vscode_test_shows_pause_without_false_running_countdown(
    monkeypatch, tmp_path
):
    import gui.base_tab as base_tab_module
    import gui.ide_interaction_tab as ide_tab_module

    settings = DummySettingsManager(
        {
            "code.mode": "codex_vscode",
            "codex_vscode.readiness_strategy": "fixed_delay",
            "codex_vscode.readiness_fixed_delay_ms": 2500,
        }
    )
    monkeypatch.setattr(
        base_tab_module,
        "get_translation_manager",
        lambda *_args, **_kwargs: DummyTranslationManager(),
    )
    monotonic_values = iter([100.0, 100.0])
    monkeypatch.setattr(
        ide_tab_module.time,
        "monotonic",
        lambda: next(monotonic_values),
    )

    widget = ide_tab_module.IdeInteractionTab(settings)
    try:
        request_path = tmp_path / "request.json"
        request_path.write_text(
            '{"bridge_options": {"readiness_fixed_delay_ms": 1500}}',
            encoding="utf-8",
        )
        result = type("Result", (), {"request_path": request_path})()
        widget._run_code_tool_test_send = (
            lambda *, show_success_dialog=True: result
        )

        widget.on_test_send_clicked()

        assert not widget.codex_vscode_test_countdown_label.isHidden()
        assert not widget.codex_vscode_test_countdown_timer.isActive()
        assert widget.codex_vscode_test_countdown_label.text() == (
            "Пауза после Prepare: 1.5 с"
        )
    finally:
        widget.codex_vscode_test_countdown_timer.stop()
        widget.deleteLater()
        _process_events()


@pytest.mark.parametrize("ambient_language", ["en_US", "zh_CN"])
def test_ide_catalog_roundtrip_preserves_modes_and_ambient_translation(
    monkeypatch, qtbot, qapp, ambient_language
):
    """Exercise real LanguageChange events, not a stubbed translation method."""
    import gui.base_tab as base_tab_module
    import gui.ide_interaction_tab as ide_tab_module

    monkeypatch.setattr(
        base_tab_module, "get_translation_manager",
        lambda *_args, **_kwargs: DummyTranslationManager(),
    )
    settings = DummySettingsManager({
        "code.mode": "pearai", "ide.selected_ide": "codex_vscode",
    })
    context, source = "IdeInteractionTab", "Передача проекта агентам"
    with _installed_ide_catalog(qapp, ambient_language) as ambient:
        ambient_text = ambient.translate(context, source)
        assert ambient_text and ambient_text != source
        widget = ide_tab_module.IdeInteractionTab(settings)
        qtbot.addWidget(widget)
        widget.resize(1100, 900)
        widget.show()
        qtbot.waitUntil(widget.isVisible)
        assert widget.agent_handoff_group.title() == ambient_text
        original_settings = dict(settings.values)
        try:
            for language in ("ru_RU", "en_US", "zh_CN", "ru_RU"):
                with _installed_ide_catalog(qapp, language) as catalog:
                    expected = catalog.translate(context, source)
                    assert expected, f"Missing {language} catalog entry for {context}"
                    qtbot.waitUntil(lambda: widget.agent_handoff_group.title() == expected)
                    assert widget.code_mode_combo.currentData() == "pearai"
                    assert widget.ide_combo.currentData() == "codex_vscode"
                    assert not widget.codex_vscode_group.isHidden()
                    assert not widget.pearai_group.isHidden()
                    assert settings.values == original_settings
                    _save_ide_widget_evidence(widget, language, ambient_language)
                qtbot.waitUntil(lambda: widget.agent_handoff_group.title() == ambient_text)
        finally:
            # qtbot owns destruction; do not delete its registered C++ object.
            widget.close()


def _save_ide_widget_evidence(widget, language, ambient_language):
    """Optional real component capture, explicitly not a main.py startup claim."""
    root = os.environ.get("SCREPH_TEST_SCREENSHOT_DIR")
    if not root or ambient_language != "en_US":
        return
    output = Path(root)
    output.mkdir(parents=True, exist_ok=True)
    path = output / f"ide-{language}.png"
    pixmap = widget.grab()
    assert not pixmap.isNull()
    assert pixmap.save(str(path), "PNG"), f"Screenshot write failed: {path}"
    metadata = {
        "capture_kind": "real-qt-component-test",
        "component": "gui.ide_interaction_tab.IdeInteractionTab",
        "main_py_launched": False,
        "settings": "DummySettingsManager; no accounts or external requests",
        "language": language,
        "width": pixmap.width(), "height": pixmap.height(),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "source_head": os.environ.get("SOURCE_HEAD", "unknown"),
        "checkout_sha": os.environ.get("GITHUB_SHA", "unknown"),
        "actions_run_id": os.environ.get("GITHUB_RUN_ID", "local"),
    }
    path.with_suffix(".json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
