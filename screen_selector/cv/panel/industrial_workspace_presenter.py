from __future__ import annotations

import json
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _yes_no(value: bool) -> str:
    return "yes" if value else "no"


def _compact_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _workflow_text(snapshot: Mapping[str, Any]) -> str:
    workflow = _mapping(snapshot.get("workflow"))
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "maturity={maturity}; full_workflow={ready}; reason={reason}",
    ).format(
        maturity=workflow.get("maturity") or "unknown",
        ready=str(bool(workflow.get("workflow_ready"))).lower(),
        reason=workflow.get("blocked_reason") or "none",
    )


def _program_runtime_text(snapshot: Mapping[str, Any]) -> str:
    runtime = _mapping(snapshot.get("program_runtime"))
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "program={program}; cv={cv}; selector={selector}; ready={ready}; "
        "reason={reason}; blockers={blockers}",
    ).format(
        program=runtime.get("program_mode") or "unresolved",
        cv=runtime.get("cv_mode") or "unknown",
        selector=runtime.get("selector_mode") or "unknown",
        ready=str(bool(runtime.get("ready"))).lower(),
        reason=runtime.get("primary_blocking_code") or "none",
        blockers=int(runtime.get("blocking_reasons") or 0),
    )


def _plan_text(snapshot: Mapping[str, Any]) -> str:
    plan = _mapping(snapshot.get("plan"))
    if not plan.get("available"):
        return QCoreApplication.translate('IndustrialCvWorkspace', "No industrial plan")
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "id={plan_id}; cv_mode={cv_mode}; actions={actions}",
    ).format(
        plan_id=plan.get("plan_id") or "unknown",
        cv_mode=plan.get("cv_mode") or "unknown",
        actions=int(plan.get("action_count") or 0),
    )


def _plan_dry_run_text(snapshot: Mapping[str, Any]) -> str:
    dry_run = _mapping(snapshot.get("plan_dry_run"))
    if not dry_run:
        return QCoreApplication.translate(
            "IndustrialCvWorkspace",
            "No preset dry-run",
        )
    effects = _mapping(dry_run.get("effects"))
    plan = _mapping(dry_run.get("plan"))
    metadata = _mapping(plan.get("metadata"))
    selection = _mapping(metadata.get("preset_selection"))
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "state={state}; task={task}; preset={preset}; run_status={run_status}; "
        "selection={selection}; confidence={confidence}; "
        "candidates={candidates}; diagnostics={diagnostics}; persisted={persisted}; "
        "plan_applied={plan_applied}; markup_mutated={markup_mutated}",
    ).format(
        state=dry_run.get("state") or "unknown",
        task=dry_run.get("task_id") or "none",
        preset=dry_run.get("preset_id") or "none",
        run_status=dry_run.get("run_status") or "unknown",
        selection=selection.get("state") or "none",
        confidence=selection.get("confidence") or "none",
        candidates=int(dry_run.get("candidate_count") or 0),
        diagnostics=int(dry_run.get("diagnostic_count") or 0),
        persisted=str(bool(effects.get("run_persisted"))).lower(),
        plan_applied=str(bool(effects.get("plan_applied"))).lower(),
        markup_mutated=str(bool(effects.get("canonical_markup_mutated"))).lower(),
    )


def _plan_dry_run_diff_text(snapshot: Mapping[str, Any]) -> str:
    diff = _mapping(snapshot.get("plan_dry_run_diff"))
    if not diff.get("available"):
        return QCoreApplication.translate(
            "IndustrialCvWorkspace",
            "No preset plan diff",
        )
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "state={state}; active={active}; proposed={proposed}; actions={before}->{after}; "
        "changed={changed}; parameter_changes={parameter_changes}; truncated={truncated}",
    ).format(
        state=diff.get("state") or "unknown",
        active=diff.get("active_plan_id") or "none",
        proposed=diff.get("proposed_plan_id") or "none",
        before=int(diff.get("active_action_count") or 0),
        after=int(diff.get("proposed_action_count") or 0),
        changed=",".join(str(item) for item in diff.get("changed_fields") or [])
        or "none",
        parameter_changes=int(diff.get("parameter_change_count") or 0),
        truncated=str(bool(diff.get("parameter_rows_truncated"))).lower(),
    )


def _run_text(snapshot: Mapping[str, Any]) -> str:
    run = _mapping(snapshot.get("run"))
    if not run.get("available"):
        return QCoreApplication.translate('IndustrialCvWorkspace', "No industrial run")
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "id={run_id}; status={status}; diagnostics={diagnostics}; "
        "evidence={evidence}; measurements={measurements}; "
        "decisions={decisions}; failed={failed}",
    ).format(
        run_id=run.get("run_id") or "unknown",
        status=run.get("status") or "unknown",
        diagnostics=int(run.get("diagnostics") or 0),
        evidence=int(run.get("artifact_ref_count") or 0),
        measurements=int(run.get("measurement_count") or 0),
        decisions=int(run.get("decision_count") or 0),
        failed=int(run.get("decision_failed") or 0),
    )


