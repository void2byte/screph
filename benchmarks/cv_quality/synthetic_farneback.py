"""Owner-registered Farneback AEE evaluator for the Plan 40C corpus.

The module is deliberately outside ``screen_selector.cv.quality``: that
package contains Qt-free contracts and must not own an OpenCV execution
dependency.  This evaluator is an explicit benchmark adapter over the
existing synthetic fixture owner and the provider-owned dense-flow seam.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np

from screen_selector.cv.performance_profiles import (
    CVPerformanceEnvironmentRecord,
    CVPerformanceHostProfile,
    CVPerformanceWorkloadProfile,
)
from screen_selector.cv.performance_qualification import (
    CVPerformanceEnvironmentQualificationRecord,
)
from screen_selector.cv.quality.benchmark import (
    CVQualityBaselineStatus,
    CVQualityBenchmarkBaseline,
    CVQualityBenchmarkEvaluationResult,
    CVQualityBenchmarkEvaluatorRegistry,
    CVQualityBenchmarkRunner,
    CVQualityBenchmarkSpec,
    CVQualityBenchmarkState,
    CVQualityMetricMeasurement,
)
from screen_selector.cv.quality.farneback_preview import (
    AVERAGE_ENDPOINT_ERROR_METRIC_REF,
    AVERAGE_ENDPOINT_ERROR_UNIT,
    GENERAL_VIDEO_FILE_FARNEBACK_OUTPUT_KIND,
    GENERAL_VIDEO_FILE_FARNEBACK_PROVIDER_REF,
    build_general_video_file_farneback_preview_quality_vertical,
    measure_average_endpoint_error,
)
from screen_selector.cv.quality.contracts import CVQualityQualificationRecord
from screen_selector.cv.quality.corpus import (
    DirectoryQualityCorpusArtifactVerifier,
    SingleQualityCorpusManifestReader,
)
from screen_selector.cv.quality.synthetic_corpus import (
    SYNTHETIC_AFFINE_ANNOTATION_REVISION_REF,
    SYNTHETIC_AFFINE_DATASET_REVISION_REF,
    build_synthetic_affine_corpus_source,
)
from screen_selector.cv.quality.registry import (
    CVQualityEvaluationSpec,
    CVQualityMetricDirection,
    CVQualityThresholdProfile,
)
from screen_selector.cv.temporal.processors.optical_flow import (
    compute_farneback_dense_flow,
)
from tests.cv_fixtures.affine_sequences import AffineFixture2D

from .synthetic_affine import materialize_synthetic_affine_fixture
from .synthetic_dev_reference import (
    SYNTHETIC_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE,
    SYNTHETIC_DEV_REFERENCE_BUILD_PROFILE,
    SyntheticDevReferenceEnvironmentPolicy,
    build_synthetic_dev_reference_environment_observation,
    issue_synthetic_dev_reference_environment_qualification,
    synthetic_dev_reference_settings_digest,
    synthetic_opencv_numpy_runtime_identity_refs,
    validate_synthetic_dev_reference_environment,
    validate_synthetic_dev_reference_evaluation_binding,
)


SYNTHETIC_FARNEBACK_EVALUATOR_REF = (
    "quality.evaluator.synthetic.affine_farneback_aee.v1"
)
SYNTHETIC_FARNEBACK_IMPLEMENTATION_REF = (
    "implementation.synthetic.affine_farneback_dense_flow.v1"
)
SYNTHETIC_FARNEBACK_EVALUATION_PROTOCOL_REF = (
    "protocol.motion.average_endpoint_error.valid_pixels.v1"
)
SYNTHETIC_FARNEBACK_PREVIEW_ENVIRONMENT_PROFILE_REF = (
    "environment.synthetic.windows_source.opencv_builtin_cpu.farneback."
    "preview_non_release_non_ci.v1"
)
SYNTHETIC_FARNEBACK_PREVIEW_THRESHOLD_REF_PREFIX = (
    "threshold.motion.farneback.synthetic_preview.non_release_non_ci.v1"
)
SYNTHETIC_FARNEBACK_PREVIEW_CASE_REFS = (
    "affine-golden-translation-7301",
    "affine-golden-translation-7302",
    "affine-representative-euclidean-7311",
    "affine-representative-affine-7312",
)
SYNTHETIC_FARNEBACK_PREVIEW_DATASET_SLICE_REF = (
    f"{SYNTHETIC_AFFINE_DATASET_REVISION_REF}/selected"
)
SYNTHETIC_FARNEBACK_PREVIEW_PASS_REGRESSION_FACTOR = 1.20
SYNTHETIC_FARNEBACK_PREVIEW_WARN_REGRESSION_FACTOR = 1.50
SYNTHETIC_FARNEBACK_DEV_REFERENCE_WORKLOAD_ID = (
    "farneback-synthetic-affine-dev-reference-v1"
)
SYNTHETIC_FARNEBACK_DEV_REFERENCE_CAPABILITY_KEY = (
    "cv.surface:sha256:41d8c7c1e50923a95c1f94ad816d0615"
    "1ae8f8962f0258c3f836469a1c87c828"
)
SYNTHETIC_FARNEBACK_DEV_REFERENCE_FIXTURE_ID = (
    "quality-synthetic-affine-farneback-preview-v1"
)
SYNTHETIC_FARNEBACK_DEV_REFERENCE_QUALIFICATION_POLICY_REF = (
    "policy.performance.environment.synthetic_farneback."
    "dev_reference_accuracy_only.v1"
)
SYNTHETIC_FARNEBACK_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE = (
    SYNTHETIC_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE
)
SYNTHETIC_FARNEBACK_DEV_REFERENCE_BUILD_PROFILE = (
    SYNTHETIC_DEV_REFERENCE_BUILD_PROFILE
)
def build_synthetic_farneback_preview_benchmark_spec(
    capability_key: str,
    *,
    threshold_profile_ref: str = "",
) -> CVQualityBenchmarkSpec:
    """Build the exact 40C/40D synthetic preview benchmark identity."""

    corpus = build_synthetic_affine_corpus_source()
    selected = (
        *corpus.golden_case_refs,
        *corpus.representative_case_refs,
    )
    if selected != SYNTHETIC_FARNEBACK_PREVIEW_CASE_REFS:
        raise ValueError("synthetic Farneback preview case identity drifted.")
    return CVQualityBenchmarkSpec(
        evaluation_spec=CVQualityEvaluationSpec(
            capability_key=capability_key,
            evaluation_protocol_ref=(
                SYNTHETIC_FARNEBACK_EVALUATION_PROTOCOL_REF
            ),
            dataset_revision_refs=(
                SYNTHETIC_AFFINE_DATASET_REVISION_REF,
            ),
            metric_refs=(AVERAGE_ENDPOINT_ERROR_METRIC_REF,),
            threshold_profile_ref=threshold_profile_ref,
        ),
        corpus_manifest_ref=corpus.manifest.corpus_ref,
        case_refs=SYNTHETIC_FARNEBACK_PREVIEW_CASE_REFS,
        annotation_revision_refs=(
            SYNTHETIC_AFFINE_ANNOTATION_REVISION_REF,
        ),
        evaluator_ref=SYNTHETIC_FARNEBACK_EVALUATOR_REF,
        deterministic_seed=40_301,
        repeat_count=2,
        network_policy="deny",
    )


def build_synthetic_farneback_dev_reference_workload_profile(
    capability_key: str,
) -> CVPerformanceWorkloadProfile:
    """Build the one Plan 42 workload bound to the 40D benchmark identity."""

    spec = build_synthetic_farneback_preview_benchmark_spec(capability_key)
    runtime_parameters = {
        "backend_profile": "opencv.builtin.cpu",
        "device": "cpu",
        "evaluator_ref": SYNTHETIC_FARNEBACK_EVALUATOR_REF,
        "model_assets": "none",
        "network_policy": "deny",
        "output_kind": GENERAL_VIDEO_FILE_FARNEBACK_OUTPUT_KIND,
        "provider_ref": GENERAL_VIDEO_FILE_FARNEBACK_PROVIDER_REF,
    }
    return CVPerformanceWorkloadProfile(
        workload_id=SYNTHETIC_FARNEBACK_DEV_REFERENCE_WORKLOAD_ID,
        revision="1",
        family="temporal_video",
        capability_id=capability_key,
        fixture_id=SYNTHETIC_FARNEBACK_DEV_REFERENCE_FIXTURE_ID,
        fixture_digest=(
            "sha256:" + spec.benchmark_ref.rsplit(":", 1)[-1]
        ),
        procedure_state="warm",
        warmup_iterations=1,
        sample_count=spec.repeat_count,
        concurrency=1,
        settings_digest=synthetic_dev_reference_settings_digest(
            runtime_parameters
        ),
        seed=spec.deterministic_seed,
        workload_parameters={
            "annotation_revision_ref": (
                SYNTHETIC_AFFINE_ANNOTATION_REVISION_REF
            ),
            "case_count": len(spec.case_refs),
            "dataset_revision_ref": SYNTHETIC_AFFINE_DATASET_REVISION_REF,
            "evaluation_protocol_ref": (
                SYNTHETIC_FARNEBACK_EVALUATION_PROTOCOL_REF
            ),
            "repeat_count": spec.repeat_count,
        },
        runtime_parameters=runtime_parameters,
    )


def build_synthetic_farneback_dev_reference_environment_observation(
    host_profile: CVPerformanceHostProfile,
    temporal_provider_registry: object,
    *,
    record_id: str,
    captured_at_utc: str,
    build_profile_manifest_bytes: bytes,
) -> CVPerformanceEnvironmentRecord:
    """Bind one host observation to the exact Farneback DEV workload."""

    vertical = build_general_video_file_farneback_preview_quality_vertical(
        temporal_provider_registry
    )
    return build_synthetic_dev_reference_environment_observation(
        _farneback_dev_reference_policy(),
        host_profile,
        vertical.capability_key,
        record_id=record_id,
        captured_at_utc=captured_at_utc,
        build_profile_manifest_bytes=build_profile_manifest_bytes,
    )


def build_synthetic_farneback_preview_threshold_profile(
    baseline: CVQualityBenchmarkBaseline,
) -> CVQualityThresholdProfile:
    """Derive a synthetic-only preview threshold from one exact observation.

    The returned profile is deliberately labelled non-release/non-CI and is
    not installed in any default registry.  A production or release profile
    requires a separate owner approval and contract.
    """

    if not isinstance(baseline, CVQualityBenchmarkBaseline):
        raise TypeError("baseline must be a typed quality baseline.")
    if baseline.status is not CVQualityBaselineStatus.OBSERVED_UNAPPROVED:
        raise ValueError("synthetic preview threshold needs an observation.")
    if (
        baseline.environment_profile_ref
        != SYNTHETIC_FARNEBACK_PREVIEW_ENVIRONMENT_PROFILE_REF
    ):
        raise ValueError(
            "synthetic preview threshold environment identity mismatch."
        )
    expected = build_synthetic_farneback_preview_benchmark_spec(
        baseline.capability_key
    )
    expected_identity = (
        expected.benchmark_ref,
        expected.evaluation_spec.capability_key,
        expected.evaluation_spec.evaluation_protocol_ref,
        expected.corpus_manifest_ref,
        expected.evaluator_ref,
        expected.evaluation_spec.metric_refs[0],
        expected.evaluation_spec.dataset_revision_refs[0],
        SYNTHETIC_FARNEBACK_PREVIEW_DATASET_SLICE_REF,
        AVERAGE_ENDPOINT_ERROR_UNIT,
    )
    baseline_identity = (
        baseline.benchmark_ref,
        baseline.capability_key,
        baseline.evaluation_protocol_ref,
        baseline.corpus_manifest_ref,
        baseline.evaluator_ref,
        baseline.metric_ref,
        baseline.dataset_revision_ref,
        baseline.dataset_slice_ref,
        baseline.unit,
    )
    if baseline_identity != expected_identity:
        raise ValueError(
            "synthetic preview threshold baseline identity mismatch."
        )
    if baseline.value <= 0.0:
        raise ValueError(
            "synthetic preview threshold needs a positive measured AEE."
        )
    baseline_digest = baseline.baseline_ref.rsplit(":", 1)[-1]
    return CVQualityThresholdProfile(
        threshold_ref=(
            f"{SYNTHETIC_FARNEBACK_PREVIEW_THRESHOLD_REF_PREFIX}."
            f"{baseline_digest[:16]}"
        ),
        metric_ref=AVERAGE_ENDPOINT_ERROR_METRIC_REF,
        unit=AVERAGE_ENDPOINT_ERROR_UNIT,
        direction=CVQualityMetricDirection.LOWER_IS_BETTER,
        pass_limit=(
            baseline.value
            * SYNTHETIC_FARNEBACK_PREVIEW_PASS_REGRESSION_FACTOR
        ),
        warn_limit=(
            baseline.value
            * SYNTHETIC_FARNEBACK_PREVIEW_WARN_REGRESSION_FACTOR
        ),
        profile_revision=(
            "threshold_revision.motion.farneback.synthetic_preview."
            f"non_release_non_ci.v1@{baseline.baseline_ref}"
        ),
    )


def run_synthetic_farneback_preview_nonrelease_evaluation(
    source_record: CVQualityQualificationRecord,
    baseline: CVQualityBenchmarkBaseline,
    temporal_provider_registry: object,
    artifact_root: str | Path,
    *,
    code_identity_ref: str,
    build_manifest_ref: str,
    settings_snapshot_ref: str,
    reviewer_refs: Iterable[str],
    valid_until_utc: str = "",
    model_manifest_refs: Iterable[str] = (),
    clock: Callable[[], str] | None = None,
) -> CVQualityQualificationRecord:
    """Run the exact synthetic preview profile without an environment input.

    This is the bounded non-release/non-CI composition for 40D.  It deliberately
    owns neither persistence nor promotion and cannot be configured with a
    production environment ref.
    """

    profile = build_synthetic_farneback_preview_threshold_profile(baseline)
    vertical = build_general_video_file_farneback_preview_quality_vertical(
        temporal_provider_registry,
        threshold_profile=profile,
    )
    corpus = build_synthetic_affine_corpus_source().manifest
    root = Path(artifact_root).resolve()
    runner = CVQualityBenchmarkRunner(
        vertical.metric_registry,
        build_synthetic_farneback_evaluator_registry(root),
        SingleQualityCorpusManifestReader(
            corpus.corpus_ref,
            root / "corpus.json",
        ),
        DirectoryQualityCorpusArtifactVerifier(root),
        clock=clock,
    )
    spec = build_synthetic_farneback_preview_benchmark_spec(
        vertical.capability_key,
        threshold_profile_ref=profile.threshold_ref,
    )
    record = runner.run(
        source_record,
        spec,
        valid_until_utc=valid_until_utc,
        code_identity_ref=code_identity_ref,
        build_manifest_ref=build_manifest_ref,
        environment_profile_ref=(
            SYNTHETIC_FARNEBACK_PREVIEW_ENVIRONMENT_PROFILE_REF
        ),
        model_manifest_refs=model_manifest_refs,
        settings_snapshot_ref=settings_snapshot_ref,
        reviewer_refs=reviewer_refs,
    )
    if (
        record.environment_profile_ref
        != SYNTHETIC_FARNEBACK_PREVIEW_ENVIRONMENT_PROFILE_REF
        or record.assessment.threshold_profile_ref != profile.threshold_ref
    ):
        raise RuntimeError(
            "synthetic preview evaluation scope contract was not preserved."
        )
    return record


def synthetic_farneback_runtime_identity_refs() -> tuple[str, ...]:
    """Return the exact numerical runtime identities used by the evaluator."""

    return synthetic_opencv_numpy_runtime_identity_refs()


def _farneback_dev_reference_policy(
) -> SyntheticDevReferenceEnvironmentPolicy:
    return SyntheticDevReferenceEnvironmentPolicy(
        label="Farneback",
        capability_key=SYNTHETIC_FARNEBACK_DEV_REFERENCE_CAPABILITY_KEY,
        environment_profile_ref=(
            SYNTHETIC_FARNEBACK_PREVIEW_ENVIRONMENT_PROFILE_REF
        ),
        qualification_policy_ref=(
            SYNTHETIC_FARNEBACK_DEV_REFERENCE_QUALIFICATION_POLICY_REF
        ),
        workload_builder=(
            build_synthetic_farneback_dev_reference_workload_profile
        ),
        runtime_identity_refs=synthetic_farneback_runtime_identity_refs(),
        build_profile=SYNTHETIC_FARNEBACK_DEV_REFERENCE_BUILD_PROFILE,
        background_load_profile=(
            SYNTHETIC_FARNEBACK_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE
        ),
    )


def issue_synthetic_farneback_dev_reference_environment_qualification(
    environment: CVPerformanceEnvironmentRecord,
    *,
    build_profile_manifest_bytes: bytes,
    issued_at_utc: str,
    valid_from_utc: str,
    valid_until_utc: str,
    owner_ref: str,
    reviewer_refs: Iterable[str],
    supersedes_record_ref: str = "",
) -> CVPerformanceEnvironmentQualificationRecord:
    """Approve one clean, controlled observation as DEV accuracy reference."""

    return issue_synthetic_dev_reference_environment_qualification(
        _farneback_dev_reference_policy(),
        environment,
        build_profile_manifest_bytes=build_profile_manifest_bytes,
        issued_at_utc=issued_at_utc,
        valid_from_utc=valid_from_utc,
        valid_until_utc=valid_until_utc,
        owner_ref=owner_ref,
        reviewer_refs=reviewer_refs,
        supersedes_record_ref=supersedes_record_ref,
    )


def validate_synthetic_farneback_dev_reference_environment(
    environment: CVPerformanceEnvironmentRecord,
    qualification: CVPerformanceEnvironmentQualificationRecord,
    *,
    build_profile_manifest_bytes: bytes,
    at_utc: str,
) -> None:
    """Require a current exact DEV-only Farneback environment attestation."""

    validate_synthetic_dev_reference_environment(
        _farneback_dev_reference_policy(),
        environment,
        qualification,
        build_profile_manifest_bytes=build_profile_manifest_bytes,
        at_utc=at_utc,
    )


def run_synthetic_farneback_dev_reference_evaluation(
    source_record: CVQualityQualificationRecord,
    baseline: CVQualityBenchmarkBaseline,
    environment: CVPerformanceEnvironmentRecord,
    environment_qualification: (
        CVPerformanceEnvironmentQualificationRecord
    ),
    temporal_provider_registry: object,
    artifact_root: str | Path,
    *,
    build_profile_manifest_bytes: bytes,
    evaluated_at_utc: str,
    code_identity_ref: str,
    build_manifest_ref: str,
    settings_snapshot_ref: str,
    reviewer_refs: Iterable[str],
    valid_until_utc: str = "",
    model_manifest_refs: Iterable[str] = (),
    clock: Callable[[], str] | None = None,
) -> CVQualityQualificationRecord:
    """Run 40D only after current Plan 42 DEV-reference validation."""

    validate_synthetic_dev_reference_evaluation_binding(
        _farneback_dev_reference_policy(),
        environment,
        environment_qualification,
        baseline,
        build_profile_manifest_bytes=build_profile_manifest_bytes,
        evaluated_at_utc=evaluated_at_utc,
        source_capability_key=source_record.capability_key,
        code_identity_ref=code_identity_ref,
        build_manifest_ref=build_manifest_ref,
        settings_snapshot_ref=settings_snapshot_ref,
    )
    reviewed = run_synthetic_farneback_preview_nonrelease_evaluation(
        source_record,
        baseline,
        temporal_provider_registry,
        artifact_root,
        code_identity_ref=code_identity_ref,
        build_manifest_ref=build_manifest_ref,
        settings_snapshot_ref=settings_snapshot_ref,
        reviewer_refs=reviewer_refs,
        valid_until_utc=valid_until_utc,
        model_manifest_refs=model_manifest_refs,
        clock=clock,
    )
    return replace(
        reviewed,
        environment_qualification_ref=environment_qualification.record_ref,
        record_ref="",
    )


def _ground_truth_flow(
    fixture: AffineFixture2D,
) -> tuple[np.ndarray, np.ndarray]:
    width, height = fixture.size
    y_coords, x_coords = np.mgrid[0:height, 0:width]
    coordinates = np.stack(
        (
            x_coords.astype(np.float64),
            y_coords.astype(np.float64),
            np.ones((height, width), dtype=np.float64),
        ),
        axis=-1,
    )
    mapped = coordinates @ fixture.matrix.T
    mapped_xy = mapped[..., :2] / mapped[..., 2:3]
    source_xy = coordinates[..., :2]
    valid = (
        (mapped_xy[..., 0] >= 0.0)
        & (mapped_xy[..., 0] <= float(width - 1))
        & (mapped_xy[..., 1] >= 0.0)
        & (mapped_xy[..., 1] <= float(height - 1))
    )
    occlusion = fixture.params.get("occlusion")
    if isinstance(occlusion, (list, tuple)) and len(occlusion) == 4:
        x0, y0, x1, y1 = (float(item) for item in occlusion)
        valid &= ~(
            (mapped_xy[..., 0] >= x0)
            & (mapped_xy[..., 0] < x1)
            & (mapped_xy[..., 1] >= y0)
            & (mapped_xy[..., 1] < y1)
        )
    return mapped_xy - source_xy, np.asarray(valid, dtype=np.bool_)


class SyntheticFarnebackAeeEvaluator:
    """Deterministic evaluator over explicit synthetic artifact bytes."""

    def __init__(self, artifact_root: str | Path) -> None:
        self._artifact_root = Path(artifact_root).resolve()

    def evaluate(
        self,
        spec: CVQualityBenchmarkSpec,
        corpus,
        evidence_refs,
    ) -> CVQualityBenchmarkEvaluationResult:
        del evidence_refs
        if spec.evaluator_ref != SYNTHETIC_FARNEBACK_EVALUATOR_REF:
            raise ValueError("synthetic Farneback evaluator ref mismatch.")
        if spec.evaluation_spec.metric_refs != (
            AVERAGE_ENDPOINT_ERROR_METRIC_REF,
        ):
            raise ValueError("synthetic Farneback evaluator metric mismatch.")
        repeats = tuple(
            self._measure_once(spec, corpus)
            for _index in range(spec.repeat_count)
        )
        aggregate = repeats[0]
        if any(item != aggregate for item in repeats[1:]):
            return CVQualityBenchmarkEvaluationResult(
                state=CVQualityBenchmarkState.FAILED,
                issue_codes=("quality.benchmark_repeat_drift",),
            )
        return CVQualityBenchmarkEvaluationResult(
            state=CVQualityBenchmarkState.COMPLETE,
            measurements=(aggregate,),
        )

    def _measure_once(
        self,
        spec: CVQualityBenchmarkSpec,
        corpus,
    ) -> CVQualityMetricMeasurement:
        measurements: list[CVQualityMetricMeasurement] = []
        case_map = {item.case_ref: item for item in corpus.cases}
        for case_ref in spec.case_refs:
            case = case_map.get(case_ref)
            if case is None:
                raise ValueError("synthetic benchmark case is unavailable.")
            fixture = materialize_synthetic_affine_fixture(
                self._artifact_root,
                case,
            )
            source_gray = cv2.cvtColor(
                fixture.source_image,
                cv2.COLOR_BGR2GRAY,
            )
            target_gray = cv2.cvtColor(
                fixture.target_image,
                cv2.COLOR_BGR2GRAY,
            )
            predicted = compute_farneback_dense_flow(
                source_gray,
                target_gray,
            )
            ground_truth, valid = _ground_truth_flow(fixture)
            measurements.append(
                measure_average_endpoint_error(
                    predicted,
                    ground_truth,
                    valid_mask=valid,
                    dataset_revision_ref=corpus.dataset_revision_ref,
                    dataset_slice_ref=(
                        f"{corpus.dataset_revision_ref}/selected"
                    ),
                )
            )
        if not measurements:
            raise ValueError("synthetic benchmark selected no cases.")
        total_samples = sum(item.sample_count for item in measurements)
        return CVQualityMetricMeasurement(
            metric_ref=AVERAGE_ENDPOINT_ERROR_METRIC_REF,
            dataset_revision_ref=corpus.dataset_revision_ref,
            dataset_slice_ref=f"{corpus.dataset_revision_ref}/selected",
            value=sum(
                item.value * item.sample_count for item in measurements
            )
            / total_samples,
            unit=measurements[0].unit,
            sample_count=total_samples,
        )


def build_synthetic_farneback_evaluator_registry(
    artifact_root: str | Path,
) -> CVQualityBenchmarkEvaluatorRegistry:
    """Create an explicit registry; no evaluator is installed by default."""

    return CVQualityBenchmarkEvaluatorRegistry().with_evaluator(
        SyntheticFarnebackAeeEvaluator(artifact_root),
        evaluator_ref=SYNTHETIC_FARNEBACK_EVALUATOR_REF,
        implementation_ref=SYNTHETIC_FARNEBACK_IMPLEMENTATION_REF,
        deterministic=True,
        network_access=False,
    )


__all__ = [
    "SYNTHETIC_FARNEBACK_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE",
    "SYNTHETIC_FARNEBACK_DEV_REFERENCE_BUILD_PROFILE",
    "SYNTHETIC_FARNEBACK_DEV_REFERENCE_CAPABILITY_KEY",
    "SYNTHETIC_FARNEBACK_DEV_REFERENCE_FIXTURE_ID",
    "SYNTHETIC_FARNEBACK_DEV_REFERENCE_QUALIFICATION_POLICY_REF",
    "SYNTHETIC_FARNEBACK_DEV_REFERENCE_WORKLOAD_ID",
    "SYNTHETIC_FARNEBACK_EVALUATION_PROTOCOL_REF",
    "SYNTHETIC_FARNEBACK_EVALUATOR_REF",
    "SYNTHETIC_FARNEBACK_IMPLEMENTATION_REF",
    "SYNTHETIC_FARNEBACK_PREVIEW_CASE_REFS",
    "SYNTHETIC_FARNEBACK_PREVIEW_DATASET_SLICE_REF",
    "SYNTHETIC_FARNEBACK_PREVIEW_ENVIRONMENT_PROFILE_REF",
    "SYNTHETIC_FARNEBACK_PREVIEW_PASS_REGRESSION_FACTOR",
    "SYNTHETIC_FARNEBACK_PREVIEW_THRESHOLD_REF_PREFIX",
    "SYNTHETIC_FARNEBACK_PREVIEW_WARN_REGRESSION_FACTOR",
    "SyntheticFarnebackAeeEvaluator",
    "build_synthetic_farneback_dev_reference_environment_observation",
    "build_synthetic_farneback_dev_reference_workload_profile",
    "build_synthetic_farneback_evaluator_registry",
    "build_synthetic_farneback_preview_benchmark_spec",
    "build_synthetic_farneback_preview_threshold_profile",
    "issue_synthetic_farneback_dev_reference_environment_qualification",
    "run_synthetic_farneback_dev_reference_evaluation",
    "run_synthetic_farneback_preview_nonrelease_evaluation",
    "synthetic_farneback_runtime_identity_refs",
    "validate_synthetic_farneback_dev_reference_environment",
]
