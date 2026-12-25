"""URL boundaries for the unprivileged, online documentation surface."""

from __future__ import annotations

from dataclasses import dataclass
import re
from urllib.parse import unquote, urlsplit, urlunsplit


DOCUMENTATION_ORIGIN = "https://screph.com"
# Matches the site's public documentation catalog; never import its Django app.
DOCUMENTATION_PAGE_KEYS = frozenset({
    "index", "getting_started", "program_modes",
    "capture_manual", "user_manual", "cv_gui_manual", "concepts",
    "data_and_exports", "local_storage", "windows_integration", "ai_automation",
    "automation_runtime", "assistant", "dependencies_and_updates",
    "connections_and_voice", "online_services", "model_assets",
    "settings_reference", "diagnostics_and_recovery", "faq",
})
_HELP_PATH = re.compile(r"/(?:(ru|en|zh-hans)/)?documentation/(?:([a-z_]+)\.html)?\Z")
_LANGUAGE_FORM_PATHS = frozenset(f"/{language}/i18n/setlang/" for language in ("ru", "en", "zh-hans"))


def documentation_language(language_code: str) -> str:
    language = str(language_code or "ru").replace("-", "_").split("_", 1)[0].lower()
    return "zh-hans" if language == "zh" else language if language in {"ru", "en"} else "en"


def _origin(url: str) -> tuple[str, str, int] | None:
    try:
        parts = urlsplit(url)
        if parts.username is not None or parts.password is not None:
            return None
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            return None
        return parts.scheme, parts.hostname.lower(), parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return None


def is_external_web_url(url: str) -> bool:
    """Only HTTP(S) links can be handed to the system browser."""
    return _origin(url) is not None


@dataclass(frozen=True)
class DocumentationWebPolicy:
    base_url: str = DOCUMENTATION_ORIGIN

    def __post_init__(self) -> None:
        parts = urlsplit(self.base_url)
        origin = _origin(self.base_url)
        if origin is None or parts.path not in {"", "/"} or parts.query or parts.fragment:
            raise ValueError("Documentation base must be an origin")
        if self.base_url.rstrip("/") != DOCUMENTATION_ORIGIN:
            # The private view injection is for isolated local renderer tests.
            if origin[0] != "http" or origin[1] not in {"127.0.0.1", "::1"}:
                raise ValueError("Documentation test origin must be loopback HTTP")
        object.__setattr__(self, "base_url", self.base_url.rstrip("/"))

    def document_url(self, language_code: str, page_key: str, anchor: str | None = None) -> str:
        if page_key not in DOCUMENTATION_PAGE_KEYS:
            raise ValueError("Unknown documentation page")
        path = f"/{documentation_language(language_code)}/documentation/"
        if page_key != "index":
            path += page_key + ".html"
        parts = urlsplit(self.base_url)
        return urlunsplit((parts.scheme, parts.netloc, path, "", anchor or ""))

    def target_for_url(self, url: str) -> tuple[str, str, str | None] | None:
        if _origin(url) != _origin(self.base_url):
            return None
        parts = urlsplit(url)
        # Reject encoded path separators, dot traversal and alternate spellings.
        if unquote(parts.path) != parts.path or "\\" in parts.path:
            return None
        match = _HELP_PATH.fullmatch(parts.path)
        if match is None:
            return None
        language, page = match.groups()
        page = page or "index"
        if page not in DOCUMENTATION_PAGE_KEYS:
            return None
        return language or "ru", page, parts.fragment or None

    def allows_language_form(self, url: str) -> bool:
        try:
            parts = urlsplit(url)
        except ValueError:
            return False
        return (
            _origin(url) == _origin(self.base_url)
            and parts.path in _LANGUAGE_FORM_PATHS
            and not parts.query and not parts.fragment
        )

    def canonical_document_url(self, url: str) -> str | None:
        target = self.target_for_url(url)
        if target is None:
            return None
        # Preserve the valid path (including the site's unprefixed redirect
        # entry point), but never request its static format=desktop variant.
        parts = urlsplit(url)
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", parts.fragment))

    def allows_resource(self, url: str) -> bool:
        try:
            parts = urlsplit(url)
        except ValueError:
            return False
        if parts.scheme in {"data", "blob"}:
            return True
        return _origin(url) == _origin(self.base_url)