def _diagnostics_text(snapshot: Mapping[str, Any]) -> str:
    diagnostics = _mapping(snapshot.get("diagnostics"))
    if not diagnostics.get("available"):
        return QCoreApplication.translate(
            "IndustrialCvWorkspace",
            "No industrial diagnostics",
        )
    primary = _mapping(diagnostics.get("primary"))
    location = "/".join(
        str(value)
        for value in (
            primary.get("plan_id"),
            primary.get("run_id"),
            primary.get("action_id"),
            primary.get("step_id"),
            primary.get("step_type"),
        )
        if str(value or "").strip()
    )
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "errors={errors}; warnings={warnings}; info={info}; codes={codes}; "
        "primary={primary}; message={message}; location={location}; "
        "required={required}; "
        "found={found}; action={action}; contract_missing={missing}",
    ).format(
        errors=int(diagnostics.get("errors") or 0),
        warnings=int(diagnostics.get("warnings") or 0),
        info=int(diagnostics.get("info") or 0),
        codes=",".join(str(item) for item in diagnostics.get("codes") or []) or "none",
        primary=primary.get("code") or "none",
        message=primary.get("message") or "missing",
        location=location or "unknown",
        required=_compact_json(primary.get("required")),
        found=_compact_json(primary.get("found")),
        action=primary.get("safe_action") or "missing",
        missing=int(diagnostics.get("contract_missing") or 0),
    )


def _diagnostic_location(diagnostic: Mapping[str, Any]) -> str:
    values = (
        diagnostic.get("plan_id"),
        diagnostic.get("run_id"),
        diagnostic.get("action_id"),
        diagnostic.get("step_id"),
        diagnostic.get("step_type"),
    )
    return (
        "/".join(str(value) for value in values if str(value or "").strip())
        or "unknown"
    )


def _diagnostic_details_text(diagnostic: Mapping[str, Any]) -> str:
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "code={code}\nseverity={severity}\nlocation={location}\nmessage={message}\n"
        "required={required}\nfound={found}\nsafe_action={safe_action}\n"
        "contract_complete={contract_complete}",
    ).format(
        code=diagnostic.get("code") or "industrial_diagnostic",
        severity=diagnostic.get("severity") or "error",
        location=_diagnostic_location(diagnostic),
        message=diagnostic.get("message") or "missing",
        required=_compact_json(diagnostic.get("required")),
        found=_compact_json(diagnostic.get("found")),
        safe_action=diagnostic.get("safe_action") or "missing",
        contract_complete=_yes_no(bool(diagnostic.get("contract_complete"))),
    )


def _candidate_evidence_text(candidate: Mapping[str, Any]) -> str:
    evidence_kind = str(candidate.get("evidence_kind") or "").strip()
    evidence_id = str(candidate.get("evidence_id") or "").strip()
    if evidence_kind and evidence_id:
        return f"{evidence_kind}:{evidence_id}"
    return evidence_kind or evidence_id


def _review_candidate_details_text(
    candidate: Mapping[str, Any],
    summary: Mapping[str, Any],
) -> str:
    blockers = [
        str(item)
        for item in list(summary.get("blockers") or [])
        if str(item or "").strip()
    ]
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "markup_candidate_id={candidate_id}\n"
        "evidence_kind={evidence_kind}\n"
        "evidence_id={evidence_id}\n"
        "type_id={type_id}\n"
        "run_id={run_id}\n"
        "action_id={action_id}\n"
        "artifact_ref={artifact_ref}\n"
        "element_id={element_id}\n"
        "region_id={region_id}\n"
        "feature_id={feature_id}\n"
        "workflow_ready={workflow_ready}\n"
        "blockers={blockers}",
    ).format(
        candidate_id=candidate.get("markup_candidate_id") or "missing",
        evidence_kind=candidate.get("evidence_kind") or "missing",
        evidence_id=candidate.get("evidence_id") or "missing",
        type_id=candidate.get("type_id") or "missing",
        run_id=candidate.get("run_id") or "missing",
        action_id=candidate.get("action_id") or "missing",
        artifact_ref=candidate.get("artifact_ref") or "missing",
        element_id=candidate.get("element_id") or "none",
        region_id=candidate.get("region_id") or "none",
        feature_id=candidate.get("feature_id") or "none",
        workflow_ready=_yes_no(bool(summary.get("workflow_ready"))),
        blockers=",".join(blockers) or "none",
    )


