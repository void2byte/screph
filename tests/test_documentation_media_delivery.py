"""Help images cross the network/cache boundary together with their HTML."""
from copy import deepcopy
import hashlib
from io import BytesIO
import json
from pathlib import Path

from PIL import Image
import pytest

from gui.docs import data, refresh
from gui.docs.html_content import extract_content, media_urls
from gui.docs.media import MEDIA_ORIGIN, MEDIA_PREFIX, decode_media, encode_media, normalize_media_url


def image_asset(color="red"):
    output = BytesIO()
    Image.new("RGB", (80, 40), color).save(output, format="PNG")
    content = output.getvalue()
    return MEDIA_ORIGIN + MEDIA_PREFIX + "example." + hashlib.sha256(content).hexdigest() + ".png", content


def markup(language, url):
    return (f'<html lang="{language}"><head><meta name="screph-documentation-cache-version" content="5"></head>'
            f'<article class="doc-content"><h1>Guide {language}</h1><h2 id="image">Image</h2>'
            f'<figure><a href="{url}"><img src="{url}" alt="Illustration" width="80" height="40"></a></figure>'
            '</article></html>')


def test_parser_preserves_bounded_images_and_their_full_size_links():
    url, content = image_asset()
    body, _, _ = extract_content(markup("ru", url.removeprefix(MEDIA_ORIGIN)), "ru", data.DOC_PAGE_KEYS)
    assert f'<img src="{url}" alt="Illustration" width="80" height="40">' in body
    assert f'href="{url}"' in body
    assert media_urls(body) == {url}
    assert decode_media({url: encode_media(url, content)}, {url}) == {url: content}


@pytest.mark.parametrize("language", ["ru", "en", "zh-hans"])
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_localized_illustrations_keep_checksum_and_cache_validation(language, theme):
    url, content = image_asset()
    url = url.replace("example.", f"example.{language}.{theme}.")
    body, _, _ = extract_content(markup(language, url), language, data.DOC_PAGE_KEYS)
    assert media_urls(body) == {url}
    assert decode_media({url: encode_media(url, content)}, {url}) == {url: content}
    with pytest.raises(ValueError, match="checksum"):
        encode_media(url, content + b"changed")


@pytest.mark.parametrize("variant", ["fr.light", "ru.custom", "en", "ru.light.extra"])
def test_unknown_localized_media_variants_are_rejected(variant):
    url, _ = image_asset()
    assert normalize_media_url(url.replace("example.", f"example.{variant}.")) is None


@pytest.mark.parametrize("url", ["file:///secret.png", "https://example.com/example.png",
                                "/static/images/documentation/../secret.png", "data:image/png;base64,eA=="])
def test_parser_rejects_resources_outside_documentation_origin(url):
    with pytest.raises(ValueError, match="image source"):
        extract_content(markup("ru", url), "ru", data.DOC_PAGE_KEYS)


@pytest.fixture
def cache(tmp_path, monkeypatch):
    payload = json.loads(Path("runtime/docs/documentation_cache.json").read_text(encoding="utf-8"))
    target = tmp_path / "help.json"
    monkeypatch.setattr(data, "DOC_CACHE_PATH", target)
    monkeypatch.setattr(data, "get_resource_root", lambda: tmp_path / "missing")
    data.write_doc_cache_payload(payload)
    data.reload_doc_pages()
    yield target, payload
    data.reload_doc_pages()


class Response:
    status_code = 200

    def __init__(self, content, after_chunk=lambda: None):
        self.content, self.after_chunk = content, after_chunk

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def raise_for_status(self):
        pass

    def iter_content(self, _size):
        yield self.content
        self.after_chunk()


class Session:
    def __init__(self, url, content, *, fail=False, cancel=None):
        self.asset_url, self.content, self.fail, self.cancel = url, content, fail, cancel
        self.urls, self.headers = [], {}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def get(self, url, **options):
        assert options == dict(timeout=refresh.REQUEST_TIMEOUT, stream=True, allow_redirects=False)
        self.urls.append(url)
        if url == self.asset_url:
            if self.fail:
                return Response(b"not the expected image")
            return Response(self.content, self.cancel.cancel if self.cancel else lambda: None)
        return Response(markup(url.split("/")[3], self.asset_url).encode("utf-8"))


