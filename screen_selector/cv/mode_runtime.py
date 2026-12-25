from __future__ import annotations

import logging
from collections.abc import MutableSequence
from typing import Any, Mapping

from screen_selector.selector.application.selector_mode import (
    DEFERRED_SELECTOR_MODES,
    selector_mode_profile,
)
from screen_selector.selector.application.selector_mode_settings import (
    SELECTOR_APP_MODE_KEY,
)

from .app_mode import (
    AppMode,
    app_mode_unavailable_reason,
    is_selectable_app_mode,
    parse_app_mode,
)
from .app_mode_profile import cv_app_mode_profile
from .settings_access import CV_APP_MODE_KEY

logger = logging.getLogger(__name__)

CV_MODE_RUNTIME_SCHEMA = "cv-mode-runtime.v1"


def mode_runtime_ready(mode_runtime: Mapping[str, object]) -> bool:
    if not mode_runtime:
        return False
    return bool(mode_runtime.get("ready"))


def mode_runtime_blocking_reasons(
    mode_runtime: Mapping[str, object],
) -> list[Mapping[str, object]]:
    raw = mode_runtime.get("blocking_reasons")
    if not isinstance(raw, (list, tuple)):
        return []
    return [item for item in raw if isinstance(item, Mapping)]


def mode_runtime_primary_blocking_code(
    mode_runtime: Mapping[str, object],
) -> str:
    reasons = mode_runtime_blocking_reasons(mode_runtime)
    if not reasons:
        return ""
    return str(reasons[0].get("code") or "").strip()


def build_mode_runtime_snapshot(
    owner: object | None,
    *,
    warnings: MutableSequence[str] | None = None,
    context: str = "CVModeRuntime",
) -> dict[str, Any]:
    warning_sink = warnings if warnings is not None else []
    cv_mode, requested_cv_mode, cv_profile, cv_error = _cv_app_mode_snapshot(
        owner,
        warning_sink,
        context=context,
    )
    selector_mode, selector_profile, selector_error = _selector_mode_snapshot(
        owner,
        warning_sink,
        context=context,
    )
    alignment = _mode_alignment(
        cv_mode=cv_mode,
        selector_mode=selector_mode,
        cv_profile=cv_profile,
        selector_profile=selector_profile,
        warnings=warning_sink,
        context=context,
    )
    errors = [
        error
        for error in (cv_error, selector_error)
        if error
    ]
    readiness = _mode_readiness(
        cv_mode=cv_mode,
        selector_mode=selector_mode,
        cv_profile=cv_profile,
        selector_profile=selector_profile,
        alignment=alignment,
        errors=errors,
    )
    return {
        "schema_version": CV_MODE_RUNTIME_SCHEMA,
        "cv_mode": cv_mode,
        "requested_cv_mode": requested_cv_mode,
        "cv_mode_profile": cv_profile,
        "selector_mode": selector_mode,
        "selector_profile": selector_profile,
        "aligned": bool(alignment.get("aligned")),
        "alignment": alignment,
        "ready": bool(readiness.get("ready")),
        "blocking_reasons": list(readiness.get("blocking_reasons") or []),
        "errors": errors,
    }


def _cv_app_mode_snapshot(
    owner: object | None,
    warnings: MutableSequence[str],
    *,
    context: str,
) -> tuple[str, str, dict[str, object], str]:
    settings_manager = _settings_manager_for_owner(owner)
    if settings_manager is None:
        logger.error(
            "cv.mode_runtime.app_mode_settings_backend_missing context=%s",
            context,
        )
        warnings.append("cv.app_mode.settings_backend_missing")
        return "", "", {}, "cv_app_mode_settings_backend_missing"
    try:
        raw_value = settings_manager.get_setting(
            CV_APP_MODE_KEY,
            AppMode.GENERAL.value,
            expected_type=str,
        )
        requested = parse_app_mode(raw_value)
        if not is_selectable_app_mode(requested):
            reason = app_mode_unavailable_reason(requested) or "mode_not_selectable"
            logger.error(
                "cv.mode_runtime.app_mode_not_selectable context=%s "
                "requested=%s reason=%s",
                context,
                requested.value,
                reason,
            )
            warnings.append("cv.app_mode.not_selectable")
            return (
                "",
                requested.value,
                cv_app_mode_profile(requested).to_dict(),
                "cv_app_mode_not_selectable",
            )
        return (
            requested.value,
            requested.value,
            cv_app_mode_profile(requested).to_dict(),
            "",
        )
    except Exception as exc:
        logger.exception(
            "cv.mode_runtime.app_mode_snapshot_failed context=%s",
            context,
        )
        warnings.append("cv.app_mode.snapshot_failed")
        return "", "", {}, f"cv_app_mode_snapshot_failed:{exc}"


