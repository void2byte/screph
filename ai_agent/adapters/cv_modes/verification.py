"""Check the state exposed by the CV owner after storing a mode draft."""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication

from ai_agent.contracts import ActionResult, ActionSpec


def draft_state(value: object | None) -> dict[str, Any] | None:
    if value is None:
        return None
    payload = value if isinstance(value, Mapping) else value.to_dict()
    if not isinstance(payload, Mapping):
        raise TypeError("A CV mode draft must expose a mapping payload.")
    return deepcopy(dict(payload))


def verify_draft_state(
    spec: ActionSpec,
    expected: dict[str, Any] | None,
    observed: object | None,
    *,
    error_code: str = "agent.cv.mode_draft_postcondition_failed",
) -> ActionResult | None:
    try:
        if draft_state(observed) == expected:
            return None
        reason = "owner_state_mismatch"
    except Exception:
        reason = "owner_state_unreadable"
    return ActionResult.failed(
        kind=spec.kind,
        competence=spec.competence,
        code=error_code,
        message=QCoreApplication.translate(
            "CVAgentAdapter",
            "Владелец CV не подтвердил ожидаемое состояние черновика.",
        ),
        details={
            "adapter_key": "cv",
            "verification": {
                "status": "failed",
                "source": "cv.mode_draft",
                "reason": reason,
            },
        },
    )
