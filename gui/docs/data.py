from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from functools import lru_cache
import json
import logging
import os
from pathlib import Path
import tempfile
from urllib.parse import urlparse

from optional_features.codegen import is_codegen_mode_available
from utils.app_paths import get_resource_root, get_runtime_file
from .html_content import (
    DocumentParser,
    LANGUAGES,
    extract_content,
    language_key,
    normalize_href,
    render_node,
    media_urls,
)
from .media import MAX_CACHE_BYTES, decode_media

logger = logging.getLogger(__name__)
DOC_CACHE_VERSION = 6  # HTML and its images are committed as one offline snapshot.
DOC_CACHE_PATH = get_runtime_file("runtime", "docs", "documentation_cache.json")


@dataclass(frozen=True)
class DocSection:
    anchor: str
    titles: dict[str, str]

    def title_for_language(self, language_code: str) -> str:
        return self.titles[language_key(language_code)]


@dataclass(frozen=True)
class DocPage:
    key: str
    template_rel_path: str
    titles: dict[str, str]
    html: dict[str, str]
    sections: tuple[DocSection, ...] = ()

    def title_for_language(self, language_code: str) -> str:
        return self.titles[language_key(language_code)]


DOC_PAGES_META = tuple(
    DocPage(key, path, {}, {})
    for key, path in (
        ("index", "documentation/index.html"),
        ("getting_started", "getting_started.html"),
        ("program_modes", "program_modes.html"),
        ("capture_manual", "capture_manual.html"),
        ("user_manual", "user_manual.html"),
        ("cv_gui_manual", "cv_gui_manual.html"),
    )
)
DOC_META_BY_KEY = {p.key: p for p in DOC_PAGES_META}
DOC_PAGE_KEYS = set(DOC_META_BY_KEY)
REMOTE_DOC_URLS = {
    p.key: "https://screph.com/documentation/"
    + ("" if p.key == "index" else p.key + ".html")
    for p in DOC_PAGES_META
}
CODEGEN_DOC_SECTION_ANCHORS = frozenset(
    {
        "codegen-context",
        "codegen-window",
        "codegen-generation-flow",
        "codegen-builder",
        "codegen-editing",
        "codegen-settings",
        "codegen-errors",
        "codegen-tips",
    }
)


def get_remote_doc_urls(language_code: str = "ru") -> dict[str, str]:
    return {
        key: url.replace("screph.com/", f"screph.com/{language_key(language_code)}/")
        for key, url in REMOTE_DOC_URLS.items()
    }


def _normalize_documentation_href(href: str, language_code: str = "ru") -> str | None:
    return normalize_href(href, DOC_PAGE_KEYS, language_key(language_code))


def build_doc_page(meta: DocPage, rendered: dict[str, str]) -> DocPage:
    if set(rendered) != set(LANGUAGES):
        raise ValueError(f"Incomplete languages for {meta.key}")
    bodies, titles, localized_sections = {}, {}, {}
    for language in LANGUAGES:
        bodies[language], titles[language], localized_sections[language] = (
            extract_content(rendered[language], language, DOC_PAGE_KEYS)
        )
    anchors = [s[0] for s in localized_sections["ru"]]
    if any([s[0] for s in localized_sections[lang]] != anchors for lang in LANGUAGES):
        raise ValueError(f"Section anchors differ between languages: {meta.key}")
    sections = tuple(
        DocSection(anchor, {lang: localized_sections[lang][i][1] for lang in LANGUAGES})
        for i, anchor in enumerate(anchors)
    )
    return replace(meta, html=bodies, titles=titles, sections=sections)


def filter_html_for_language(localized_html: dict[str, str], language_code: str) -> str:
    return localized_html[language_key(language_code)]


def _serialize_doc_page(page: DocPage) -> dict:
    return asdict(page)


