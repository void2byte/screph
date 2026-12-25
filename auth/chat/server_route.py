"""The two supported support-chat origins and the local preference."""

from utils.runtime_detection import is_packaged_runtime
from utils.runtime_mode import has_backend_checkout
from auth.support_chat_contract import SERVER_TARGET_KEY

REMOTE = "remote"
LOCAL = "local"
REMOTE_ORIGIN = "https://screph.com"
LOCAL_ORIGIN = "https://127.0.0.1:8000"
ORIGINS = {REMOTE: REMOTE_ORIGIN, LOCAL: LOCAL_ORIGIN}


def local_server_available() -> bool:
    """Only a source checkout with the site backend can run the local server."""
    return not is_packaged_runtime(module_globals=globals()) and has_backend_checkout()


def target_url(target: str) -> str:
    try:
        return ORIGINS[target]
    except (KeyError, TypeError) as exc:
        raise ValueError("Unknown support-chat server target") from exc


def initial_target(settings_manager) -> str:
    if settings_manager is None or not local_server_available():
        return REMOTE
    try:
        selected = settings_manager.get_setting(SERVER_TARGET_KEY, REMOTE)
    except Exception:
        return REMOTE
    return selected if isinstance(selected, str) and selected in ORIGINS else REMOTE
