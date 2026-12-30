from pathlib import Path

from tools.benchmarks.cv_quality.synthetic_pinhole import (
    materialize_synthetic_pinhole_fixture,
)
from screen_selector.cv.quality import (
    CVQualityCorpusArtifactStatus,
    CVQualityCorpusReadStatus,
    CVQualitySyntheticReviewState,
    DirectoryQualityCorpusArtifactVerifier,
    SingleQualityCorpusManifestReader,
    build_synthetic_pinhole_corpus_source,
    canonical_synthetic_corpus_source_bytes,
    read_synthetic_corpus_source_path,
)


_ROOT = Path("tests/cv_fixtures/quality_synthetic_pinhole")


def test_pinhole_source_reuses_synthetic_owner_and_disjoint_splits():
    source = build_synthetic_pinhole_corpus_source()

    assert source.owner_ref == (
        "owner.screen_selector.cv.quality.synthetic.v1"
    )
    assert source.source_ref == (
        "source.synthetic.pinhole_point_sprites.v1"
    )
    assert source.review_state is CVQualitySyntheticReviewState.VERIFIED
    assert len(source.golden_case_refs) == 2
    assert len(source.representative_case_refs) == 2
    assert len(source.holdout_case_refs) == 2
    assert set(source.holdout_case_refs).isdisjoint(
        source.golden_case_refs + source.representative_case_refs
    )


def test_checked_in_pinhole_source_and_artifacts_match_owner_builder():
    source = build_synthetic_pinhole_corpus_source()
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


def test_pinhole_recipes_materialize_deterministic_non_planar_pairs():
    source = build_synthetic_pinhole_corpus_source()
    fixtures = tuple(
        materialize_synthetic_pinhole_fixture(_ROOT, case)
        for case in source.manifest.cases
    )

    assert all(item.size == (320, 240) for item in fixtures)
    assert all(item.visible_point_count >= 32 for item in fixtures)
    assert all(len(item.fixture_hash) == 64 for item in fixtures)
    assert all(item.frames[0].shape == (240, 320, 3) for item in fixtures)
    first_again = materialize_synthetic_pinhole_fixture(
        _ROOT,
        source.manifest.cases[0],
    )
    assert first_again.fixture_hash == fixtures[0].fixture_hash
