"""Fetch pre-generated speech into a verified, writable runtime cache."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlsplit

from utils.app_paths import get_resource_file, get_runtime_file
from utils.server_client import assert_supported_download_url, join_url_path
from .narration_download import download_narration

CACHE_ENV = "SCREPH_DEMO_NARRATION_CACHE_ROOT"
MAX_CLIP_BYTES = 16 * 1024 * 1024
MAX_MANIFEST_BYTES = 4 * 1024 * 1024
METADATA_FILES = {
    "ru-RU": ("narration_manifest.json", "narration_delivery.json"),
    "en-US": ("narration_manifest.en-US.json", "narration_delivery.en-US.json"),
}


def metadata_filenames(locale="ru-RU"):
    try:
        return METADATA_FILES[locale]
    except KeyError:
        raise ValueError(f"Unsupported narration delivery locale: {locale!r}") from None


def cache_root():
    supplied = os.environ.get(CACHE_ENV, "").strip()
    if supplied:
        path = Path(supplied)
        if not path.is_absolute():
            raise ValueError("Narration cache root must be absolute")
        return path
    return get_runtime_file("cache", "demo-narration", "audio")


def _read(path):
    if path.is_symlink() or path.stat().st_size > MAX_MANIFEST_BYTES:
        raise ValueError("Unsafe narration delivery manifest")
    return path.read_bytes()


def delivery_catalog(resource_root=None, *, locale="ru-RU"):
    root = Path(resource_root) if resource_root is not None else get_resource_file("application_test_lab")
    manifest_name, descriptor_name = metadata_filenames(locale)
    try:
        descriptor = json.loads(_read(root / descriptor_name))
    except FileNotFoundError:
        raise RuntimeError(f"Narration delivery is not configured ({locale}): {descriptor_name}") from None
    if not isinstance(descriptor, dict) or descriptor.get("format") != "screph.demo-narration.delivery.v1" or descriptor.get("locale") != locale:
        raise ValueError("Unsupported narration delivery descriptor")
    payload = _read(root / manifest_name)
    if hashlib.sha256(payload).hexdigest() != descriptor.get("manifest_sha256"):
        raise ValueError("Narration delivery manifest integrity mismatch")
    document = json.loads(payload)
    if not isinstance(document, dict) or document.get("format") != "screph.demo-narration.v1" or document.get("locale") != locale:
        raise ValueError("Unsupported narration delivery manifest")
    if not isinstance(document.get("clips"), dict):
        raise ValueError("Invalid narration delivery clips")
    return descriptor, document["clips"]


def clip_entry(text, clips):
    from .narration import normalized_text, text_key
    entry = clips.get(text_key(text))
    if not isinstance(entry, dict) or normalized_text(entry.get("text", "")) != normalized_text(text):
        raise RuntimeError(f"No prepared narration for description: {text[:120]}")
    filename, digest = entry.get("file"), entry.get("sha256")
    if (not isinstance(filename, str) or not filename or Path(filename).name != filename
            or "/" in filename or "\\" in filename or ":" in filename
            or Path(filename).suffix.lower() not in {".wav", ".mp3"}):
        raise ValueError("Unsafe narration clip filename")
    if not isinstance(digest, str) or len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
        raise ValueError("Invalid narration clip SHA-256")
    size = entry.get("size")
    if type(size) is not int or not 0 < size <= MAX_CLIP_BYTES:
        raise ValueError("Invalid narration clip size")
    return entry


def cached_path(entry, root=None):
    return Path(root if root is not None else cache_root()) / (entry["sha256"] + Path(entry["file"]).suffix)


def verified(path, entry):
    if path.is_symlink():
        raise ValueError("Narration asset must not be a symbolic link")
    if not path.is_file() or path.stat().st_size != entry["size"]:
        return False
    return hashlib.sha256(path.read_bytes()).hexdigest() == entry["sha256"]


def prepare_narration(*, resource_root=None, asset_root=None, destination=None, texts=None,
                      cancelled=lambda: False, progress=lambda done, total: None, allow_file_url=False,
                      locale="ru-RU"):
    """Worker-only preflight; publish each clip after the pinned size and digest pass."""
    from .narration import asset_root as locale_asset_root, normalized_text, text_key
    from .narration_locales import narration_locale, localized_catalogue
    locale = narration_locale(locale)
    if texts is None:
        from .narration_catalog import source_texts
        report = localized_catalogue(source_texts(), locale)
        if report["unavailable"]:
            raise RuntimeError(f"Narration translations unavailable ({locale}): {report['unavailable']}")
        texts = report["texts"].values()
    texts = tuple(dict.fromkeys(normalized_text(text) for text in texts if normalized_text(text)))
    assets = Path(asset_root if asset_root is not None else locale_asset_root(locale))
    target = Path(destination if destination is not None else cache_root())
    descriptor = clips = None
    # A complete installed/developer set remains usable offline without a delivery origin.
    local = {}
    try:
        candidate = json.loads((assets / "manifest.json").read_text("utf-8"))
        if (isinstance(candidate, dict) and isinstance(candidate.get("clips"), dict)
                and (locale == "ru-RU" or candidate.get("locale") == locale)):
            local = candidate["clips"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    progress(0, len(texts))
    for index, text in enumerate(texts, 1):
        if cancelled():
            raise RuntimeError("Narration preparation cancelled")
        entry = local.get(text_key(text))
        if isinstance(entry, dict) and normalized_text(entry.get("text", "")) == text:
            from .narration import local_narration_asset
            try:
                local_narration_asset(text, assets, local)
                progress(index, len(texts))
                continue
            except (OSError, ValueError, KeyError, TypeError, RuntimeError):
                pass
        if descriptor is None:
            descriptor, clips = delivery_catalog(resource_root, locale=locale)
        entry = clip_entry(text, clips)
        path = cached_path(entry, target)
        if not verified(path, entry):
            origin = descriptor.get("base_url")
            if not isinstance(origin, str) or not origin.strip():
                raise RuntimeError(f"No narration download source is configured for this locale ({locale}). Prepare the assets or configure narration delivery.")
            assert_supported_download_url(origin, allow_file_url=allow_file_url, label="Narration origin")
            if urlsplit(origin).query or urlsplit(origin).fragment:
                raise ValueError("Narration origin must be a directory URL without query or fragment")
            target.mkdir(parents=True, exist_ok=True)
            if target.is_symlink() or getattr(target, "is_junction", lambda: False)():
                raise ValueError("Narration cache must not be a filesystem link")
            temporary = target / (entry["sha256"] + "." + uuid4().hex + ".partial")
            try:
                download_narration(url=join_url_path(origin, entry["file"]), destination=temporary,
                                   max_bytes=entry["size"], allow_file_url=allow_file_url,
                                   cancellation_callback=cancelled)
                if not verified(temporary, entry):
                    raise ValueError("Downloaded narration integrity mismatch")
                if cancelled():
                    raise RuntimeError("Narration preparation cancelled")
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
        progress(index, len(texts))
    return str(target)
