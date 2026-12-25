from gui.settings_schema import GUI_USER_DEFAULTS, iter_gui_specs


def test_gui_language_schema_does_not_keep_main_language_alias():
    assert GUI_USER_DEFAULTS["language"] == "ru_RU"
    assert "main" not in GUI_USER_DEFAULTS


def test_gui_language_schema_supports_all_shipped_catalogs():
    language_spec = next(spec for spec in iter_gui_specs() if spec.key == "language")

    assert language_spec.choices == ("ru_RU", "en_US", "zh_CN")
