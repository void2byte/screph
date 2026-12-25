from types import SimpleNamespace
from dataclasses import replace
import hashlib

import pytest

from screen_selector.cv.quality import (
    CVQualityBenchmarkEvaluationResult,
    CVQualityBenchmarkEvaluatorRegistry,
    CVQualityBenchmarkRunError,
    CVQualityBenchmarkRunner,
    CVQualityBenchmarkSpec,
    CVQualityBenchmarkState,
    CVQualityDecision,
    CVQualityEvaluationState,
    CVQualityMetricMeasurement,
    CVQualityMetricRegistry,
    CVQualityCorpusCase,
    CVQualityCorpusArtifactStatus,
    CVQualityCorpusArtifactVerification,
    CVQualityCorpusManifest,
    CVQualityCorpusPrivacyClass,
    CVQualityCorpusReadResult,
    CVQualityCorpusReadStatus,
    DirectoryQualityCorpusArtifactVerifier,
)
from screen_selector.cv.sequences.adapters.quality import (
    SequenceQualificationAdapter,
)
from screen_selector.cv.sequences.contracts import (
    SequencePresentationStatus,
)
from screen_selector.selector.persistence.quality_record_artifacts import (
    SelectorProjectQualityRecordReader,
    publish_project_quality_record,
)
from tests.test_cv_quality_registry import _registry_and_spec
from tests.test_cv_sequence_qualification import (
    _canonical_manifest,
    _linked,
    _record,
)


