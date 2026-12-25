"""Session-aware runtime paths for Screph Code launches."""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from pathlib import Path

from utils.app_paths import get_runtime_file


CODEGEN_SESSION_ID_ENV_NAME = "SCREPH_CODEGEN_SESSION_ID"
CODEGEN_CONTEXT_PATH_ENV_NAME = "SCREPH_CODEGEN_CONTEXT_PATH"
CODEGEN_SHUTDOWN_REQUEST_PATH_ENV_NAME = "SCREPH_CODEGEN_SHUTDOWN_REQUEST_PATH"
CODEGEN_TRUSTED_WORKSPACE_ENV_NAME = "SCREPH_CODEGEN_TRUSTED_WORKSPACE"


@dataclass(frozen=True)
class CodegenSessionPaths:
    session_id: str
    session_dir: Path
    context_path: Path
    shutdown_request_path: Path
    action_requests_dir: Path
    conversations_dir: Path


def get_codegen_sessions_root() -> Path:
    return get_runtime_file("runtime", "codegen", "sessions")


def _normalize_session_id(session_id: str | None) -> str:
    raw_value = str(session_id or "").strip()
    if not raw_value:
        return uuid.uuid4().hex

    cleaned = "".join(
        char for char in raw_value if char.isalnum() or char in {"-", "_"}
    ).strip("._-")
    return cleaned or uuid.uuid4().hex


def build_codegen_session_paths(session_id: str | None) -> CodegenSessionPaths:
    normalized_id = _normalize_session_id(session_id)
    session_dir = get_codegen_sessions_root() / normalized_id
    return CodegenSessionPaths(
        session_id=normalized_id,
        session_dir=session_dir,
        context_path=session_dir / "context.json",
        shutdown_request_path=session_dir / "shutdown_request.json",
        action_requests_dir=session_dir / "action_requests",
        conversations_dir=session_dir / "conversations",
    )


def ensure_codegen_session(session_id: str | None = None) -> CodegenSessionPaths:
    session = build_codegen_session_paths(session_id)
    session.session_dir.mkdir(parents=True, exist_ok=True)
    return session


def get_codegen_session_from_env() -> CodegenSessionPaths | None:
    raw_session_id = str(os.environ.get(CODEGEN_SESSION_ID_ENV_NAME, "") or "").strip()
    raw_context_path = str(os.environ.get(CODEGEN_CONTEXT_PATH_ENV_NAME, "") or "").strip()
    raw_shutdown_path = str(
        os.environ.get(CODEGEN_SHUTDOWN_REQUEST_PATH_ENV_NAME, "") or ""
    ).strip()

    if not raw_session_id and not raw_context_path and not raw_shutdown_path:
        return None

    session = build_codegen_session_paths(raw_session_id or None)
    context_path = Path(raw_context_path) if raw_context_path else session.context_path
    shutdown_request_path = (
        Path(raw_shutdown_path)
        if raw_shutdown_path
        else session.shutdown_request_path
    )
    session_dir = context_path.parent if raw_context_path else session.session_dir
    return CodegenSessionPaths(
        session_id=session.session_id,
        session_dir=session_dir,
        context_path=context_path,
        shutdown_request_path=shutdown_request_path,
        action_requests_dir=session_dir / "action_requests",
        conversations_dir=session_dir / "conversations",
    )


def ensure_current_process_codegen_session() -> CodegenSessionPaths:
    session = get_codegen_session_from_env()
    if session is None:
        session = ensure_codegen_session()
        os.environ[CODEGEN_SESSION_ID_ENV_NAME] = session.session_id
        os.environ[CODEGEN_CONTEXT_PATH_ENV_NAME] = str(session.context_path)
        os.environ[CODEGEN_SHUTDOWN_REQUEST_PATH_ENV_NAME] = str(
            session.shutdown_request_path
        )
    else:
        session.session_dir.mkdir(parents=True, exist_ok=True)
    session.action_requests_dir.mkdir(parents=True, exist_ok=True)
    session.conversations_dir.mkdir(parents=True, exist_ok=True)
    return session


def conversation_id_for_session(session_id: str, *, backend: str = "openhands", profile_id: str = "", workspace_root: Path | None = None) -> str:
    """Bind conversation history to this IDE session, engine and connection."""

    normalized = _normalize_session_id(session_id)
    if backend not in {"codex", "openhands", "unavailable"}:
        raise ValueError("Unknown Screph Code backend")
    workspace = os.path.normcase(str(Path(workspace_root).resolve())) if workspace_root is not None else ""
    return str(uuid.uuid5(uuid.NAMESPACE_URL,
        f"screph-codegen:{normalized}:{backend}:{profile_id}:{workspace}"))


def build_codegen_session_env(
    session: CodegenSessionPaths,
    *,
    base_env: dict[str, str] | None = None,
    trusted_workspace: Path | None = None,
) -> dict[str, str]:
    env = dict(base_env or os.environ)
    env[CODEGEN_SESSION_ID_ENV_NAME] = session.session_id
    env[CODEGEN_CONTEXT_PATH_ENV_NAME] = str(session.context_path)
    env[CODEGEN_SHUTDOWN_REQUEST_PATH_ENV_NAME] = str(session.shutdown_request_path)
    if trusted_workspace is not None:
        env[CODEGEN_TRUSTED_WORKSPACE_ENV_NAME] = str(
            Path(trusted_workspace).resolve()
        )
    else:
        # This authority is launch-specific and must never leak from a parent
        # process into an unrelated Screph Code session.
        env.pop(CODEGEN_TRUSTED_WORKSPACE_ENV_NAME, None)
    return env


def resolve_codegen_context_path() -> Path:
    session = get_codegen_session_from_env()
    if session is not None:
        return session.context_path
    return get_runtime_file("settings_modules", "codegen_context.json")
