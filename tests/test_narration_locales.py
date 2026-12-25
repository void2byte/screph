import hashlib
import json
from xml.sax.saxutils import escape

import pytest

from application_test_lab.narration_locales import (
    _CATALOGUE_FORMAT,
    localized_catalogue,
    prepared_texts,
    localized_text,
    narration_locale,
    speech_locale_for_ui,
)


def test_frozen_ui_locale_resolves_without_ambient_state():
    assert narration_locale("en_US") == "en-US"
    assert narration_locale("zh_CN") == "zh-CN"
    assert narration_locale() == "ru-RU"
    with pytest.raises(ValueError, match="Unsupported"):
        narration_locale("fr_FR")


def test_qt_ui_syntax_example_is_not_parsed_as_authored_speech(tmp_path):
    from application_test_lab.narration_locales import _read_qt_translations
    (tmp_path / "en_US_auto.ts").write_text(
        '<TS><context><message><source>Метки [[skrep …]]</source>'
        '<translation type="unfinished"></translation></message>'
        '<message><source>Готово.</source><translation>Ready.</translation>'
        '</message></context></TS>', encoding="utf-8")
    assert _read_qt_translations("en-US", tmp_path) == {"Готово.": "Ready."}


@pytest.mark.parametrize("ui_language,speech_language", [("ru_RU", "ru-RU"), ("en_US", "en-US"), ("zh_CN", "en-US")])
def test_ui_language_selects_available_speech(ui_language, speech_language):
    assert speech_locale_for_ui(ui_language) == speech_language


@pytest.mark.parametrize("locale", ["en-US", "zh-CN"])
def test_packaged_sidecars_cover_all_sources_without_qt_source_catalogues(tmp_path, locale):
    from application_test_lab.narration_catalog import source_texts
    sources = source_texts()
    report = localized_catalogue(sources, locale, i18n_root=tmp_path)
    assert report["total"] == len(sources)
    assert report["available"] == report["total"], f"{locale}: {report['unavailable']} untranslated narration texts"
    assert report["unavailable"] == 0


def test_missing_localized_text_blocks_instead_of_using_russian(tmp_path):
    with pytest.raises(RuntimeError, match="translation unavailable.*en-US"):
        localized_text("Новая неизвестная реплика.", "en_US", translations_root=tmp_path,
                       i18n_root=tmp_path)


def test_already_translated_scene_speech_resolves_without_double_translation():
    from application_test_lab.demonstration_speech import russian_speech_text
    source = "Показ пройдёт в текущем окне Screph. Он откроет разделы настроек, не меняя ваш проект. После показа вы продолжите работу."
    english = localized_text(source, "en-US")
    assert localized_text(english, "en-US") == english
    assert localized_text(english, "ru-RU") == russian_speech_text(source)


