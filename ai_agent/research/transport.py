"""Credential-free public HTTPS reader with explicit search provider selection."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
import http.client
import ipaddress
import socket
import ssl
import time
from threading import Lock
from urllib.parse import urlsplit, urljoin, parse_qs, quote

MAX_DOCUMENT_BYTES = 2_000_000
MAX_TEXT_CHARS = 24_000
SEARCH_PROVIDERS = {"duckduckgo": "https://html.duckduckgo.com/html/?q="}


class ResearchError(ValueError):
    pass


def public_https_url(url: str) -> str:
    if not isinstance(url, str) or len(url) > 2048 or any(ord(c) < 33 for c in url):
        raise ResearchError("research.invalid_url")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None, 443):
        raise ResearchError("research.public_https_required")
    if parsed.fragment:
        url = url.split("#", 1)[0]
    return url


def public_addresses(host: str):
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(row[4][0]).is_global for row in addresses):
        raise ResearchError("research.nonpublic_address")
    return [row[4][0] for row in addresses]


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, address, timeout):
        super().__init__(host, timeout=timeout, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        # Connect to the validated address. TLS still verifies the original host.
        sock = socket.create_connection((self.address, self.port), timeout=self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text, self.links = [], []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript"}:
            self.hidden += 1
        if tag == "a":
            attrs = dict(attrs)
            if attrs.get("href"):
                self.links.append(attrs["href"])

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript"}:
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden and data.strip():
            self.text.append(data.strip())


@dataclass(frozen=True)
class PublicHttpsResearchTransport:
    search_provider: str = "duckduckgo"
    timeout: float = 8.0
    _connections: dict = field(default_factory=dict, init=False, repr=False, compare=False)
    _lock: object = field(default_factory=Lock, init=False, repr=False, compare=False)

    def cancel(self, cancelled):
        with self._lock:
            connection = self._connections.get(cancelled)
        if connection is not None:
            sock = connection.sock
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            connection.close()

    def _fetch(self, url, cancelled):
        deadline = time.monotonic() + 25
        for _ in range(4):
            if cancelled.is_set() or time.monotonic() >= deadline:
                raise ResearchError("research.cancelled")
            url = public_https_url(url)
            parsed = urlsplit(url)
            addresses = public_addresses(parsed.hostname)
            conn = _PinnedHTTPS(parsed.hostname, addresses[0], min(self.timeout, max(.1, deadline - time.monotonic())))
            with self._lock:
                self._connections[cancelled] = conn
            try:
                if cancelled.is_set():
                    raise ResearchError("research.cancelled")
                conn.request("GET", (parsed.path or "/") + ("?" + parsed.query if parsed.query else ""),
                             headers={"User-Agent": "Screph-public-document-reader/1", "Accept-Encoding": "identity"})
                response = conn.getresponse()
                if response.status in {301, 302, 303, 307, 308}:
                    url = urljoin(url, response.getheader("Location", ""))
                    continue
                if response.status != 200:
                    raise ResearchError(f"research.http_{response.status}")
                if response.getheader("Content-Encoding", "identity") != "identity":
                    raise ResearchError("research.encoded_response_unsupported")
                content_type = response.getheader("Content-Type", "").split(";", 1)[0].lower()
                if content_type not in {"text/html", "text/plain", "application/pdf"}:
                    raise ResearchError("research.document_type_unsupported")
                if int(response.getheader("Content-Length", "0")) > MAX_DOCUMENT_BYTES:
                    raise ResearchError("research.byte_limit")
                data = bytearray()
                while True:
                    if cancelled.is_set() or time.monotonic() > deadline:
                        raise ResearchError("research.cancelled")
                    chunk = response.read(min(32768, MAX_DOCUMENT_BYTES + 1 - len(data)))
                    if not chunk:
                        return url, content_type, bytes(data)
                    data.extend(chunk)
                    if len(data) > MAX_DOCUMENT_BYTES:
                        raise ResearchError("research.byte_limit")
            finally:
                with self._lock:
                    self._connections.pop(cancelled, None)
                conn.close()
        raise ResearchError("research.redirect_limit")

    def search(self, query, cancelled):
        if self.search_provider not in SEARCH_PROVIDERS:
            raise ResearchError("research.search_provider_unavailable")
        if not isinstance(query, str) or not 2 <= len(query) <= 200 or "\x00" in query:
            raise ResearchError("research.query_limit")
        url, _, data = self._fetch(SEARCH_PROVIDERS[self.search_provider] + quote(query), cancelled)
        parser = _Text(); parser.feed(data.decode("utf-8", errors="replace"))
        links = []
        for href in parser.links:
            href = urljoin(url, href)
            parsed = urlsplit(href)
            candidate = parse_qs(parsed.query).get("uddg", [href])[0]
            try:
                candidate = public_https_url(candidate)
            except (ResearchError, ValueError):
                continue
            if urlsplit(candidate).hostname and "duckduckgo.com" not in urlsplit(candidate).hostname and candidate not in links:
                links.append(candidate)
            if len(links) >= 8:
                break
        return {"provider": self.search_provider, "provider_qualification": "not_live_qualified",
                "query": query, "results": [{"url": link, "verification": "not_read"} for link in links],
                "retrieved_at": datetime.now(timezone.utc).isoformat(), "untrusted_content": True}

    def read(self, url, cancelled):
        url, content_type, data = self._fetch(url, cancelled)
        locator = "extracted_text:1"
        truncated = False
        if content_type == "application/pdf":
            from PySide6.QtCore import QBuffer, QByteArray, QIODevice
            from PySide6.QtPdf import QPdfDocument
            buffer = QBuffer(); buffer.setData(QByteArray(data)); buffer.open(QIODevice.OpenModeFlag.ReadOnly)
            document = QPdfDocument(None)
            try:
                document.load(buffer)
                if document.status() != QPdfDocument.Status.Ready:
                    raise ResearchError("research.pdf_unreadable")
                parts = []
                for page in range(min(document.pageCount(), 12)):
                    if cancelled.is_set():
                        raise ResearchError("research.cancelled")
                    parts.append(f"[page {page + 1}]\n" + document.getAllText(page).text())
                text = "\n".join(parts)
                locator = "pdf:page:1"
                truncated = document.pageCount() > 12
            finally:
                document.close(); buffer.close()
        else:
            text = data.decode("utf-8", errors="replace")
        if content_type == "text/html":
            parser = _Text(); parser.feed(text); text = "\n".join(parser.text)
        return {"url": url, "sha256": sha256(data).hexdigest(), "bytes": len(data),
                "media_type": content_type, "text": text[:MAX_TEXT_CHARS],
                "text_truncated": truncated or len(text) > MAX_TEXT_CHARS, "locator": locator,
                "retrieved_at": datetime.now(timezone.utc).isoformat(), "untrusted_content": True,
                "revision": "unknown", "verification": "document_read"}
