from pathlib import Path


def test_cv_settings_tab_does_not_expose_a_competing_mode_switch():
    source = Path("gui/cv_settings_tab.py").read_text(encoding="utf-8")

    assert "cv_app_mode_combo" not in source
    assert "CVAppModeTransitionService" not in source
    assert "_on_cv_app_mode_changed" not in source


def test_program_mode_settings_tab_owns_the_user_facing_mode_switch():
    source = Path("settings_modules/tabs/program_mode_tab.py").read_text(
        encoding="utf-8"
    )

    assert "_mode_buttons" in source
    assert "Платформа разработки" in source
    assert "ProgramModeTransitionService" in source


def test_selector_specific_dialog_does_not_duplicate_program_mode_switch():
    source = Path("settings_modules/selector_settings_dialog.py").read_text(
        encoding="utf-8"
    )

    assert "ProgramModeSettingsTab" not in source
    assert "_create_program_mode_tab" not in source


def test_general_settings_owns_program_mode_switch():
    source = Path("gui/settings_tab.py").read_text(encoding="utf-8")

    assert "ProgramModeSettingsTab" in source
    assert "focus_program_mode_section" in source
    assert "active_element_selector_provider" in source
    assert "refresh_program_mode_runtime" in source
    assert "ProgramModeTransitionService(" not in source
    assert "ModeTransitionService(" not in source
    assert "active_selector if active_selector is not None else self" not in source


def test_program_mode_text_keeps_the_readable_theme_color():
    source = Path("settings_modules/tabs/program_mode_tab.py").read_text(
        encoding="utf-8"
    )

    # State is stated in words; a color of its own was unreadable in the dark theme.
    assert "color:" not in source
