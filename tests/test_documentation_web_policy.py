import pytest
import ast
from pathlib import Path

from gui.docs.web_policy import (
    DOCUMENTATION_PAGE_KEYS, DocumentationWebPolicy, documentation_language, is_external_web_url,
)


@pytest.mark.parametrize("url", [
    "http://screph.com/ru/documentation/", "https://screph.com.evil.test/ru/documentation/",
    "https://evil.test/ru/documentation/", "https://screph.com:444/ru/documentation/",
    "https://user@screph.com/ru/documentation/", "https://screph.com/ru/documentation-other/",
    "https://screph.com/ru/documentation/unknown.html",
    "https://screph.com/ru/documentation/../user_manual.html",
    "https://screph.com/ru/documentation/%2e%2e/user_manual.html",
    "https://screph.com/ru%2fdocumentation/user_manual.html",
    "https://screph.com/de/documentation/", "file:///tmp/help.html",
    "javascript:alert(1)", "https://screph.com:bad/ru/documentation/",
])
def test_untrusted_navigation_is_rejected(url):
    assert DocumentationWebPolicy().canonical_document_url(url) is None


def test_document_targets_and_desktop_query_removal():
    policy = DocumentationWebPolicy()
    assert policy.document_url("zh_CN", "cv_gui_manual", "catalog") == (
        "https://screph.com/zh-hans/documentation/cv_gui_manual.html#catalog")
    assert policy.canonical_document_url(
        "https://screph.com/en/documentation/user_manual.html?format=desktop&other=1#code") == (
        "https://screph.com/en/documentation/user_manual.html#code")
    assert policy.target_for_url("https://screph.com/documentation/") == ("ru", "index", None)
    with pytest.raises(ValueError, match="Unknown"):
        policy.document_url("ru", "../../private")


def test_only_private_literal_loopback_test_origins_are_accepted():
    policy = DocumentationWebPolicy("http://127.0.0.1:8765")
    assert policy.document_url("en", "index") == "http://127.0.0.1:8765/en/documentation/"
    for origin in ("http://localhost:80", "http://evil.test", "https://example.org", "http://127.0.0.1/path"):
        with pytest.raises(ValueError):
            DocumentationWebPolicy(origin)


def test_resources_do_not_expose_files_or_external_networks():
    policy = DocumentationWebPolicy()
    assert policy.allows_resource("https://screph.com/static/documentation-scenes/index.js")
    assert policy.allows_resource("data:image/png;base64,AA==")
    assert not policy.allows_resource("file:///C:/secret.txt")
    assert not policy.allows_resource("https://example.org/pixel.png")
    assert not policy.allows_resource("http://127.0.0.1:8080/secrets")
    assert not is_external_web_url("file:///C:/secret.txt")
    assert not is_external_web_url("javascript:alert(1)")


def test_document_locale_normalization():
    assert documentation_language("ru_RU") == "ru"
    assert documentation_language("en-US") == "en"
    assert documentation_language("zh_CN") == "zh-hans"
    assert documentation_language("zh-Hans") == "zh-hans"
    assert documentation_language("de_DE") == "en"


def test_language_form_only_allows_site_locale_endpoints():
    policy = DocumentationWebPolicy()
    for locale in ("ru", "en", "zh-hans"):
        assert policy.allows_language_form(f"https://screph.com/{locale}/i18n/setlang/")
    for url in (
        "https://evil.test/ru/i18n/setlang/", "https://screph.com/de/i18n/setlang/",
        "https://screph.com/ru/i18n/setlang/?next=evil", "https://screph.com/ru/account/login/",
    ):
        assert not policy.allows_language_form(url)


def test_embedded_navigation_catalog_matches_website_routes():
    source = Path(__file__).resolve().parents[1] / "WebSite/src/frontend/page_catalog.py"
    if not source.is_file():
        pytest.skip("the website backend is not part of this copy")
    tree = ast.parse(source.read_text(encoding="utf-8"))
    catalog = next(
        ast.literal_eval(node.value) for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "DOCUMENTATION_PAGES" for target in node.targets)
    )
    assert DOCUMENTATION_PAGE_KEYS == {"index", *(page.removesuffix(".html") for page in catalog)}
