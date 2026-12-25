import re

from application_test_lab.demo_script_catalog import scene_cards
from application_test_lab.narration_catalog import source_texts
from application_test_lab.narration_locales import localized_catalogue, localized_text


def test_visual_brand_is_preserved_while_authored_russian_speech_uses_cyrillic():
    card = scene_cards("demo.canvas-project")[0]
    assert "Screph Code" in card.visual_text
    assert "Скреп Code" in card.speech_text
    texts = source_texts()
    assert any("Скреп" in text for text in texts.values())
    assert not any(re.search(r"\bScreph\b", text, re.IGNORECASE) for text in texts.values())


def test_russian_spelling_does_not_change_english_or_chinese_companion_text():
    russian = "Показ пройдёт в текущем окне Screph. Он откроет разделы настроек, не меняя ваш проект. После показа вы продолжите работу."
    spoken = localized_text(russian, "ru-RU")
    english = localized_text(russian, "en-US")
    chinese = localized_text(russian, "zh-CN")
    assert "Скреп" in spoken and "Screph" not in spoken
    assert "Screph" in english and "Скреп" not in english
    assert "Screph" in chinese and "Скреп" not in chinese
    assert localized_text(english, "ru-RU") == spoken
    assert localized_text(chinese, "en-US") == english
    for locale in ("en-US", "zh-CN"):
        assert localized_catalogue(source_texts(), locale)["unavailable"] == 0
