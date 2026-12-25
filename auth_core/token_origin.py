"""Hash-bound provenance for auth tokens issued by a particular API origin."""

import hashlib
import json
from urllib.parse import urlsplit

from utils.secret_types import SecretBackendError, SecretReadStatus
from utils.secure_storage import SecureStorage


def normalize_origin(value: str) -> str:
    parsed = urlsplit(str(value or ""))
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or parsed.path not in ("", "/")):
        raise ValueError("Token issuer must be an HTTPS origin")
    return f"https://{parsed.netloc.lower()}"


def endpoint_origin(value: str) -> str:
    parsed = urlsplit(str(value or ""))
    return normalize_origin(f"{parsed.scheme}://{parsed.netloc}")


class TokenOriginStore:
    def __init__(self, storage=None):
        self.storage = storage or SecureStorage(namespace="token_origins")

    def bind(self, kind: str, token: str, origin: str) -> bool:
        record = json.dumps({"origin": normalize_origin(origin),
                             "sha256": hashlib.sha256(token.encode("utf-8")).hexdigest()},
                            separators=(",", ":"))
        return self.storage.set_secret(kind, record)

    def matches(self, kind: str, token: str, origin: str) -> bool:
        record = self._record(kind)
        return bool(record and record.get("origin") == normalize_origin(origin)
                    and record.get("sha256") == hashlib.sha256(token.encode("utf-8")).hexdigest())

    def origin_for(self, kind: str) -> str | None:
        record = self._record(kind)
        return record.get("origin") if record else None

    def _record(self, kind: str) -> dict | None:
        result = self.storage.read_secret(kind)
        if result.status is SecretReadStatus.BACKEND_ERROR:
            raise SecretBackendError(kind, result.error)
        if result.status is SecretReadStatus.MISSING:
            return None
        try:
            record = json.loads(result.value)
            if (isinstance(record, dict) and isinstance(record.get("origin"), str)
                    and isinstance(record.get("sha256"), str)):
                normalize_origin(record["origin"])
                return record
        except (ValueError, TypeError, KeyError):
            pass
        return None

    def clear(self, kind: str) -> bool:
        return self.storage.delete_secret(kind)