def _deserialize_doc_page(payload: dict) -> DocPage:
    key = payload["key"]
    if key not in DOC_META_BY_KEY:
        raise ValueError(f"Unknown documentation page: {key}")
    for field in ("titles", "html"):
        values = payload[field]
        if (
            not isinstance(values, dict)
            or set(values) != set(LANGUAGES)
            or any(not isinstance(v, str) or not v.strip() for v in values.values())
        ):
            raise ValueError(f"Incomplete {field} for {key}")
    sections = tuple(DocSection(s["anchor"], s["titles"]) for s in payload["sections"])
    for section in sections:
        if (
            not isinstance(section.anchor, str)
            or not section.anchor
            or set(section.titles) != set(LANGUAGES)
            or any(
                not isinstance(v, str) or not v.strip() for v in section.titles.values()
            )
        ):
            raise ValueError(f"Invalid section for {key}")
    if len({s.anchor for s in sections}) != len(sections):
        raise ValueError(f"Duplicate sections for {key}")
    return replace(
        DOC_META_BY_KEY[key],
        titles=payload["titles"],
        html=payload["html"],
        sections=sections,
    )


def validate_doc_cache_payload(payload: dict) -> tuple[DocPage, ...]:
    if not isinstance(payload, dict) or payload.get("version") != DOC_CACHE_VERSION:
        raise ValueError("Unsupported documentation cache schema")
    pages = tuple(_deserialize_doc_page(p) for p in payload["pages"])
    if len(pages) != len(DOC_PAGE_KEYS) or {p.key for p in pages} != DOC_PAGE_KEYS:
        raise ValueError(
            "Documentation cache must contain every registered page exactly once"
        )
    anchors, documents = {}, {}
    for page in pages:
        for lang in LANGUAGES:
            body = page.html[lang]
            if "{%" in body or "{{" in body:
                raise ValueError("Unrendered documentation template")
            nodes = list(DocumentParser(body).root.walk())
            documents[page.key, lang] = nodes
            ids = [n.attrs["id"] for n in nodes if n.attrs.get("id")]
            anchors[page.key, lang] = set(ids)
            headings = [n for n in nodes if n.tag == "h1"]
            if (
                len(headings) != 1
                or headings[0].text() != page.titles[lang]
                or len(ids) != len(set(ids))
            ):
                raise ValueError(f"Invalid page title or anchors: {page.key}/{lang}")
            if any(s.anchor not in ids for s in page.sections):
                raise ValueError(f"Missing navigation anchor: {page.key}/{lang}")
    for (key, lang), nodes in documents.items():
        for node in nodes:
            href = node.attrs.get("href", "")
            link = urlparse(href)
            if link.scheme == "docs" or href.startswith("#"):
                target = link.netloc if link.scheme else key
                if target not in DOC_PAGE_KEYS or (
                    link.fragment and link.fragment not in anchors[target, lang]
                ):
                    raise ValueError(f"Broken documentation link: {key}/{lang}: {href}")
    referenced = set().union(*(media_urls(body) for page in pages for body in page.html.values()))
    decode_media(payload.get("media"), referenced)
    return tuple(sorted(pages, key=lambda p: list(DOC_META_BY_KEY).index(p.key)))


def _read_payload(path: Path) -> dict:
    try:
        if path.stat().st_size > MAX_CACHE_BYTES:
            return {}
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {}
    except (OSError, ValueError):
        return {}


def _valid(payload: dict) -> bool:
    try:
        validate_doc_cache_payload(payload)
        return True
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def write_doc_cache_payload(payload: dict, *, path: Path | None = None) -> None:
    destination = path if path is not None else DOC_CACHE_PATH
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            temporary_path = Path(fh.name)
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temporary_path, destination)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _seed_doc_cache_from_bundle_if_needed() -> None:
    if _valid(_read_payload(DOC_CACHE_PATH)):
        return
    bundle = _read_payload(get_resource_root() / "runtime/docs/documentation_cache.json")
    if _valid(bundle):
        write_doc_cache_payload(bundle)


def read_doc_cache_payload() -> dict:
    try:
        _seed_doc_cache_from_bundle_if_needed()
    except OSError as exc:
        logger.warning("Cannot seed documentation cache: %s", exc)
    payload = _read_payload(DOC_CACHE_PATH)
    if _valid(payload):
        return payload
    # Read-only user directories still have working offline help.
    bundle = _read_payload(get_resource_root() / "runtime/docs/documentation_cache.json")
    return bundle if _valid(bundle) else payload


