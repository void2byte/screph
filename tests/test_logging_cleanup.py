from pathlib import Path


def test_legacy_utils_logging_config_removed():
    assert not Path("utils/logging_config.py").exists()


def test_search_data_uses_settings_json_for_logging_source():
    text = Path("gui/search/data.py").read_text(encoding="utf-8")

    assert "Загружено из settings.json" in text
    assert "Загружено из logging_config.py" not in text
