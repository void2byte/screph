from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .domain.inputs import IndustrialInputBundle
from .domain.plans import IndustrialCvPlan
from .execution.runner import (
    IndustrialCvPlanRunResult,
    IndustrialCvPlanRunner,
    IndustrialCvPlanRunnerConfig,
)
from .stored_run_loader import (
    read_industrial_collection_manifest_for_run,
    read_industrial_export_manifest_for_run,
    read_industrial_json_object,
    read_industrial_markup_refs_for_stored_run,
    read_industrial_plan_for_stored_run,
    stored_industrial_run_refs_from_payload,
    validate_industrial_run_artifact_payload,
)
from .store import IndustrialCvRunStore


@dataclass(frozen=True)
class IndustrialStoreConfig:
    root: Path
    session_id: str

    def __post_init__(self) -> None:
        root = Path(self.root)
        session_id = str(self.session_id or "").strip()
        if not session_id:
            raise ValueError("Industrial store session_id is required.")
        object.__setattr__(self, "root", root)
        object.__setattr__(self, "session_id", session_id)

    @classmethod
    def create(
        cls,
        root: str | Path,
        session_id: str,
    ) -> "IndustrialStoreConfig":
        if not str(root).strip():
            raise ValueError("Industrial store root is required.")
        return cls(root=Path(root), session_id=session_id)


@dataclass(frozen=True)
class IndustrialRunRequest:
    plan: IndustrialCvPlan | Mapping[str, Any]
    inputs: IndustrialInputBundle
    run_id: str
    allow_side_effect_steps: bool = False
    store_config: IndustrialStoreConfig | None = None

    def __post_init__(self) -> None:
        run_id = str(self.run_id or "").strip()
        if not run_id:
            raise ValueError("Industrial run_id is required.")
        if not isinstance(self.inputs, IndustrialInputBundle):
            raise TypeError("Industrial run request requires IndustrialInputBundle.")
        # The worker must receive the submitted plan, not later editor mutations.
        plan = dict(self.plan) if isinstance(self.plan, Mapping) else self.plan
        object.__setattr__(self, "plan", deepcopy(plan))
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(
            self,
            "allow_side_effect_steps",
            bool(self.allow_side_effect_steps),
        )


@dataclass(frozen=True)
class IndustrialRunExecution:
    result: IndustrialCvPlanRunResult
    run_payload: dict[str, Any]
    store_root: Path | None = None
    stored_run: dict[str, Any] | None = None


@dataclass(frozen=True)
class IndustrialLoadedRun:
    store_root: Path
    plan: dict[str, Any]
    run: dict[str, Any]
    stored_run: dict[str, Any]
    markup_refs: dict[str, Any]
    review: dict[str, Any]
    review_audit: dict[str, Any]
    promotion_audit: dict[str, Any]
    promotion_result: dict[str, Any]
    export: dict[str, Any]
    collection: dict[str, Any]


def execute_industrial_run_request(
    request: IndustrialRunRequest,
) -> IndustrialRunExecution:
    if not isinstance(request, IndustrialRunRequest):
        raise TypeError("Industrial execution requires IndustrialRunRequest.")
    return execute_industrial_plan(
        request.plan,
        request.inputs,
        run_id=request.run_id,
        allow_side_effect_steps=request.allow_side_effect_steps,
        store_config=request.store_config,
    )


def execute_industrial_plan(
    plan: IndustrialCvPlan | Mapping[str, Any],
    inputs: IndustrialInputBundle,
    *,
    run_id: str,
    allow_side_effect_steps: bool = False,
    store_config: IndustrialStoreConfig | None = None,
) -> IndustrialRunExecution:
    typed_plan = _coerce_plan(plan)
    result = IndustrialCvPlanRunner(
        IndustrialCvPlanRunnerConfig(
            allow_side_effect_steps=bool(allow_side_effect_steps)
        )
    ).run_plan(typed_plan, inputs, run_id=str(run_id or "").strip())
    run_payload = result.run.to_dict()
    if store_config is None:
        return IndustrialRunExecution(result=result, run_payload=run_payload)

    store = IndustrialCvRunStore.at(
        store_config.root,
        session_id=store_config.session_id,
    )
    stored = store.persist(result)
    run_payload = read_industrial_json_object(store.layout.root / stored.run_ref)
    stored_payload = stored.to_dict()
    stored_payload["run_id"] = str(run_payload.get("run_id") or "").strip()
    stored_payload["plan_id"] = str(run_payload.get("plan_id") or "").strip()
    return IndustrialRunExecution(
        result=result,
        run_payload=run_payload,
        store_root=store.layout.root,
        stored_run=stored_payload,
    )


