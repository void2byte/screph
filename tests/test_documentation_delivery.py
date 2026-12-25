from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
from threading import Event

import pytest

from gui.docs import data, refresh
from gui.docs.html_content import DocumentParser, extract_content


@pytest.fixture
def bundle():
    return json.loads(
        Path("runtime/docs/documentation_cache.json").read_text(encoding="utf-8")
    )


@pytest.fixture
def cache(tmp_path, monkeypatch, bundle):
    path = tmp_path / "documentation_cache.json"
    path.write_text(json.dumps(bundle), encoding="utf-8")
    monkeypatch.setattr(data, "DOC_CACHE_PATH", path)
    monkeypatch.setattr(data, "get_resource_root", lambda: tmp_path / "missing-install")
    data.reload_doc_pages()
    yield path
    data.reload_doc_pages()


def rendered_page(
    lang,
    content="<section class='doc-section' id='intro'><h2>Intro</h2><p>Body</p></section>",
):
    return f"<html lang='{lang}'><head><meta content='5' name='screph-documentation-cache-version'></head><body><header>SITE SHELL</header><article data-test='x' class='extra doc-content'><h1>Title {lang}</h1>{content}</article><footer>SITE FOOTER</footer></body></html>"


@pytest.mark.parametrize("lang", data.LANGUAGES)
def test_parser_extracts_only_guide_and_real_sections(lang):
    markup = rendered_page(
        lang,
        "<section id='intro' class='doc-section'><h2>A <em>heading</em></h2><p>Body<script>bad()</script></p><a href='/"
        + lang
        + "/documentation/'>Index</a></section>",
    )
    body, title, sections = extract_content(markup, lang, data.DOC_PAGE_KEYS)
    assert "SITE SHELL" not in body and "SITE FOOTER" not in body
    assert "script" not in body and "bad()" not in body
    assert title == f"Title {lang}"
    assert sections == (("intro", "A heading"),)
    assert 'href="docs://index"' in body
    assert '<a name="intro">' in body


@pytest.mark.parametrize(
    "source",
    [
        "<html lang='ru'><article class='doc-content'><h1>{% translate 'Title' %}</h1></article></html>",
        "<html lang='en'><article class='doc-content'><h1>Wrong language</h1></article></html>",
        "<html lang='ru'><h1>No container</h1></html>",
        rendered_page(
            "ru",
            '<h2><span lang="ru">Русский</span><span lang="en">English</span></h2>',
        ),
        rendered_page("ru", "<p id='dup'>One</p><p id='dup'>Two</p>"),
    ],
)
def test_invalid_source_is_rejected(source):
    with pytest.raises(ValueError):
        extract_content(source, "ru", data.DOC_PAGE_KEYS)


def test_generated_anchors_are_stable_and_qt_compatible():
    page = data.build_doc_page(
        data.DOC_PAGES_META[0],
        {
            lang: rendered_page(
                lang, "<section class='doc-section'><h2>Heading</h2></section>"
            )
            for lang in data.LANGUAGES
        },
    )
    assert [s.anchor for s in page.sections] == ["desktop-section-1"]
    assert all('<a name="desktop-section-1">' in html for html in page.html.values())


@pytest.mark.parametrize(
    "mutation",
    [
        "version",
        "missing-page",
        "duplicate-page",
        "missing-locale",
        "missing-anchor",
        "broken-link",
        "bad-title",
    ],
)
def test_cache_validation_rejects_partial_or_broken_payload(bundle, mutation):
    if mutation == "version":
        bundle["version"] -= 1
    elif mutation == "missing-page":
        bundle["pages"].pop()
    elif mutation == "duplicate-page":
        bundle["pages"][1] = deepcopy(bundle["pages"][0])
    elif mutation == "missing-locale":
        del bundle["pages"][0]["html"]["zh-hans"]
    elif mutation == "missing-anchor":
        bundle["pages"][0]["sections"][0]["anchor"] = "missing"
    elif mutation == "broken-link":
        bundle["pages"][0]["html"][
            "en"
        ] += '<a href="docs://user_manual#missing">Bad</a>'
    elif mutation == "bad-title":
        bundle["pages"][0]["titles"]["ru"] = "Wrong"
    with pytest.raises(ValueError):
        data.validate_doc_cache_payload(bundle)


@pytest.mark.parametrize(
    "corruption",
    ["{broken json", '{"version":4,"pages":[]}', '{"version":5,"pages":[]}'],
)
def test_seed_repairs_corrupt_or_partial_cache_atomically(
    cache, tmp_path, monkeypatch, bundle, corruption
):
    bundled = tmp_path / "install/runtime/docs/documentation_cache.json"
    bundled.parent.mkdir(parents=True)
    bundled.write_text(json.dumps(bundle), encoding="utf-8")
    monkeypatch.setattr(data, "get_resource_root", lambda: tmp_path / "install")
    cache.write_text(corruption, encoding="utf-8")
    data._seed_doc_cache_from_bundle_if_needed()
    assert json.loads(cache.read_text(encoding="utf-8")) == bundle
    assert not list(cache.parent.glob("*.tmp"))