def test_refresh_fetches_media_once_and_reuses_content_addressed_bytes(cache, monkeypatch):
    target, _ = cache
    url, content = image_asset()
    session = Session(url, content)
    monkeypatch.setattr(refresh.requests, "Session", lambda: session)
    assert refresh.refresh_documentation_from_remote(force=True).updated
    saved = json.loads(target.read_text(encoding="utf-8"))
    assert saved["version"] == data.DOC_CACHE_VERSION
    assert decode_media(saved["media"], {url}) == {url: content}
    assert len(session.urls) == 19 and session.urls.count(url) == 1
    assert refresh.refresh_documentation_from_remote(force=True).updated
    assert len(session.urls) == 37 and session.urls.count(url) == 1


@pytest.mark.parametrize("fault", ["corrupt", "cancel"])
def test_failed_media_transfer_preserves_previous_text_and_images(cache, monkeypatch, fault):
    target, previous = cache
    url, content = image_asset()
    cancellation = refresh.RefreshCancellation()
    session = Session(url, content, fail=fault == "corrupt",
                      cancel=cancellation if fault == "cancel" else None)
    monkeypatch.setattr(refresh.requests, "Session", lambda: session)
    result = refresh.refresh_documentation_from_remote(force=True, cancellation=cancellation)
    assert not result.updated
    after = json.loads(target.read_text(encoding="utf-8"))
    assert all(after[key] == previous[key] for key in ("pages", "media", "source", "last_success_at"))


def test_corrupt_or_missing_cached_media_rejects_whole_snapshot(cache):
    _, payload = cache
    assert payload["media"]
    missing = deepcopy(payload)
    missing["media"].pop(next(iter(missing["media"])))
    with pytest.raises(ValueError, match="referenced"):
        data.validate_doc_cache_payload(missing)
    corrupt = deepcopy(payload)
    first = next(iter(corrupt["media"].values()))
    first["data"] = "eA=="
    with pytest.raises(ValueError, match="checksum"):
        data.validate_doc_cache_payload(corrupt)


def test_page_and_media_are_one_snapshot_until_reload(cache, monkeypatch):
    target, _ = cache
    url, content = image_asset()
    monkeypatch.setattr(refresh.requests, "Session", lambda: Session(url, content))
    assert refresh.refresh_documentation_from_remote(force=True).updated
    page, media = data.get_doc_page_content("getting_started", "ru_RU")
    assert media == {url: content}
    replacement_url, replacement = image_asset("blue")
    payload = json.loads(target.read_text(encoding="utf-8"))
    for entry in payload["pages"]:
        entry["html"] = {lang: body.replace(url, replacement_url) for lang, body in entry["html"].items()}
    payload["media"] = {replacement_url: encode_media(replacement_url, replacement)}
    data.validate_doc_cache_payload(payload)
    data.write_doc_cache_payload(payload)
    assert data.get_doc_page_content("getting_started", "ru_RU")[1] == {url: content}
    data.reload_doc_pages()
    assert data.get_doc_page_content("getting_started", "ru_RU")[1] == {replacement_url: replacement}
    # An already retrieved pair remains valid even after the worker's reload.
    assert media_urls(page.html["ru"]) == set(media) == {url}


def test_page_content_retains_snapshot_when_refresh_invalidates_it(cache, monkeypatch):
    original_load = data._load_doc_snapshot
    expected_pages, expected_media = original_load()
    calls = []

    def racing_load():
        calls.append(True)
        snapshot = original_load()
        original_load.cache_clear()
        return snapshot

    monkeypatch.setattr(data, "_load_doc_snapshot", racing_load)
    page, media = data.get_doc_page_content("getting_started", "ru_RU")
    assert len(calls) == 1
    assert page == next(page for page in expected_pages if page.key == "getting_started")
    assert media == {url: expected_media[url] for url in media_urls(page.html["ru"])}
    monkeypatch.setattr(data, "_load_doc_snapshot", original_load)
