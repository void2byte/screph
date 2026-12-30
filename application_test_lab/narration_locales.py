"""Resolve explicitly authored narration text for supported locales.

English and Simplified Chinese entries are hand-maintained companions to the
Russian card narration. This module never translates text or falls back to
Russian when a localized entry is unavailable.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET

from .narration import normalized_text, text_key


SUPPORTED_LOCALES = ("ru-RU", "en-US", "zh-CN")
_CATALOGUE_FORMAT = "screph.narration.translations.v1"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_DEFAULT_TRANSLATIONS_ROOT = Path(__file__).with_name("narration_texts")
_DEFAULT_I18N_ROOT = Path(__file__).resolve().parents[1] / "i18n"
_QT_CATALOGUES = {"en-US": "en_US_auto.ts", "zh-CN": "zh_CN_auto.ts"}


def narration_locale(language="ru-RU"):
    """Validate a frozen language value, without consulting ambient Qt state."""
    locale = str(language).replace("_", "-")
    if locale not in SUPPORTED_LOCALES:
        raise ValueError(f"Unsupported narration locale: {language!r}")
    return locale


def speech_locale_for_ui(language):
    """Russian UI uses Russian speech; English and Chinese use English."""
    return "ru-RU" if narration_locale(language) == "ru-RU" else "en-US"


def current_narration_locale():
    """Read the active interface once at the GUI-side launch boundary."""
    from i18n.translation_manager import get_translation_manager
    try:
        manager = get_translation_manager()
    except ValueError:
        return "ru-RU"
    return speech_locale_for_ui(manager.current_language)


def narration_locale_for_parameters(values):
    """Freeze auto speech against an explicit scenario UI locale when supplied."""
    requested = values.get('narration_locale', 'auto')
    if requested != 'auto':
        return narration_locale(requested)
    if values.get('ui_locale'):
        return narration_locale(values['ui_locale'])
    return current_narration_locale()


def localized_text(source_text, locale, **catalogue_options):
    """Resolve source or known UI translation without translating twice."""
    locale = narration_locale(locale)
    source_text = normalized_text(source_text)
    # Some scene executors translate their speech through Qt with the card.
    # Recover the source so narration and interface languages can differ.
    from .narration_catalog import source_texts
    sources = source_texts()
    if text_key(source_text) not in sources:
        candidates = set()
        for language in ("en-US", "zh-CN"):
            ready = localized_catalogue(sources, language, **catalogue_options)
            candidates.update(ready["source_keys"].get(text_key(source_text), ()))
        if candidates:
            recovered = localized_catalogue({key: sources[key] for key in candidates},
                                            locale, **catalogue_options)
            if recovered["unavailable"] or len(recovered["texts"]) != 1:
                raise RuntimeError(f"Narration translation ambiguous or unavailable ({locale})")
            return next(iter(recovered["texts"].values()))
    from .demonstration_speech import russian_speech_text
    source_text = russian_speech_text(source_text)
    report = localized_catalogue([source_text], locale, **catalogue_options)
    if report["unavailable"]:
        raise RuntimeError(f"Narration translation unavailable ({locale}): {source_text[:120]}")
    return next(iter(report["texts"].values()), "")


def _source_map(source_texts: Mapping[str, str] | Iterable[str]) -> dict[str, str]:
    """Return normalized source text indexed by its canonical narration key."""
    if isinstance(source_texts, Mapping):
        items = source_texts.items()
    elif isinstance(source_texts, str):
        raise TypeError("source_texts must be a key-to-text mapping or iterable of texts")
    else:
        items = ((None, text) for text in source_texts)

    result: dict[str, str] = {}
    for supplied_key, raw_text in items:
        if not isinstance(raw_text, str):
            raise TypeError("source narration texts must be strings")
        text = normalized_text(raw_text)
        if not text:
            continue
        key = text_key(text)
        if supplied_key is not None and supplied_key != key:
            raise ValueError(f"Source narration key does not match its text: {supplied_key!r}")
        result.setdefault(key, text)
    return result


def _read_entries(path: Path, locale: str) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise ValueError(f"Cannot read narration translations for {locale}: {path}") from exc

    try:
        catalogue = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid narration translation JSON for {locale}: {path}") from exc
    if not isinstance(catalogue, dict):
        raise ValueError(f"Narration translation catalogue must be an object: {path}")
    if catalogue.get("format") != _CATALOGUE_FORMAT:
        raise ValueError(f"Unsupported narration translation format: {path}")
    if catalogue.get("locale") != locale:
        raise ValueError(f"Narration translation locale does not match {locale}: {path}")
    entries = catalogue.get("translations")
    if not isinstance(entries, dict):
        raise ValueError(f"Narration translations must be an object: {path}")
    return entries


def _read_catalogue(
    locale: str,
    translations_root: str | Path | None,
    active_source_keys: set[str],
) -> dict[str, Any]:
    root = Path(translations_root) if translations_root is not None else _DEFAULT_TRANSLATIONS_ROOT
    entries = _read_entries(root / f"{locale}.json", locale)
    # A film that is not part of every source tree keeps its translations in "<locale>.<film>.json".
    for path in sorted(root.glob(f"{locale}.*.json")):
        entries = {**entries, **_read_entries(path, locale)}

    validated: dict[str, tuple[str, str]] = {}
    for source_key, entry in entries.items():
        if not isinstance(source_key, str) or not _SHA256_RE.fullmatch(source_key):
            raise ValueError(f"Invalid source SHA-256 key in narration catalogue: {source_key!r}")
        if source_key not in active_source_keys:
            # Old Russian copy is intentionally ignored after its key leaves
            # the live card catalogue.
            continue
        if not isinstance(entry, dict):
            raise ValueError(f"Invalid narration translation entry for {source_key}")
        source_text = entry.get("source_text")
        translated_text = entry.get("text")
        if not isinstance(source_text, str) or not normalized_text(source_text):
            raise ValueError(f"Narration entry {source_key} must contain non-empty source_text")
        if normalized_text(source_text) != source_text or text_key(source_text) != source_key:
            raise ValueError(f"Narration entry {source_key} has an invalid source_text/hash pair")
        if not isinstance(translated_text, str) or not normalized_text(translated_text):
            raise ValueError(f"Narration entry {source_key} must contain non-empty translated text")
        validated[source_key] = (source_text, normalized_text(translated_text))
    return validated


def _read_qt_translations(locale: str, i18n_root: str | Path | None) -> dict[str, str]:
    """Read only finished, exact-source full-string translations from Qt TS."""
    root = Path(i18n_root) if i18n_root is not None else _DEFAULT_I18N_ROOT
    path = root / _QT_CATALOGUES[locale]
    try:
        tree = ET.parse(path)
    except FileNotFoundError:
        return {}
    except (OSError, ET.ParseError) as exc:
        raise ValueError(f"Cannot read Qt narration translations for {locale}: {path}") from exc

    candidates: dict[str, list[str | None]] = {}
    for message in tree.getroot().iter("message"):
        source_node = message.find("source")
        if source_node is None:
            continue
        # Qt catalogues also contain syntax examples and unfinished UI prose;
        # only authored narration, not every UI label, is a speech score.
        source = " ".join("".join(source_node.itertext()).split())
        if not source:
            continue
        translation = message.find("translation")
        translation_type = translation.get("type", "") if translation is not None else ""
        if translation_type in {"obsolete", "vanished"}:
            continue
        if (translation is None or translation_type == "unfinished"
                or translation.find("numerusform") is not None):
            candidates.setdefault(source, []).append(None)
            continue
        translated = " ".join("".join(translation.itertext()).split())
        candidates.setdefault(source, []).append(translated or None)

    ready = {}
    for source, translations in candidates.items():
        # A duplicate source is usable only if every active occurrence is
        # finished and all contexts agree on the same complete narration.
        if not translations or any(value is None for value in translations):
            continue
        unique = set(translations)
        if len(unique) != 1:
            continue
        translated = next(iter(unique))
        if translated != source:
            ready[source] = translated
    return ready


def localized_catalogue(
    source_texts: Mapping[str, str] | Iterable[str],
    locale: str,
    *,
    translations_root: str | Path | None = None,
    i18n_root: str | Path | None = None,
) -> dict[str, Any]:
    """Resolve authored narration for a locale and report actual coverage.

    English and Chinese catalogues associate a translated clip text with the
    SHA-256 key of its exact normalized Russian source. Stale source entries are
    excluded automatically after Russian copy changes. Missing entries are
    reported as unavailable and never copied from the Russian catalogue.
    """
    if locale not in SUPPORTED_LOCALES:
        raise ValueError(f"Unsupported narration locale: {locale!r}")

    sources = _source_map(source_texts)
    if locale == "ru-RU":
        localized = {key: text for key, text in sources.items()}
        return {
            "texts": localized,
            "source_keys": {key: [key] for key in localized},
            "available": len(sources),
            "unavailable": 0,
            "total": len(sources),
        }

    entries = _read_catalogue(locale, translations_root, set(sources))
    qt_translations = None
    localized: dict[str, str] = {}
    source_keys: dict[str, list[str]] = {}
    available = 0
    for source_key, source_text in sources.items():
        entry = entries.get(source_key)
        if entry is not None and entry[0] == source_text:
            # An explicitly authored companion entry takes precedence over Qt.
            translated_text = entry[1]
        else:
            if qt_translations is None:
                qt_translations = _read_qt_translations(locale, i18n_root)
            translated_text = qt_translations.get(source_text)
            if translated_text is None:
                continue
        translated_key = text_key(translated_text)
        localized.setdefault(translated_key, translated_text)
        source_keys.setdefault(translated_key, []).append(source_key)
        available += 1

    return {
        "texts": localized,
        "source_keys": source_keys,
        "available": available,
        "unavailable": len(sources) - available,
        "total": len(sources),
    }


def prepared_texts(
    source_texts: Mapping[str, str] | Iterable[str],
    locale: str,
    *,
    translations_root: str | Path | None = None,
    i18n_root: str | Path | None = None,
) -> dict[str, str]:
    """Return only available localized clip text, keyed by localized SHA-256."""
    return localized_catalogue(
        source_texts, locale, translations_root=translations_root, i18n_root=i18n_root
    )["texts"]
