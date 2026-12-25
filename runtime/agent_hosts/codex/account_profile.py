"""Resolve an explicitly selected account home without copying credentials."""

from dataclasses import dataclass
import os
from pathlib import Path

from utils.app_paths import get_runtime_file
from .errors import CodexError
from .settings import account_profile_setting


@dataclass(frozen=True)
class AccountProfile:
    home: Path
    inherit_user_config: bool = False
    environment_override: bool = False


def existing_account_home() -> Path:
    """Codex's documented native home, with its explicit environment override."""
    return _absolute(os.environ.get("CODEX_HOME", "").strip() or str(Path.home() / ".codex"))


def _absolute(raw: str) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise CodexError("Codex account home must be an absolute path", code="invalid_account_profile")
    return path.resolve()


def selected_account_profile(settings=None) -> AccountProfile:
    override = os.environ.get("SCREPH_CHATGPT_ACCOUNT_HOME", "").strip()
    # The explicit test/deployment override never imports a personal profile.
    if override:
        return AccountProfile(_absolute(override), environment_override=True)
    choice = account_profile_setting(settings)
    if choice["mode"] == "existing":
        home = _absolute(choice["home"].strip()) if choice["home"].strip() else existing_account_home()
        return AccountProfile(home, inherit_user_config=True)
    return AccountProfile(get_runtime_file("llm", "chatgpt", "codex").resolve())
