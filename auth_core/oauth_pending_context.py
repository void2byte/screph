"""One-time PKCE context shared with the OAuth callback process."""

from __future__ import annotations

import json
import math
import time
import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
import secrets
import sys
from typing import Callable

from utils.secret_types import SecretReadStatus
from project_core.locking import AdvisoryFileLock
from project_core.safe_fs import PinnedDirectory


PENDING_OAUTH_CONTEXT_KEY = "pending_callback_context"
PENDING_OAUTH_CONTEXT_VERSION = 1
DEFAULT_PENDING_OAUTH_TTL_SECONDS = 600


class OAuthPendingContextErrorCode(str, Enum):
    MISSING = "missing"
    INVALID = "invalid"
    EXPIRED = "expired"
    STORAGE_ERROR = "storage_error"
    STATE_MISMATCH = "state_mismatch"


class OAuthPendingContextError(RuntimeError):
    def __init__(self, code: OAuthPendingContextErrorCode, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class OAuthPendingContext:
    state: str = field(repr=False)
    code_verifier: str = field(repr=False)
    created_at: float


def pending_oauth_lock_path(namespace: str) -> Path:
    """Coordinate the global keyring namespace across installs and config dirs."""
    normalized = str(namespace).strip().upper()
    if not normalized or any(character not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_" for character in normalized):
        raise ValueError("oauth_lock_namespace_invalid")
    if sys.platform == "win32":
        configured = Path(os.environ.get("LOCALAPPDATA", ""))
        root = configured if configured.is_absolute() else Path.home() / "AppData" / "Local"
        root = root / "Screph"
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support" / "Screph"
    else:
        configured = Path(os.environ.get("XDG_DATA_HOME", ""))
        root = (configured if configured.is_absolute() else Path.home() / ".local" / "share") / "screph"
    return root / "auth-locks" / f"{normalized.lower()}-pending-context.lock"


class OAuthPendingContextStore:
    """Persist and consume one pending PKCE transaction via secret storage."""

    def __init__(
        self,
        storage,
        *,
        ttl_seconds: int = DEFAULT_PENDING_OAUTH_TTL_SECONDS,
        clock: Callable[[], float] = time.time,
        lock_path: str | Path | None = None,
    ):
        self._storage = storage
        self._ttl_seconds = max(1, int(ttl_seconds))
        self._clock = clock
        self._lock_path = Path(lock_path) if lock_path is not None else pending_oauth_lock_path(storage.namespace)

    @contextmanager
    def _locked(self):
        try:
            with PinnedDirectory(self._lock_path.parent, create=True) as parent:
                with AdvisoryFileLock(self._lock_path, timeout_seconds=.25, pinned_parent=parent):
                    yield
        except OAuthPendingContextError:
            raise
        except Exception:
            raise OAuthPendingContextError(
                OAuthPendingContextErrorCode.STORAGE_ERROR,
                "oauth_pending_storage_error",
            ) from None

    def save(self, *, state: str, code_verifier: str) -> OAuthPendingContext:
        normalized_state = str(state or "").strip()
        normalized_verifier = str(code_verifier or "").strip()
        if not normalized_state or not normalized_verifier:
            raise OAuthPendingContextError(
                OAuthPendingContextErrorCode.INVALID,
                "PKCE state and code verifier are required",
            )
        context = OAuthPendingContext(
            state=normalized_state,
            code_verifier=normalized_verifier,
            created_at=float(self._clock()),
        )
        if not math.isfinite(context.created_at):
            raise OAuthPendingContextError(
                OAuthPendingContextErrorCode.INVALID, "PKCE timestamp must be finite",
            )
        payload = json.dumps(
            {
                "version": PENDING_OAUTH_CONTEXT_VERSION,
                "state": context.state,
                "code_verifier": context.code_verifier,
                "created_at": context.created_at,
            },
            separators=(",", ":"),
            sort_keys=True,
        )
        with self._locked():
            if not self._storage.set_secret(PENDING_OAUTH_CONTEXT_KEY, payload):
                raise OAuthPendingContextError(
                    OAuthPendingContextErrorCode.STORAGE_ERROR,
                    "oauth_pending_storage_error",
                )
        return context

    def consume(self, *, expected_state: str) -> OAuthPendingContext:
        if type(expected_state) is not str or not expected_state.strip():
            raise OAuthPendingContextError(OAuthPendingContextErrorCode.INVALID, "oauth_pending_invalid")
        with self._locked():
            context = self._read_valid_context()
            if not secrets.compare_digest(context.state.encode("utf-8"), expected_state.encode("utf-8")):
                raise OAuthPendingContextError(
                    OAuthPendingContextErrorCode.STATE_MISMATCH, "oauth_pending_state_mismatch",
                )
            if not self._storage.delete_secret(PENDING_OAUTH_CONTEXT_KEY):
                raise OAuthPendingContextError(
                    OAuthPendingContextErrorCode.STORAGE_ERROR, "oauth_pending_storage_error",
                )
            return context

    def _read_valid_context(self) -> OAuthPendingContext:
        result = self._storage.read_secret(PENDING_OAUTH_CONTEXT_KEY)
        if result.status is SecretReadStatus.BACKEND_ERROR:
            raise OAuthPendingContextError(
                OAuthPendingContextErrorCode.STORAGE_ERROR,
                "Pending OAuth context storage is unavailable",
            )
        if result.status is SecretReadStatus.MISSING:
            raise OAuthPendingContextError(
                OAuthPendingContextErrorCode.MISSING,
                "Pending OAuth context was not found; restart login",
            )
        raw_payload = result.value.strip()
        if not raw_payload:
            raise OAuthPendingContextError(
                OAuthPendingContextErrorCode.INVALID,
                "Pending OAuth context is empty",
            )
        try:
            payload = json.loads(raw_payload)
            if (type(payload) is not dict or set(payload) != {"version", "state", "code_verifier", "created_at"}
                    or type(payload["version"]) is not int
                    or type(payload["state"]) is not str
                    or type(payload["code_verifier"]) is not str
                    or type(payload["created_at"]) not in (int, float)):
                raise ValueError("invalid_payload")
            version = payload["version"]
            context = OAuthPendingContext(
                state=payload["state"], code_verifier=payload["code_verifier"],
                created_at=float(payload["created_at"]),
            )
        except (AttributeError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise OAuthPendingContextError(
                OAuthPendingContextErrorCode.INVALID,
                "Pending OAuth context is invalid",
            ) from exc
        if version != PENDING_OAUTH_CONTEXT_VERSION:
            raise OAuthPendingContextError(
                OAuthPendingContextErrorCode.INVALID,
                "oauth_pending_invalid_version",
            )
        if not context.state.strip() or not context.code_verifier.strip():
            raise OAuthPendingContextError(
                OAuthPendingContextErrorCode.INVALID,
                "Pending OAuth context has empty PKCE fields",
            )
        age_seconds = float(self._clock()) - context.created_at
        if not math.isfinite(age_seconds) or age_seconds < 0 or age_seconds > self._ttl_seconds:
            raise OAuthPendingContextError(
                OAuthPendingContextErrorCode.EXPIRED,
                "Pending OAuth context expired; restart login",
            )
        return context

    def discard(self) -> None:
        with self._locked():
            if not self._storage.delete_secret(PENDING_OAUTH_CONTEXT_KEY):
                raise OAuthPendingContextError(
                    OAuthPendingContextErrorCode.STORAGE_ERROR, "oauth_pending_storage_error",
                )
