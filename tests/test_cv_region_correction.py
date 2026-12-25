import json

import numpy as np
import pytest

from screen_selector.cv.mode_markup import (
    ModeMarkupRefPackage,
    ModeMarkupReviewDecision,
    make_mode_markup_ref,
)
from screen_selector.cv.mode_markup_store import ModeMarkupStore
from screen_selector.cv.region_correction import (
    RegionCorrectionBudget,
    RegionCorrectionError,
    RegionCorrectionIssueCode,
    RegionCorrectionOperation,
    RegionCorrectionSession,
    vectorize_binary_region,
)


def _package():
    return ModeMarkupRefPackage(
        source_id="mode_source",
        type_catalog_id="general_image",
        refs=(
            make_mode_markup_ref(
                source_id="mode_source",
                catalog_id="general_image",
                type_value="OBJECT",
                evidence_kind="object_detection",
                evidence_id="object_1",
                source_artifact_ref="artifacts/candidates.json",
                geometry={
                    "type": "bbox",
                    "space": "image_px",
                    "bbox": {"x": 2, "y": 3, "width": 8, "height": 9},
                },
            ),
        ),
    )


def _session(mask, *, history_bytes=1024 * 1024):
    return RegionCorrectionSession(
        mask,
        base_candidate_digest="b" * 64,
        source_token={"canonical_source_ref": "source", "source_revision": 1},
        pane_id="primary",
        mode_revision="general:1",
        budget=RegionCorrectionBudget(max_history_bytes=history_bytes),
    )


def test_region_correction_binary_operations_have_bounded_local_undo_redo():
    base = np.zeros((32, 40), np.uint8)
    base[8:20, 10:25] = 255
    session = _session(base)
    assert session.apply_brush(
        [(28, 14)], radius=3, operation=RegionCorrectionOperation.ADD
    )
    after_add = session.snapshot()
    assert after_add[14, 28] == 255
    assert session.undo()
    assert session.snapshot()[14, 28] == 0
    assert session.redo()
    assert session.snapshot()[14, 28] == 255
    assert session.history_bytes < base.nbytes


def test_region_correction_cancel_returns_exact_base_and_stale_fails_closed():
    base = np.zeros((16, 16), np.uint8)
    base[2:8, 3:9] = 255
    session = _session(base)
    with pytest.raises(RegionCorrectionError) as captured:
        session.ensure_current(
            pane_id="secondary",
            mode_revision="general:1",
            source_token=session.source_token,
        )
    assert captured.value.code is RegionCorrectionIssueCode.STALE_SESSION
    assert np.array_equal(session.cancel(), base)


def test_region_vectorization_separates_components_and_blocks_holes():
    mask = np.zeros((40, 50), np.uint8)
    mask[2:12, 3:15] = 255
    mask[20:35, 30:46] = 255
    plan = vectorize_binary_region(
        mask,
        origin=(100, 200),
        source_size=(500, 400),
        source_revision="source-r1",
        group_id="correction_group",
    )
    assert len(plan.candidates) == 2
    assert {item.group_id for item in plan.candidates} == {"correction_group"}
    assert all(item.geometry.to_payload()["schema_version"] == "screph.geometry.v1" for item in plan.candidates)
    assert plan.preview()["after"]["candidate_count"] == 2
    assert plan.preview()["before"]["foreground_pixels"] == int(
        np.count_nonzero(mask)
    )
    assert len(plan.preview()["after"]["contour_point_count"]) == 2
    assert all(
        row["properties"]["candidate_group_id"] == "correction_group"
        for row in plan.to_mode_candidates()
    )

    holed = np.zeros((30, 30), np.uint8)
    holed[2:28, 2:28] = 255
    holed[10:20, 10:20] = 0
    with pytest.raises(RegionCorrectionError) as captured:
        vectorize_binary_region(holed)
    assert captured.value.code is RegionCorrectionIssueCode.HOLES_REQUIRE_DECISION


def test_corrected_review_publish_is_atomic_and_reader_lease_blocks_cleanup(tmp_path):
    store = ModeMarkupStore.at(
        tmp_path / "review",
        session_id="correction_review",
        type_catalog_id="general_image",
    )
    package = _package()
    store.persist_markup_refs(package)
    mask = np.zeros((20, 24), np.uint8)
    mask[3:16, 4:18] = 255
    session = _session(mask)
    artifact, payload = session.build_artifact(
        corrected_artifact_ref="review/artifacts/corrected_1.png"
    )
    decision = ModeMarkupReviewDecision(
        decision_id="corrected_review_1",
        source_id=package.source_id,
        artifact_ref="artifacts/candidates.json",
        markup_candidate_id=package.refs[0].markup_candidate_id,
        type_catalog_id="general_image",
        type_id="OBJECT",
        decision="accepted",
        region_correction=artifact,
    )
    lease = store.acquire_review_reader_lease(source_id=package.source_id)
    with pytest.raises(RuntimeError, match="reader leases"):
        store.cleanup_session()
    published = store.publish_corrected_review_decision(decision, payload)
    assert published.region_correction == artifact
    assert (store.root / artifact.corrected_artifact_ref).read_bytes() == payload
    assert store.list_review_decisions() == (decision,)
    lease.release()
    assert store.cleanup_session() is True


@pytest.mark.parametrize("catalog_id", ("general_image", "gui_automation"))
def test_region_vectors_use_shared_mode_review_without_project_raster_refs(
    tmp_path,
    catalog_id,
):
    mask = np.zeros((32, 48), np.uint8)
    mask[3:12, 4:16] = 255
    mask[18:29, 30:44] = 255
    session = _session(mask)
    artifact, _payload = session.build_artifact(
        corrected_artifact_ref="review/artifacts/corrected.png"
    )
    plan = vectorize_binary_region(
        mask,
        source_size=(48, 32),
        source_revision="source-r1",
        group_id="correction_group",
    )
    store = ModeMarkupStore.at(
        tmp_path / catalog_id,
        session_id=f"{catalog_id}_correction",
        type_catalog_id=catalog_id,
    )
    source_id = "corrected_vectors"
    stored = store.persist_region_vectorization(
        plan,
        source_id=source_id,
        correction=artifact,
    )
    package = store.read_markup_refs(source_id=source_id)

    assert len(package.refs) == 2
    assert all(ref.type_id == "REGION" for ref in package.refs)
    assert all(not ref.source_artifact_ref for ref in package.refs)
    for index, ref in enumerate(package.refs, start=1):
        store.append_review_decision(
            ModeMarkupReviewDecision(
                decision_id=f"accept_component_{index}",
                source_id=source_id,
                artifact_ref=stored.markup_refs_ref,
                markup_candidate_id=ref.markup_candidate_id,
                type_catalog_id=catalog_id,
                type_id="REGION",
                decision="accepted",
            )
        )

    patches = store.build_markup_promotion_patches(
        source_id=source_id,
        markup_candidate_ids=tuple(
            ref.markup_candidate_id for ref in package.refs
        ),
    )

    assert [patch["target_kind"] for patch in patches] == ["feature", "feature"]
    assert "corrected.png" not in json.dumps(patches, sort_keys=True)
    assert all(
        patch["operations"][0]["payload"]["properties"]["markup_refs_ref"]
        == stored.markup_refs_ref
        for patch in patches
    )
