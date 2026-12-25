"""Public read-only system secret adapter for runtime consumers."""

from __future__ import annotations

import logging
import os

from utils.secret_types import SecretReadResult

logger = logging.getLogger(__name__)
APP_NAME = "Screph"


class SystemSecretReader:
    """Read environment/keyring secrets without depending on root bootstrap code."""

    def read(self, key: str) -> SecretReadResult:
        normalized_key = str(key or "").strip()
        if not normalized_key:
            return SecretReadResult.backend_error("secret key is empty")

        environment_value = str(os.environ.get(normalized_key, "") or "").strip()
        if environment_value:
            return SecretReadResult.found(environment_value)

        try:
            import keyring
        except ImportError:
            return SecretReadResult.backend_error("keyring is unavailable")

        try:
            value = str(keyring.get_password(APP_NAME, normalized_key) or "").strip()
        except Exception as exc:
            logger.exception("System secret read failed for key=%s", normalized_key)
            return SecretReadResult.backend_error(f"{type(exc).__name__}: {exc}")
        return SecretReadResult.found(value) if value else SecretReadResult.missing()


system_secret_reader = SystemSecretReader()
