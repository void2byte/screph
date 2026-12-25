"""The English film keeps authored speech, provenance and playback in one locale."""
import json
from types import SimpleNamespace

import pytest

from application_test_lab.intro_film import story, narration_assets
from experiments.intro_film import show_plan


def test_english_queue_preserves_exact_russian_source_and_english_boundaries(tmp_path, monkeypatch):
    google = pytest.importorskip("experiments.intro_film.prepare_google_narration",
                                 reason="the narration production tools are not part of this copy")
    monkeypatch.setattr(google, "ROOT", tmp_path / "film")
    root = tmp_path / "job"
    result = google.prepare_film(root, "https://docs.google.com/videos/d/film-English/edit", "en-US")
    assert result["total"] == 33 and result["ready"] == 0
    _, queue = google._queue(root)
    _, _, russian = google.film_sources("ru-RU")
    _, _, english = google.film_sources("en-US")
    assert queue["locales"] == ["en-US"] and queue["voice"] == "Knox"
    assert [item["text"] for item in queue["items"]] == list(english.values())
    assert [item["source_texts"] for item in queue["items"]] == [[text] for text in russian.values()]
    assert (root / "screenplay.json").read_bytes() == story.screenplay_path("en-US").read_bytes()
    assert (root / "source-screenplay.json").read_bytes() == story.screenplay_path().read_bytes()
    for route in story.ROUTES:
        ru, en = story.beats(route), story.beats(route, "en-US")
        assert [beat.surface for beat in ru] == [beat.surface for beat in en]
        assert {beat.speech_text for beat in ru}.isdisjoint({beat.speech_text for beat in en})


def test_stale_translation_refuses_before_using_old_speech(tmp_path, monkeypatch):
    ru = story.screenplay_path().read_bytes()
    en = story.screenplay_path("en-US").read_bytes()
    source = tmp_path / "screenplay.json"
    source.write_bytes(ru + b" ")
    source.with_name("screenplay.en-US.json").write_bytes(en)
    monkeypatch.setattr(story, "SCREENPLAY", source)
    with pytest.raises(ValueError, match="current Russian source"):
        story.screenplay("en-US")


def test_film_resolver_rejects_wrong_language_or_other_scene(monkeypatch):
    route = next(iter(story.ROUTES))
    values = dict(story_mode=True, narration_locale="en-US", narration_enabled=True,
                  narration_asset_root="english-clips")
    ex = SimpleNamespace(scenario_id=route, parameters=values)
    monkeypatch.setattr(narration_assets, "DemoNarration", lambda _ex, **kwargs: SimpleNamespace(**kwargs))
    narration_assets.attach(ex)
    resolve = ex.demo_narration.text_resolver
    english = story.beats(route, "en-US")[0].speech_text
    assert resolve(english, "en-US") == english
    with pytest.raises(ValueError, match="selected film screenplay"):
        resolve(english, "ru-RU")
    with pytest.raises(ValueError, match="selected film screenplay"):
        resolve(story.beats(route)[0].speech_text, "en-US")


def test_english_cannot_select_russian_draft():
    with pytest.raises(ValueError, match="Google narration"):
        show_plan.build_plan(locale="en-US", narration="draft")
