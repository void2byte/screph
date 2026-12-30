"""Plan 40C/40D evaluator for calibrated monocular visual odometry."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from screen_selector.capture.application.temporal_reader import (
    DecodedFramePacket,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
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
    CVQualityMetricRegistry,
    CVQualityThresholdProfile,
)
from screen_selector.cv.quality.synthetic_pinhole_corpus import (
    SYNTHETIC_PINHOLE_ANNOTATION_REVISION_REF,
    SYNTHETIC_PINHOLE_CALIBRATION_REF,
    SYNTHETIC_PINHOLE_DATASET_REVISION_REF,
    build_synthetic_pinhole_corpus_source,
)
from screen_selector.cv.quality.visual_odometry_preview import (
    MONOCULAR_VO_ROTATION_ERROR_METRIC_REF,
    MONOCULAR_VO_ROTATION_ERROR_UNIT,
    build_monocular_vo_preview_quality_vertical,
    measure_camera_pose_rotation_geodesic_error,
)
from screen_selector.cv.temporal.contracts import TemporalExecutionContext
from screen_selector.cv.temporal.pose import CameraPoseSE3
from screen_selector.cv.temporal.processors.visual_odometry import (
    CalibratedMonocularVisualOdometryProcessor,
    MONOCULAR_VO_OBSERVATION_SCHEMA,
    monocular_visual_odometry_calibration_ref,
    normalize_monocular_visual_odometry_params,
)

from .synthetic_pinhole import materialize_synthetic_pinhole_fixture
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


SYNTHETIC_MONOCULAR_VO_EVALUATOR_REF = (
    "quality.evaluator.synthetic.pinhole_monocular_vo."
    "rotation_geodesic.v1"
)
SYNTHETIC_MONOCULAR_VO_IMPLEMENTATION_REF = (
    "implementation.synthetic.pinhole_monocular_vo."
    "rotation_geodesic.v1"
)
SYNTHETIC_MONOCULAR_VO_EVALUATION_PROTOCOL_REF = (
    "protocol.pose.rotation_geodesic."
    "monocular_vo_fixed_params.v1"
)
SYNTHETIC_MONOCULAR_VO_CASE_REFS = (
    "pinhole-golden-forward-40401",
    "pinhole-golden-yaw-40402",
    "pinhole-representative-yaw-40403",
    "pinhole-representative-negative-yaw-40404",
)
SYNTHETIC_MONOCULAR_VO_DATASET_SLICE_REF = (
    f"{SYNTHETIC_PINHOLE_DATASET_REVISION_REF}/selected"
)
SYNTHETIC_MONOCULAR_VO_PROCESSOR_PARAMS_REF = (
    "params.monocular_visual_odometry.synthetic_quality.v1"
)
SYNTHETIC_MONOCULAR_VO_PREVIEW_ENVIRONMENT_PROFILE_REF = (
    "environment.synthetic.windows_source.opencv_builtin_cpu."
    "monocular_visual_odometry.preview_non_release_non_ci.v1"
)
SYNTHETIC_MONOCULAR_VO_PREVIEW_THRESHOLD_REF_PREFIX = (
    "threshold.pose.monocular_visual_odometry.rotation_geodesic."
    "synthetic_preview.non_release_non_ci.v1"
)
SYNTHETIC_MONOCULAR_VO_PREVIEW_PASS_REGRESSION_FACTOR = 1.20
SYNTHETIC_MONOCULAR_VO_PREVIEW_WARN_REGRESSION_FACTOR = 1.50
SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_WORKLOAD_ID = (
    "monocular-vo-synthetic-pinhole-dev-reference-v1"
)
SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_CAPABILITY_KEY = (
    "cv.surface:sha256:ed4abcbb3b3e68cb6d7cb3045481207a"
    "7319a446bf6cf6154f12c85fa1053668"
)
SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_FIXTURE_ID = (
    "quality-synthetic-pinhole-monocular-vo-preview-v1"
)
SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_QUALIFICATION_POLICY_REF = (
    "policy.performance.environment.synthetic_monocular_vo."
    "dev_reference_accuracy_only.v1"
)
SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE = (
    SYNTHETIC_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE
)
SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_BUILD_PROFILE = (
    SYNTHETIC_DEV_REFERENCE_BUILD_PROFILE
)

_PROCESSOR_PARAMS = {
    "calibration_width": 320,
    "calibration_height": 240,
    "fx": 280.0,
    "fy": 280.0,
    "cx": 160.0,
    "cy": 120.0,
    "k1": 0.0,
    "k2": 0.0,
    "p1": 0.0,
    "p2": 0.0,
    "k3": 0.0,
    "max_corners": 500,
    "quality_level": 0.01,
    "min_distance": 7.0,
    "block_size": 7,
    "window_size": 21,
    "pyramid_levels": 3,
    "criteria_iterations": 30,
    "criteria_epsilon": 0.01,
    "max_lk_error": 30.0,
    "max_fb_error": 2.0,
    "min_tracks": 12,
    "min_inliers": 8,
    "min_inlier_ratio": 0.2,
    "essential_probability": 0.999,
    "essential_threshold_px": 2.0,
    "min_parallax_degrees": 0.03,
}


class _SyntheticMonocularVoOutputFailure(RuntimeError):
    pass


def synthetic_monocular_vo_processor_params() -> dict[str, object]:
    normalized = normalize_monocular_visual_odometry_params(
        _PROCESSOR_PARAMS
    )
    if normalized != _PROCESSOR_PARAMS:
        raise ValueError(
            "synthetic monocular VO parameter contract drifted."
        )
    if (
        monocular_visual_odometry_calibration_ref(normalized)
        != SYNTHETIC_PINHOLE_CALIBRATION_REF
    ):
        raise ValueError(
            "synthetic monocular VO calibration identity drifted."
        )
    return normalized


def synthetic_monocular_vo_runtime_identity_refs() -> tuple[str, ...]:
    return synthetic_opencv_numpy_runtime_identity_refs()


def build_synthetic_monocular_vo_benchmark_spec(
    capability_key: str,
    *,
    threshold_profile_ref: str = "",
) -> CVQualityBenchmarkSpec:
    corpus = build_synthetic_pinhole_corpus_source()
    selected = (
        *corpus.golden_case_refs,
        *corpus.representative_case_refs,
    )
    if selected != SYNTHETIC_MONOCULAR_VO_CASE_REFS:
        raise ValueError(
            "synthetic monocular VO case identity drifted."
        )
    return CVQualityBenchmarkSpec(
        evaluation_spec=CVQualityEvaluationSpec(
            capability_key=capability_key,
            evaluation_protocol_ref=(
                SYNTHETIC_MONOCULAR_VO_EVALUATION_PROTOCOL_REF
            ),
            dataset_revision_refs=(
                SYNTHETIC_PINHOLE_DATASET_REVISION_REF,
            ),
            metric_refs=(
                MONOCULAR_VO_ROTATION_ERROR_METRIC_REF,
            ),
            threshold_profile_ref=threshold_profile_ref,
        ),
        corpus_manifest_ref=corpus.manifest.corpus_ref,
        case_refs=SYNTHETIC_MONOCULAR_VO_CASE_REFS,
        annotation_revision_refs=(
            SYNTHETIC_PINHOLE_ANNOTATION_REVISION_REF,
        ),
        evaluator_ref=SYNTHETIC_MONOCULAR_VO_EVALUATOR_REF,
        deterministic_seed=40_403,
        repeat_count=2,
        network_policy="deny",
    )


class SyntheticMonocularVoEvaluator:
    """Run the provider-owned VO processor over verified pinhole cases."""

    def __init__(self, artifact_root: str | Path) -> None:
        self._artifact_root = Path(artifact_root).resolve()

    def evaluate(
        self,
        spec: CVQualityBenchmarkSpec,
        corpus,
        evidence_refs,
    ) -> CVQualityBenchmarkEvaluationResult:
        del evidence_refs
        if spec.evaluator_ref != SYNTHETIC_MONOCULAR_VO_EVALUATOR_REF:
            raise ValueError(
                "synthetic monocular VO evaluator ref mismatch."
            )
        if spec.evaluation_spec.metric_refs != (
            MONOCULAR_VO_ROTATION_ERROR_METRIC_REF,
        ):
            raise ValueError(
                "synthetic monocular VO evaluator metric mismatch."
            )
        try:
            repeats = tuple(
                self._measure_once(spec, corpus)
                for _index in range(spec.repeat_count)
            )
        except _SyntheticMonocularVoOutputFailure:
            return CVQualityBenchmarkEvaluationResult(
                state=CVQualityBenchmarkState.FAILED,
                issue_codes=(
                    "quality.monocular_vo_pose_unavailable",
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
        case_map = {item.case_ref: item for item in corpus.cases}
        measurements = []
        for case_ref in spec.case_refs:
            case = case_map.get(case_ref)
            if case is None:
                raise ValueError(
                    "synthetic monocular VO case is unavailable."
                )
            fixture = materialize_synthetic_pinhole_fixture(
                self._artifact_root,
                case,
            )
            measurements.append(
                self._measure_case(case_ref, fixture, corpus)
            )
        if not measurements:
            raise ValueError(
                "synthetic monocular VO selected no cases."
            )
        total_samples = sum(item.sample_count for item in measurements)
        return CVQualityMetricMeasurement(
            metric_ref=MONOCULAR_VO_ROTATION_ERROR_METRIC_REF,
            dataset_revision_ref=corpus.dataset_revision_ref,
            dataset_slice_ref=(
                SYNTHETIC_MONOCULAR_VO_DATASET_SLICE_REF
            ),
            value=(
                sum(
                    item.value * item.sample_count
                    for item in measurements
                )
                / total_samples
            ),
            unit=MONOCULAR_VO_ROTATION_ERROR_UNIT,
            sample_count=total_samples,
        )

    @staticmethod
    def _measure_case(case_ref: str, fixture, corpus):
        params = synthetic_monocular_vo_processor_params()
        if dict(fixture.calibration) != {
            name: params[name]
            for name in (
                "calibration_width",
                "calibration_height",
                "fx",
                "fy",
                "cx",
                "cy",
                "k1",
                "k2",
                "p1",
                "p2",
                "k3",
            )
        }:
            raise ValueError(
                "synthetic pinhole fixture calibration drifted."
            )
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
        processor = CalibratedMonocularVisualOdometryProcessor()
        processor.open(
            TemporalExecutionContext(
                run_id=f"quality:{case_ref}",
                params=params,
            )
        )
        try:
            processor.process(
                DecodedFramePacket(
                    0,
                    source_ref,
                    None,
                    fixture.frames[0],
                    "BGR",
                )
            )
            observation = processor.process(
                DecodedFramePacket(
                    1,
                    target_ref,
                    None,
                    fixture.frames[1],
                    "BGR",
                )
            )
        finally:
            processor.close("quality_measurement_complete")
        if (
            observation.output_kind != "camera_pose_se3"
            or observation.empty
            or observation.payload.get("schema_version")
            != MONOCULAR_VO_OBSERVATION_SCHEMA
            or observation.payload.get("state") != "valid"
        ):
            raise _SyntheticMonocularVoOutputFailure()
        predicted = CameraPoseSE3.from_data(
            observation.payload["camera_pose"]
        )
        if predicted.calibration_ref != SYNTHETIC_PINHOLE_CALIBRATION_REF:
            raise _SyntheticMonocularVoOutputFailure()
        ground_truth = CameraPoseSE3(
            matrix=tuple(
                tuple(float(value) for value in row)
                for row in fixture.origin_from_current_unit_step
            ),
            source_frame_ref=target_ref.to_dict(),
            target_frame_ref=source_ref.to_dict(),
            calibration_ref=SYNTHETIC_PINHOLE_CALIBRATION_REF,
            valid=True,
            inlier_count=fixture.visible_point_count,
            sample_count=fixture.visible_point_count,
            residual=0.0,
            quality={"state": "synthetic_ground_truth"},
        )
        return measure_camera_pose_rotation_geodesic_error(
            predicted,
            ground_truth,
            dataset_revision_ref=corpus.dataset_revision_ref,
            dataset_slice_ref=(
                SYNTHETIC_MONOCULAR_VO_DATASET_SLICE_REF
            ),
        )


def build_synthetic_monocular_vo_evaluator_registry(
    artifact_root: str | Path,
) -> CVQualityBenchmarkEvaluatorRegistry:
    return CVQualityBenchmarkEvaluatorRegistry().with_evaluator(
        SyntheticMonocularVoEvaluator(artifact_root),
        evaluator_ref=SYNTHETIC_MONOCULAR_VO_EVALUATOR_REF,
        implementation_ref=SYNTHETIC_MONOCULAR_VO_IMPLEMENTATION_REF,
        deterministic=True,
        network_access=False,
    )


def _synthetic_monocular_vo_runner(
    metric_registry: CVQualityMetricRegistry,
    artifact_root: str | Path,
    *,
    clock: Callable[[], str] | None = None,
) -> CVQualityBenchmarkRunner:
    corpus = build_synthetic_pinhole_corpus_source().manifest
    root = Path(artifact_root).resolve()
    return CVQualityBenchmarkRunner(
        metric_registry,
        build_synthetic_monocular_vo_evaluator_registry(root),
        SingleQualityCorpusManifestReader(
            corpus.corpus_ref,
            root / "corpus.json",
        ),
        DirectoryQualityCorpusArtifactVerifier(root),
        clock=clock,
    )


def measure_synthetic_monocular_vo_preview(
    source_record: CVQualityQualificationRecord,
    temporal_provider_registry: object,
    artifact_root: str | Path,
) -> CVQualityBenchmarkEvaluationResult:
    vertical = build_monocular_vo_preview_quality_vertical(
        temporal_provider_registry
    )
    runner = _synthetic_monocular_vo_runner(
        vertical.metric_registry,
        artifact_root,
    )
    return runner.measure(
        source_record,
        build_synthetic_monocular_vo_benchmark_spec(
            vertical.capability_key
        ),
    )


def build_synthetic_monocular_vo_preview_threshold_profile(
    baseline: CVQualityBenchmarkBaseline,
) -> CVQualityThresholdProfile:
    """Derive one non-release regression envelope from an exact baseline."""

    if not isinstance(baseline, CVQualityBenchmarkBaseline):
        raise TypeError("baseline must be a typed quality baseline.")
    if baseline.status is not CVQualityBaselineStatus.OBSERVED_UNAPPROVED:
        raise ValueError("synthetic VO preview threshold needs an observation.")
    if (
        baseline.environment_profile_ref
        != SYNTHETIC_MONOCULAR_VO_PREVIEW_ENVIRONMENT_PROFILE_REF
    ):
        raise ValueError(
            "synthetic VO threshold environment identity mismatch."
        )
    expected = build_synthetic_monocular_vo_benchmark_spec(
        SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_CAPABILITY_KEY
    )
    expected_identity = (
        expected.benchmark_ref,
        expected.evaluation_spec.capability_key,
        expected.evaluation_spec.evaluation_protocol_ref,
        expected.corpus_manifest_ref,
        expected.evaluator_ref,
        expected.evaluation_spec.metric_refs[0],
        expected.evaluation_spec.dataset_revision_refs[0],
        SYNTHETIC_MONOCULAR_VO_DATASET_SLICE_REF,
        MONOCULAR_VO_ROTATION_ERROR_UNIT,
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
            "synthetic VO threshold baseline identity mismatch."
        )
    if baseline.value <= 0.0:
        raise ValueError(
            "synthetic VO threshold needs a positive rotation error."
        )
    baseline_digest = baseline.baseline_ref.rsplit(":", 1)[-1]
    return CVQualityThresholdProfile(
        threshold_ref=(
            f"{SYNTHETIC_MONOCULAR_VO_PREVIEW_THRESHOLD_REF_PREFIX}."
            f"{baseline_digest[:16]}"
        ),
        metric_ref=MONOCULAR_VO_ROTATION_ERROR_METRIC_REF,
        unit=MONOCULAR_VO_ROTATION_ERROR_UNIT,
        direction=CVQualityMetricDirection.LOWER_IS_BETTER,
        pass_limit=(
            baseline.value
            * SYNTHETIC_MONOCULAR_VO_PREVIEW_PASS_REGRESSION_FACTOR
        ),
        warn_limit=(
            baseline.value
            * SYNTHETIC_MONOCULAR_VO_PREVIEW_WARN_REGRESSION_FACTOR
        ),
        profile_revision=(
            "threshold_revision.pose.monocular_visual_odometry."
            "synthetic_preview.non_release_non_ci.v1@"
            f"{baseline.baseline_ref}"
        ),
    )


def build_synthetic_monocular_vo_dev_reference_workload_profile(
    capability_key: str,
) -> CVPerformanceWorkloadProfile:
    """Bind Plan 42 to the exact thresholdless monocular VO benchmark."""

    spec = build_synthetic_monocular_vo_benchmark_spec(capability_key)
    runtime_parameters = {
        "backend_profile": "opencv.builtin.cpu",
        "calibration_ref": SYNTHETIC_PINHOLE_CALIBRATION_REF,
        "device": "cpu",
        "evaluator_ref": SYNTHETIC_MONOCULAR_VO_EVALUATOR_REF,
        "model_assets": "none",
        "network_policy": "deny",
        "processor_params_digest": synthetic_dev_reference_settings_digest(
            synthetic_monocular_vo_processor_params()
        ),
        "processor_params_ref": (
            SYNTHETIC_MONOCULAR_VO_PROCESSOR_PARAMS_REF
        ),
    }
    return CVPerformanceWorkloadProfile(
        workload_id=SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_WORKLOAD_ID,
        revision="1",
        family="temporal_video",
        capability_id=capability_key,
        fixture_id=SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_FIXTURE_ID,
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
                SYNTHETIC_PINHOLE_ANNOTATION_REVISION_REF
            ),
            "case_count": len(spec.case_refs),
            "dataset_revision_ref": SYNTHETIC_PINHOLE_DATASET_REVISION_REF,
            "evaluation_protocol_ref": (
                SYNTHETIC_MONOCULAR_VO_EVALUATION_PROTOCOL_REF
            ),
            "repeat_count": spec.repeat_count,
        },
        runtime_parameters=runtime_parameters,
    )


def _monocular_vo_dev_reference_policy(
) -> SyntheticDevReferenceEnvironmentPolicy:
    return SyntheticDevReferenceEnvironmentPolicy(
        label="monocular VO",
        capability_key=(
            SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_CAPABILITY_KEY
        ),
        environment_profile_ref=(
            SYNTHETIC_MONOCULAR_VO_PREVIEW_ENVIRONMENT_PROFILE_REF
        ),
        qualification_policy_ref=(
            SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_QUALIFICATION_POLICY_REF
        ),
        workload_builder=(
            build_synthetic_monocular_vo_dev_reference_workload_profile
        ),
        runtime_identity_refs=synthetic_monocular_vo_runtime_identity_refs(),
        build_profile=SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_BUILD_PROFILE,
        background_load_profile=(
            SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE
        ),
    )


def build_synthetic_monocular_vo_dev_reference_environment_observation(
    host_profile: CVPerformanceHostProfile,
    temporal_provider_registry: object,
    *,
    record_id: str,
    captured_at_utc: str,
    build_profile_manifest_bytes: bytes,
) -> CVPerformanceEnvironmentRecord:
    vertical = build_monocular_vo_preview_quality_vertical(
        temporal_provider_registry
    )
    return build_synthetic_dev_reference_environment_observation(
        _monocular_vo_dev_reference_policy(),
        host_profile,
        vertical.capability_key,
        record_id=record_id,
        captured_at_utc=captured_at_utc,
        build_profile_manifest_bytes=build_profile_manifest_bytes,
    )


def issue_synthetic_monocular_vo_dev_reference_environment_qualification(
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
        _monocular_vo_dev_reference_policy(),
        environment,
        build_profile_manifest_bytes=build_profile_manifest_bytes,
        issued_at_utc=issued_at_utc,
        valid_from_utc=valid_from_utc,
        valid_until_utc=valid_until_utc,
        owner_ref=owner_ref,
        reviewer_refs=reviewer_refs,
        supersedes_record_ref=supersedes_record_ref,
    )


def validate_synthetic_monocular_vo_dev_reference_environment(
    environment: CVPerformanceEnvironmentRecord,
    qualification: CVPerformanceEnvironmentQualificationRecord,
    *,
    build_profile_manifest_bytes: bytes,
    at_utc: str,
) -> None:
    validate_synthetic_dev_reference_environment(
        _monocular_vo_dev_reference_policy(),
        environment,
        qualification,
        build_profile_manifest_bytes=build_profile_manifest_bytes,
        at_utc=at_utc,
    )


def capture_synthetic_monocular_vo_dev_reference_baseline(
    source_record: CVQualityQualificationRecord,
    environment: CVPerformanceEnvironmentRecord,
    environment_qualification: CVPerformanceEnvironmentQualificationRecord,
    temporal_provider_registry: object,
    artifact_root: str | Path,
    *,
    build_profile_manifest_bytes: bytes,
    captured_at_utc: str,
) -> CVQualityBenchmarkBaseline:
    """Capture one qualified, still-unapproved monocular VO baseline."""

    validate_synthetic_monocular_vo_dev_reference_environment(
        environment,
        environment_qualification,
        build_profile_manifest_bytes=build_profile_manifest_bytes,
        at_utc=captured_at_utc,
    )
    vertical = build_monocular_vo_preview_quality_vertical(
        temporal_provider_registry
    )
    capability_identity = environment.workload_profile.capability_id
    if (
        vertical.capability_key != capability_identity
        or source_record.capability_key != capability_identity
    ):
        raise ValueError(
            "monocular VO DEV baseline capability does not match environment"
        )
    captured_at = datetime.fromisoformat(
        str(captured_at_utc).replace("Z", "+00:00")
    )
    environment_captured_at = datetime.fromisoformat(
        environment.captured_at_utc.replace("Z", "+00:00")
    )
    if captured_at < environment_captured_at:
        raise ValueError(
            "monocular VO DEV baseline predates its environment observation"
        )
    spec = build_synthetic_monocular_vo_benchmark_spec(
        vertical.capability_key
    )
    result = measure_synthetic_monocular_vo_preview(
        source_record,
        temporal_provider_registry,
        artifact_root,
    )
    return capture_quality_baseline(
        spec,
        result,
        environment_profile_ref=(
            SYNTHETIC_MONOCULAR_VO_PREVIEW_ENVIRONMENT_PROFILE_REF
        ),
        code_identity_ref=environment.host_profile.code_identity,
        build_manifest_ref=environment.build_profile_manifest_digest,
        settings_snapshot_ref=environment.workload_profile.settings_digest,
        captured_at_utc=captured_at_utc,
        metric_registry=vertical.metric_registry,
    )


def run_synthetic_monocular_vo_dev_reference_evaluation(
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
    """Evaluate the opt-in VO regression profile after DEV attestation."""

    validate_synthetic_dev_reference_evaluation_binding(
        _monocular_vo_dev_reference_policy(),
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
    profile = build_synthetic_monocular_vo_preview_threshold_profile(
        baseline
    )
    vertical = build_monocular_vo_preview_quality_vertical(
        temporal_provider_registry,
        threshold_profile=profile,
    )
    spec = build_synthetic_monocular_vo_benchmark_spec(
        vertical.capability_key,
        threshold_profile_ref=profile.threshold_ref,
    )
    record = _synthetic_monocular_vo_runner(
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
            SYNTHETIC_MONOCULAR_VO_PREVIEW_ENVIRONMENT_PROFILE_REF
        ),
        model_manifest_refs=model_manifest_refs,
        settings_snapshot_ref=settings_snapshot_ref,
        reviewer_refs=reviewer_refs,
    )
    if (
        record.environment_profile_ref
        != SYNTHETIC_MONOCULAR_VO_PREVIEW_ENVIRONMENT_PROFILE_REF
        or record.assessment.threshold_profile_ref != profile.threshold_ref
    ):
        raise RuntimeError(
            "synthetic VO preview scope contract was not preserved."
        )
    return replace(
        record,
        environment_qualification_ref=environment_qualification.record_ref,
        record_ref="",
    )


__all__ = [
    "SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE",
    "SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_BUILD_PROFILE",
    "SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_CAPABILITY_KEY",
    "SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_FIXTURE_ID",
    "SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_QUALIFICATION_POLICY_REF",
    "SYNTHETIC_MONOCULAR_VO_DEV_REFERENCE_WORKLOAD_ID",
    "SYNTHETIC_MONOCULAR_VO_CASE_REFS",
    "SYNTHETIC_MONOCULAR_VO_DATASET_SLICE_REF",
    "SYNTHETIC_MONOCULAR_VO_EVALUATION_PROTOCOL_REF",
    "SYNTHETIC_MONOCULAR_VO_EVALUATOR_REF",
    "SYNTHETIC_MONOCULAR_VO_IMPLEMENTATION_REF",
    "SYNTHETIC_MONOCULAR_VO_PREVIEW_ENVIRONMENT_PROFILE_REF",
    "SYNTHETIC_MONOCULAR_VO_PREVIEW_PASS_REGRESSION_FACTOR",
    "SYNTHETIC_MONOCULAR_VO_PREVIEW_THRESHOLD_REF_PREFIX",
    "SYNTHETIC_MONOCULAR_VO_PREVIEW_WARN_REGRESSION_FACTOR",
    "SYNTHETIC_MONOCULAR_VO_PROCESSOR_PARAMS_REF",
    "SyntheticMonocularVoEvaluator",
    "build_synthetic_monocular_vo_dev_reference_environment_observation",
    "build_synthetic_monocular_vo_dev_reference_workload_profile",
    "build_synthetic_monocular_vo_benchmark_spec",
    "build_synthetic_monocular_vo_evaluator_registry",
    "build_synthetic_monocular_vo_preview_threshold_profile",
    "capture_synthetic_monocular_vo_dev_reference_baseline",
    "issue_synthetic_monocular_vo_dev_reference_environment_qualification",
    "measure_synthetic_monocular_vo_preview",
    "run_synthetic_monocular_vo_dev_reference_evaluation",
    "synthetic_monocular_vo_processor_params",
    "synthetic_monocular_vo_runtime_identity_refs",
    "validate_synthetic_monocular_vo_dev_reference_environment",
]
