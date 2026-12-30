from pathlib import Path

from PySide6.QtWidgets import QApplication

from settings_core.issues import get_settings_issue_reporter


_APP = QApplication.instance() or QApplication([])


def _clear_reporter():
    reporter = get_settings_issue_reporter()
    reporter.clear()
    return reporter


def test_require_settings_manager_reports_issue_before_raising():
    from gui.settings_injection import require_settings_manager

    reporter = _clear_reporter()

    try:
        try:
            require_settings_manager(None, owner="UnitWidget")
        except ValueError as exc:
            assert "UnitWidget requires an injected settings_manager" in str(exc)
        else:
            raise AssertionError("require_settings_manager accepted None")

        issues = reporter.issues()
        assert any(
            issue.key == "settings.injection.backend_missing"
            and issue.owner == "UnitWidget"
            and issue.reason == "settings_backend_missing"
            for issue in issues
        )
    finally:
        reporter.clear()


def test_selector_settings_dialog_requires_injected_backend():
    from settings_modules.selector_settings_dialog import SelectorSettingsDialog

    reporter = _clear_reporter()

    try:
        try:
            SelectorSettingsDialog(settings_manager=None)
        except ValueError as exc:
            assert "SelectorSettingsDialog requires an injected settings_manager" in str(
                exc
            )
        else:
            raise AssertionError("SelectorSettingsDialog accepted missing backend")

        assert any(
            issue.owner == "SelectorSettingsDialog"
            and issue.reason == "settings_backend_missing"
            for issue in reporter.issues()
        )
    finally:
        reporter.clear()


def test_account_widget_requires_injected_backend():
    from auth.account_widget import ModernAccountWidget

    reporter = _clear_reporter()

    try:
        try:
            ModernAccountWidget(settings_manager=None)
        except ValueError as exc:
            assert "ModernAccountWidget requires an injected settings_manager" in str(
                exc
            )
        else:
            raise AssertionError("ModernAccountWidget accepted missing backend")

        assert any(
            issue.owner == "ModernAccountWidget"
            and issue.reason == "settings_backend_missing"
            for issue in reporter.issues()
        )
    finally:
        reporter.clear()


def test_auth_manager_requires_injected_backend():
    from auth_core.auth_manager import ModernAuthManager

    reporter = _clear_reporter()

    try:
        try:
            ModernAuthManager(settings_manager=None)
        except ValueError as exc:
            assert "ModernAuthManager requires an injected settings_manager" in str(
                exc
            )
        else:
            raise AssertionError("ModernAuthManager accepted missing backend")

        assert any(
            issue.owner == "ModernAuthManager"
            and issue.reason == "settings_backend_missing"
            for issue in reporter.issues()
        )
    finally:
        reporter.clear()


def test_auth_widget_injects_settings_backend_into_auth_manager():
    source = Path("auth/account_widget.py").read_text(encoding="utf-8")
    auth_source = Path("auth_core/auth_manager.py").read_text(encoding="utf-8")

    assert "ModernAuthManager(" in source
    assert "settings_manager=self.settings_manager" in source
    assert "SettingsManager.instance" not in auth_source
    assert "settings_modules.settings_manager" not in auth_source


def test_voice_settings_adapter_does_not_fallback_to_screph_singleton():
    source = Path("voice_control/settings_access.py").read_text(encoding="utf-8")
    main_window_source = Path("gui/main_window.py").read_text(encoding="utf-8")

    assert "SettingsManager.instance" not in source
    assert "settings_modules.settings_manager" not in source
    assert "self.voice_session_runtime" in main_window_source
    assert '"settings_adapter"' in main_window_source
    assert "SettingsTabRecognizer(voice_settings)" in main_window_source
    assert "session_runtime=self.voice_session_runtime" in main_window_source


def test_cv_prompt_and_typing_boundaries_do_not_import_settings_singleton():
    checked = [
        Path("gui/cv_settings_tab.py"),
        Path("gui/llm_settings_tab.py"),
        Path("ide_interaction/codegen/target_files/resolver.py"),
        Path("llm/core/prompts/cv_prompts_config.py"),
        Path("i18n/translation_manager.py"),
    ]

    for path in checked:
        source = path.read_text(encoding="utf-8")
        assert "settings_modules.settings_manager" not in source
        assert "SettingsManager.instance" not in source

    cv_tab_source = checked[0].read_text(encoding="utf-8")
    assert "require_settings_manager(" in cv_tab_source
    cv_prompts_source = checked[3].read_text(encoding="utf-8")
    assert "configure_settings_manager(" not in cv_prompts_source
    assert "settings_manager if settings_manager is not None" not in cv_prompts_source

    auto_tune_config_source = Path("vision/auto_tune/config.py").read_text(
        encoding="utf-8"
    )
    assert "configure_settings_manager(" not in auto_tune_config_source
    assert "_settings_manager_backend" not in auto_tune_config_source
