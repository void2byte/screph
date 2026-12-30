from pathlib import Path

import numpy as np

from tools.benchmarks.cv_quality.synthetic_scene_boundary import (
    materialize_synthetic_scene_boundary_fixture,
)
from screen_selector.cv.quality import (
    CVQualityCorpusArtifactStatus,
    CVQualityCorpusReadStatus,
    CVQualitySyntheticReviewState,
    DirectoryQualityCorpusArtifactVerifier,
    SingleQualityCorpusManifestReader,
    build_synthetic_scene_boundary_corpus_source,
    canonical_synthetic_corpus_source_bytes,
    read_synthetic_corpus_source_path,
)


_ROOT = Path("tests/cv_fixtures/quality_synthetic_scene_boundary")


def test_scene_boundary_source_reuses_owner_and_has_disjoint_splits():
    source = build_synthetic_scene_boundary_corpus_source()

    assert source.owner_ref == (
        "owner.screen_selector.cv.quality.synthetic.v1"
    )
    assert source.source_ref == (
        "source.synthetic.scene_boundary_hard_cuts.v1"
    )
    assert source.review_state is CVQualitySyntheticReviewState.VERIFIED
    assert len(source.golden_case_refs) == 2
    assert len(source.representative_case_refs) == 2
    assert len(source.holdout_case_refs) == 2
    assert set(source.holdout_case_refs).isdisjoint(
        source.golden_case_refs + source.representative_case_refs
    )


def test_checked_scene_source_and_artifacts_match_owner_builder():
    source = build_synthetic_scene_boundary_corpus_source()
    manifest_path = _ROOT / "manifest.json"

    assert manifest_path.read_bytes() == (
        canonical_synthetic_corpus_source_bytes(source)
    )
    assert read_synthetic_corpus_source_path(
        manifest_path,
        expected_ref=source.synthetic_ref,
    ) == source
    corpus_read = SingleQualityCorpusManifestReader(
        source.manifest.corpus_ref,
        _ROOT / "corpus.json",
    ).read_quality_corpus(source.manifest.corpus_ref)
    assert corpus_read.status is CVQualityCorpusReadStatus.AVAILABLE
    assert corpus_read.manifest == source.manifest

    verifier = DirectoryQualityCorpusArtifactVerifier(_ROOT)
    for case in source.manifest.cases:
        assert verifier.verify_quality_corpus_artifact(
            case.source_artifact_ref,
            case.source_digest,
        ).status is CVQualityCorpusArtifactStatus.AVAILABLE
        assert verifier.verify_quality_corpus_artifact(
            case.ground_truth_artifact_ref,
            case.ground_truth_digest,
        ).status is CVQualityCorpusArtifactStatus.AVAILABLE


def test_scene_recipes_materialize_deterministic_exact_hard_cuts():
    source = build_synthetic_scene_boundary_corpus_source()
    fixtures = tuple(
        materialize_synthetic_scene_boundary_fixture(_ROOT, case)
        for case in source.manifest.cases
    )

    assert all(len(item.frames) >= 8 for item in fixtures)
    assert all(len(item.fixture_hash) == 64 for item in fixtures)
    assert all(item.boundary_frames for item in fixtures)
    for fixture in fixtures:
        for frame_index in range(1, len(fixture.frames)):
            same_scene = (
                fixture.scene_index_by_frame[frame_index]
                == fixture.scene_index_by_frame[frame_index - 1]
            )
            frames_equal = np.array_equal(
                fixture.frames[frame_index],
                fixture.frames[frame_index - 1],
            )
            assert frames_equal is same_scene
            assert (
                frame_index in fixture.boundary_frames
            ) is not same_scene

    repeated = materialize_synthetic_scene_boundary_fixture(
        _ROOT,
        source.manifest.cases[0],
    )
    assert repeated.fixture_hash == fixtures[0].fixture_hash
