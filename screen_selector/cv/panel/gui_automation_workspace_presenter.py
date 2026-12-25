from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _to_mapping(value: object) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        payload = to_dict()
        if isinstance(payload, Mapping):
            return dict(payload)
    return {}


def _markup_text(snapshot: Mapping[str, Any]) -> str:
    markup = _mapping(snapshot.get("markup"))
    if not markup.get("available"):
        return QCoreApplication.translate(
            "GuiAutomationCvWorkspace",
            "No GUI automation markup refs",
        )
    return QCoreApplication.translate(
        "GuiAutomationCvWorkspace",
        "source={source_id}; candidates={candidates}; catalog={catalog}",
    ).format(
        source_id=markup.get("source_id") or "unknown",
        candidates=int(markup.get("candidate_count") or 0),
        catalog=markup.get("type_catalog_id") or "none",
    )


def _review_text(snapshot: Mapping[str, Any]) -> str:
    review = _mapping(snapshot.get("review"))
    if not review.get("available"):
        return QCoreApplication.translate(
            "GuiAutomationCvWorkspace",
            "No review draft",
        )
    target = review.get("markup_candidate_id") or "unknown"
    return QCoreApplication.translate(
        "GuiAutomationCvWorkspace",
        "id={decision_id}; decision={decision}; target={target}",
    ).format(
        decision_id=review.get("decision_id") or "unknown",
        decision=review.get("decision") or "unknown",
        target=target,
    )


def _promotion_text(snapshot: Mapping[str, Any]) -> str:
    promotion = _mapping(snapshot.get("promotion_patch"))
    if not promotion.get("available"):
        return QCoreApplication.translate(
            "GuiAutomationCvWorkspace",
            "No promotion patch",
        )
    return QCoreApplication.translate(
        "GuiAutomationCvWorkspace",
        "state={state}; target={target_kind}:{target_ref}; candidate={candidate_id}",
    ).format(
        state=promotion.get("state") or "draft",
        target_kind=promotion.get("target_kind") or "unknown",
        target_ref=promotion.get("target_ref") or "unknown",
        candidate_id=promotion.get("markup_candidate_id") or "unknown",
    )