def _evidence_text(snapshot: Mapping[str, Any]) -> str:
    evidence = _mapping(snapshot.get("evidence"))
    if not evidence.get("available"):
        return QCoreApplication.translate(
            "IndustrialCvWorkspace",
            "No industrial evidence",
        )
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "artifacts={artifacts}; trace={trace}; "
        "diagnostics={diagnostics}; report={report}; "
        "markup_refs={markup_refs}; exported={exported}",
    ).format(
        artifacts=int(evidence.get("artifact_ref_count") or 0),
        trace=_yes_no(bool(evidence.get("trace_ref"))),
        diagnostics=_yes_no(bool(evidence.get("diagnostics_ref"))),
        report=_yes_no(bool(evidence.get("report_ref"))),
        markup_refs=_yes_no(bool(evidence.get("markup_refs_ref"))),
        exported=int(evidence.get("exported_artifacts") or 0),
    )


def _markup_text(snapshot: Mapping[str, Any]) -> str:
    markup = _mapping(snapshot.get("markup_refs"))
    if not markup.get("available"):
        return QCoreApplication.translate(
            "IndustrialCvWorkspace",
            "No industrial markup refs",
        )
    by_kind = _mapping(markup.get("by_evidence_kind"))
    kind_text = (
        ",".join(f"{key}:{int(by_kind.get(key) or 0)}" for key in sorted(by_kind))
        or "none"
    )
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "catalog={catalog}; refs={refs}; candidates={candidates}; "
        "by_kind={by_kind}; truncated={truncated}",
    ).format(
        catalog=markup.get("type_catalog_id") or "none",
        refs=_yes_no(bool(markup.get("markup_refs_ref"))),
        candidates=int(markup.get("candidate_count") or 0),
        by_kind=kind_text,
        truncated=str(bool(markup.get("refs_truncated"))).lower(),
    )


def _review_candidates_text(snapshot: Mapping[str, Any]) -> str:
    candidates = _mapping(snapshot.get("review_candidates"))
    if not candidates.get("available"):
        return QCoreApplication.translate(
            "IndustrialCvWorkspace",
            "No decision candidates",
        )
    blockers = ",".join(str(item) for item in list(candidates.get("blockers") or []))
    if not blockers:
        blockers = "none"
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "state={state}; candidates={candidates}; shown={shown}; "
        "first={first}; kind={kind}; type={type_id}; blockers={blockers}",
    ).format(
        state=candidates.get("state") or "unknown",
        candidates=int(candidates.get("candidate_count") or 0),
        shown=int(candidates.get("candidate_refs_shown") or 0),
        first=candidates.get("first_candidate_id") or "none",
        kind=candidates.get("first_evidence_kind") or "none",
        type_id=candidates.get("first_type_id") or "none",
        blockers=blockers,
    )


def _review_preflight_text(snapshot: Mapping[str, Any]) -> str:
    preflight = _mapping(snapshot.get("review_preflight"))
    if not preflight.get("available"):
        return QCoreApplication.translate(
            "IndustrialCvWorkspace",
            "No decision preflight",
        )
    blockers = ",".join(str(item) for item in list(preflight.get("blockers") or []))
    if not blockers:
        blockers = "none"
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "state={state}; can_prepare={can_prepare}; selected={selected}; "
        "target={target}; confirmed={confirmed}; actor={actor}; "
        "artifact={artifact}; run={run}; blockers={blockers}",
    ).format(
        state=preflight.get("state") or "unknown",
        can_prepare=str(bool(preflight.get("can_prepare"))).lower(),
        selected=preflight.get("selected_candidate_id") or "none",
        target=_review_target_ref_text(_mapping(preflight.get("review_target"))),
        confirmed=str(bool(_mapping(preflight.get("audit")).get("confirmed"))).lower(),
        actor=_mapping(preflight.get("audit")).get("actor_id") or "none",
        artifact=preflight.get("artifact_ref") or "none",
        run=preflight.get("run_id") or "none",
        blockers=blockers,
    )


def _review_target_ref_text(target: Mapping[str, Any]) -> str:
    target_kind = str(target.get("target_kind") or "").strip()
    target_ref = str(target.get("target_ref") or "").strip()
    if target_kind and target_ref:
        return f"{target_kind}:{target_ref}"
    return target_ref or target_kind or "none"


def _review_text(snapshot: Mapping[str, Any]) -> str:
    review = _mapping(snapshot.get("review_draft"))
    if not review.get("available"):
        return QCoreApplication.translate('IndustrialCvWorkspace', "No candidate decision")
    target = _mapping(review.get("review_target"))
    target_ref = (
        "invalid"
        if target.get("error")
        else target.get("target_ref") or review.get("markup_candidate_id") or "none"
    )
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "state={state}; id={decision_id}; decision={decision}; target={target}; "
        "workflow_bypass={bypass}; reason={reason}",
    ).format(
        state=review.get("state") or "unknown",
        decision_id=review.get("decision_id") or "unknown",
        decision=review.get("decision") or "unknown",
        target=target_ref,
        bypass=str(bool(review.get("workflow_bypass"))).lower(),
        reason=review.get("workflow_reason") or "none",
    )