def load_latest_industrial_run(
    store_config: IndustrialStoreConfig,
) -> IndustrialLoadedRun:
    store = IndustrialCvRunStore.at(
        store_config.root,
        session_id=store_config.session_id,
    )
    manifest = store.read_manifest()
    run_refs = tuple(str(item) for item in manifest.run_refs if str(item).strip())
    if not run_refs:
        raise ValueError("Industrial store has no persisted runs.")
    run_ref = run_refs[-1]
    run = read_industrial_json_object(store.layout.root / run_ref)
    validate_industrial_run_artifact_payload(run)
    run_id = str(run.get("run_id") or "").strip()
    plan_id = str(run.get("plan_id") or "").strip()
    if not run_id:
        raise ValueError("Stored Industrial run payload is missing run_id.")
    if not plan_id:
        raise ValueError("Stored Industrial run payload is missing plan_id.")
    stored_run = stored_industrial_run_refs_from_payload(run, run_ref)
    plan = read_industrial_plan_for_stored_run(
        store.layout.root, stored_run, expected_plan_id=plan_id
    )
    markup_refs = read_industrial_markup_refs_for_stored_run(
        store.layout.root,
        stored_run,
        expected_run_id=run_id,
        expected_plan_id=plan_id,
    )
    review = _latest_for_run(
        store.list_review_decisions(), run_id=run_id, run_ref=run_ref
    )
    review_payload = _to_dict(review)
    # The restored decision must not inherit another decision's confirmation.
    review_audit = _latest_for_run(
        tuple(
            audit for audit in store.list_review_decision_audits()
            if audit.decision_id == review_payload.get("decision_id")
        ),
        run_id=run_id,
        run_ref=run_ref,
    )
    promotion_audit = _latest_for_run(
        store.list_promotion_apply_audits(), run_id=run_id, run_ref=run_ref
    )
    review_audit_payload = _persisted_audit(
        review_audit, "review/audits.jsonl"
    )
    promotion_audit_payload = _persisted_audit(
        promotion_audit, "promotion/apply_audits.jsonl"
    )
    return IndustrialLoadedRun(
        store_root=store.layout.root,
        plan=plan,
        run=run,
        stored_run=stored_run,
        markup_refs=markup_refs,
        review=review_payload,
        review_audit=review_audit_payload,
        promotion_audit=promotion_audit_payload,
        promotion_result=_promotion_result(promotion_audit_payload),
        export=read_industrial_export_manifest_for_run(store, run_id),
        collection=read_industrial_collection_manifest_for_run(store, run_id),
    )


def _coerce_plan(value: IndustrialCvPlan | Mapping[str, Any]) -> IndustrialCvPlan:
    if isinstance(value, IndustrialCvPlan):
        return value
    if isinstance(value, Mapping):
        return IndustrialCvPlan.from_dict(dict(value))
    raise TypeError("Industrial plan must be an IndustrialCvPlan or mapping.")


def _latest_for_run(
    values: tuple[object, ...], *, run_id: str, run_ref: str
) -> object | None:
    for value in reversed(values):
        if str(getattr(value, "run_id", "") or "") != run_id:
            continue
        value_run_ref = str(getattr(value, "run_ref", "") or "")
        if value_run_ref and value_run_ref != run_ref:
            continue
        return value
    return None


def _to_dict(value: object | None) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if not callable(to_dict):
        raise TypeError(f"Industrial stored value is not serializable: {type(value)!r}")
    return dict(to_dict())


def _persisted_audit(value: object | None, ref: str) -> dict[str, Any]:
    payload = _to_dict(value)
    if payload:
        payload["persistence"] = {
            "status": "persisted",
            "ref": f"{ref}#{str(payload.get('audit_id') or '').strip()}",
        }
    return payload


def _promotion_result(audit: Mapping[str, Any]) -> dict[str, Any]:
    if not audit:
        return {}
    target_kind = str(audit.get("target_kind") or "")
    target_ref = str(audit.get("target_ref") or "")
    return {
        "schema_version": "industrial-markup-promotion.v2",
        "target_kind": target_kind,
        "target_ref": target_ref,
        "element_id": str(audit.get("element_id") or ""),
        "feature_id": str(audit.get("feature_id") or ""),
        "markup_candidate_id": str(
            audit.get("markup_candidate_id") or audit.get("candidate_id") or ""
        ),
        "decision_id": str(audit.get("decision_id") or ""),
        "applied": str(audit.get("status") or "") == "applied",
        "audit": dict(audit),
    }
