from __future__ import annotations

import subprocess
import sys
from dataclasses import replace

import pytest

from runtime.inspection import ArtifactPayloadRef
from runtime.workbench import (
    RuntimeCatalogContext,
    RuntimeTargetCatalog,
    RunInspectionController,
    WorkbenchLifecycle,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.result_store.runtime_evidence_adapter import (
    build_temporal_run_evidence_ref,
    load_temporal_run_evidence,
)
from screen_selector.cv.result_store.runtime_evidence_contracts import (
    TemporalRunEvidenceRef,
    TemporalRuntimeEvidenceError,
)
from screen_selector.cv.result_store.runtime_target import (
    TEMPORAL_OWNER_REF_CHANNEL,
    TEMPORAL_ISSUES_CHANNEL,
    TEMPORAL_OUTPUTS_CHANNEL,
    TEMPORAL_RESULT_TARGET_ID,
    TEMPORAL_SUMMARY_CHANNEL,
    TemporalResultRuntimeTargetProvider,
)
from screen_selector.cv.result_store.temporal_retention import (
    temporal_protected_run_ids,
)
from screen_selector.cv.result_store.temporal_store import (
    StoredRunStatus,
    TemporalRunStoreService,
)
from screen_selector.cv.temporal.contracts import (
    TemporalObservation,
    TemporalRunIssue,
)


def _committed_run(root, *, run_id: str = "runtime-run"):
    store = TemporalRunStoreService(root)
    writer = store.create_writer(
        run_id=run_id,
        processor_id="motion.mog2",
        input_snapshot_id="input-snapshot-7",
        input_snapshot_hash="sha256:input",
        config_hash="sha256:config",
        requested_count=2,
        input_snapshot={"snapshot_id": "input-snapshot-7", "frame_count": 2},
        config_snapshot={"threshold": 0.35},
        provenance={"project_ref": "project-1", "project_generation": 4},
        parameter_revision=3,
    )
    source_ref = SourceFrameRef(
        "video-asset",
        "video-revision-2",
        source_frame_ordinal=0,
    )
    writer.start()
    writer.append_observations(
        (
            TemporalObservation(
                0,
                source_ref,
                "diagnostic",
                {"metric": "motion", "value": 0.7},
            ),
            TemporalObservation(
                1,
                replace(source_ref, source_frame_ordinal=1),
                "diagnostic",
                {"metric": "motion", "value": 0.2},
                empty=True,
            ),
        ),
        visited_count=2,
    )
    writer.finish(
        StoredRunStatus.COMPLETED,
        (
            TemporalRunIssue(
                "motion.notice",
                "bounded diagnostic",
                1,
                severity="info",
            ),
        ),
    )
    writer.close()
    return build_temporal_run_evidence_ref(root, run_id)


def test_temporal_evidence_adapter_projects_bounded_owner_catalog(tmp_path):
    evidence_ref = _committed_run(tmp_path)

    snapshot = load_temporal_run_evidence(evidence_ref)

    assert snapshot.evidence_revision == evidence_ref.commit_revision
    assert snapshot.status == "completed"
    assert snapshot.summary["run_id"] == "runtime-run"
    assert snapshot.summary["coverage"]["visited_count"] == 2
    assert snapshot.document_revisions["commit"] == evidence_ref.commit_revision
    outputs, entities, issues = snapshot.catalogs
    assert outputs.section == "outputs"
    assert outputs.total_count == 1
    assert outputs.items[0]["output_kind"] == "diagnostic"
    assert entities.total_count == 0
    assert issues.total_count == 1
    assert issues.items[0]["code"] == "motion.notice"


def test_temporal_evidence_ref_rejects_ambient_path_expansion(tmp_path):
    with pytest.raises(TemporalRuntimeEvidenceError, match="must be absolute"):
        TemporalRunEvidenceRef(
            store_root="%TEMP%/temporal-store",
            run_id="runtime-run",
            commit_revision="sha256:" + "0" * 64,
        )
    with pytest.raises(TemporalRuntimeEvidenceError, match="must be absolute"):
        build_temporal_run_evidence_ref("relative/store", "runtime-run")


def test_temporal_result_target_publishes_artifact_ref_and_releases_lease(tmp_path):
    evidence_ref = _committed_run(tmp_path)
    provider = TemporalResultRuntimeTargetProvider(evidence_ref)
    context = RuntimeCatalogContext(program_mode="general")
    descriptor = provider.descriptors(context)[0]

    assert descriptor.target_id == TEMPORAL_RESULT_TARGET_ID
    assert descriptor.ready
    assert descriptor.actions == ()
    assert descriptor.metadata["executes_temporal_runner"] is False

    controller = RunInspectionController(
        RuntimeTargetCatalog((provider,)),
        context,
    )
    attached = controller.open_selected(configuration={})

    assert attached.lifecycle is WorkbenchLifecycle.ATTACHED
    assert attached.control_snapshot.state["state"] == "loaded"
    assert attached.control_snapshot.state["executes_temporal_runner"] is False
    with pytest.raises(TypeError):
        attached.control_snapshot.state["coverage"]["visited_count"] = 99
    assert temporal_protected_run_ids(tmp_path) == ("runtime-run",)
    inspection = attached.inspection_snapshot
    by_channel = {
        sample.channel_id: sample for sample in inspection.latest_samples
    }
    artifact_sample = by_channel[TEMPORAL_OWNER_REF_CHANNEL]
    assert isinstance(artifact_sample.payload_ref, ArtifactPayloadRef)
    assert artifact_sample.payload_ref.artifact_id == "runtime-run"
    assert (
        artifact_sample.payload_ref.artifact_revision
        == evidence_ref.commit_revision
    )
    assert by_channel[TEMPORAL_SUMMARY_CHANNEL].inline_payload["issue_count"] == 1
    outputs = by_channel[TEMPORAL_OUTPUTS_CHANNEL].inline_payload
    assert outputs["total_count"] == 1
    assert outputs["items"][0]["output_kind"] == "diagnostic"
    assert "observations" not in outputs

    controller.close()
    assert temporal_protected_run_ids(tmp_path) == ()


def test_temporal_result_issue_navigates_through_declared_projection(
    tmp_path,
    qt_application,
):
    from PySide6.QtCore import Qt
    from runtime.workbench.ui import RunInspectionWindow

    evidence_ref = _committed_run(tmp_path)
    controller = RunInspectionController(
        RuntimeTargetCatalog((TemporalResultRuntimeTargetProvider(evidence_ref),)),
        RuntimeCatalogContext(program_mode="general"),
    )
    controller.open_selected(configuration={})
    window = RunInspectionWindow(controller)
    qt_application.processEvents()

    assert window.problem_tree.topLevelItemCount() == 1
    problem = window.problem_tree.topLevelItem(0)
    assert problem.text(0) == "INFO"
    assert problem.text(1) == "Temporal run · issues"
    assert problem.text(2) == "motion.notice: bounded diagnostic"
    assert (
        problem.data(0, Qt.ItemDataRole.UserRole)
        == TEMPORAL_ISSUES_CHANNEL
    )

    window.problem_tree.itemClicked.emit(problem, 0)
    qt_application.processEvents()
    assert (
        window.channel_tree.currentItem().data(
            0,
            Qt.ItemDataRole.UserRole,
        )
        == TEMPORAL_ISSUES_CHANNEL
    )
    assert "motion.notice" in window.channel_detail.toPlainText()
    assert window.close()
    qt_application.processEvents()


def test_temporal_result_target_rejects_changed_exact_commit(tmp_path):
    evidence_ref = _committed_run(tmp_path)
    stale_ref = replace(
        evidence_ref,
        commit_revision="sha256:" + "0" * 64,
    )
    controller = RunInspectionController(
        RuntimeTargetCatalog((TemporalResultRuntimeTargetProvider(stale_ref),)),
        RuntimeCatalogContext(program_mode="general"),
    )

    with pytest.raises(TemporalRuntimeEvidenceError, match="commit changed"):
        controller.open_selected(configuration={})
    assert temporal_protected_run_ids(tmp_path) == ()


def test_temporal_result_target_is_explicitly_unready_or_unavailable():
    unbound = TemporalResultRuntimeTargetProvider().descriptors(
        RuntimeCatalogContext(program_mode="general")
    )[0]
    wrong_mode = TemporalResultRuntimeTargetProvider().descriptors(
        RuntimeCatalogContext(program_mode="gui_automation")
    )[0]

    assert unbound.available and not unbound.ready
    assert "exact Temporal Result Store run" in unbound.blocking_reason
    assert not wrong_mode.available and not wrong_mode.ready
    assert "gui_automation" in wrong_mode.blocking_reason


def test_temporal_result_provider_import_stays_lightweight():
    code = """
import sys
from screen_selector.cv.result_store.runtime_evidence_contracts import TemporalRunEvidenceRef
from screen_selector.cv.result_store.runtime_target import TemporalResultRuntimeTargetProvider

blocked = ("PySide6", "cv2", "numpy", "torch")
loaded = sorted(name for name in sys.modules if name.startswith(blocked))
if loaded:
    raise SystemExit("unexpected Temporal Runtime imports: " + ", ".join(loaded))
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr or result.stdout
