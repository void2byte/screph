"""Approved speech and its finite readiness boundaries."""
from hashlib import sha256
import json
from pathlib import Path

SCREENPLAY = Path(__file__).resolve().parents[2] / "experiments/plugin_authoring_film/screenplay.json"
SPLITS = {"03": 5, "04": 3, "05": 3, "06": 2, "07": 2, "09": 2}
BEAT_IDS = tuple(identity + suffix for identity in (f"{n:02}" for n in range(1, 11))
                 for suffix in ("abcde"[:SPLITS[identity]] if identity in SPLITS else [""]))


def document(locale="ru-RU"):
    if locale not in ("ru-RU", "en-US", "zh-CN"):
        raise ValueError("Unsupported plugin film locale")
    path = SCREENPLAY if locale == "ru-RU" else SCREENPLAY.with_name(f"screenplay.{locale}.json")
    raw = path.read_bytes()
    if len(raw) > 256_000:
        raise ValueError("Plugin film screenplay exceeds its bounded size")
    value = json.loads(raw)
    if value.get("locale") != locale:
        raise ValueError("Screenplay locale mismatch")
    if locale != "ru-RU" and value.get("originalScreenplaySha256") != sha256(SCREENPLAY.read_bytes()).hexdigest():
        raise ValueError("Translated screenplay refers to an obsolete original")
    source = SCREENPLAY.with_name("screenplay.ru.md")
    if value.get("sourceSha256") != sha256(source.read_bytes()).hexdigest():
        raise ValueError("Machine screenplay differs from its approved author text")
    if [row["id"] for row in value["scenes"]] != [f"{n:02}" for n in range(1, 11)]:
        raise ValueError("Plugin film scenes differ from the approved route")
    return value, sha256(raw).hexdigest()


def beats(locale="ru-RU"):
    result = {}
    for scene in document(locale)[0]["scenes"]:
        parts = scene.get("speechBeats", [])
        if scene["id"] in SPLITS:
            if len(parts) != SPLITS[scene["id"]] or " ".join(part["speech"] for part in parts) != scene["speech"]:
                raise ValueError("Result readiness boundaries must preserve the complete authored speech")
            for suffix, part in zip("abcde", parts):
                result[scene["id"] + suffix] = {**scene, "speech": part["speech"]}
        else:
            if parts:
                raise ValueError("Unexpected plugin film speech split")
            result[scene["id"]] = scene
    if tuple(result) != BEAT_IDS:
        raise ValueError("Unknown plugin film beat")
    return result


def prepare(identity, values, *, cancelled=lambda: False):
    from . import FILM_ID
    from application_test_lab.narration import narration_asset
    if identity != FILM_ID:
        raise ValueError("Unknown narration route")
    root = Path(values["narration_asset_root"]).resolve(strict=True)
    locale = values.get("narration_locale", "ru-RU")
    for row in beats(locale).values():
        if cancelled():
            raise RuntimeError("Narration preparation cancelled")
        narration_asset(row["speech"], root, locale=locale)
    return str(root / "manifest.json")


def attach_narration(ex):
    from application_test_lab.narration import DemoNarration, normalized_text
    if not ex.parameters["narration_enabled"]:
        return
    from . import FILM_ID
    prepare(FILM_ID, ex.parameters)
    locale = ex.parameters.get("narration_locale", "ru-RU")
    expected = {normalized_text(row["speech"]) for row in beats(locale).values()}
    def resolver(text, language):
        value = normalized_text(text)
        if language != locale or value not in expected:
            raise ValueError("Speech does not belong to the approved plugin film")
        return value
    ex.demo_narration = DemoNarration(ex, asset_directory=ex.parameters["narration_asset_root"], text_resolver=resolver)
