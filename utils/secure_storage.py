"""Secret storage adapter for auth/runtime tokens.

Persistence belongs to the typed app secret backend (`secrets_config` / keyring).
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional

from utils.secret_types import (
    SecretBackendError,
    SecretReadResult,
    SecretReadStatus,
)


logger = logging.getLogger(__name__)


class _SecretsConfigBackend:
    def read_persistent(self, key: str) -> SecretReadResult:
        from utils.secrets_config import secrets

        return secrets.read_persistent(key)

    def set_persistent(self, key: str, value: str) -> bool:
        from utils.secrets_config import secrets

        return secrets.set_persistent(key, value)

    def delete_persistent(self, key: str) -> bool:
        from utils.secrets_config import secrets

        return secrets.delete_persistent(key)

    def read(self, key: str) -> SecretReadResult:
        from utils.secrets_config import read_secret

        return read_secret(key)

    def set(self, key: str, value: str) -> bool:
        from utils.secrets_config import set_secret

        return bool(set_secret(key, value))

    def delete(self, key: str) -> bool:
        from utils.secrets_config import delete_secret

        return bool(delete_secret(key))


class SecureStorage:
    """Namespaced adapter over typed secret reads and explicit writes/deletes."""

    def __init__(
        self,
        *,
        namespace: str = "auth",
        backend: Any | None = None,
        persistence: str = "cached",
    ):
        if persistence not in {"cached", "persistent_only"}:
            raise ValueError("secret_persistence_policy_invalid")
        self.namespace = _normalize_part(namespace) or "AUTH"
        self._backend = _SecretsConfigBackend() if backend is None else backend
        self._persistent_only = persistence == "persistent_only"

    def _key(self, key: str) -> str:
        return f"SCREPH_{self.namespace}_{_normalize_part(key)}"

    def set_secret(self, key: str, value: Optional[str]) -> bool:
        try:
            if not value:
                return self.delete_secret(key)
            setter = self._backend.set_persistent if self._persistent_only else self._backend.set
            ok = bool(setter(self._key(key), str(value)))
            if not ok:
                logger.error("SecureStorage backend failed to save key=%s", self._key(key))
            return ok
        except Exception:
            if self._persistent_only:
                logger.error("SecureStorage.set_secret failed key=%s", self._key(key))
            else:
                logger.exception("SecureStorage.set_secret error key=%s", key)
            return False

    def get_secret(self, key: str) -> str:
        result = self.read_secret(key)
        if result.status is SecretReadStatus.FOUND:
            return result.value
        if result.status is SecretReadStatus.MISSING:
            return ""
        raise SecretBackendError(self._key(key), result.error)

    def read_secret(self, key: str) -> SecretReadResult:
        backend_key = self._key(key)
        try:
            reader = self._backend.read_persistent if self._persistent_only else self._backend.read
            result = reader(backend_key)
            if not isinstance(result, SecretReadResult):
                raise TypeError("Secret backend read() returned an invalid result")
            if self._persistent_only and result.status is SecretReadStatus.BACKEND_ERROR:
                return SecretReadResult.backend_error("secret_backend_read_failed")
            return result
        except SecretBackendError as exc:
            logger.error("SecureStorage backend read failed key=%s", backend_key)
            return SecretReadResult.backend_error(
                "secret_backend_read_failed" if self._persistent_only else exc.detail or str(exc))
        except Exception as exc:
            if self._persistent_only:
                logger.error("SecureStorage.read_secret failed key=%s", backend_key)
                return SecretReadResult.backend_error("secret_backend_read_failed")
            logger.exception("SecureStorage.read_secret error key=%s", key)
            return SecretReadResult.backend_error(f"{type(exc).__name__}: {exc}")

    def delete_secret(self, key: str) -> bool:
        try:
            deleter = self._backend.delete_persistent if self._persistent_only else self._backend.delete
            return bool(deleter(self._key(key)))
        except Exception:
            if self._persistent_only:
                logger.error("SecureStorage.delete_secret failed key=%s", self._key(key))
            else:
                logger.exception("SecureStorage.delete_secret error key=%s", key)
            return False


def _normalize_part(value: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9]+", "_", str(value or "").strip())
    return normalized.strip("_").upper()
