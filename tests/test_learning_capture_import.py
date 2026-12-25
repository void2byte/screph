from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from learning_data import (
    ClassificationDraftStore,
    DetectionDraftStore,
    SegmentationDraftStore,
    MediaSourceKind,
    SourceEvidenceError,
    encode_source_evidence_link,
    parse_source_evidence_link,
    source_provenance_entry,
    verified_source_provenance_entry,
)
from learning_workspace.capture_import import (
    CAPTURE_DATASET_IMPORT_FORMAT,
    materialize_capture_import,
    prepare_capture_import,
)
from learning_workspace.capture_import_dialog import CaptureImportDialog
from learning_workspace.segmentation_sequence import (
    resolve_temporal_segmentation_sequence,
)
from project_core import ArtifactStore
from screen_selector.capture.application.temporal_source_service import (
    CaptureTemporalSourceService,
)
from screen_selector.capture.domain.temporal_identity import TimelineMappingService


def test_capture_import_dialog_defaults_to_visible_timeline_selection(qtbot) -> None:
    dialog = CaptureImportDialog(
        frame_count=20,
        current_frame=9,
        selected_ranges=((2, 5), (10, 14)),
    )
    qtbot.addWidget(dialog)

    assert dialog.scope_combo.currentData() == "selection"
    dialog.stride_spin.setValue(2)
    selection = dialog.selection()

    assert selection.ranges == ((2, 5), (10, 14))
    assert selection.stride == 2
    assert "5" in dialog.summary_label.text()
    assert dialog.sizeHint().width() > 0
    assert dialog.sizeHint().height() > 0


class _CapturedTimeline:
    def __init__(self, frames: tuple[np.ndarray | None, ...]) -> None:
        self._frames = frames

    def timeline_mapping_service(self) -> TimelineMappingService:
        return TimelineMappingService(
            timeline_id="timeline:capture-import-test",
            timeline_revision=7,
            clips=(
                {
                    "clip_id": "clip:capture-import-test",
                    "asset_id": "asset:capture-session-test",
                    "asset_revision_id": "asset-revision:capture-session-test",
                    "start_frame": 0,
                    "end_frame": len(self._frames) - 1,
                    "source_start_frame": 0,
                    "frame_count": len(self._frames),
                },
            ),
        )

    @staticmethod
    def get_frame_timestamp(_index: int):
        return None

    @staticmethod
    def has_external_source() -> bool:
        return False

    @staticmethod
    def get_timeline_media_source_specs() -> tuple[()]:
        return ()

    def get_frame_array(self, index: int, color_space: str):
        frame = self._frames[index]
        if frame is None:
            return None
        assert color_space in {"bgr", "rgb"}
        if color_space == "rgb":
            return frame[:, :, ::-1].copy()
        return frame.copy()

    def get_captured_frame_array(
        self, index: int, color_space: str, *, asset_id: str, asset_revision_id: str
    ):
        if (
            asset_id != "asset:capture-session-test"
            or asset_revision_id != "asset-revision:capture-session-test"
        ):
            return None
        return self.get_frame_array(index, color_space)