def test_failed_atomic_write_preserves_old_cache(cache, monkeypatch):
    before = cache.read_bytes()

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(data.os, "replace", fail)
    with pytest.raises(OSError):
        data.write_doc_cache_payload({"new": True})
    assert cache.read_bytes() == before
    assert not list(cache.parent.glob("*.tmp"))


def test_installed_help_seeds_from_app_payload_into_shared_data(
    monkeypatch, tmp_path, bundle
):
    from utils import app_paths
    from utils.packaged_layout import write_packaged_layout

    install = tmp_path / "install"
    payload = install / "app"
    payload.mkdir(parents=True)
    executable = payload / "screph.exe"
    executable.touch()
    write_packaged_layout(payload, layout="installed")
    monkeypatch.setattr(app_paths.sys, "frozen", True, raising=False)
    monkeypatch.setattr(app_paths.sys, "executable", str(executable))
    monkeypatch.setattr(app_paths, "current_platform", lambda: "windows")
    monkeypatch.delenv("SCREPH_CONFIG_DIR", raising=False)
    bundled = payload / "runtime/docs/documentation_cache.json"
    bundled.parent.mkdir(parents=True)
    bundled.write_text(json.dumps(bundle), encoding="utf-8")
    cache = app_paths.get_runtime_file("runtime/docs/documentation_cache.json")
    monkeypatch.setattr(data, "DOC_CACHE_PATH", cache)

    assert data.read_doc_cache_payload() == bundle
    assert cache == install / "ScrephData/runtime/docs/documentation_cache.json"
    assert json.loads(cache.read_text(encoding="utf-8")) == bundle


def test_metadata_does_not_promote_old_schema(cache):
    cache.write_text('{"version":4,"pages":[]}', encoding="utf-8")
    data.update_doc_cache_metadata(last_attempt_at="now")
    assert json.loads(cache.read_text(encoding="utf-8"))["version"] == 4


def test_unwritable_runtime_still_reads_offline_bundle(
    cache, tmp_path, monkeypatch, bundle
):
    bundled = tmp_path / "install/runtime/docs/documentation_cache.json"
    bundled.parent.mkdir(parents=True)
    bundled.write_text(json.dumps(bundle), encoding="utf-8")
    monkeypatch.setattr(data, "get_resource_root", lambda: tmp_path / "install")
    cache.write_text("bad", encoding="utf-8")
    monkeypatch.setattr(
        data,
        "write_doc_cache_payload",
        lambda *a, **kw: (_ for _ in ()).throw(PermissionError("read only")),
    )
    assert data.read_doc_cache_payload() == bundle
    result = refresh.refresh_documentation_from_remote(force=True)
    assert not result.updated and "read only" in result.error_message


class Response:
    status_code = 200

    def __init__(self, text):
        self.text = text

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def raise_for_status(self):
        pass

    def iter_content(self, _size):
        yield self.text.encode("utf-8")


class Session:
    def __init__(self, mutate=lambda url, text: text):
        self.headers, self.urls, self.mutate = {}, [], mutate

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def get(self, url, **kwargs):
        assert kwargs == dict(
            timeout=refresh.REQUEST_TIMEOUT, stream=True, allow_redirects=False
        )
        self.urls.append(url)
        lang = url.split("/")[3]
        return Response(self.mutate(url, rendered_page(lang)))


def test_refresh_fetches_explicit_locales_and_commits_complete_set(cache, monkeypatch):
    session = Session()
    monkeypatch.setattr(refresh.requests, "Session", lambda: session)
    result = refresh.refresh_documentation_from_remote(force=True)
    assert result.updated
    payload = json.loads(cache.read_text(encoding="utf-8"))
    assert payload["source"] == "remote"
    assert len(data.validate_doc_cache_payload(payload)) == 6
    assert len(session.urls) == 18
    assert {u.split("/")[3] for u in session.urls} == set(data.LANGUAGES)
    assert all(u.endswith("?format=desktop") for u in session.urls)


