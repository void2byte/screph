#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Centralized secret management through the system store.

Uses:
- Windows: Credential Manager
- macOS: Keychain
- Linux: Secret Service (GNOME Keyring)

Usage:
    from secrets_config import secrets

    api_key = secrets.get('YANDEX_API_KEY')
    secrets.set('YANDEX_API_KEY', 'my_key')
"""

import logging
import os
import sys
from typing import Any, Dict, Optional

from utils.secret_types import (
    SecretBackendError,
    SecretReadResult,
    SecretReadStatus,
)

logger = logging.getLogger(__name__)

# Constants
APP_NAME = "Screph"

# Try to import keyring
try:
    import keyring

    KEYRING_AVAILABLE = True
except ImportError:
    KEYRING_AVAILABLE = False
    logger.warning("keyring not installed. pip install keyring")


class SecretsManager:
    """Secret manager that works through the system store (keyring)."""

    _instance: Optional["SecretsManager"] = None
    _cache: Dict[str, str] = {}

    # Known secret keys
    KNOWN_KEYS = [
        "YANDEX_API_KEY",
        "YANDEX_IAM_TOKEN",
        "YANDEX_FOLDER_ID",
        "YANDEX_OCR_API_KEY",
        "YANDEX_OCR_FOLDER_ID",
        "GOOGLE_API_KEY",
        "GOOGLE_CREDENTIALS_PATH",
        "SCREPH_API_URL",
        "SCREPH_USER_TOKEN",
        "SCREPH_TOKENS_ACCESS_TOKEN",
        "SCREPH_TOKENS_REFRESH_TOKEN",
        "OAUTH_CLIENT_ID",
        "OAUTH_CLIENT_SECRET",
        "VOICE_OPENAI_API_KEY",
        "LLM_PROFILE_OPENAI_DIRECT_API_KEY",
        "DEMO_OPENAI_API_KEY",
    ]

    def __new__(cls) -> "SecretsManager":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._load_from_env()
        return cls._instance

    def _load_from_env(self) -> None:
        """Load secrets from environment variables (highest priority)."""
        for key in self.KNOWN_KEYS:
            value = os.environ.get(key)
            if value:
                self._cache[key] = value

    def read(self, key: str) -> SecretReadResult:
        """Read one secret without collapsing backend failure into missing."""
        if key in self._cache:
            return SecretReadResult.found(self._cache[key])

        if KEYRING_AVAILABLE:
            try:
                value = keyring.get_password(APP_NAME, key)
                if value:
                    self._cache[key] = value
                    return SecretReadResult.found(value)
            except Exception as e:
                logger.exception("Secret keyring read failed for key=%s", key)
                return SecretReadResult.backend_error(
                    f"{type(e).__name__}: {e}"
                )

        # Environment values are an explicit runtime source, but they are never
        # consulted after a keyring exception.
        value = os.environ.get(key)
        if value:
            self._cache[key] = value
            return SecretReadResult.found(value)

        if not KEYRING_AVAILABLE:
            return SecretReadResult.backend_error("keyring is unavailable")
        return SecretReadResult.missing()

    def get(self, key: str, default: Any = None) -> Any:
        """Compatibility string API with explicit backend failure."""
        result = self.read(key)
        if result.status is SecretReadStatus.FOUND:
            return result.value
        if result.status is SecretReadStatus.MISSING:
            return default
        raise SecretBackendError(key, result.error)

    def read_persistent(self, key: str) -> SecretReadResult:
        """Read ephemeral authority from keyring, without cache or environment."""
        self._cache.pop(key, None)
        if not KEYRING_AVAILABLE:
            return SecretReadResult.backend_error("secret_backend_unavailable")
        try:
            value = keyring.get_password(APP_NAME, key)
            return SecretReadResult.found(value) if value else SecretReadResult.missing()
        except Exception:
            logger.error("Persistent secret read failed key=%s", key)
            return SecretReadResult.backend_error("secret_backend_read_failed")

    def set_persistent(self, key: str, value: str) -> bool:
        """Never retain ephemeral authority for a later bulk cache save."""
        self._cache.pop(key, None)
        if not value:
            return self.delete_persistent(key)
        if not KEYRING_AVAILABLE:
            return False
        try:
            keyring.set_password(APP_NAME, key, value)
            return True
        except Exception:
            logger.error("Persistent secret write failed key=%s", key)
            return False

    def delete_persistent(self, key: str) -> bool:
        self._cache.pop(key, None)
        if not KEYRING_AVAILABLE:
            return False
        try:
            keyring.delete_password(APP_NAME, key)
            return True
        except keyring.errors.PasswordDeleteError:
            return True
        except Exception:
            logger.error("Persistent secret delete failed key=%s", key)
            return False

    def set(self, key: str, value: str) -> bool:
        """Save a secret to the system store.

        On Windows this is Credential Manager, on macOS it is Keychain.
        """
        if not value:
            logger.warning(
                "Deleting secret '%s' because an empty value was passed to set()",
                key,
            )
            return self.delete(key)

        # Save to keyring
        if KEYRING_AVAILABLE:
            try:
                keyring.set_password(APP_NAME, key, value)
                self._cache[key] = value
                logger.debug(f"Secret '{key}' saved to system keyring")
                return True
            except Exception as e:
                logger.error(f"Failed to save secret '{key}': {e}")
                return False
        else:
            logger.warning(
                f"Keyring not available. Secret '{key}' stored in memory only."
            )
            return False

    def delete(self, key: str) -> bool:
        """Delete a secret."""
        if KEYRING_AVAILABLE:
            try:
                keyring.delete_password(APP_NAME, key)
                self._cache.pop(key, None)
                return True
            except keyring.errors.PasswordDeleteError:
                self._cache.pop(key, None)
                return True
            except Exception as e:
                logger.warning("Failed to delete secret '%s': %s", key, e)
        return False

    def has(self, key: str) -> bool:
        """Check whether a secret exists."""
        return self.get(key) is not None

    def keys(self) -> list:
        """Get the list of keys that have values set."""
        result = []
        for key in self.KNOWN_KEYS:
            if self.get(key):
                result.append(key)
        return result

    def save(self) -> bool:
        """Save all secrets from the cache to keyring."""
        if not KEYRING_AVAILABLE:
            return False

        success = True
        for key, value in self._cache.items():
            if value:
                try:
                    keyring.set_password(APP_NAME, key, value)
                except Exception as e:
                    logger.error(f"Failed to save {key}: {e}")
                    success = False
        return success

    def __getattr__(self, name: str) -> Any:
        """Attribute access: secrets.yandex_api_key"""
        key = name.upper()
        value = self.get(key)
        if value is not None:
            return value
        raise AttributeError(f"Secret '{name}' not found")

    @property
    def is_available(self) -> bool:
        """Whether the system store is available."""
        return KEYRING_AVAILABLE


# Global instance
secrets = SecretsManager()


# Convenience functions
def get_secret(key: str, default: Any = None) -> Any:
    return secrets.get(key, default)


def read_secret(key: str) -> SecretReadResult:
    return secrets.read(key)


def set_secret(key: str, value: str) -> bool:
    return secrets.set(key, value)


def delete_secret(key: str) -> bool:
    return secrets.delete(key)


def save_secrets() -> bool:
    return secrets.save()


def has_secret(key: str) -> bool:
    return secrets.has(key)


# Getters for frequently used keys
def get_yandex_api_key() -> Optional[str]:
    return secrets.get("YANDEX_API_KEY")


def get_yandex_iam_token() -> Optional[str]:
    return secrets.get("YANDEX_IAM_TOKEN")


def get_yandex_folder_id() -> Optional[str]:
    return secrets.get("YANDEX_FOLDER_ID")


def get_screph_api_url() -> str:
    return secrets.get("SCREPH_API_URL", "https://screph.com/api")


def get_openai_api_key() -> Optional[str]:
    """Get the OpenAI API key from the main OpenAI LLM profile."""
    try:
        from llm.core.profiles import profile_secret_key

        llm_secret_name = profile_secret_key("openai_direct")
    except Exception:
        logger.exception("Failed to resolve OpenAI LLM profile secret name")
        llm_secret_name = "LLM_PROFILE_OPENAI_DIRECT_API_KEY"
    return secrets.get(llm_secret_name)


from pathlib import Path


def get_project_root() -> Path:
    """Get the project root."""
    return Path(__file__).parent


def load_env_file(env_path: Path) -> Dict[str, str]:
    """Load values from the .env file."""
    result = {}
    if not env_path.exists():
        return result

    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            # Skip comments and empty lines
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue

            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")

            # Save only non-empty values
            if value:
                result[key] = value

    return result


def import_from_env(env_file: str = ".env") -> int:
    """Import secrets from the .env file into the protected store.

    Usage for deployment:
        1. Copy .env.example to .env
        2. Fill in the values in .env
        3. Run: python secrets_config.py
        4. After the import, .env can be deleted

    Args:
        env_file: Path to the .env file (relative to the project root)

    Returns:
        Number of imported secrets
    """
    env_path = get_project_root() / env_file

    if not env_path.exists():
        print(f"[ERROR] File {env_path} not found")
        print(f"   Copy .env.example to .env and fill in values")
        return 0

    print(f"[*] Loading secrets from: {env_path}")
    env_values = load_env_file(env_path)

    if not env_values:
        print("[ERROR] File is empty or has no values")
        return 0

    if not KEYRING_AVAILABLE:
        print("[ERROR] keyring not installed. Run: pip install keyring")
        return 0

    imported = 0
    for key, value in env_values.items():
        if key in SecretsManager.KNOWN_KEYS:
            if secrets.set(key, value):
                print(f"   [+] {key}")
                imported += 1
            else:
                print(f"   [-] {key} (save error)")
        else:
            print(f"   [?] {key} (unknown key, skipped)")

    print(f"\n[OK] Imported secrets: {imported}")
    print(f"     Storage: Windows Credential Manager")
    print(f"\n[TIP] You can now delete .env file for security")

    return imported


def clear_all_secrets() -> int:
    """Delete all secrets from the store."""
    if not KEYRING_AVAILABLE:
        return 0

    deleted = 0
    for key in SecretsManager.KNOWN_KEYS:
        if secrets.delete(key):
            deleted += 1

    return deleted


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Управление секретами Screph",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Примеры использования:
  python secrets_config.py --import           Импорт из .env в Credential Manager
  python secrets_config.py --list             Показать сохранённые секреты
  python secrets_config.py --clear            Удалить все секреты
  python secrets_config.py --set KEY value    Установить конкретный секрет
        """,
    )

    parser.add_argument(
        "--import",
        "-i",
        dest="import_env",
        action="store_true",
        help="Импортировать секреты из .env файла",
    )
    parser.add_argument(
        "--list", "-l", action="store_true", help="Показать список сохранённых секретов"
    )
    parser.add_argument(
        "--clear", "-c", action="store_true", help="Удалить все секреты из хранилища"
    )
    parser.add_argument(
        "--set",
        "-s",
        nargs=2,
        metavar=("KEY", "VALUE"),
        help="Установить значение секрета",
    )
    parser.add_argument("--get", "-g", metavar="KEY", help="Получить значение секрета")

    args = parser.parse_args()

    print("Screph Secrets Manager")
    print(f"   Keyring available: {KEYRING_AVAILABLE}")
    print()

    if args.import_env:
        import_from_env()
    elif args.list:
        keys = secrets.keys()
        if keys:
            print(f"Saved secrets ({len(keys)}):")
            for key in keys:
                print(f"   [+] {key}")
        else:
            print("No secrets found")
    elif args.clear:
        count = clear_all_secrets()
        print(f"Deleted secrets: {count}")
    elif args.set:
        key, value = args.set
        if secrets.set(key, value):
            print(f"[+] {key} saved")
        else:
            print(f"[-] Error saving {key}")
    elif args.get:
        value = secrets.get(args.get)
        if value:
            print(f"{args.get} = ***")
        else:
            print(f"{args.get} not found")
    else:
        parser.print_help()
