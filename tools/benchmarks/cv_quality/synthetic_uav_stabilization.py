"""Plan 40C/40D evaluator for synthetic stabilization geometry."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import numpy as np

from screen_selector.capture.application.temporal_reader import (
    DecodedFramePacket,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.artifacts_2d import FrameTransform2D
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
    capture_quality_baseline,
)
from screen_selector.cv.quality.contracts import (
    CVQualityQualificationRecord,
)
from screen_selector.cv.quality.corpus import (
    DirectoryQualityCorpusArtifactVerifier,
    SingleQualityCorpusManifestReader,
)
from screen_selector.cv.quality.registry import (
    CVQualityEvaluationSpec,
    CVQualityMetricDirection,
    CVQualityThresholdProfile,
)
from screen_selector.cv.quality.synthetic_corpus import (
    SYNTHETIC_AFFINE_ANNOTATION_REVISION_REF,
    SYNTHETIC_AFFINE_DATASET_REVISION_REF,
    build_synthetic_affine_corpus_source,
)
from screen_selector.cv.quality.uav_stabilization_preview import (
    MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF,
    MEAN_CORNER_REPROJECTION_ERROR_UNIT,
    build_uav_stabilization_preview_quality_vertical,
    measure_mean_corner_reprojection_error,
)
from screen_selector.cv.temporal.contracts import TemporalExecutionContext
from screen_selector.cv.temporal.processors.uav_stabilization import (
    UavSparseStabilizationProcessor,
    normalize_uav_stabilization_params,
)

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


SYNTHETIC_UAV_STABILIZATION_EVALUATOR_REF = (
    "quality.evaluator.synthetic.affine_sparse_stabilization."
    "corner_reprojection.v1"
)
SYNTHETIC_UAV_STABILIZATION_IMPLEMENTATION_REF = (
    "implementation.synthetic.affine_sparse_stabilization."
    "corner_reprojection.v1"
)
SYNTHETIC_UAV_STABILIZATION_EVALUATION_PROTOCOL_REF = (
    "protocol.registration.mean_corner_reprojection."
    "sparse_stabilization_fixed_params.v1"
)
SYNTHETIC_UAV_STABILIZATION_PROCESSOR_PARAMS_REF = (
    "params.sparse_stabilization.synthetic_quality.v1"
)
SYNTHETIC_UAV_STABILIZATION_CASE_REFS = (
    "affine-golden-translation-7301",
    "affine-golden-translation-7302",
    "affine-representative-euclidean-7311",
    "affine-representative-affine-7312",
)
SYNTHETIC_UAV_STABILIZATION_DATASET_SLICE_REF = (
    f"{SYNTHETIC_AFFINE_DATASET_REVISION_REF}/selected"
)
SYNTHETIC_UAV_STABILIZATION_PREVIEW_ENVIRONMENT_PROFILE_REF = (
    "environment.synthetic.windows_source.opencv_builtin_cpu."
    "sparse_stabilization.preview_non_release_non_ci.v1"
)
SYNTHETIC_UAV_STABILIZATION_PREVIEW_THRESHOLD_REF_PREFIX = (
    "threshold.registration.sparse_stabilization.synthetic_preview."
    "non_release_non_ci.v1"
)
SYNTHETIC_UAV_STABILIZATION_PREVIEW_PASS_REGRESSION_FACTOR = 1.20
SYNTHETIC_UAV_STABILIZATION_PREVIEW_WARN_REGRESSION_FACTOR = 1.50
SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_WORKLOAD_ID = (
    "sparse-stabilization-synthetic-affine-dev-reference-v1"
)
SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_CAPABILITY_KEY = (
    "cv.surface:sha256:6b971cd68a784e0826d5ed59a247e59c"
    "7009120836e953ebfcba04cda3c1542f"
)
SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_FIXTURE_ID = (
    "quality-synthetic-affine-sparse-stabilization-preview-v1"
)
SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_QUALIFICATION_POLICY_REF = (
    "policy.performance.environment.synthetic_sparse_stabilization."
    "dev_reference_accuracy_only.v1"
)
SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE = (
    SYNTHETIC_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE
)
SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_BUILD_PROFILE = (
    SYNTHETIC_DEV_REFERENCE_BUILD_PROFILE
)

_PROCESSOR_PARAMS = {
    "max_corners": 400,
    "quality_level": 0.01,
    "min_distance": 7.0,
    "block_size": 7,
    "window_size": 21,
    "pyramid_levels": 3,
    "criteria_iterations": 30,
    "criteria_epsilon": 0.01,
    "max_lk_error": 30.0,
    "max_fb_error": 1.0,
    "min_tracks": 12,
    "min_inliers": 8,
    "min_inlier_ratio": 0.5,
    "ransac_reproj_threshold": 2.0,
    "max_rotation_deg": 12.0,
    "min_scale": 0.85,
    "max_scale": 1.15,
    "min_overlap_ratio": 0.7,
    "ema_alpha": 0.2,
    "valid_rect_window": 30,
    "emit_track_points": False,
    "max_debug_tracks": 64,
}


class _SyntheticUavStabilizationOutputFailure(RuntimeError):
    pass


def synthetic_uav_stabilization_processor_params() -> dict[str, object]:
    """Return the exact v1 processor parameter snapshot."""

    normalized = normalize_uav_stabilization_params(_PROCESSOR_PARAMS)
    if normalized != _PROCESSOR_PARAMS:
        raise ValueError(
            "synthetic UAV stabilization parameter contract drifted."
        )
    return normalized


def synthetic_uav_stabilization_runtime_identity_refs() -> tuple[str, ...]:
    return synthetic_opencv_numpy_runtime_identity_refs()


def build_synthetic_uav_stabilization_benchmark_spec(
    capability_key: str,
    *,
    threshold_profile_ref: str = "",
) -> CVQualityBenchmarkSpec:
    """Build the exact UAV stabilization benchmark identity."""

    corpus = build_synthetic_affine_corpus_source()
    selected = (
        *corpus.golden_case_refs,
        *corpus.representative_case_refs,
    )
    if selected != SYNTHETIC_UAV_STABILIZATION_CASE_REFS:
        raise ValueError(
            "synthetic UAV stabilization case identity drifted."
        )
    return CVQualityBenchmarkSpec(
        evaluation_spec=CVQualityEvaluationSpec(
            capability_key=capability_key,
            evaluation_protocol_ref=(
                SYNTHETIC_UAV_STABILIZATION_EVALUATION_PROTOCOL_REF
            ),
            dataset_revision_refs=(
                SYNTHETIC_AFFINE_DATASET_REVISION_REF,
            ),
            metric_refs=(
                MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF,
            ),
            threshold_profile_ref=threshold_profile_ref,
        ),
        corpus_manifest_ref=corpus.manifest.corpus_ref,
        case_refs=SYNTHETIC_UAV_STABILIZATION_CASE_REFS,
        annotation_revision_refs=(
            SYNTHETIC_AFFINE_ANNOTATION_REVISION_REF,
        ),
        evaluator_ref=SYNTHETIC_UAV_STABILIZATION_EVALUATOR_REF,
        deterministic_seed=40_302,
        repeat_count=2,
        network_policy="deny",
    )


class SyntheticUavStabilizationEvaluator:
    """Run the provider-owned processor over verified affine cases."""

    def __init__(self, artifact_root: str | Path) -> None:
        self._artifact_root = Path(artifact_root).resolve()

    def evaluate(
        self,
        spec: CVQualityBenchmarkSpec,
        corpus,
        evidence_refs,
    ) -> CVQualityBenchmarkEvaluationResult:
        del evidence_refs
        if spec.evaluator_ref != SYNTHETIC_UAV_STABILIZATION_EVALUATOR_REF:
            raise ValueError(
                "synthetic UAV stabilization evaluator ref mismatch."
            )
        if spec.evaluation_spec.metric_refs != (
            MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF,
        ):
            raise ValueError(
                "synthetic UAV stabilization evaluator metric mismatch."
            )
        try:
            repeats = tuple(
                self._measure_once(spec, corpus)
                for _index in range(spec.repeat_count)
            )
        except _SyntheticUavStabilizationOutputFailure:
            return CVQualityBenchmarkEvaluationResult(
                state=CVQualityBenchmarkState.FAILED,
                issue_codes=(
                    "quality.uav_stabilization_transform_unavailable",
                ),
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
                raise ValueError(
                    "synthetic UAV stabilization case is unavailable."
                )
            fixture = materialize_synthetic_affine_fixture(
                self._artifact_root,
                case,
            )
            measurements.append(
                self._measure_case(case_ref, fixture, corpus)
            )
        if not measurements:
            raise ValueError(
                "synthetic UAV stabilization selected no cases."
            )
        total_samples = sum(item.sample_count for item in measurements)
        return CVQualityMetricMeasurement(
            metric_ref=MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF,
            dataset_revision_ref=corpus.dataset_revision_ref,
            dataset_slice_ref=(
                SYNTHETIC_UAV_STABILIZATION_DATASET_SLICE_REF
            ),
            value=(
                sum(
                    item.value * item.sample_count
                    for item in measurements
                )
                / total_samples
            ),
            unit=measurements[0].unit,
            sample_count=total_samples,
        )

    @staticmethod
    def _measure_case(
        case_ref: str,
        fixture,
        corpus,
    ) -> CVQualityMetricMeasurement:
        source_ref = SourceFrameRef(
            asset_id=f"synthetic:{case_ref}",
            asset_revision_id=corpus.dataset_revision_ref,
            source_frame_ordinal=0,
        )
        target_ref = SourceFrameRef(
            asset_id=f"synthetic:{case_ref}",
            asset_revision_id=corpus.dataset_revision_ref,
            source_frame_ordinal=1,
        )
        processor = UavSparseStabilizationProcessor()
        processor.open(
            TemporalExecutionContext(
                run_id=f"quality:{case_ref}",
                params=synthetic_uav_stabilization_processor_params(),
            )
        )
        try:
            processor.process(
                DecodedFramePacket(
                    0,
                    source_ref,
                    None,
                    fixture.source_image,
                    "BGR",
                )
            )
            produced = processor.process(
                DecodedFramePacket(
                    1,
                    target_ref,
                    None,
                    fixture.target_image,
                    "BGR",
                )
            )
        finally:
            processor.close("quality_measurement_complete")
        observations = produced if isinstance(produced, tuple) else (produced,)
        observation = next(
            (
                item
                for item in observations
                if item.output_kind == "uav_stabilization_transform"
            ),
            None,
        )
        if observation is None:
            raise _SyntheticUavStabilizationOutputFailure()
        payload = dict(observation.payload)
        if (
            payload.get("state") != "valid"
            or not payload.get("raw_path_transform")
        ):
            raise _SyntheticUavStabilizationOutputFailure()
        predicted = FrameTransform2D.from_data(
            payload["raw_path_transform"]
        )
        ground_truth = FrameTransform2D(
            matrix=np.asarray(fixture.matrix, dtype=np.float64),
            model=str(fixture.params["model"]),
            direction="source_to_target",
            source_space="frame_px",
            target_space="frame_px",
            source_frame_ref=source_ref.to_dict(),
            target_frame_ref=target_ref.to_dict(),
            source_size=fixture.size,
            target_size=fixture.size,
            valid=True,
        )
        return measure_mean_corner_reprojection_error(
            predicted,
            ground_truth,
            dataset_revision_ref=corpus.dataset_revision_ref,
            dataset_slice_ref=(
                SYNTHETIC_UAV_STABILIZATION_DATASET_SLICE_REF
            ),
        )


def build_synthetic_uav_stabilization_evaluator_registry(
    artifact_root: str | Path,
) -> CVQualityBenchmarkEvaluatorRegistry:
    """Create the explicit evaluator registry for this one benchmark."""

    return CVQualityBenchmarkEvaluatorRegistry().with_evaluator(
        SyntheticUavStabilizationEvaluator(artifact_root),
        evaluator_ref=SYNTHETIC_UAV_STABILIZATION_EVALUATOR_REF,
        implementation_ref=(
            SYNTHETIC_UAV_STABILIZATION_IMPLEMENTATION_REF
        ),
        deterministic=True,
        network_access=False,
    )


def _synthetic_uav_stabilization_runner(
    metric_registry,
    artifact_root: str | Path,
    *,
    clock: Callable[[], str] | None = None,
) -> CVQualityBenchmarkRunner:
    corpus = build_synthetic_affine_corpus_source().manifest
    root = Path(artifact_root).resolve()
    return CVQualityBenchmarkRunner(
        metric_registry,
        build_synthetic_uav_stabilization_evaluator_registry(root),
        SingleQualityCorpusManifestReader(
            corpus.corpus_ref,
            root / "corpus.json",
        ),
        DirectoryQualityCorpusArtifactVerifier(root),
        clock=clock,
    )


def measure_synthetic_uav_stabilization_preview(
    source_record: CVQualityQualificationRecord,
    temporal_provider_registry: object,
    artifact_root: str | Path,
) -> CVQualityBenchmarkEvaluationResult:
    """Execute the exact measurement-only path without promotion inputs."""

    vertical = build_uav_stabilization_preview_quality_vertical(
        temporal_provider_registry
    )
    runner = _synthetic_uav_stabilization_runner(
        vertical.metric_registry,
        artifact_root,
    )
    return runner.measure(
        source_record,
        build_synthetic_uav_stabilization_benchmark_spec(
            vertical.capability_key
        ),
    )


def build_synthetic_uav_stabilization_preview_threshold_profile(
    baseline: CVQualityBenchmarkBaseline,
) -> CVQualityThresholdProfile:
    """Derive one non-release/non-CI profile from an exact observation."""

    if not isinstance(baseline, CVQualityBenchmarkBaseline):
        raise TypeError("baseline must be a typed quality baseline.")
    if baseline.status is not CVQualityBaselineStatus.OBSERVED_UNAPPROVED:
        raise ValueError("synthetic preview threshold needs an observation.")
    if (
        baseline.environment_profile_ref
        != SYNTHETIC_UAV_STABILIZATION_PREVIEW_ENVIRONMENT_PROFILE_REF
    ):
        raise ValueError(
            "synthetic stabilization threshold environment identity mismatch."
        )
    expected = build_synthetic_uav_stabilization_benchmark_spec(
        SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_CAPABILITY_KEY
    )
    expected_identity = (
        expected.benchmark_ref,
        expected.evaluation_spec.capability_key,
        expected.evaluation_spec.evaluation_protocol_ref,
        expected.corpus_manifest_ref,
        expected.evaluator_ref,
        expected.evaluation_spec.metric_refs[0],
        expected.evaluation_spec.dataset_revision_refs[0],
        SYNTHETIC_UAV_STABILIZATION_DATASET_SLICE_REF,
        MEAN_CORNER_REPROJECTION_ERROR_UNIT,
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
            "synthetic stabilization threshold baseline identity mismatch."
        )
    if baseline.value <= 0.0:
        raise ValueError(
            "synthetic stabilization threshold needs a positive measurement."
        )
    baseline_digest = baseline.baseline_ref.rsplit(":", 1)[-1]
    return CVQualityThresholdProfile(
        threshold_ref=(
            f"{SYNTHETIC_UAV_STABILIZATION_PREVIEW_THRESHOLD_REF_PREFIX}."
            f"{baseline_digest[:16]}"
        ),
        metric_ref=MEAN_CORNER_REPROJECTION_ERROR_METRIC_REF,
        unit=MEAN_CORNER_REPROJECTION_ERROR_UNIT,
        direction=CVQualityMetricDirection.LOWER_IS_BETTER,
        pass_limit=(
            baseline.value
            * SYNTHETIC_UAV_STABILIZATION_PREVIEW_PASS_REGRESSION_FACTOR
        ),
        warn_limit=(
            baseline.value
            * SYNTHETIC_UAV_STABILIZATION_PREVIEW_WARN_REGRESSION_FACTOR
        ),
        profile_revision=(
            "threshold_revision.registration.sparse_stabilization."
            "synthetic_preview.non_release_non_ci.v1@"
            f"{baseline.baseline_ref}"
        ),
    )


def build_synthetic_uav_stabilization_dev_reference_workload_profile(
    capability_key: str,
) -> CVPerformanceWorkloadProfile:
    """Bind Plan 42 to the exact thresholdless UAV benchmark."""

    spec = build_synthetic_uav_stabilization_benchmark_spec(capability_key)
    runtime_parameters = {
        "backend_profile": "opencv.builtin.cpu",
        "device": "cpu",
        "evaluator_ref": SYNTHETIC_UAV_STABILIZATION_EVALUATOR_REF,
        "model_assets": "none",
        "network_policy": "deny",
        "processor_params_digest": synthetic_dev_reference_settings_digest(
            synthetic_uav_stabilization_processor_params()
        ),
        "processor_params_ref": (
            SYNTHETIC_UAV_STABILIZATION_PROCESSOR_PARAMS_REF
        ),
    }
    return CVPerformanceWorkloadProfile(
        workload_id=(
            SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_WORKLOAD_ID
        ),
        revision="1",
        family="temporal_video",
        capability_id=capability_key,
        fixture_id=(
            SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_FIXTURE_ID
        ),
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
                SYNTHETIC_UAV_STABILIZATION_EVALUATION_PROTOCOL_REF
            ),
            "repeat_count": spec.repeat_count,
        },
        runtime_parameters=runtime_parameters,
    )


def _uav_dev_reference_policy() -> SyntheticDevReferenceEnvironmentPolicy:
    return SyntheticDevReferenceEnvironmentPolicy(
        label="UAV stabilization",
        capability_key=(
            SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_CAPABILITY_KEY
        ),
        environment_profile_ref=(
            SYNTHETIC_UAV_STABILIZATION_PREVIEW_ENVIRONMENT_PROFILE_REF
        ),
        qualification_policy_ref=(
            SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_QUALIFICATION_POLICY_REF
        ),
        workload_builder=(
            build_synthetic_uav_stabilization_dev_reference_workload_profile
        ),
        runtime_identity_refs=(
            synthetic_uav_stabilization_runtime_identity_refs()
        ),
        build_profile=(
            SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_BUILD_PROFILE
        ),
        background_load_profile=(
            SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE
        ),
    )


def build_synthetic_uav_stabilization_dev_reference_environment_observation(
    host_profile: CVPerformanceHostProfile,
    temporal_provider_registry: object,
    *,
    record_id: str,
    captured_at_utc: str,
    build_profile_manifest_bytes: bytes,
) -> CVPerformanceEnvironmentRecord:
    vertical = build_uav_stabilization_preview_quality_vertical(
        temporal_provider_registry
    )
    return build_synthetic_dev_reference_environment_observation(
        _uav_dev_reference_policy(),
        host_profile,
        vertical.capability_key,
        record_id=record_id,
        captured_at_utc=captured_at_utc,
        build_profile_manifest_bytes=build_profile_manifest_bytes,
    )


def issue_synthetic_uav_stabilization_dev_reference_environment_qualification(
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
    return issue_synthetic_dev_reference_environment_qualification(
        _uav_dev_reference_policy(),
        environment,
        build_profile_manifest_bytes=build_profile_manifest_bytes,
        issued_at_utc=issued_at_utc,
        valid_from_utc=valid_from_utc,
        valid_until_utc=valid_until_utc,
        owner_ref=owner_ref,
        reviewer_refs=reviewer_refs,
        supersedes_record_ref=supersedes_record_ref,
    )


def validate_synthetic_uav_stabilization_dev_reference_environment(
    environment: CVPerformanceEnvironmentRecord,
    qualification: CVPerformanceEnvironmentQualificationRecord,
    *,
    build_profile_manifest_bytes: bytes,
    at_utc: str,
) -> None:
    validate_synthetic_dev_reference_environment(
        _uav_dev_reference_policy(),
        environment,
        qualification,
        build_profile_manifest_bytes=build_profile_manifest_bytes,
        at_utc=at_utc,
    )


def capture_synthetic_uav_stabilization_dev_reference_baseline(
    source_record: CVQualityQualificationRecord,
    environment: CVPerformanceEnvironmentRecord,
    environment_qualification: CVPerformanceEnvironmentQualificationRecord,
    temporal_provider_registry: object,
    artifact_root: str | Path,
    *,
    build_profile_manifest_bytes: bytes,
    captured_at_utc: str,
) -> CVQualityBenchmarkBaseline:
    """Measure and capture one qualified, still-unapproved Plan 40D baseline."""

    validate_synthetic_uav_stabilization_dev_reference_environment(
        environment,
        environment_qualification,
        build_profile_manifest_bytes=build_profile_manifest_bytes,
        at_utc=captured_at_utc,
    )
    vertical = build_uav_stabilization_preview_quality_vertical(
        temporal_provider_registry
    )
    capability_identity = environment.workload_profile.capability_id
    if (
        vertical.capability_key != capability_identity
        or source_record.capability_key != capability_identity
    ):
        raise ValueError(
            "UAV stabilization DEV baseline capability does not match "
            "environment"
        )
    captured_at = datetime.fromisoformat(
        str(captured_at_utc).replace("Z", "+00:00")
    )
    environment_captured_at = datetime.fromisoformat(
        environment.captured_at_utc.replace("Z", "+00:00")
    )
    if captured_at < environment_captured_at:
        raise ValueError(
            "UAV stabilization DEV baseline predates its environment "
            "observation"
        )
    spec = build_synthetic_uav_stabilization_benchmark_spec(
        vertical.capability_key
    )
    result = _synthetic_uav_stabilization_runner(
        vertical.metric_registry,
        artifact_root,
    ).measure(source_record, spec)
    return capture_quality_baseline(
        spec,
        result,
        environment_profile_ref=(
            SYNTHETIC_UAV_STABILIZATION_PREVIEW_ENVIRONMENT_PROFILE_REF
        ),
        code_identity_ref=environment.host_profile.code_identity,
        build_manifest_ref=environment.build_profile_manifest_digest,
        settings_snapshot_ref=environment.workload_profile.settings_digest,
        captured_at_utc=captured_at_utc,
        metric_registry=vertical.metric_registry,
    )


def run_synthetic_uav_stabilization_dev_reference_evaluation(
    source_record: CVQualityQualificationRecord,
    baseline: CVQualityBenchmarkBaseline,
    environment: CVPerformanceEnvironmentRecord,
    environment_qualification: CVPerformanceEnvironmentQualificationRecord,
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
    """Evaluate the exact preview profile after Plan 42 DEV qualification."""

    validate_synthetic_dev_reference_evaluation_binding(
        _uav_dev_reference_policy(),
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
    profile = build_synthetic_uav_stabilization_preview_threshold_profile(
        baseline
    )
    vertical = build_uav_stabilization_preview_quality_vertical(
        temporal_provider_registry,
        threshold_profile=profile,
    )
    spec = build_synthetic_uav_stabilization_benchmark_spec(
        vertical.capability_key,
        threshold_profile_ref=profile.threshold_ref,
    )
    record = _synthetic_uav_stabilization_runner(
        vertical.metric_registry,
        artifact_root,
        clock=clock,
    ).run(
        source_record,
        spec,
        valid_until_utc=valid_until_utc,
        code_identity_ref=code_identity_ref,
        build_manifest_ref=build_manifest_ref,
        environment_profile_ref=(
            SYNTHETIC_UAV_STABILIZATION_PREVIEW_ENVIRONMENT_PROFILE_REF
        ),
        model_manifest_refs=model_manifest_refs,
        settings_snapshot_ref=settings_snapshot_ref,
        reviewer_refs=reviewer_refs,
    )
    if (
        record.environment_profile_ref
        != SYNTHETIC_UAV_STABILIZATION_PREVIEW_ENVIRONMENT_PROFILE_REF
        or record.assessment.threshold_profile_ref != profile.threshold_ref
    ):
        raise RuntimeError(
            "synthetic stabilization preview scope contract was not preserved."
        )
    return replace(
        record,
        environment_qualification_ref=environment_qualification.record_ref,
        record_ref="",
    )


__all__ = [
    "SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE",
    "SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_BUILD_PROFILE",
    "SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_CAPABILITY_KEY",
    "SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_FIXTURE_ID",
    "SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_QUALIFICATION_POLICY_REF",
    "SYNTHETIC_UAV_STABILIZATION_DEV_REFERENCE_WORKLOAD_ID",
    "SYNTHETIC_UAV_STABILIZATION_CASE_REFS",
    "SYNTHETIC_UAV_STABILIZATION_DATASET_SLICE_REF",
    "SYNTHETIC_UAV_STABILIZATION_EVALUATION_PROTOCOL_REF",
    "SYNTHETIC_UAV_STABILIZATION_EVALUATOR_REF",
    "SYNTHETIC_UAV_STABILIZATION_IMPLEMENTATION_REF",
    "SYNTHETIC_UAV_STABILIZATION_PREVIEW_ENVIRONMENT_PROFILE_REF",
    "SYNTHETIC_UAV_STABILIZATION_PREVIEW_PASS_REGRESSION_FACTOR",
    "SYNTHETIC_UAV_STABILIZATION_PREVIEW_THRESHOLD_REF_PREFIX",
    "SYNTHETIC_UAV_STABILIZATION_PREVIEW_WARN_REGRESSION_FACTOR",
    "SYNTHETIC_UAV_STABILIZATION_PROCESSOR_PARAMS_REF",
    "SyntheticUavStabilizationEvaluator",
    "build_synthetic_uav_stabilization_dev_reference_environment_observation",
    "build_synthetic_uav_stabilization_dev_reference_workload_profile",
    "build_synthetic_uav_stabilization_benchmark_spec",
    "build_synthetic_uav_stabilization_evaluator_registry",
    "build_synthetic_uav_stabilization_preview_threshold_profile",
    "capture_synthetic_uav_stabilization_dev_reference_baseline",
    "issue_synthetic_uav_stabilization_dev_reference_environment_qualification",
    "measure_synthetic_uav_stabilization_preview",
    "run_synthetic_uav_stabilization_dev_reference_evaluation",
    "synthetic_uav_stabilization_processor_params",
    "synthetic_uav_stabilization_runtime_identity_refs",
    "validate_synthetic_uav_stabilization_dev_reference_environment",
]