@pytest.mark.parametrize(
    "fault",
    [
        "wrong-language",
        "missing-body",
        "future-version",
        "oversized",
        "network",
        "redirect",
        "interactive-only",
    ],
)
def test_refresh_failure_keeps_complete_previous_set(cache, monkeypatch, bundle, fault):
    def mutate(url, text):
        if "cv_gui_manual" not in url:
            return text
        if fault == "wrong-language":
            return text.replace("lang='zh-hans'", "lang='ru'")
        if fault == "missing-body":
            return text.replace("doc-content", "error-content")
        if fault == "future-version":
            return text.replace("content='5'", "content='999'")
        if fault == "oversized":
            return text + "x" * refresh.MAX_RESPONSE_BYTES
        if fault == "network":
            raise refresh.requests.ConnectionError("offline")
        if fault == "interactive-only":
            return text.replace("</article>", '<figure data-doc-scene="selector-workspace"><dialog>Practice</dialog></figure></article>')
        return text

    session = Session(mutate)
    if fault == "redirect":
        monkeypatch.setattr(Response, "status_code", 302)
    monkeypatch.setattr(refresh.requests, "Session", lambda: session)
    result = refresh.refresh_documentation_from_remote(force=True)
    after = json.loads(cache.read_text(encoding="utf-8"))
    assert not result.updated and result.error_message
    assert after["pages"] == bundle["pages"]
    assert after["source"] == bundle["source"]
    assert after["last_success_at"] == bundle["last_success_at"]


def test_cancellation_prevents_late_publication(cache, monkeypatch, bundle):
    cancel = refresh.RefreshCancellation()

    def mutate(url, text):
        if "/zh-hans/" in url:
            cancel.cancel()
        return text

    monkeypatch.setattr(refresh.requests, "Session", lambda: Session(mutate))
    result = refresh.refresh_documentation_from_remote(force=True, cancellation=cancel)
    assert result.skipped and not result.updated
    assert json.loads(cache.read_text(encoding="utf-8"))["pages"] == bundle["pages"]


def test_daily_freshness_and_hourly_failure_retry(cache, bundle):
    now = datetime.now(timezone.utc)
    bundle.update(
        last_success_at=(now - timedelta(hours=2)).isoformat(),
        last_attempt_at=(now - timedelta(hours=2)).isoformat(),
    )
    data.write_doc_cache_payload(bundle)
    assert refresh.should_refresh_documentation(now)[0] is False
    bundle["last_success_at"] = (now - timedelta(days=2)).isoformat()
    data.write_doc_cache_payload(bundle)
    assert refresh.should_refresh_documentation(now)[0] is True
    bundle["last_attempt_at"] = (now - timedelta(minutes=10)).isoformat()
    data.write_doc_cache_payload(bundle)
    assert refresh.should_refresh_documentation(now)[0] is False


def test_capability_filter_supports_nested_sections_and_all_languages(monkeypatch):
    monkeypatch.setattr(data, "is_codegen_mode_available", lambda: False)
    rendered = {
        lang: rendered_page(
            lang,
            "<section class='doc-section' id='codegen-context'><h2>Code</h2><section><p>PRIVATE</p></section></section><section class='doc-section' id='public'><h2>Public</h2></section>",
        )
        for lang in data.LANGUAGES
    }
    page = data._filter_doc_page_for_capabilities(
        data.build_doc_page(data.DOC_PAGES_META[0], rendered)
    )
    assert [s.anchor for s in page.sections] == ["public"]
    assert all("PRIVATE" not in value for value in page.html.values())


def test_current_screph_code_section_is_hidden_as_a_whole(bundle, monkeypatch):
    monkeypatch.setattr(data, "is_codegen_mode_available", lambda: False)
    page = next(
        p for p in data.validate_doc_cache_payload(bundle) if p.key == "user_manual"
    )
    section = next(s for s in page.sections if s.titles["en"] == "Screph Code")
    filtered = data._filter_doc_page_for_capabilities(page)
    assert section not in filtered.sections
    for language in data.LANGUAGES:
        assert "<h2>Screph Code</h2>" not in filtered.html[language]
        assert f'id="{section.anchor}"' not in filtered.html[language]


def test_daemon_shutdown_does_not_wait_for_network_or_emit_late_qt_result(
    qtbot, monkeypatch
):
    from gui.docs import service

    started, release = Event(), Event()
    cancelled = []

    def blocked(*, force, cancellation):
        started.set()
        release.wait(5)
        cancelled.append(cancellation.event.is_set())
        return refresh.DocumentationRefreshResult(True, False, True, "cancelled")

    monkeypatch.setattr(service, "refresh_documentation_from_remote", blocked)
    owner = service.DocumentationRefreshService()
    results = []
    owner.result_ready.connect(results.append)
    owner.start(force=True)
    qtbot.waitUntil(started.is_set)
    thread = owner._thread
    try:
        owner.shutdown()
        assert not owner.running and not owner._timer.isActive()
        assert thread.daemon and thread.is_alive()
        owner.deleteLater()
    finally:
        release.set()
        thread.join(2)
    assert cancelled == [True] and not results