def update_doc_cache_metadata(*, last_attempt_at=None) -> None:
    payload = read_doc_cache_payload()
    if last_attempt_at is not None:
        payload["last_attempt_at"] = last_attempt_at
    # Never relabel obsolete or partial content with the current schema.
    write_doc_cache_payload(payload)


def save_doc_pages_to_cache(
    pages, *, media, last_attempt_at=None, last_success_at=None, source="remote"
) -> None:
    payload = dict(
        version=DOC_CACHE_VERSION,
        source=source,
        pages=[_serialize_doc_page(p) for p in pages],
        media=media,
        last_attempt_at=last_attempt_at,
        last_success_at=last_success_at,
    )
    validate_doc_cache_payload(payload)
    write_doc_cache_payload(payload)


def _filter_doc_page_for_capabilities(page: DocPage) -> DocPage:
    if is_codegen_mode_available():
        return page
    # The current site labels this whole section by the stable product name;
    # it no longer publishes the old codegen-* subsection IDs.
    hidden = CODEGEN_DOC_SECTION_ANCHORS | {
        s.anchor
        for s in page.sections
        if page.key == "user_manual" and s.titles["en"] == "Screph Code"
    }
    bodies = {}
    for lang, body in page.html.items():
        root = DocumentParser(body).root
        bodies[lang] = "".join(
            render_node(c, DOC_PAGE_KEYS, lang, hidden) for c in root.children
        )
    return replace(
        page,
        html=bodies,
        sections=tuple(s for s in page.sections if s.anchor not in hidden),
    )


@lru_cache(maxsize=1)
def _load_doc_snapshot() -> tuple[tuple[DocPage, ...], dict[str, bytes]]:
    # HTML and media must come from the same snapshot even when a worker
    # atomically replaces the cache between two GUI calls.
    try:
        payload = read_doc_cache_payload()
        pages = validate_doc_cache_payload(payload)
        references = set().union(*(media_urls(body) for page in pages for body in page.html.values()))
        resources = decode_media(payload["media"], references)
        return tuple(_filter_doc_page_for_capabilities(p) for p in pages), resources
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    titles = dict(
        zip(
            LANGUAGES,
            ("Документация недоступна", "Documentation unavailable", "文档暂不可用"),
        )
    )
    return ((
        replace(
            DOC_META_BY_KEY["index"],
            titles=titles,
            html={
                lang: f'<h1>{title}</h1><p><a href="{get_remote_doc_urls(lang)["index"]}">{title}</a></p>'
                for lang, title in titles.items()
            },
        ),
    ), {})


def load_doc_pages() -> tuple[DocPage, ...]:
    return _load_doc_snapshot()[0]


def get_doc_page_content(page_key: str, language_code: str) -> tuple[DocPage, dict[str, bytes]]:
    # Retain this snapshot locally: a refresh worker can invalidate the shared
    # cache while the GUI prepares a page, but cannot split its text and images.
    pages, resources = _load_doc_snapshot()
    page = next((page for page in pages if page.key == page_key), pages[0])
    media = {url: resources[url] for url in media_urls(page.html[language_key(language_code)])}
    return page, media


def reload_doc_pages() -> None:
    _load_doc_snapshot.cache_clear()


def get_doc_page(page_key: str) -> DocPage:
    return next((p for p in load_doc_pages() if p.key == page_key), load_doc_pages()[0])


def normalize_doc_target(
    page_key: str | None, anchor: str | None = None
) -> tuple[str, str | None]:
    key = Path((page_key or "index").strip().lower()).stem
    page = get_doc_page(key)
    anchor = (anchor or "").strip() or None
    if anchor and not all(
        anchor in {n.attrs.get("id") for n in DocumentParser(body).root.walk()}
        for body in page.html.values()
    ):
        anchor = None
    return page.key, anchor
