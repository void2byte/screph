"""Independent durable guest identities for the two real support origins."""

from uuid import uuid4
from pathlib import Path
import hashlib

from runtime.filesystem.locking import exclusive_file_lock
from utils.secret_types import SecretReadStatus
from utils.secure_storage import SecureStorage

from .api import SupportChatApiError
from .server_route import ORIGINS
from screph_process.messages import translate


class GuestIdentityStore:
    def __init__(self, storage=None, *, lock_path: Path | None = None):
        self.storage = storage or SecureStorage(namespace="support_chat_guest")
        # This lock follows the OS user, like keyring credentials. Config
        # profiles may differ while still sharing the same keyring namespace.
        self.lock_path = (Path(lock_path) if lock_path is not None
                          else Path.home() / ".screph" / "support-chat-guest.lock")

    def existing_analytics_identity(self, origin: str) -> str | None:
        """A domain-separated digest of an existing guest key; never issue one.

        This read-only projection is OS-user scoped like the original keyring
        entry. It is not a machine identifier or the support credential itself.
        Missing, corrupt or unavailable secrets have no analytics identity.
        """
        if origin not in ORIGINS.values():
            raise SupportChatApiError(translate("AccountMessages", "Неизвестный сервер чата."), code="invalid_api_url")
        key = "remote" if origin == ORIGINS["remote"] else "local"
        try:
            existing = self._value(self.storage.read_secret(key))
            if existing is None:
                return None
            return hashlib.sha256(
                b"screph-installation-analytics-v1\0" + existing.encode("ascii")
            ).hexdigest()
        except Exception:
            return None

    def get_or_create(self, origin: str) -> str:
        if origin not in ORIGINS.values():
            raise SupportChatApiError(translate("AccountMessages", "Неизвестный сервер чата."), code="invalid_api_url")
        key = "remote" if origin == ORIGINS["remote"] else "local"
        result = self.storage.read_secret(key)
        existing = self._value(result)
        if existing is not None:
            return existing
        # Keyring writes are not compare-and-swap. Serialize first issuance
        # across app instances, then read again while holding the OS lock.
        try:
            with exclusive_file_lock(self.lock_path):
                existing = self._value(self.storage.read_secret(key))
                if existing is not None:
                    return existing
                token = uuid4().hex
                if not self.storage.set_secret(key, token):
                    raise SupportChatApiError(translate(
                        "AccountMessages",
                        "Не удалось сохранить гостевой ключ чата.",
                    ), code="guest_token_save_failed")
                return token
        except OSError as exc:
            raise SupportChatApiError(translate(
                "AccountMessages",
                "Не удалось заблокировать гостевой ключ чата.",
            ),
                                      code="guest_token_lock_failed") from exc

    @staticmethod
    def _value(result):
        if result.status is SecretReadStatus.BACKEND_ERROR:
            raise SupportChatApiError(translate(
                "AccountMessages",
                "Не удалось прочитать гостевой ключ чата.",
            ), code="guest_token_read_failed")
        if result.status is SecretReadStatus.FOUND:
            if len(result.value) != 32 or any(c not in "0123456789abcdef" for c in result.value):
                raise SupportChatApiError(translate(
                    "AccountMessages",
                    "Гостевой ключ чата повреждён.",
                ), code="guest_token_invalid")
            return result.value
        return None
