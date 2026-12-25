from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from threading import Event, Lock
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import requests

from .data import (
    DOC_PAGES_META,
    LANGUAGES,
    build_doc_page,
    get_remote_doc_urls,
    read_doc_cache_payload,
    reload_doc_pages,
    save_doc_pages_to_cache,
    update_doc_cache_metadata,
    _valid,
)
from .html_content import DocumentParser, media_urls
from .media import (MAX_MEDIA_BYTES, MAX_MEDIA_COUNT, MAX_TOTAL_MEDIA_BYTES,
                    encode_media, normalize_media_url)

logger = logging.getLogger(__name__)
MIN_REFRESH_INTERVAL = timedelta(hours=1)
STALE_REFRESH_INTERVAL = timedelta(days=1)
REQUEST_TIMEOUT = (5.0, 5.0)
MAX_RESPONSE_BYTES = 2_000_000
MAX_REFRESH_SECONDS = 180
SUPPORTED_HTML_REVISIONS = {5}
USER_AGENT = "ScrephDocs/3.0 (+https://screph.com/documentation/)"


@dataclass(frozen=True)
class DocumentationRefreshResult:
    attempted: bool
    updated: bool
    skipped: bool
    reason: str
    error_message: str = ""


class RefreshCancelled(Exception):
    pass


class RefreshCancellation:
    """Cancellation and final publication share a lock: no writes after cancel returns."""

    def __init__(self):
        self.event = Event()
        self.commit_lock = Lock()

    def cancel(self):
        with self.commit_lock:
            self.event.set()

    def check(self):
        if self.event.is_set():
            raise RefreshCancelled()


def extract_remote_documentation_cache_version(html_text: str) -> int | None:
    for node in DocumentParser(html_text).root.walk():
        if (
            node.tag == "meta"
            and node.attrs.get("name") == "screph-documentation-cache-version"
        ):
            try:
                return int(node.attrs.get("content", ""))
            except ValueError:
                return None
    return None


def _parse_timestamp(value) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return (
            parsed.replace(tzinfo=timezone.utc)
            if parsed.tzinfo is None
            else parsed.astimezone(timezone.utc)
        )
    except ValueError:
        return None


def should_refresh_documentation(now: datetime | None = None) -> tuple[bool, str]:
    current = now or datetime.now(timezone.utc)
    payload = read_doc_cache_payload()
    attempt = _parse_timestamp(payload.get("last_attempt_at"))
    success = _parse_timestamp(payload.get("last_success_at"))
    if attempt and timedelta(0) <= current - attempt < MIN_REFRESH_INTERVAL:
        return False, "Hourly retry limit."
    if (
        _valid(payload)
        and success
        and timedelta(0) <= current - success < STALE_REFRESH_INTERVAL
    ):
        return False, "Documentation cache is fresh."
    return True, "Documentation cache is missing, invalid or older than one day."


def _fetch_bytes(session, url, cancellation, deadline, *, limit):
    cancellation.check()
    if time.monotonic() > deadline:
        raise TimeoutError("Documentation refresh deadline exceeded")
    with session.get(
        url, timeout=REQUEST_TIMEOUT, stream=True, allow_redirects=False
    ) as response:
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError(
                f"Unexpected documentation status {response.status_code}: {url}"
            )
        content = bytearray()
        for chunk in response.iter_content(65536):
            cancellation.check()
            if time.monotonic() > deadline:
                raise TimeoutError("Documentation refresh deadline exceeded")
            content.extend(chunk)
            if len(content) > limit:
                raise ValueError("Documentation response exceeds size limit")
    cancellation.check()
    if time.monotonic() > deadline:
        raise TimeoutError("Documentation refresh deadline exceeded")
    return bytes(content)


def fetch_document(
    session, url: str, cancellation: RefreshCancellation, deadline: float
) -> str:
    # The browser version contains interactive scenes. QTextBrowser needs the
    # same guide rendered with static illustrations, including remote refresh.
    parts = urlsplit(url)
    query = [(key, value) for key, value in parse_qsl(parts.query) if key != "format"]
    desktop_url = urlunsplit(parts._replace(query=urlencode([*query, ("format", "desktop")])))
    markup = _fetch_bytes(session, desktop_url, cancellation, deadline,
                          limit=MAX_RESPONSE_BYTES).decode("utf-8")
    revision = extract_remote_documentation_cache_version(markup)
    if revision not in SUPPORTED_HTML_REVISIONS:
        raise ValueError(f"Unsupported documentation HTML revision {revision}: {url}")
    return markup


def fetch_media(session, url: str, cancellation: RefreshCancellation, deadline: float) -> dict:
    if normalize_media_url(url) != url:
        raise ValueError("Unsupported documentation media URL")
    return encode_media(url, _fetch_bytes(session, url, cancellation, deadline,
                                         limit=MAX_MEDIA_BYTES))


def refresh_documentation_from_remote(
    *, force: bool = False, cancellation: RefreshCancellation | None = None
) -> DocumentationRefreshResult:
    cancellation = cancellation or RefreshCancellation()
    attempted_at = datetime.now(timezone.utc).isoformat()
    try:
        cancellation.check()
        if not force:
            allowed, reason = should_refresh_documentation()
            if not allowed:
                return DocumentationRefreshResult(False, False, True, reason)
        with cancellation.commit_lock:
            cancellation.check()
            update_doc_cache_metadata(last_attempt_at=attempted_at)
        pages, media = [], {}
        deadline = time.monotonic() + MAX_REFRESH_SECONDS
        with requests.Session() as session:
            session.headers.update({"User-Agent": USER_AGENT})
            for meta in DOC_PAGES_META:
                rendered = {}
                for language in LANGUAGES:
                    url = get_remote_doc_urls(language)[meta.key]
                    rendered[language] = fetch_document(
                        session, url, cancellation, deadline
                    )
                pages.append(build_doc_page(meta, rendered))
            references = set().union(*(media_urls(body) for page in pages for body in page.html.values()))
            if len(references) > MAX_MEDIA_COUNT:
                raise ValueError("Too many documentation illustrations")
            # Content-addressed URLs can safely reuse the validated cache's
            # bytes; each missing illustration is fetched once for all locales.
            cached = read_doc_cache_payload()
            previous = cached["media"] if _valid(cached) else {}
            total = 0
            for url in sorted(references):
                cancellation.check()
                if time.monotonic() > deadline:
                    raise TimeoutError("Documentation refresh deadline exceeded")
                media[url] = previous.get(url) or fetch_media(session, url, cancellation, deadline)
                total += media[url]["bytes"]
                if total > MAX_TOTAL_MEDIA_BYTES:
                    raise ValueError("Documentation media set exceeds size limit")
        with cancellation.commit_lock:
            cancellation.check()
            if time.monotonic() > deadline:
                raise TimeoutError("Documentation refresh deadline exceeded")
            save_doc_pages_to_cache(
                pages,
                media=media,
                last_attempt_at=attempted_at,
                last_success_at=datetime.now(timezone.utc).isoformat(),
                source="remote",
            )
            reload_doc_pages()
        return DocumentationRefreshResult(True, True, False, "Documentation updated.")
    except RefreshCancelled:
        return DocumentationRefreshResult(
            True, False, True, "Documentation refresh cancelled."
        )
    except Exception as exc:
        logger.warning("Documentation refresh failed: %s", exc)
        return DocumentationRefreshResult(
            True, False, False, "Documentation refresh failed.", str(exc)
        )