def key(text):
    normalized = " ".join(text.split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def write_catalogue(root, locale, entries):
    root.mkdir(parents=True, exist_ok=True)
    (root / f"{locale}.json").write_text(
        json.dumps({
            "format": _CATALOGUE_FORMAT,
            "locale": locale,
            "translations": entries,
        }, ensure_ascii=False),
        encoding="utf-8",
    )


def entry(source_text, text):
    return {"source_text": source_text, "text": text}


def write_qt_catalogue(root, locale, messages):
    root.mkdir(parents=True, exist_ok=True)
    filename = {"en-US": "en_US_auto.ts", "zh-CN": "zh_CN_auto.ts"}[locale]
    def message_xml(source, text, state):
        state_attribute = f' type="{escape(state)}"' if state else ""
        return (f"<message><source>{escape(source)}</source>"
                f"<translation{state_attribute}>{escape(text)}</translation></message>")

    contexts = "".join(
        f"<context><name>{escape(context)}</name>"
        f"{''.join(message_xml(*row) for row in rows)}</context>"
        for context, rows in messages
    )
    (root / filename).write_text(
        f'<TS version="2.1" language="{locale}">{contexts}</TS>', encoding="utf-8"
    )


def test_missing_catalogue_does_not_fall_back_to_russian(tmp_path):
    sources = {key("Русский текст карточки."): "Русский текст карточки."}

    report = localized_catalogue(sources, "en-US", translations_root=tmp_path)

    assert report == {
        "texts": {},
        "source_keys": {},
        "available": 0,
        "unavailable": 1,
        "total": 1,
    }
    assert prepared_texts(sources, "zh-CN", translations_root=tmp_path) == {}


def test_changed_russian_source_invalidates_old_translation(tmp_path):
    old_source = "Старое описание карточки."
    new_source = "Обновлённое описание карточки."
    write_catalogue(tmp_path, "en-US", {key(old_source): {"old_stale_entry": True}})

    report = localized_catalogue(
        {key(new_source): new_source}, "en-US", translations_root=tmp_path
    )

    assert report["texts"] == {}
    assert report["available"] == 0
    assert report["unavailable"] == report["total"] == 1


def test_duplicate_translation_maps_to_one_text_with_both_sources(tmp_path):
    first = "Первая русская реплика."
    second = "Вторая русская реплика."
    translated = "One approved narration line."
    write_catalogue(tmp_path, "en-US", {
        key(first): entry(first, translated),
        key(second): entry(second, f"  {translated}  "),
    })

    report = localized_catalogue(
        {key(first): first, key(second): second}, "en-US", translations_root=tmp_path
    )

    translated_key = key(translated)
    assert report["texts"] == {translated_key: translated}
    assert report["source_keys"] == {translated_key: [key(first), key(second)]}
    assert report["available"] == report["total"] == 2
    assert report["unavailable"] == 0


def test_malformed_nonempty_translation_entry_is_rejected(tmp_path):
    source = "Русская реплика."
    write_catalogue(tmp_path, "zh-CN", {key(source): {"source_text": source, "text": " "}})

    with pytest.raises(ValueError, match="non-empty translated text"):
        localized_catalogue({key(source): source}, "zh-CN", translations_root=tmp_path)


def test_russian_locale_is_passthrough_with_source_associations(tmp_path):
    source = "Русская реплика."

    report = localized_catalogue({key(source): source}, "ru-RU", translations_root=tmp_path)

    assert report["texts"] == {key(source): source}
    assert report["source_keys"] == {key(source): [key(source)]}
    assert report["available"] == report["total"] == 1
    assert report["unavailable"] == 0


def test_rejects_unknown_locale(tmp_path):
    with pytest.raises(ValueError, match="Unsupported narration locale"):
        prepared_texts([], "fr-FR", translations_root=tmp_path)


def test_uses_finished_exact_qt_translation_and_skips_unfinished(tmp_path):
    source = "Русская реплика карточки."
    write_qt_catalogue(tmp_path, "en-US", [
        ("CardContext", [(source, "Approved English narration.", "")]),
        ("OtherContext", [("Незавершённая реплика.", "", "unfinished")]),
    ])

    report = localized_catalogue(
        {key(source): source, key("Незавершённая реплика."): "Незавершённая реплика."},
        "en-US",
        i18n_root=tmp_path,
        translations_root=tmp_path / "no-sidecars",
    )

    assert report["texts"] == {key("Approved English narration."): "Approved English narration."}
    assert report["available"] == 1
    assert report["unavailable"] == 1


def test_skips_qt_source_with_disagreeing_context_translations(tmp_path):
    source = "Одна русская реплика."
    write_qt_catalogue(tmp_path, "zh-CN", [
        ("FirstContext", [(source, "第一种译文。", "")]),
        ("SecondContext", [(source, "第二种译文。", "")]),
    ])

    assert localized_catalogue(
        {key(source): source}, "zh-CN", i18n_root=tmp_path,
        translations_root=tmp_path / "no-sidecars",
    )["texts"] == {}


def test_sidecar_overrides_qt_for_same_source(tmp_path):
    source = "Русская реплика."
    write_catalogue(tmp_path / "sidecars", "en-US", {
        key(source): entry(source, "Hand-authored English.")
    })
    write_qt_catalogue(tmp_path / "qt", "en-US", [
        ("OneContext", [(source, "Catalog English.", "")]),
    ])

    assert prepared_texts(
        {key(source): source}, "en-US",
        translations_root=tmp_path / "sidecars", i18n_root=tmp_path / "qt",
    ) == {key("Hand-authored English."): "Hand-authored English."}