def _selector_mode_snapshot(
    owner: object | None,
    warnings: MutableSequence[str],
    *,
    context: str,
) -> tuple[str, dict[str, object], str]:
    service = _mode_transition_service_for_owner(owner)
    if service is not None:
        try:
            mode = getattr(service, "current_mode", None)
            if mode is not None:
                resolved = selector_mode_profile(mode)
                deferred_error = _selector_deferred_error(
                    resolved.mode,
                    warnings,
                    context=context,
                )
                if deferred_error:
                    return "", resolved.to_dict(), deferred_error
                return resolved.mode.value, resolved.to_dict(), ""
            profile = getattr(service, "last_result", None)
            profile_payload = getattr(profile, "profile", None)
            if isinstance(profile_payload, Mapping):
                mode = str(
                    profile_payload.get("mode")
                    or getattr(getattr(service, "current_mode", ""), "value", "")
                    or ""
                ).strip()
                deferred_error = _selector_deferred_error(
                    mode,
                    warnings,
                    context=context,
                )
                return mode, dict(profile_payload), deferred_error
            mode = getattr(service, "current_mode", "")
            resolved = selector_mode_profile(mode)
            deferred_error = _selector_deferred_error(
                resolved.mode,
                warnings,
                context=context,
            )
            if deferred_error:
                return "", resolved.to_dict(), deferred_error
            return resolved.mode.value, resolved.to_dict(), ""
        except Exception as exc:
            logger.exception(
                "cv.mode_runtime.selector_mode_service_snapshot_failed "
                "context=%s",
                context,
            )
            warnings.append("selector.app_mode.service_snapshot_failed")
            return "", {}, f"selector_mode_service_snapshot_failed:{exc}"

    settings_manager = _settings_manager_for_owner(owner)
    if settings_manager is None:
        logger.error(
            "cv.mode_runtime.selector_mode_settings_backend_missing context=%s",
            context,
        )
        warnings.append("selector.app_mode.settings_backend_missing")
        return "", {}, "selector_mode_settings_backend_missing"
    try:
        raw_value = settings_manager.get_setting(
            SELECTOR_APP_MODE_KEY,
            "general",
            expected_type=str,
        )
        profile = selector_mode_profile(raw_value)
        if profile.mode in DEFERRED_SELECTOR_MODES:
            logger.error(
                "cv.mode_runtime.selector_mode_deferred context=%s requested=%s",
                context,
                profile.mode.value,
            )
            warnings.append("selector.app_mode.deferred")
            return "", profile.to_dict(), "selector_mode_deferred"
        return profile.mode.value, profile.to_dict(), ""
    except Exception as exc:
        logger.exception(
            "cv.mode_runtime.selector_mode_snapshot_failed context=%s",
            context,
        )
        warnings.append("selector.app_mode.snapshot_failed")
        return "", {}, f"selector_mode_snapshot_failed:{exc}"


def _selector_deferred_error(
    mode: object,
    warnings: MutableSequence[str],
    *,
    context: str,
) -> str:
    try:
        profile = selector_mode_profile(mode)
    except Exception:
        return ""
    if profile.mode not in DEFERRED_SELECTOR_MODES:
        return ""
    logger.error(
        "cv.mode_runtime.selector_mode_deferred context=%s requested=%s",
        context,
        profile.mode.value,
    )
    warnings.append("selector.app_mode.deferred")
    return "selector_mode_deferred"


