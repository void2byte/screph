"""Bounded OpenCodex discovery. No inference, account mutation or shell calls."""

from dataclasses import dataclass
import hashlib
import json
import re
import threading

import httpx

from runtime.agent_hosts.codex.errors import CodexError
from utils.secure_storage import SecureStorage

from .settings import DEFAULT_URL, normalize_url

QUALIFIED_VERSION = "2.55.0"
_cache_lock = threading.Lock()
_model_cache = {}


def cached_models(base_url):
    with _cache_lock:
        return _model_cache.get(base_url, ())


@dataclass(frozen=True)
class ProxyModel:
    id: str
    label: str
    modalities: tuple[str, ...] = ("text",)
    default: bool = False

    @property
    def provider(self):
        return self.id.partition("/")[0]


def valid_model_id(value):
    return (isinstance(value, str) and 0 < len(value) <= 512
            and re.fullmatch(r"[A-Za-z0-9_.:@+/-]+", value) is not None)


def parse_models(payload):
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or len(rows) > 10000:
        raise CodexError("Invalid OpenCodex catalog", code="opencodex_protocol_error")
    models, seen = [], set()
    for row in rows:
        if not isinstance(row, dict) or not valid_model_id(row.get("id")):
            raise CodexError("Invalid OpenCodex model", code="opencodex_protocol_error")
        model_id = row["id"]
        # Explicit provider/model only. Composite routes and bare aliases can
        # choose another upstream without a corresponding Screph user decision.
        if ("/" not in model_id or row.get("is_combo") or row.get("alias_of")
                or model_id.split("/", 1)[0].lower() in {"combo", "policy", "auto"}):
            continue
        if model_id in seen:
            raise CodexError("Duplicate OpenCodex model", code="opencodex_protocol_error")
        seen.add(model_id)
        caps = row.get("capabilities") or {}
        if not isinstance(caps, dict):
            raise CodexError("Invalid OpenCodex capabilities", code="opencodex_protocol_error")
        modalities = ("text", "image") if caps.get("supports_vision") is True else ("text",)
        models.append(ProxyModel(model_id, model_id, modalities))
    return tuple(sorted(models, key=lambda model: model.id.casefold()))


class OpenCodexConnection:
    def __init__(self, settings, *, secret_store=None):
        self.settings = settings
        self.store = secret_store or SecureStorage(namespace="opencodex")
        self.managed = settings.get_setting("codex_agent.opencodex.mode", "managed") == "managed"
        self.base_url = DEFAULT_URL if self.managed else normalize_url(
            settings.get_setting("codex_agent.opencodex.base_url", DEFAULT_URL))
        self._credential = None

    @property
    def key_ref(self):
        return "proxy_" + hashlib.sha256(self.base_url.encode()).hexdigest()

    def credential(self):
        if self._credential is not None:
            return self._credential
        raw = self.store.get_secret(self.key_ref)
        if not raw:
            self._credential = ("", "anonymous")
            return self._credential
        try:
            value = json.loads(raw)
            if (not isinstance(value, dict) or not isinstance(value.get("key"), str)
                    or not isinstance(value.get("revision"), str) or not value["revision"]):
                raise ValueError()
            self._credential = (value["key"], value["revision"])
            return self._credential
        except (ValueError, KeyError, TypeError):
            raise CodexError("OpenCodex credential is invalid", code="host_credentials_unavailable") from None

    def save_key(self, key):
        import uuid

        key = key.strip()
        if not key or any(not 33 <= ord(c) <= 126 for c in key) or len(key) > 8192:
            raise ValueError("Invalid OpenCodex API key")
        if not self.store.set_secret(self.key_ref, json.dumps({"key": key.strip(), "revision": uuid.uuid4().hex})):
            raise CodexError("Cannot save OpenCodex key", code="host_credentials_unavailable")
        self._credential = None

    def get_json(self, path, *, cancelled=None, authenticated=True):
        if cancelled and cancelled():
            raise CodexError("Cancelled", code="cancelled")
        key, _ = self.credential() if authenticated else ("", "")
        headers = {"X-OpenCodex-API-Key": key} if key else {}
        try:
            with httpx.Client(trust_env=False, follow_redirects=False, timeout=10) as http:
                with http.stream("GET", self.base_url.removesuffix("/v1") + path, headers=headers) as response:
                    if response.status_code in {401, 403}:
                        raise CodexError("OpenCodex API key required", code="opencodex_auth_required")
                    response.raise_for_status()
                    content = bytearray()
                    for chunk in response.iter_bytes():
                        if cancelled and cancelled():
                            raise CodexError("Cancelled", code="cancelled")
                        content.extend(chunk)
                        if len(content) > 4 * 1024 * 1024:
                            raise CodexError("OpenCodex response is too large", code="opencodex_protocol_error")
                    return json.loads(content)
        except (httpx.HTTPError, ValueError):
            # Do not expose server bodies, URLs with credentials, or provider diagnostics.
            raise CodexError("OpenCodex is unavailable", code="opencodex_unavailable") from None

    def check_health(self, *, cancelled=None):
        health = self.get_json("/healthz", cancelled=cancelled, authenticated=False)
        if not isinstance(health, dict) or health.get("service") != "opencodex" or health.get("status") != "ok":
            raise CodexError("Endpoint is not OpenCodex", code="opencodex_protocol_error")
        if health.get("version") != QUALIFIED_VERSION:
            raise CodexError("Unsupported OpenCodex version", code="opencodex_incompatible")

    def discover(self, *, cancelled=None):
        self.check_health(cancelled=cancelled)
        models = parse_models(self.get_json("/v1/models", cancelled=cancelled))
        with _cache_lock:
            _model_cache[self.base_url] = models
        return models
