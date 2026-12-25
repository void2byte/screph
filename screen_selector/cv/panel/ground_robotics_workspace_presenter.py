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


def _plan_text(snapshot: Mapping[str, Any]) -> str:
    plan = _mapping(snapshot.get("plan"))
    if not plan.get("available"):
        return QCoreApplication.translate(
            "GroundRoboticsCvWorkspace",
            "No plan",
        )
    error = str(plan.get("error") or "").strip()
    if error:
        return QCoreApplication.translate(
            "GroundRoboticsCvWorkspace",
            "plan error={error}",
        ).format(error=error)
    validation = "ok" if not plan.get("validation_codes") else "blocked"
    return QCoreApplication.translate(
        "GroundRoboticsCvWorkspace",
        "plan={plan_id}; actions={actions}; steps={steps}; validation={validation}",
    ).format(
        plan_id=plan.get("plan_id") or "unknown",
        actions=int(plan.get("action_count") or 0),
        steps=int(plan.get("step_count") or 0),
        validation=validation,
    )


def _markup_text(snapshot: Mapping[str, Any]) -> str:
    markup = _mapping(snapshot.get("markup"))
    if not markup.get("available"):
        return QCoreApplication.translate(
            "GroundRoboticsCvWorkspace",
            "No ground robotics markup refs",
        )
    return QCoreApplication.translate(
        "GroundRoboticsCvWorkspace",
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
            "GroundRoboticsCvWorkspace",
            "No candidate decision",
        )
    target = review.get("markup_candidate_id") or "unknown"
    return QCoreApplication.translate(
        "GroundRoboticsCvWorkspace",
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
            "GroundRoboticsCvWorkspace",
            "No candidate-to-markup patch",
        )
    return QCoreApplication.translate(
        "GroundRoboticsCvWorkspace",
        "state={state}; element={element_id}; candidate={candidate_id}",
    ).format(
        state=promotion.get("state") or "draft",
        element_id=promotion.get("element_id") or "unknown",
        candidate_id=promotion.get("markup_candidate_id") or "unknown",
    )


def _export_text(snapshot: Mapping[str, Any]) -> str:
    export = _mapping(snapshot.get("export"))
    if not export.get("available"):
        return QCoreApplication.translate(
            "GroundRoboticsCvWorkspace",
            "No evidence manifest",
        )
    return QCoreApplication.translate(
        "GroundRoboticsCvWorkspace",
        "state={state}; run={run_id}; artifacts={artifacts}; decision_refs={review_refs}; control={control}",
    ).format(
        state=export.get("state") or "draft",
        run_id=export.get("run_id") or "unknown",
        artifacts=int(export.get("artifact_count") or 0),
        review_refs=int(export.get("review_ref_count") or 0),
        control=str(bool(export.get("publishes_control"))).lower(),
    )
