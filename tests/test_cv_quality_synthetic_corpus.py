import json
from pathlib import Path

import pytest

from screen_selector.cv.quality import (
    CVQualityCorpusArtifactStatus,
    CVQualityCorpusReadStatus,
    DirectoryQualityCorpusArtifactVerifier,
    SingleQualityCorpusManifestReader,
    CVQualitySyntheticReviewState,
    build_synthetic_affine_corpus_source,
    canonical_synthetic_corpus_source_bytes,
    decode_synthetic_corpus_source_bytes,
    read_synthetic_corpus_source_path,
    synthetic_affine_case_specs,
)
from tests.cv_fixtures.affine_sequences import (
    make_affine_fixture,
    make_excessive_transform_fixture,
    make_partial_occlusion_fixture,
)


_ROOT = Path("tests/cv_fixtures/quality_synthetic")
_MANIFEST = _ROOT / "manifest.json"
_CORPUS = _ROOT / "corpus.json"


def test_synthetic_source_has_explicit_owner_seed_splits_and_holdout():
    source = build_synthetic_affine_corpus_source()

    assert source.owner_ref == "owner.screen_selector.cv.quality.synthetic.v1"
    assert source.source_ref == "source.synthetic.affine_sequences.v1"
    assert source.generator_ref == "tests.cv_fixtures.affine_sequences.v1"
    assert source.corpus_manifest_artifact_ref == "corpus.json"
    assert source.review_state is CVQualitySyntheticReviewState.VERIFIED
    assert source.manifest.privacy_classification.value == "public"
    assert len(source.seed_values) == 6
    assert len(source.golden_case_refs) == 2
    assert len(source.representative_case_refs) == 2
    assert len(source.holdout_case_refs) == 2
    assert set(source.holdout_case_refs).isdisjoint(
        source.golden_case_refs + source.representative_case_refs
    )


def test_checked_in_synthetic_source_is_canonical_and_matches_builder():
    expected = build_synthetic_affine_corpus_source()
    raw = _MANIFEST.read_bytes()

    assert raw == canonical_synthetic_corpus_source_bytes(expected)
    decoded = decode_synthetic_corpus_source_bytes(raw)
    assert decoded == expected
    assert read_synthetic_corpus_source_path(
        _MANIFEST,
        expected_ref=expected.synthetic_ref,
    ) == expected


def test_checked_in_synthetic_artifacts_verify_against_manifest():
    source = build_synthetic_affine_corpus_source()
    verifier = DirectoryQualityCorpusArtifactVerifier(_ROOT)
    corpus_read = SingleQualityCorpusManifestReader(
        corpus_ref=source.manifest.corpus_ref,
        path=_CORPUS,
    ).read_quality_corpus(source.manifest.corpus_ref)

    assert corpus_read.status is CVQualityCorpusReadStatus.AVAILABLE
    assert corpus_read.manifest == source.manifest

    for case in source.manifest.cases:
        source_result = verifier.verify_quality_corpus_artifact(
            case.source_artifact_ref,
            case.source_digest,
        )
        ground_truth_result = verifier.verify_quality_corpus_artifact(
            case.ground_truth_artifact_ref,
            case.ground_truth_digest,
        )
        assert source_result.status is CVQualityCorpusArtifactStatus.AVAILABLE
        assert (
            ground_truth_result.status
            is CVQualityCorpusArtifactStatus.AVAILABLE
        )


def test_declared_source_recipes_materialize_through_existing_fixture_owner():
    for spec in synthetic_affine_case_specs():
        if spec.fixture_kind == "holdout_partial_occlusion":
            fixture = make_partial_occlusion_fixture(
                size=spec.size,
                seed=spec.seed,
                tx=spec.tx,
                ty=spec.ty,
            )
        elif spec.fixture_kind == "holdout_excessive_transform":
            fixture = make_excessive_transform_fixture(
                size=spec.size,
                seed=spec.seed,
            )
        else:
            fixture = make_affine_fixture(
                model=spec.model,
                size=spec.size,
                seed=spec.seed,
                tx=spec.tx,
                ty=spec.ty,
                angle_deg=spec.angle_deg,
                scale=spec.scale,
                shear_x=spec.shear_x,
            )

        assert fixture.seed == spec.seed
        assert fixture.size == spec.size
        assert fixture.params["model"] == spec.model
        assert fixture.params["tx"] == pytest.approx(spec.tx)
        assert fixture.params["ty"] == pytest.approx(spec.ty)
        assert fixture.params["angle_deg"] == pytest.approx(spec.angle_deg)
        assert fixture.params["scale"] == pytest.approx(spec.scale)
        assert fixture.params["shear_x"] == pytest.approx(spec.shear_x)
        assert len(fixture.fixture_hash) == 64


def test_synthetic_source_rejects_category_overlap_and_manifest_drift():
    source = build_synthetic_affine_corpus_source()
    payload = source.to_dict()
    payload["holdout_case_refs"] = [source.golden_case_refs[0]]
    payload["synthetic_ref"] = ""
    with pytest.raises(ValueError, match="categories must be disjoint"):
        type(source).from_mapping(payload)

    payload = source.to_dict()
    payload["manifest"]["dataset_revision_ref"] = "dataset.other.v1"
    with pytest.raises(ValueError, match="digest mismatch"):
        type(source).from_mapping(payload)


def test_checked_in_manifest_is_not_a_plausible_raw_payload_fallback():
    payload = json.loads(_MANIFEST.read_text(encoding="utf-8"))
    payload["owner_ref"] = ""
    with pytest.raises(ValueError, match="owner_ref is required"):
        decode_synthetic_corpus_source_bytes(
            json.dumps(payload, separators=(",", ":")).encode("utf-8")
        )