@pytest.mark.parametrize(
    ("store_type", "draft_id"),
    (
        (ClassificationDraftStore, "dataset:capture-classification"),
        (DetectionDraftStore, "dataset:capture-detection"),
        (SegmentationDraftStore, "dataset:capture-segmentation"),
    ),
)
def test_capture_timeline_import_is_managed_deduplicated_and_provenance_bound(
    tmp_path: Path,
    store_type,
    draft_id: str,
) -> None:
    database = tmp_path / "draft.sqlite3"
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    with store_type.create(database, draft_id=draft_id, name="Capture import"):
        pass
    black = np.zeros((12, 20, 3), dtype=np.uint8)
    white = np.full((12, 20, 3), 255, dtype=np.uint8)
    service = CaptureTemporalSourceService(
        _CapturedTimeline((black, black.copy(), white, None))
    )

    plan = prepare_capture_import(
        service,
        ((0, 3),),
        stride=1,
        draft_database_path=database,
        expected_draft_id=draft_id,
    )
    staging = Path(plan.staging_directory)

    assert plan.selected_frame_count == 4
    assert len(plan.frames) == 2
    assert plan.duplicate_count == 1
    assert len(plan.issues) == 1
    assert plan.timeline_revision == 7
    assert staging.is_dir()

    materialized = materialize_capture_import(
        plan,
        artifact_root=artifact_root,
        dataset_token=draft_id.split(":", 1)[-1],
    )
    assert not staging.exists()
    assert len(materialized.samples) == 2
    assert materialized.duplicate_count == 1
    assert materialized.issue_count == 1
    assert all(
        sample.source_kind is MediaSourceKind.TIMELINE
        for sample in materialized.samples
    )

    artifacts = ArtifactStore(artifact_root.resolve(strict=True))
    assert artifacts.current_digest(materialized.evidence_ref) == (
        materialized.evidence_digest
    )
    evidence = artifacts.load_json(materialized.evidence_ref)
    assert evidence["format"] == CAPTURE_DATASET_IMPORT_FORMAT
    assert evidence["timeline_id"] == "timeline:capture-import-test"
    assert evidence["timeline_revision"] == 7
    assert len(evidence["frames"]) == 2
    assert len({frame["split_group_id"] for frame in evidence["frames"]}) == 1
    assert evidence["sampling"] == {
        "ranges": [[0, 3]],
        "stride": 1,
        "selected_frame_count": 4,
        "materialized_frame_count": 2,
        "duplicate_count": 1,
        "issue_count": 1,
    }

    split_group_ids = set()
    for sample in materialized.samples:
        link = parse_source_evidence_link(sample.source_ref)
        assert link is not None
        assert link.artifact_ref == materialized.evidence_ref
        assert link.content_sha256 == materialized.evidence_digest
        split_group_ids.add(link.split_group_id)
        projected = source_provenance_entry(
            sample_id=sample.sample_id,
            source_kind=sample.source_kind,
            source_ref=sample.source_ref,
        )
        assert projected["source_evidence_ref"] == materialized.evidence_ref
        assert projected["source_evidence_digest"] == materialized.evidence_digest
        assert projected["source_split_group_id"] == link.split_group_id
        assert (
            verified_source_provenance_entry(
                artifacts,
                sample_id=sample.sample_id,
                source_kind=sample.source_kind,
                source_ref=sample.source_ref,
            )
            == projected
        )

    assert len(split_group_ids) == 1

    first_sample = materialized.samples[0]
    first_link = parse_source_evidence_link(first_sample.source_ref)
    assert first_link is not None
    changed_evidence_ref = encode_source_evidence_link(
        first_link.artifact_ref,
        f"sha256:{'0' * 64}",
        first_link.entry_id,
        first_link.split_group_id,
    )
    with pytest.raises(SourceEvidenceError, match="missing or changed"):
        verified_source_provenance_entry(
            artifacts,
            sample_id=first_sample.sample_id,
            source_kind=first_sample.source_kind,
            source_ref=changed_evidence_ref,
        )

    with store_type.open(database) as store:
        store.import_batch(
            classes=(),
            samples=materialized.samples,
            expected_revision=store.revision,
        )
        assert store.summary().sample_count == 2
        if isinstance(store, SegmentationDraftStore):
            sequence = resolve_temporal_segmentation_sequence(
                store,
                artifacts,
                materialized.samples[0].sample_id,
            )
            assert sequence is not None
            assert [frame.sample.sample_id for frame in sequence.frames] == [
                sample.sample_id for sample in materialized.samples
            ]
            assert sequence.current_index == 0

    repeated = prepare_capture_import(
        service,
        ((0, 3),),
        stride=1,
        draft_database_path=database,
        expected_draft_id=draft_id,
    )
    try:
        assert repeated.frames == ()
        assert repeated.duplicate_count == 3
        assert len(repeated.issues) == 1
    finally:
        repeated.close()
