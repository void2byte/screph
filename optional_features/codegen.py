"""Optional Screph Code / codegen capability helpers."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from optional_features.pro_agent import (
    ProAgentCodegenBackend,
    clear_pro_agent_cache,
    get_pro_agent_status,
    list_pro_agent_codegen_instances,
    request_pro_agent_codegen_shutdown,
    terminate_pro_agent_codegen_instances,
)

logger = logging.getLogger(__name__)

CODEGEN_ENV_NAMES = ("SCREPH_CODEGEN_ENABLED",)
CODEGEN_MODE = "codegen"
CODEGEN_FALLBACK_MODE = "pearai"


@dataclass(frozen=True)
class OptionalCapabilityStatus:
    available: bool
    reason: str = ""


@dataclass(frozen=True)
class DisabledCodegenShutdownRequest:
    request_id: str = ""
    reason: str = ""
    created_at: str = ""


def _feature_enabled(*env_names: str, default: bool = True) -> bool:
    for env_name in env_names:
        raw_value = str(os.environ.get(env_name, "") or "").strip().lower()
        if not raw_value:
            continue
        return raw_value not in {"0", "false", "off", "no"}
    return default


def _disabled_reason(*env_names: str) -> str:
    return f"Disabled by environment flag(s): {', '.join(env_names)}"


def _log_unsupported_backend_override_once() -> None:
    raw_value = str(os.environ.get("SCREPH_CODEGEN_BACKEND_MODE", "") or "").strip().lower()
    if not raw_value or raw_value in {"agent", "auto"}:
        return
    logger.warning(
        "Unsupported Screph Code backend override '%s' ignored; only Screph Pro Agent is supported now.",
        raw_value,
    )


@lru_cache(maxsize=1)
def get_codegen_mode_status() -> OptionalCapabilityStatus:
    _log_unsupported_backend_override_once()
    if not _feature_enabled(*CODEGEN_ENV_NAMES):
        return OptionalCapabilityStatus(
            available=False,
            reason=_disabled_reason(*CODEGEN_ENV_NAMES),
        )

    pro_agent_status = get_pro_agent_status()
    if pro_agent_status.available and pro_agent_status.codegen_enabled:
        return OptionalCapabilityStatus(available=True)
    return OptionalCapabilityStatus(
        available=False,
        reason=pro_agent_status.reason or "Screph Pro Agent codegen capability is unavailable",
    )


@lru_cache(maxsize=1)
def get_codegen_runtime_status() -> OptionalCapabilityStatus:
    _log_unsupported_backend_override_once()
    if not _feature_enabled(*CODEGEN_ENV_NAMES):
        return OptionalCapabilityStatus(
            available=False,
            reason=_disabled_reason(*CODEGEN_ENV_NAMES),
        )

    pro_agent_status = get_pro_agent_status()
    if pro_agent_status.available and pro_agent_status.codegen_enabled:
        return OptionalCapabilityStatus(available=True)
    return OptionalCapabilityStatus(
        available=False,
        reason=pro_agent_status.reason or "Screph Pro Agent runtime capability is unavailable",
    )


def is_codegen_mode_available() -> bool:
    return get_codegen_mode_status().available


def is_codegen_runtime_available() -> bool:
    return get_codegen_runtime_status().available


def normalize_code_mode(mode: str | None, *, fallback: str = CODEGEN_FALLBACK_MODE) -> str:
    normalized = str(mode or "").strip().lower()
    if normalized == CODEGEN_MODE and not is_codegen_mode_available():
        return str(fallback or CODEGEN_FALLBACK_MODE).strip().lower() or CODEGEN_FALLBACK_MODE
    return normalized or str(fallback or CODEGEN_FALLBACK_MODE).strip().lower() or CODEGEN_FALLBACK_MODE


def create_codegen_backend(settings_manager: Any = None) -> Any:
    status = get_codegen_mode_status()
    if not status.available:
        logger.info("Screph Code backend unavailable: %s", status.reason)
        return None

    return ProAgentCodegenBackend(settings_manager=settings_manager)


def list_codegen_instances(*, clean_stale: bool = True) -> list[Any]:
    status = get_codegen_runtime_status()
    if not status.available:
        return []

    try:
        return list(list_pro_agent_codegen_instances(clean_stale=clean_stale))
    except Exception as exc:
        logger.warning("Failed to list Screph Code instances through Screph Pro Agent: %s", exc)
        return []


def request_codegen_shutdown(*, reason: str = "") -> Any:
    status = get_codegen_runtime_status()
    if not status.available:
        return DisabledCodegenShutdownRequest(reason=str(reason or "").strip())

    try:
        return request_pro_agent_codegen_shutdown(reason=reason)
    except Exception as exc:
        logger.warning("Failed to request Screph Code shutdown through Screph Pro Agent: %s", exc)
        return DisabledCodegenShutdownRequest(reason=str(reason or "").strip())


def terminate_codegen_instances(pids: list[int]) -> list[int]:
    status = get_codegen_runtime_status()
    if not status.available:
        return []

    try:
        return list(terminate_pro_agent_codegen_instances(pids))
    except Exception as exc:
        logger.warning("Failed to terminate Screph Code instances through Screph Pro Agent: %s", exc)
        return []


def clear_codegen_optional_feature_cache() -> None:
    get_codegen_mode_status.cache_clear()
    get_codegen_runtime_status.cache_clear()
    clear_pro_agent_cache()
