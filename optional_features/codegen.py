"""Optional Screph Code / codegen capability helpers."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

from optional_features.pro_agent import (
    ProAgentCodegenBackend,
    ProAgentCodegenInstance,
    ProAgentError,
    clear_pro_agent_cache,
    get_pro_agent_status,
    list_pro_agent_codegen_instances,
    list_pro_agent_codegen_action_requests,
    request_pro_agent_codegen_shutdown,
    request_pro_agent_codegen_instances_shutdown,
    resolve_pro_agent_codegen_action_request,
    terminate_pro_agent_codegen_instances,
)

logger = logging.getLogger(__name__)

CODEGEN_ENV_NAMES = ("SCREPH_CODEGEN_ENABLED",)
CODEGEN_MODE = "codegen"
_CACHED_CODEGEN_MODE_STATUS: "OptionalCapabilityStatus | None" = None
_CACHED_CODEGEN_RUNTIME_STATUS: "OptionalCapabilityStatus | None" = None


@dataclass(frozen=True)
class OptionalCapabilityStatus:
    available: bool
    reason: str = ""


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


def get_codegen_mode_status() -> OptionalCapabilityStatus:
    global _CACHED_CODEGEN_MODE_STATUS
    if _CACHED_CODEGEN_MODE_STATUS is not None:
        return _CACHED_CODEGEN_MODE_STATUS

    _log_unsupported_backend_override_once()
    if not _feature_enabled(*CODEGEN_ENV_NAMES):
        return OptionalCapabilityStatus(
            available=False,
            reason=_disabled_reason(*CODEGEN_ENV_NAMES),
        )

    pro_agent_status = get_pro_agent_status()
    if pro_agent_status.available and pro_agent_status.codegen_enabled:
        status = OptionalCapabilityStatus(available=True)
        _CACHED_CODEGEN_MODE_STATUS = status
        return status
    return OptionalCapabilityStatus(
        available=False,
        reason=pro_agent_status.reason or "Screph Pro Agent codegen capability is unavailable",
    )


def get_codegen_runtime_status() -> OptionalCapabilityStatus:
    global _CACHED_CODEGEN_RUNTIME_STATUS
    if _CACHED_CODEGEN_RUNTIME_STATUS is not None:
        return _CACHED_CODEGEN_RUNTIME_STATUS

    _log_unsupported_backend_override_once()
    if not _feature_enabled(*CODEGEN_ENV_NAMES):
        return OptionalCapabilityStatus(
            available=False,
            reason=_disabled_reason(*CODEGEN_ENV_NAMES),
        )

    pro_agent_status = get_pro_agent_status()
    if pro_agent_status.available and pro_agent_status.codegen_enabled:
        status = OptionalCapabilityStatus(available=True)
        _CACHED_CODEGEN_RUNTIME_STATUS = status
        return status
    return OptionalCapabilityStatus(
        available=False,
        reason=pro_agent_status.reason or "Screph Pro Agent runtime capability is unavailable",
    )


def is_codegen_mode_available() -> bool:
    return get_codegen_mode_status().available


def is_codegen_runtime_available() -> bool:
    return get_codegen_runtime_status().available


def create_codegen_backend(settings_manager: Any = None) -> Any:
    status = get_codegen_mode_status()
    if not status.available:
        logger.info("Screph Code backend unavailable: %s", status.reason)
        return None

    return ProAgentCodegenBackend(settings_manager=settings_manager)


def list_codegen_instances(*, clean_stale: bool = True) -> list[ProAgentCodegenInstance]:
    status = get_codegen_runtime_status()
    if not status.available:
        if _feature_enabled(*CODEGEN_ENV_NAMES):
            pro_agent_status = get_pro_agent_status()
            if pro_agent_status.command and pro_agent_status.reason:
                raise ProAgentError(pro_agent_status.reason)
        return []
    # Discovery failures must reach callers such as the update coordinator.
    return list_pro_agent_codegen_instances(clean_stale=clean_stale)


def request_codegen_shutdown(*, reason: str = "") -> Any:
    status = get_codegen_runtime_status()
    if not status.available:
        raise ProAgentError(status.reason or "Codegen shutdown is unavailable")
    return request_pro_agent_codegen_shutdown(reason=reason)


def request_codegen_instances_shutdown(
    instances: list[ProAgentCodegenInstance], *, reason: str = "",
) -> dict[str, Any]:
    status = get_codegen_runtime_status()
    if not status.available:
        raise ProAgentError(status.reason or "Codegen shutdown is unavailable")
    return request_pro_agent_codegen_instances_shutdown(instances, reason=reason)


def terminate_codegen_instances(instances: list[ProAgentCodegenInstance]) -> list[int]:
    status = get_codegen_runtime_status()
    if not status.available:
        if not instances:
            return []
        raise ProAgentError(status.reason or "Codegen termination is unavailable")
    return terminate_pro_agent_codegen_instances(instances)


def list_codegen_action_requests(
    *,
    session_id: str = "",
    targets: tuple[str, ...] = ("ai_agent", "screph"),
    limit: int = 100,
) -> list[Any]:
    status = get_codegen_runtime_status()
    if not status.available:
        return []
    return list_pro_agent_codegen_action_requests(
        session_id=session_id,
        targets=targets,
        limit=limit,
    )


def resolve_codegen_action_request(
    *,
    session_id: str,
    request_id: str,
    status: str,
    responder: str,
    action_kind: str = "",
    message: str = "",
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    capability = get_codegen_runtime_status()
    if not capability.available:
        raise RuntimeError(
            capability.reason or "Screph Code runtime capability is unavailable"
        )
    return resolve_pro_agent_codegen_action_request(
        session_id=session_id,
        request_id=request_id,
        status=status,
        responder=responder,
        action_kind=action_kind,
        message=message,
        payload=payload,
    )

def clear_codegen_optional_feature_cache() -> None:
    global _CACHED_CODEGEN_MODE_STATUS
    global _CACHED_CODEGEN_RUNTIME_STATUS
    _CACHED_CODEGEN_MODE_STATUS = None
    _CACHED_CODEGEN_RUNTIME_STATUS = None
    clear_pro_agent_cache()
