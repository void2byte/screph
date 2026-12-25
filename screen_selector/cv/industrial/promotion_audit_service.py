from __future__ import annotations

import logging
from typing import Any, Mapping

from screen_selector.cv.industrial.domain.promotion_audit import (
    IndustrialPromotionApplyAudit,
)
from screen_selector.cv.industrial.store import IndustrialCvRunStore

logger = logging.getLogger(__name__)

IndustrialStoreConfig = tuple[object, str] | None


def preflight_promotion_apply_audit_persistence(
    store_config: IndustrialStoreConfig,
    audit_result: Mapping[str, Any],
) -> None:
    """Validate audit authority before any canonical canvas mutation."""
    if store_config is None:
        raise ValueError(
            "Industrial canonical markup apply requires configured store_root and "
            "session_id before canvas mutation."
        )
    root, session_id = store_config
    store = IndustrialCvRunStore.at(root, session_id=session_id)
    store.validate_promotion_apply_audit_authority(
        IndustrialPromotionApplyAudit.from_dict(dict(audit_result))
    )


def persist_promotion_apply_audit(
    store_config: IndustrialStoreConfig,
    audit_result: Mapping[str, Any],
    *,
    required_after_mutation: bool,
) -> dict[str, Any]:
    """Persist one audit row with explicit optional/required failure semantics."""
    payload = dict(audit_result)
    if store_config is None:
        if required_after_mutation:
            raise ValueError(
                "Industrial canonical markup apply audit persistence requires "
                "configured store_root and session_id."
            )
        payload["persistence"] = {
            "status": "not_configured",
            "required_after_mutation": bool(required_after_mutation),
        }
        return payload

    root, session_id = store_config
    try:
        store = IndustrialCvRunStore.at(root, session_id=session_id)
        persisted = store.append_promotion_apply_audit(
            IndustrialPromotionApplyAudit.from_dict(payload)
        )
    except Exception as exc:
        logger.exception("industrial.promotion_apply_audit_persist_failed")
        payload["persistence"] = {
            "status": "failed",
            "required_after_mutation": bool(required_after_mutation),
            "error_type": type(exc).__name__,
            "error": str(exc),
        }
        if required_after_mutation:
            raise ValueError(
                "Industrial canonical markup apply audit persistence failed after "
                f"canvas mutation: {exc}"
            ) from exc
        return payload

    persisted_payload = persisted.to_dict()
    persisted_payload["persistence"] = {
        "status": "persisted",
        "ref": f"promotion/apply_audits.jsonl#{persisted.audit_id}",
    }
    return persisted_payload