def _mode_alignment(
    *,
    cv_mode: str,
    selector_mode: str,
    cv_profile: Mapping[str, object],
    selector_profile: Mapping[str, object],
    warnings: MutableSequence[str],
    context: str,
) -> dict[str, object]:
    if not cv_mode or not selector_mode:
        return {
            "aligned": False,
            "status": "incomplete",
            "reason": "mode_snapshot_incomplete",
            "cv_mode": cv_mode,
            "selector_mode": selector_mode,
        }
    cv_surface = str(cv_profile.get("surface") or "")
    selector_surface = str(selector_profile.get("surface") or "")
    if cv_mode == selector_mode:
        return {
            "aligned": True,
            "status": "aligned",
            "reason": "",
            "cv_mode": cv_mode,
            "selector_mode": selector_mode,
            "cv_surface": cv_surface,
            "selector_surface": selector_surface,
        }
    logger.error(
        "cv.mode_runtime.mode_mismatch context=%s cv_mode=%s selector_mode=%s",
        context,
        cv_mode,
        selector_mode,
    )
    warnings.append("cv.selector_mode.mismatch")
    return {
        "aligned": False,
        "status": "mismatch",
        "reason": "cv_selector_mode_mismatch",
        "cv_mode": cv_mode,
        "selector_mode": selector_mode,
        "cv_surface": cv_surface,
        "selector_surface": selector_surface,
    }


def _mode_readiness(
    *,
    cv_mode: str,
    selector_mode: str,
    cv_profile: Mapping[str, object],
    selector_profile: Mapping[str, object],
    alignment: Mapping[str, object],
    errors: list[str],
) -> dict[str, object]:
    reasons: list[dict[str, object]] = []
    for error in errors:
        reasons.append(
            {
                "source": "mode_runtime",
                "code": error,
                "severity": "error",
            }
        )
    if not bool(alignment.get("aligned")):
        reasons.append(
            {
                "source": "alignment",
                "code": str(alignment.get("reason") or "mode_alignment_not_ready"),
                "cv_mode": cv_mode,
                "selector_mode": selector_mode,
                "severity": "error",
            }
        )
    _append_profile_readiness_reason(
        reasons,
        source="cv_mode",
        mode=cv_mode,
        profile=cv_profile,
    )
    _append_profile_readiness_reason(
        reasons,
        source="selector_mode",
        mode=selector_mode,
        profile=selector_profile,
    )
    return {
        "ready": not reasons,
        "blocking_reasons": reasons,
    }


def _append_profile_readiness_reason(
    reasons: list[dict[str, object]],
    *,
    source: str,
    mode: str,
    profile: Mapping[str, object],
) -> None:
    if not profile or bool(profile.get("workflow_ready", True)):
        return
    reasons.append(
        {
            "source": source,
            "code": str(profile.get("blocked_reason") or f"{source}_workflow_not_ready"),
            "mode": mode,
            "surface": str(profile.get("surface") or ""),
            "maturity": str(profile.get("maturity") or ""),
            "severity": "error",
        }
    )


def _settings_manager_for_owner(owner: object | None) -> object | None:
    for candidate in _owner_graph(owner):
        settings_manager = getattr(candidate, "settings_manager", None)
        if settings_manager is not None:
            return settings_manager
    return None


def _mode_transition_service_for_owner(owner: object | None) -> object | None:
    for candidate in _owner_graph(owner):
        service = getattr(candidate, "mode_transition_service", None)
        if service is not None:
            return service
    return None


def _owner_graph(owner: object | None):
    seen: set[int] = set()
    queue = [owner]
    while queue:
        candidate = queue.pop(0)
        if candidate is None or id(candidate) in seen:
            continue
        seen.add(id(candidate))
        yield candidate
        for attr_name in ("mw", "main_window", "main_window_logic"):
            nested = getattr(candidate, attr_name, None)
            if nested is not None:
                queue.append(nested)