def _review_target_text(snapshot: Mapping[str, Any]) -> str:
    review = _mapping(snapshot.get("review_draft"))
    target = _mapping(review.get("review_target"))
    if target.get("error"):
        return QCoreApplication.translate(
            "IndustrialCvWorkspace",
            "error={error}",
        ).format(error=target.get("error"))
    if not target:
        return QCoreApplication.translate(
            "IndustrialCvWorkspace",
            "No normalized candidate target",
        )
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "kind={kind}; ref={ref}; priority={priority}; artifact={artifact}; run={run}",
    ).format(
        kind=target.get("target_kind") or "unknown",
        ref=target.get("target_ref") or "unknown",
        priority=int(target.get("target_priority") or 0),
        artifact=target.get("artifact_ref") or "none",
        run=target.get("run_ref") or "none",
    )


def _promotion_text(snapshot: Mapping[str, Any]) -> str:
    promotion = _mapping(snapshot.get("promotion_patch"))
    if not promotion.get("available"):
        return QCoreApplication.translate('IndustrialCvWorkspace', "No canonical markup apply draft")
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "state={state}; operation={operation}; target={target_kind}:{target_ref}; "
        "candidate={candidate_id}",
    ).format(
        state=promotion.get("state") or "draft",
        operation=promotion.get("apply_operation") or "unknown",
        target_kind=promotion.get("target_kind") or "unknown",
        target_ref=promotion.get("target_ref") or "unknown",
        candidate_id=promotion.get("markup_candidate_id") or "unknown",
    )


def _export_text(snapshot: Mapping[str, Any]) -> str:
    export = _mapping(snapshot.get("export_draft"))
    if not export.get("available"):
        return QCoreApplication.translate('IndustrialCvWorkspace', "No evidence manifest")
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "state={state}; run={run_id}; artifacts={artifacts}; "
        "decision_required={review}; decision_refs={review_refs}; "
        "markup_refs={markup_refs}; catalog={catalog}; "
        "workflow_bypass={bypass}; reason={reason}",
    ).format(
        state=export.get("state") or "unknown",
        run_id=export.get("run_id") or "unknown",
        artifacts=int(export.get("artifacts") or 0),
        review=str(bool(export.get("review_required"))).lower(),
        review_refs=int(export.get("review_ref_count") or 0),
        markup_refs=_yes_no(bool(export.get("markup_refs_ref"))),
        catalog=export.get("type_catalog_id") or "none",
        bypass=str(bool(export.get("workflow_bypass"))).lower(),
        reason=export.get("workflow_reason") or "none",
    )


def _export_readiness_text(snapshot: Mapping[str, Any]) -> str:
    readiness = _mapping(snapshot.get("export_readiness"))
    reasons = [
        str(item)
        for item in list(readiness.get("reasons") or [])
        if str(item or "").strip()
    ]
    terminals = [
        str(item)
        for item in list(readiness.get("terminal_export_types") or [])
        if str(item or "").strip()
    ]
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "state={state}; ready={ready}; terminal={terminal}; reasons={reasons}",
    ).format(
        state=readiness.get("state") or "unknown",
        ready=str(bool(readiness.get("ready"))).lower(),
        terminal=",".join(terminals) or "none",
        reasons=",".join(reasons) or "none",
    )


def _collection_text(snapshot: Mapping[str, Any]) -> str:
    collection = _mapping(snapshot.get("collection_manifest"))
    if not collection.get("available"):
        return QCoreApplication.translate(
            "IndustrialCvWorkspace",
            "No collection manifest",
        )
    reasons = [
        str(item)
        for item in list(collection.get("safety_reasons") or [])
        if str(item or "").strip()
    ]
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "state={state}; scope={scope}; samples={samples}; reviewed={reviewed}; "
        "usable_for_ml={usable}; training={training}; workflow_bypass={bypass}; "
        "reason={reason}; safety={safety}",
    ).format(
        state=collection.get("state") or "unknown",
        scope=collection.get("collection_scope") or "missing",
        samples=int(collection.get("samples") or 0),
        reviewed=int(collection.get("reviewed_samples") or 0),
        usable=int(collection.get("usable_for_ml_samples") or 0),
        training=str(bool(collection.get("training_performed_by_screph"))).lower(),
        bypass=str(bool(collection.get("workflow_bypass"))).lower(),
        reason=collection.get("workflow_reason") or "none",
        safety=",".join(reasons) or "none",
    )
