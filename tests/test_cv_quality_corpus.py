import json
import hashlib

from screen_selector.cv.quality import (
    CVQualityCorpusManifest,
    CVQualityCorpusReadStatus,
    CVQualityCorpusArtifactStatus,
    DirectoryQualityCorpusArtifactVerifier,
    SingleQualityCorpusManifestReader,
    canonical_quality_corpus_bytes,
    decode_quality_corpus_bytes,
)
from tests.test_cv_quality_benchmark import _corpus


def test_corpus_manifest_is_content_addressed_and_strict_roundtrip(tmp_path):
    manifest = _corpus()
    encoded = canonical_quality_corpus_bytes(manifest)
    path = tmp_path / "corpus.json"
    path.write_bytes(encoded)
    reader = SingleQualityCorpusManifestReader(
        corpus_ref=manifest.corpus_ref,
        path=path,
    )

    decoded = decode_quality_corpus_bytes(encoded)
    readback = reader.read_quality_corpus(manifest.corpus_ref)

    assert decoded == manifest
    assert manifest.corpus_ref.startswith("cvqc:sha256:")
    assert readback.status is CVQualityCorpusReadStatus.AVAILABLE
    assert readback.manifest == manifest


def test_corpus_reader_reports_missing_and_tampered_manifest(tmp_path):
    manifest = _corpus()
    path = tmp_path / "corpus.json"
    reader = SingleQualityCorpusManifestReader(
        corpus_ref=manifest.corpus_ref,
        path=path,
    )
    missing = reader.read_quality_corpus(manifest.corpus_ref)
    payload = manifest.to_dict()
    payload["cases"][0]["source_digest"] = "sha256:" + "f" * 64
    path.write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )
    tampered = reader.read_quality_corpus(manifest.corpus_ref)

    assert missing.status is CVQualityCorpusReadStatus.UNAVAILABLE
    assert missing.issue_codes == ("quality.corpus_manifest_unavailable",)
    assert tampered.status is CVQualityCorpusReadStatus.FAILED
    assert tampered.issue_codes == (
        "quality.corpus_manifest_integrity_failed",
    )


def test_corpus_manifest_rejects_duplicate_case_identity():
    manifest = _corpus()
    payload = manifest.to_dict()
    payload["cases"].append(dict(payload["cases"][0]))
    payload["corpus_ref"] = ""

    try:
        CVQualityCorpusManifest.from_mapping(payload)
    except ValueError as exc:
        assert "duplicate case refs" in str(exc)
    else:
        raise AssertionError("duplicate corpus case must be rejected")


def test_directory_corpus_artifact_verifier_streams_exact_digest(tmp_path):
    root = tmp_path / "corpus"
    path = root / "sources" / "case.json"
    payload = b"typed corpus case"
    path.parent.mkdir(parents=True)
    path.write_bytes(payload)
    expected = "sha256:" + hashlib.sha256(payload).hexdigest()
    verifier = DirectoryQualityCorpusArtifactVerifier(root)

    available = verifier.verify_quality_corpus_artifact(
        "sources/case.json",
        expected,
    )
    mismatch = verifier.verify_quality_corpus_artifact(
        "sources/case.json",
        "sha256:" + "f" * 64,
    )
    escape = verifier.verify_quality_corpus_artifact(
        "../outside",
        expected,
    )

    assert available.status is CVQualityCorpusArtifactStatus.AVAILABLE
    assert mismatch.status is CVQualityCorpusArtifactStatus.FAILED
    assert mismatch.issue_codes == (
        "quality.corpus_artifact_digest_mismatch",
    )
    assert escape.status is CVQualityCorpusArtifactStatus.FAILED
    assert escape.issue_codes == (
        "quality.corpus_artifact_ref_invalid",
    )