class _Evaluator:
    evaluator_ref = "quality.evaluator.synthetic.v1"

    def __init__(self, result=None, *, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def evaluate(self, spec, corpus, evidence_refs):
        self.calls.append((spec, corpus, evidence_refs))
        if self.error is not None:
            raise self.error
        return self.result


class _CorpusReader:
    def __init__(self, manifest):
        self.manifest = manifest

    def read_quality_corpus(self, corpus_ref):
        if corpus_ref != self.manifest.corpus_ref:
            return CVQualityCorpusReadResult(
                status=CVQualityCorpusReadStatus.UNAVAILABLE,
                requested_ref=corpus_ref,
                issue_codes=("quality.corpus_not_bound",),
            )
        return CVQualityCorpusReadResult(
            status=CVQualityCorpusReadStatus.AVAILABLE,
            requested_ref=corpus_ref,
            manifest=self.manifest,
        )


class _ArtifactVerifier:
    def verify_quality_corpus_artifact(
        self,
        artifact_ref,
        expected_digest,
    ):
        return CVQualityCorpusArtifactVerification(
            status=CVQualityCorpusArtifactStatus.AVAILABLE,
            artifact_ref=artifact_ref,
            expected_digest=expected_digest,
            actual_digest=expected_digest,
        )


def _corpus():
    return CVQualityCorpusManifest(
        dataset_revision_ref="dataset.synthetic.v1",
        annotation_guide_ref="guide.synthetic.motion.v1",
        license_refs=("license.synthetic.internal.v1",),
        privacy_classification=CVQualityCorpusPrivacyClass.INTERNAL,
        cases=(
            CVQualityCorpusCase(
                case_ref="case.motion.translation.001",
                source_artifact_ref="sources/case-001.json",
                source_digest="sha256:" + "1" * 64,
                ground_truth_artifact_ref="ground-truth/case-001.json",
                ground_truth_digest="sha256:" + "2" * 64,
                slice_refs=("dataset.synthetic.v1/pair",),
                annotation_revision_ref="annotations.synthetic.motion.v1",
            ),
            CVQualityCorpusCase(
                case_ref="case.motion.translation.002",
                source_artifact_ref="sources/case-002.json",
                source_digest="sha256:" + "3" * 64,
                ground_truth_artifact_ref="ground-truth/case-002.json",
                ground_truth_digest="sha256:" + "4" * 64,
                slice_refs=("dataset.synthetic.v1/pair",),
                annotation_revision_ref="annotations.synthetic.motion.v1",
            ),
        ),
    )


def _benchmark_spec(evaluation_spec, corpus=None):
    corpus = corpus or _corpus()
    return CVQualityBenchmarkSpec(
        evaluation_spec=evaluation_spec,
        corpus_manifest_ref=corpus.corpus_ref,
        case_refs=(
            "case.motion.translation.001",
            "case.motion.translation.002",
        ),
        annotation_revision_refs=(
            "annotations.synthetic.motion.v1",
        ),
        evaluator_ref="quality.evaluator.synthetic.v1",
        deterministic_seed=41,
        repeat_count=2,
    )


def _measurement(*, value=0.2, unit="px"):
    return CVQualityMetricMeasurement(
        metric_ref="metric.motion.endpoint_error.v1",
        dataset_revision_ref="dataset.synthetic.v1",
        dataset_slice_ref="dataset.synthetic.v1/pair",
        value=value,
        unit=unit,
        sample_count=20,
    )


def _run(runner, source, spec):
    return runner.run(
        source,
        spec,
        valid_until_utc="2027-07-29T11:00:00Z",
        code_identity_ref="commit:reviewed",
        build_manifest_ref="build:full",
        environment_profile_ref="environment:reference",
        settings_snapshot_ref="settings:exact",
        reviewer_refs=("reviewer:cv-owner",),
    )


def _runner(registry, evaluator, corpus, *, clock=None):
    evaluator_registry = CVQualityBenchmarkEvaluatorRegistry().with_evaluator(
        evaluator,
        evaluator_ref="quality.evaluator.synthetic.v1",
        implementation_ref="implementation.synthetic.v1",
        deterministic=True,
        network_access=False,
    )
    return CVQualityBenchmarkRunner(
        registry,
        evaluator_registry,
        _CorpusReader(corpus),
        _ArtifactVerifier(),
        clock=clock,
    )


def test_benchmark_spec_is_content_addressed_and_strict_roundtrip():
    source = _record(
        _canonical_manifest(),
        state="not_evaluated",
    )
    _registry, evaluation_spec = _registry_and_spec(source)
    spec = _benchmark_spec(evaluation_spec)

    decoded = CVQualityBenchmarkSpec.from_mapping(spec.to_dict())

    assert decoded == spec
    assert spec.benchmark_ref.startswith("cvqb:sha256:")
    assert spec.network_policy == "deny"


def test_headless_runner_thresholds_and_publishes_sequence_ready_record(
    tmp_path,
):
    manifest = _canonical_manifest()
    source = _record(manifest, state="not_evaluated")
    registry, evaluation_spec = _registry_and_spec(source)
    corpus = _corpus()
    spec = _benchmark_spec(evaluation_spec, corpus)
    evaluator = _Evaluator(
        CVQualityBenchmarkEvaluationResult(
            state=CVQualityBenchmarkState.COMPLETE,
            measurements=(_measurement(),),
        )
    )
    runner = _runner(
        registry,
        evaluator,
        corpus,
        clock=lambda: "2026-07-29T11:00:00Z",
    )

    reviewed = _run(runner, source, spec)
    data_manager = SimpleNamespace(
        current_project_dir=str(tmp_path),
        current_artifact_root_rel="project_artifacts",
    )
    publish_project_quality_record(data_manager, reviewed)
    projection = SequenceQualificationAdapter(
        SelectorProjectQualityRecordReader(data_manager),
        clock=lambda: "2026-08-01T00:00:00Z",
    ).project(_linked(manifest, reviewed))

    assert reviewed.assessment.evaluation_state is (
        CVQualityEvaluationState.COMPLETE
    )
    assert reviewed.assessment.decision is CVQualityDecision.PASS
    assert reviewed.supersedes_record_ref == source.record_ref
    assert projection.status is SequencePresentationStatus.READY
    assert len(evaluator.calls) == 1


def test_headless_runner_verifies_selected_corpus_artifacts_before_evaluator(
    tmp_path,
):
    manifest = _canonical_manifest()
    source = _record(manifest, state="not_evaluated")
    registry, evaluation_spec = _registry_and_spec(source)
    corpus = _corpus()
    root = tmp_path / "corpus"
    cases = []
    for index, case in enumerate(corpus.cases):
        source_payload = f"source-{index}".encode("utf-8")
        truth_payload = f"truth-{index}".encode("utf-8")
        source_path = root / case.source_artifact_ref
        truth_path = root / case.ground_truth_artifact_ref
        source_path.parent.mkdir(parents=True, exist_ok=True)
        truth_path.parent.mkdir(parents=True, exist_ok=True)
        source_path.write_bytes(source_payload)
        truth_path.write_bytes(truth_payload)
        cases.append(
            replace(
                case,
                source_digest="sha256:" + hashlib.sha256(
                    source_payload
                ).hexdigest(),
                ground_truth_digest="sha256:" + hashlib.sha256(
                    truth_payload
                ).hexdigest(),
            )
        )
    corpus = replace(corpus, cases=tuple(cases), corpus_ref="")
    spec = _benchmark_spec(evaluation_spec, corpus)
    evaluator = _Evaluator(
        CVQualityBenchmarkEvaluationResult(
            state=CVQualityBenchmarkState.COMPLETE,
            measurements=(_measurement(),),
        )
    )
    runner = CVQualityBenchmarkRunner(
        registry,
        CVQualityBenchmarkEvaluatorRegistry().with_evaluator(
            evaluator,
            evaluator_ref="quality.evaluator.synthetic.v1",
            implementation_ref="implementation.synthetic.v1",
            deterministic=True,
            network_access=False,
        ),
        _CorpusReader(corpus),
        DirectoryQualityCorpusArtifactVerifier(root),
        clock=lambda: "2026-07-29T11:00:00Z",
    )

    reviewed = _run(runner, source, spec)

    assert reviewed.assessment.decision is CVQualityDecision.PASS
    assert len(evaluator.calls) == 1


def test_headless_runner_separates_infrastructure_failure_from_quality_fail():
    source = _record(
        _canonical_manifest(),
        state="not_evaluated",
    )
    registry, evaluation_spec = _registry_and_spec(source)
    corpus = _corpus()
    spec = _benchmark_spec(evaluation_spec, corpus)
    infrastructure = _runner(
        registry,
        _Evaluator(error=RuntimeError("worker unavailable")),
        corpus,
        clock=lambda: "2026-07-29T11:00:00Z",
    )
    algorithm = _runner(
        registry,
        _Evaluator(
            CVQualityBenchmarkEvaluationResult(
                state=CVQualityBenchmarkState.COMPLETE,
                measurements=(_measurement(value=1.2),),
            )
        ),
        corpus,
        clock=lambda: "2026-07-29T11:00:00Z",
    )

    failed_run = _run(infrastructure, source, spec)
    quality_fail = _run(algorithm, source, spec)

    assert failed_run.assessment.evaluation_state is (
        CVQualityEvaluationState.FAILED
    )
    assert failed_run.assessment.decision is (
        CVQualityDecision.NOT_EVALUATED
    )
    assert failed_run.assessment.issue_codes == (
        "quality.benchmark_infrastructure_error",
    )
    assert quality_fail.assessment.evaluation_state is (
        CVQualityEvaluationState.COMPLETE
    )
    assert quality_fail.assessment.decision is CVQualityDecision.FAIL


def test_headless_runner_fails_closed_without_registered_metric():
    source = _record(
        _canonical_manifest(),
        state="not_evaluated",
    )
    _registry, evaluation_spec = _registry_and_spec(source)
    corpus = _corpus()
    spec = _benchmark_spec(evaluation_spec, corpus)
    runner = _runner(
        CVQualityMetricRegistry(),
        _Evaluator(
            CVQualityBenchmarkEvaluationResult(
                state=CVQualityBenchmarkState.COMPLETE,
                measurements=(_measurement(),),
            )
        ),
        corpus,
    )

    with pytest.raises(CVQualityBenchmarkRunError) as caught:
        _run(runner, source, spec)

    assert caught.value.issue_codes == (
        "quality.metric_definition_unavailable",
    )


def test_headless_runner_records_measurement_contract_failure():
    source = _record(
        _canonical_manifest(),
        state="not_evaluated",
    )
    registry, evaluation_spec = _registry_and_spec(source)
    corpus = _corpus()
    spec = _benchmark_spec(evaluation_spec, corpus)
    runner = _runner(
        registry,
        _Evaluator(
            CVQualityBenchmarkEvaluationResult(
                state=CVQualityBenchmarkState.COMPLETE,
                measurements=(_measurement(unit="meters"),),
            )
        ),
        corpus,
        clock=lambda: "2026-07-29T11:00:00Z",
    )

    reviewed = _run(runner, source, spec)

    assert reviewed.assessment.evaluation_state is (
        CVQualityEvaluationState.FAILED
    )
    assert reviewed.assessment.issue_codes == (
        "quality.benchmark_measurement_contract_failed",
    )


def test_headless_runner_rejects_unregistered_evaluator():
    source = _record(
        _canonical_manifest(),
        state="not_evaluated",
    )
    registry, evaluation_spec = _registry_and_spec(source)
    corpus = _corpus()
    spec = _benchmark_spec(evaluation_spec, corpus)
    runner = CVQualityBenchmarkRunner(
        registry,
        CVQualityBenchmarkEvaluatorRegistry(),
        _CorpusReader(corpus),
        _ArtifactVerifier(),
    )

    with pytest.raises(CVQualityBenchmarkRunError) as caught:
        _run(runner, source, spec)

    assert caught.value.issue_codes == (
        "quality.benchmark_evaluator_unavailable",
    )


def test_headless_runner_rejects_network_enabled_evaluator():
    source = _record(
        _canonical_manifest(),
        state="not_evaluated",
    )
    registry, evaluation_spec = _registry_and_spec(source)
    corpus = _corpus()
    spec = _benchmark_spec(evaluation_spec, corpus)
    evaluator = _Evaluator(
        CVQualityBenchmarkEvaluationResult(
            state=CVQualityBenchmarkState.COMPLETE,
            measurements=(_measurement(),),
        )
    )
    evaluator_registry = CVQualityBenchmarkEvaluatorRegistry().with_evaluator(
        evaluator,
        evaluator_ref="quality.evaluator.synthetic.v1",
        implementation_ref="implementation.networked.v1",
        deterministic=True,
        network_access=True,
    )
    runner = CVQualityBenchmarkRunner(
        registry,
        evaluator_registry,
        _CorpusReader(corpus),
        _ArtifactVerifier(),
    )

    with pytest.raises(CVQualityBenchmarkRunError) as caught:
        _run(runner, source, spec)

    assert caught.value.issue_codes == (
        "quality.benchmark_network_policy_violation",
    )
    assert evaluator.calls == []


def test_headless_runner_rejects_nondeterministic_evaluator():
    source = _record(
        _canonical_manifest(),
        state="not_evaluated",
    )
    registry, evaluation_spec = _registry_and_spec(source)
    corpus = _corpus()
    spec = _benchmark_spec(evaluation_spec, corpus)
    evaluator = _Evaluator(
        CVQualityBenchmarkEvaluationResult(
            state=CVQualityBenchmarkState.COMPLETE,
            measurements=(_measurement(),),
        )
    )
    evaluator_registry = CVQualityBenchmarkEvaluatorRegistry().with_evaluator(
        evaluator,
        evaluator_ref="quality.evaluator.synthetic.v1",
        implementation_ref="implementation.random.v1",
        deterministic=False,
        network_access=False,
    )
    runner = CVQualityBenchmarkRunner(
        registry,
        evaluator_registry,
        _CorpusReader(corpus),
        _ArtifactVerifier(),
    )

    with pytest.raises(CVQualityBenchmarkRunError) as caught:
        _run(runner, source, spec)

    assert caught.value.issue_codes == (
        "quality.benchmark_evaluator_nondeterministic",
    )
    assert evaluator.calls == []


def test_headless_runner_rejects_case_not_bound_to_corpus():
    source = _record(
        _canonical_manifest(),
        state="not_evaluated",
    )
    registry, evaluation_spec = _registry_and_spec(source)
    corpus = _corpus()
    spec = CVQualityBenchmarkSpec(
        evaluation_spec=evaluation_spec,
        corpus_manifest_ref=corpus.corpus_ref,
        case_refs=("case.motion.missing",),
        annotation_revision_refs=("annotations.synthetic.motion.v1",),
        evaluator_ref="quality.evaluator.synthetic.v1",
        deterministic_seed=41,
    )
    runner = _runner(
        registry,
        _Evaluator(
            CVQualityBenchmarkEvaluationResult(
                state=CVQualityBenchmarkState.COMPLETE,
                measurements=(_measurement(),),
            )
        ),
        corpus,
    )

    with pytest.raises(CVQualityBenchmarkRunError) as caught:
        _run(runner, source, spec)

    assert caught.value.issue_codes == (
        "quality.benchmark_corpus_identity_mismatch",
    )
