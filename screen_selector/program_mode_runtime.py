from __future__ import annotations

import logging
from collections.abc import MutableSequence
from typing import Any, Mapping

from screen_selector.cv.mode_runtime import (
    build_mode_runtime_snapshot,
    mode_runtime_blocking_reasons,
    mode_runtime_ready,
)
from screen_selector.program_mode import program_mode_profile

logger = logging.getLogger(__name__)

PROGRAM_MODE_RUNTIME_SCHEMA = "program-mode-runtime.v1"


def program_mode_projection_error(owner: object | None) -> str:
    """Read the existing desktop coordinator; detached subjects have no UI gate."""
    queue, seen = [owner], set()
    while queue:
        candidate = queue.pop(0)
        if candidate is None or id(candidate) in seen:
            continue
        seen.add(id(candidate))
        coordinator = getattr(candidate, "program_mode_transition_service", None)
        error = str(getattr(coordinator, "projection_error", "") or "")
        if error:
            return error
        for name in ("mw", "main_window", "main_window_logic", "_main_window", "_panel", "panel"):
            nested = getattr(candidate, name, None)
            if nested is not None:
                queue.append(nested)
    return ""


def program_mode_runtime_ready(program_runtime: Mapping[str, object]) -> bool:
    if not program_runtime:
        return False
    return bool(program_runtime.get("ready"))


def program_mode_runtime_blocking_reasons(
    program_runtime: Mapping[str, object],
) -> list[Mapping[str, object]]:
    raw = program_runtime.get("blocking_reasons")
    if not isinstance(raw, (list, tuple)):
        return []
    return [item for item in raw if isinstance(item, Mapping)]


def program_mode_runtime_primary_blocking_code(
    program_runtime: Mapping[str, object],
) -> str:
    reasons = program_mode_runtime_blocking_reasons(program_runtime)
    if not reasons:
        return ""
    return str(reasons[0].get("code") or "").strip()


def build_program_mode_runtime_snapshot(
    owner: object | None = None,
    *,
    mode_runtime: Mapping[str, object] | None = None,
    warnings: MutableSequence[str] | None = None,
    context: str = "ProgramModeRuntime",
) -> dict[str, Any]:
    warning_sink = warnings if warnings is not None else []
    cv_runtime = (
        dict(mode_runtime)
        if mode_runtime is not None
        else build_mode_runtime_snapshot(
            owner,
            warnings=warning_sink,
            context=context,
        )
    )
    cv_mode = str(cv_runtime.get("cv_mode") or "").strip()
    selector_mode = str(cv_runtime.get("selector_mode") or "").strip()
    profile_payload: dict[str, object] = {}
    profile_error = ""
    program_mode = ""

    if cv_mode and selector_mode and cv_mode == selector_mode:
        try:
            profile_payload = program_mode_profile(cv_mode).to_dict()
            program_mode = str(profile_payload.get("mode") or "")
        except Exception as exc:
            logger.exception(
                "program_mode_runtime.profile_resolution_failed context=%s "
                "mode=%r",
                context,
                cv_mode,
            )
            profile_error = f"program_mode_profile_failed:{exc}"
            warning_sink.append("program_mode.profile_failed")

    readiness = _program_readiness(
        cv_mode=cv_mode,
        selector_mode=selector_mode,
        mode_runtime=cv_runtime,
        program_mode=program_mode,
        program_profile=profile_payload,
        profile_error=profile_error,
    )
    errors = list(_runtime_errors(cv_runtime))
    if profile_error:
        errors.append(profile_error)
    coordinator = next((getattr(candidate, "program_mode_transition_service", None)
                        for candidate in (owner, getattr(owner, "mw", None), getattr(owner, "main_window", None))
                        if getattr(candidate, "program_mode_transition_service", None) is not None), None)
    projection_error = program_mode_projection_error(owner)
    if projection_error:
        errors.append(projection_error)
        readiness["ready"] = False
        readiness["blocking_reasons"].append({
            "source": "program_projection", "code": projection_error, "severity": "error",
        })
    return {
        "schema_version": PROGRAM_MODE_RUNTIME_SCHEMA,
        "program_mode": program_mode,
        "program_mode_profile": profile_payload,
        "cv_mode": cv_mode,
        "selector_mode": selector_mode,
        "aligned": bool(cv_runtime.get("aligned")) and bool(program_mode),
        "mode_runtime_ready": mode_runtime_ready(cv_runtime),
        "ready": bool(readiness.get("ready")),
        "blocking_reasons": list(readiness.get("blocking_reasons") or []),
        "mode_runtime": cv_runtime,
        "errors": errors,
        "projection_revision": int(getattr(coordinator, "projection_revision", 0)),
        "projection_ready": not bool(projection_error),
    }


def _program_readiness(
    *,
    cv_mode: str,
    selector_mode: str,
    mode_runtime: Mapping[str, object],
    program_mode: str,
    program_profile: Mapping[str, object],
    profile_error: str,
) -> dict[str, object]:
    reasons = [dict(item) for item in mode_runtime_blocking_reasons(mode_runtime)]
    if profile_error:
        _append_unique_reason(
            reasons,
            {
                "source": "program_mode",
                "code": profile_error,
                "severity": "error",
            },
        )
    if not program_mode:
        _append_unique_reason(
            reasons,
            {
                "source": "program_mode",
                "code": "program_mode_unresolved",
                "cv_mode": cv_mode,
                "selector_mode": selector_mode,
                "severity": "error",
            },
        )
    if program_profile:
        if not bool(program_profile.get("selectable", True)):
            _append_unique_reason(
                reasons,
                {
                    "source": "program_mode",
                    "code": "program_mode_not_selectable",
                    "mode": str(program_profile.get("mode") or program_mode),
                    "maturity": str(program_profile.get("maturity") or ""),
                    "severity": "error",
                },
            )
        if not bool(program_profile.get("workflow_ready", True)):
            for reason in _profile_blocking_reasons(program_profile):
                _append_unique_reason(reasons, reason)
    return {"ready": not reasons, "blocking_reasons": reasons}


def _profile_blocking_reasons(
    program_profile: Mapping[str, object],
) -> tuple[dict[str, object], ...]:
    raw = program_profile.get("blocking_reasons")
    if not isinstance(raw, (list, tuple)):
        return ()
    reasons: list[dict[str, object]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        reason = dict(item)
        reason.setdefault("source", "program_mode")
        reason.setdefault("severity", "error")
        reasons.append(reason)
    return tuple(reasons)


def _append_unique_reason(
    reasons: list[dict[str, object]],
    reason: Mapping[str, object],
) -> None:
    candidate = dict(reason)
    candidate_key = _reason_key(candidate)
    if any(_reason_key(existing) == candidate_key for existing in reasons):
        return
    reasons.append(candidate)


def _reason_key(reason: Mapping[str, object]) -> tuple[str, str, str, str]:
    return (
        str(reason.get("source") or ""),
        str(reason.get("code") or ""),
        str(reason.get("mode") or ""),
        str(reason.get("severity") or ""),
    )


def _runtime_errors(mode_runtime: Mapping[str, object]) -> tuple[str, ...]:
    raw = mode_runtime.get("errors")
    if not isinstance(raw, (list, tuple)):
        return ()
    return tuple(str(item) for item in raw if str(item or "").strip())
