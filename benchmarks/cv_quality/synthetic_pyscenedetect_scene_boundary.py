"""Thresholdless Plan 40C evaluator for PySceneDetect scene boundaries."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime
import math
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
from screen_selector.cv.quality.pyscenedetect_preview import (
    build_pyscenedetect_scene_boundary_preview_quality_vertical,
)
from screen_selector.cv.quality.registry import (
    CVQualityEvaluationSpec,
    CVQualityMetricDirection,
    CVQualityMetricRegistry,
    CVQualityThresholdProfile,
)
from screen_selector.cv.quality.scene_boundary_preview import (
    EXACT_FRAME_BOUNDARY_F1_METRIC_REF,
    EXACT_FRAME_BOUNDARY_F1_UNIT,
    measure_exact_frame_boundary_f1,
)
from screen_selector.cv.quality.synthetic_scene_boundary_corpus import (
    SYNTHETIC_SCENE_BOUNDARY_ANNOTATION_REVISION_REF,
    SYNTHETIC_SCENE_BOUNDARY_DATASET_REVISION_REF,
    build_synthetic_scene_boundary_corpus_source,
)
from screen_selector.cv.temporal.contracts import TemporalExecutionContext
from screen_selector.cv.temporal.processors.scene_boundary import (
    PYSCENEDETECT_BOUNDARY_SCHEMA_VERSION,
    PYSCENEDETECT_BOUNDARY_UNITS,
    PySceneDetectContentProcessor,
    SCENE_BOUNDARY_CLOCK_DOMAIN,
    SCENE_BOUNDARY_COORDINATE_SPACE,
    SCENE_BOUNDARY_OUTPUT_KIND,
    pyscenedetect_availability,
)

from .synthetic_scene_boundary import (
    materialize_synthetic_scene_boundary_fixture,
)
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


SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_EVALUATOR_REF = (
    "quality.evaluator.synthetic.scene_boundary."
    "pyscenedetect_exact_frame_f1.v1"
)
SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_IMPLEMENTATION_REF = (
    "implementation.synthetic.scene_boundary."
    "pyscenedetect_exact_frame_f1.v1"
)
SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_EVALUATION_PROTOCOL_REF = (
    "protocol.scene_boundary.exact_frame_f1."
    "pyscenedetect_content_fixed_params.v1"
)
SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_CASE_REFS = (
    "scene-golden-single-cut-40501",
    "scene-golden-two-cuts-40502",
    "scene-representative-textured-cut-40503",
    "scene-representative-textured-two-cuts-40504",
)
SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DATASET_SLICE_REF = (
    f"{SYNTHETIC_SCENE_BOUNDARY_DATASET_REVISION_REF}/selected"
)
SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PROCESSOR_PARAMS_REF = (
    "params.pyscenedetect_content.synthetic_quality.v1"
)
SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_ENVIRONMENT_PROFILE_REF = (
    "environment.synthetic.windows_source.pyscenedetect_cpu."
    "scene_boundary.preview_non_release_non_ci.v1"
)
SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_THRESHOLD_REF_PREFIX = (
    "threshold.scene_boundary.exact_frame_f1."
    "pyscenedetect_synthetic_preview.non_release_non_ci.v1"
)
SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_PASS_REGRESSION_FACTOR = 0.95
SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_WARN_REGRESSION_FACTOR = 0.90
SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_WORKLOAD_ID = (
    "pyscenedetect-scene-boundary-synthetic-hard-cuts-dev-reference-v1"
)
SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_CAPABILITY_KEY = (
    "cv.surface:sha256:103c653697a761779a87ab4945fe040c"
    "0cd3c1d92c7a2e809b95befd8286fc64"
)
SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_FIXTURE_ID = (
    "quality-synthetic-hard-cuts-pyscenedetect-scene-boundary-preview-v1"
)
SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_QUALIFICATION_POLICY_REF = (
    "policy.performance.environment.synthetic_pyscenedetect_scene_boundary."
    "dev_reference_accuracy_only.v1"
)
SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE = (
    SYNTHETIC_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE
)
SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_BUILD_PROFILE = (
    SYNTHETIC_DEV_REFERENCE_BUILD_PROFILE
)

_PROCESSOR_PARAMS = {
    "threshold": 27.0,
    "minimum_gap": 1,
    "fps": 30.0,
}


class _SyntheticPySceneDetectOutputFailure(RuntimeError):
    pass


def synthetic_pyscenedetect_scene_boundary_processor_params(
) -> dict[str, object]:
    params = dict(_PROCESSOR_PARAMS)
    threshold = float(params["threshold"])
    minimum_gap = params["minimum_gap"]
    fps = float(params["fps"])
    if (
        not math.isfinite(threshold)
        or not 0.1 <= threshold <= 255.0
        or isinstance(minimum_gap, bool)
        or int(minimum_gap) < 1
        or not math.isfinite(fps)
        or fps <= 0.0
    ):
        raise ValueError(
            "synthetic PySceneDetect parameter contract drifted."
        )
    return params


def synthetic_pyscenedetect_scene_boundary_runtime_identity_refs(
) -> tuple[str, ...]:
    available, version, _reason = pyscenedetect_availability()
    normalized_version = str(version or "").strip()
    if (
        not available
        or not normalized_version
        or normalized_version == "unknown"
    ):
        raise ValueError(
            "exact PySceneDetect runtime identity is unavailable."
        )
    return (
        *synthetic_opencv_numpy_runtime_identity_refs(),
        f"scenedetect:{normalized_version}",
    )


def build_synthetic_pyscenedetect_scene_boundary_benchmark_spec(
    capability_key: str,
    *,
    threshold_profile_ref: str = "",
) -> CVQualityBenchmarkSpec:
    corpus = build_synthetic_scene_boundary_corpus_source()
    selected = (
        *corpus.golden_case_refs,
        *corpus.representative_case_refs,
    )
    if selected != SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_CASE_REFS:
        raise ValueError(
            "synthetic PySceneDetect case identity drifted."
        )
    return CVQualityBenchmarkSpec(
        evaluation_spec=CVQualityEvaluationSpec(
            capability_key=capability_key,
            evaluation_protocol_ref=(
                SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_EVALUATION_PROTOCOL_REF
            ),
            dataset_revision_refs=(
                SYNTHETIC_SCENE_BOUNDARY_DATASET_REVISION_REF,
            ),
            metric_refs=(EXACT_FRAME_BOUNDARY_F1_METRIC_REF,),
            threshold_profile_ref=threshold_profile_ref,
        ),
        corpus_manifest_ref=corpus.manifest.corpus_ref,
        case_refs=SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_CASE_REFS,
        annotation_revision_refs=(
            SYNTHETIC_SCENE_BOUNDARY_ANNOTATION_REVISION_REF,
        ),
        evaluator_ref=(
            SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_EVALUATOR_REF
        ),
        deterministic_seed=40_503,
        repeat_count=2,
        network_policy="deny",
    )


class SyntheticPySceneDetectSceneBoundaryEvaluator:
    """Run the optional provider over verified synthetic hard-cut cases."""

    def __init__(self, artifact_root: str | Path) -> None:
        self._artifact_root = Path(artifact_root).resolve()

    def evaluate(
        self,
        spec: CVQualityBenchmarkSpec,
        corpus,
        evidence_refs,
    ) -> CVQualityBenchmarkEvaluationResult:
        del evidence_refs
        if (
            spec.evaluator_ref
            != SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_EVALUATOR_REF
        ):
            raise ValueError(
                "synthetic PySceneDetect evaluator ref mismatch."
            )
        if spec.evaluation_spec.metric_refs != (
            EXACT_FRAME_BOUNDARY_F1_METRIC_REF,
        ):
            raise ValueError(
                "synthetic PySceneDetect metric mismatch."
            )
        try:
            repeats = tuple(
                self._measure_once(spec, corpus)
                for _index in range(spec.repeat_count)
            )
        except _SyntheticPySceneDetectOutputFailure:
            return CVQualityBenchmarkEvaluationResult(
                state=CVQualityBenchmarkState.FAILED,
                issue_codes=(
                    "quality.pyscenedetect_scene_boundary_output_unavailable",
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
        predicted_global = []
        ground_truth_global = []
        frame_offset = 0
        for case_ref in spec.case_refs:
            case = case_map.get(case_ref)
            if case is None:
                raise ValueError(
                    "synthetic PySceneDetect case is unavailable."
                )
            fixture = materialize_synthetic_scene_boundary_fixture(
                self._artifact_root,
                case,
            )
            predicted = self._predict_case(case_ref, fixture, corpus)
            predicted_global.extend(
                frame_offset + value for value in predicted
            )
            ground_truth_global.extend(
                frame_offset + value
                for value in fixture.boundary_frames
            )
            frame_offset += len(fixture.frames)
        if frame_offset <= 0:
            raise ValueError(
                "synthetic PySceneDetect selected no frames."
            )
        return measure_exact_frame_boundary_f1(
            predicted_global,
            ground_truth_global,
            evaluated_frame_count=frame_offset,
            dataset_revision_ref=corpus.dataset_revision_ref,
            dataset_slice_ref=(
                SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DATASET_SLICE_REF
            ),
        )

    @staticmethod
    def _predict_case(case_ref: str, fixture, corpus) -> tuple[int, ...]:
        if not pyscenedetect_availability()[0]:
            raise _SyntheticPySceneDetectOutputFailure()
        processor = PySceneDetectContentProcessor()
        processor.open(
            TemporalExecutionContext(
                run_id=f"quality:{case_ref}",
                params=(
                    synthetic_pyscenedetect_scene_boundary_processor_params()
                ),
            )
        )
        predicted = []
        try:
            for frame_index, frame in enumerate(fixture.frames):
                source_ref = SourceFrameRef(
                    asset_id=f"synthetic:{case_ref}",
                    asset_revision_id=corpus.dataset_revision_ref,
                    source_frame_ordinal=frame_index,
                )
                observation = processor.process(
                    DecodedFramePacket(
                        frame_index,
                        source_ref,
                        None,
                        frame,
                        "BGR",
                    )
                )
                payload = observation.payload
                score = payload.get("score")
                if (
                    observation.output_kind
                    != SCENE_BOUNDARY_OUTPUT_KIND
                    or observation.empty
                    or observation.sequence_number != frame_index
                    or observation.source_frame_ref != source_ref
                    or payload.get("schema_version")
                    != PYSCENEDETECT_BOUNDARY_SCHEMA_VERSION
                    or payload.get("coordinate_space")
                    != SCENE_BOUNDARY_COORDINATE_SPACE
                    or payload.get("clock_domain")
                    != SCENE_BOUNDARY_CLOCK_DOMAIN
                    or payload.get("units")
                    != PYSCENEDETECT_BOUNDARY_UNITS
                    or payload.get("algorithm")
                    != "pyscenedetect.content"
                    or not isinstance(payload.get("boundary"), bool)
                    or isinstance(score, bool)
                    or not isinstance(score, (int, float))
                    or not math.isfinite(float(score))
                    or float(score) < 0.0
                ):
                    raise _SyntheticPySceneDetectOutputFailure()
                if payload["boundary"]:
                    predicted.append(frame_index)
        finally:
            processor.close("quality_measurement_complete")
        return tuple(predicted)


def build_synthetic_pyscenedetect_scene_boundary_evaluator_registry(
    artifact_root: str | Path,
) -> CVQualityBenchmarkEvaluatorRegistry:
    return CVQualityBenchmarkEvaluatorRegistry().with_evaluator(
        SyntheticPySceneDetectSceneBoundaryEvaluator(artifact_root),
        evaluator_ref=(
            SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_EVALUATOR_REF
        ),
        implementation_ref=(
            SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_IMPLEMENTATION_REF
        ),
        deterministic=True,
        network_access=False,
    )


def _synthetic_pyscenedetect_scene_boundary_runner(
    metric_registry: CVQualityMetricRegistry,
    artifact_root: str | Path,
    *,
    clock: Callable[[], str] | None = None,
) -> CVQualityBenchmarkRunner:
    corpus = build_synthetic_scene_boundary_corpus_source().manifest
    root = Path(artifact_root).resolve()
    return CVQualityBenchmarkRunner(
        metric_registry,
        build_synthetic_pyscenedetect_scene_boundary_evaluator_registry(
            root
        ),
        SingleQualityCorpusManifestReader(
            corpus.corpus_ref,
            root / "corpus.json",
        ),
        DirectoryQualityCorpusArtifactVerifier(root),
        clock=clock,
    )


def measure_synthetic_pyscenedetect_scene_boundary_preview(
    source_record: CVQualityQualificationRecord,
    temporal_provider_registry: object,
    artifact_root: str | Path,
) -> CVQualityBenchmarkEvaluationResult:
    vertical = (
        build_pyscenedetect_scene_boundary_preview_quality_vertical(
            temporal_provider_registry
        )
    )
    runner = _synthetic_pyscenedetect_scene_boundary_runner(
        vertical.metric_registry,
        artifact_root,
    )
    return runner.measure(
        source_record,
        build_synthetic_pyscenedetect_scene_boundary_benchmark_spec(
            vertical.capability_key
        ),
    )


def build_synthetic_pyscenedetect_scene_boundary_preview_threshold_profile(
    baseline: CVQualityBenchmarkBaseline,
) -> CVQualityThresholdProfile:
    """Derive one non-release F1 envelope from an exact baseline."""

    if not isinstance(baseline, CVQualityBenchmarkBaseline):
        raise TypeError("baseline must be a typed quality baseline.")
    if baseline.status is not CVQualityBaselineStatus.OBSERVED_UNAPPROVED:
        raise ValueError(
            "synthetic PySceneDetect threshold needs an observation."
        )
    if (
        baseline.environment_profile_ref
        != SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_ENVIRONMENT_PROFILE_REF
    ):
        raise ValueError(
            "synthetic PySceneDetect threshold environment identity "
            "mismatch."
        )
    expected = build_synthetic_pyscenedetect_scene_boundary_benchmark_spec(
        SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_CAPABILITY_KEY
    )
    expected_identity = (
        expected.benchmark_ref,
        expected.evaluation_spec.capability_key,
        expected.evaluation_spec.evaluation_protocol_ref,
        expected.corpus_manifest_ref,
        expected.evaluator_ref,
        expected.evaluation_spec.metric_refs[0],
        expected.evaluation_spec.dataset_revision_refs[0],
        SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DATASET_SLICE_REF,
        EXACT_FRAME_BOUNDARY_F1_UNIT,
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
            "synthetic PySceneDetect threshold baseline identity mismatch."
        )
    if not 0.0 < baseline.value <= 1.0:
        raise ValueError(
            "synthetic PySceneDetect threshold needs F1 inside (0, 1]."
        )
    baseline_digest = baseline.baseline_ref.rsplit(":", 1)[-1]
    return CVQualityThresholdProfile(
        threshold_ref=(
            f"{SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_THRESHOLD_REF_PREFIX}."
            f"{baseline_digest[:16]}"
        ),
        metric_ref=EXACT_FRAME_BOUNDARY_F1_METRIC_REF,
        unit=EXACT_FRAME_BOUNDARY_F1_UNIT,
        direction=CVQualityMetricDirection.HIGHER_IS_BETTER,
        pass_limit=(
            baseline.value
            * SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_PASS_REGRESSION_FACTOR
        ),
        warn_limit=(
            baseline.value
            * SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_WARN_REGRESSION_FACTOR
        ),
        profile_revision=(
            "threshold_revision.scene_boundary.exact_frame_f1."
            "pyscenedetect_synthetic_preview.non_release_non_ci.v1@"
            f"{baseline.baseline_ref}"
        ),
    )


def build_synthetic_pyscenedetect_scene_boundary_dev_reference_workload_profile(
    capability_key: str,
) -> CVPerformanceWorkloadProfile:
    """Bind Plan 42 to the exact thresholdless PySceneDetect benchmark."""

    spec = build_synthetic_pyscenedetect_scene_boundary_benchmark_spec(
        capability_key
    )
    runtime_refs = (
        synthetic_pyscenedetect_scene_boundary_runtime_identity_refs()
    )
    scenedetect_ref = next(
        item for item in runtime_refs if item.startswith("scenedetect:")
    )
    runtime_parameters = {
        "backend_profile": "pyscenedetect.cpu",
        "device": "cpu",
        "evaluator_ref": (
            SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_EVALUATOR_REF
        ),
        "model_assets": "none",
        "network_policy": "deny",
        "processor_params_digest": synthetic_dev_reference_settings_digest(
            synthetic_pyscenedetect_scene_boundary_processor_params()
        ),
        "processor_params_ref": (
            SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PROCESSOR_PARAMS_REF
        ),
        "scenedetect_version": scenedetect_ref.removeprefix(
            "scenedetect:"
        ),
    }
    return CVPerformanceWorkloadProfile(
        workload_id=(
            SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_WORKLOAD_ID
        ),
        revision="1",
        family="temporal_video",
        capability_id=capability_key,
        fixture_id=(
            SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_FIXTURE_ID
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
                SYNTHETIC_SCENE_BOUNDARY_ANNOTATION_REVISION_REF
            ),
            "case_count": len(spec.case_refs),
            "dataset_revision_ref": (
                SYNTHETIC_SCENE_BOUNDARY_DATASET_REVISION_REF
            ),
            "evaluation_protocol_ref": (
                SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_EVALUATION_PROTOCOL_REF
            ),
            "repeat_count": spec.repeat_count,
        },
        runtime_parameters=runtime_parameters,
    )


def _pyscenedetect_scene_boundary_dev_reference_policy(
) -> SyntheticDevReferenceEnvironmentPolicy:
    qualification_policy_ref = (
        SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_QUALIFICATION_POLICY_REF
    )
    workload_builder = (
        build_synthetic_pyscenedetect_scene_boundary_dev_reference_workload_profile
    )
    return SyntheticDevReferenceEnvironmentPolicy(
        label="PySceneDetect scene boundary",
        capability_key=(
            SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_CAPABILITY_KEY
        ),
        environment_profile_ref=(
            SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_ENVIRONMENT_PROFILE_REF
        ),
        qualification_policy_ref=qualification_policy_ref,
        workload_builder=workload_builder,
        runtime_identity_refs=(
            synthetic_pyscenedetect_scene_boundary_runtime_identity_refs()
        ),
        build_profile=(
            SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_BUILD_PROFILE
        ),
        background_load_profile=(
            SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE
        ),
    )


def build_synthetic_pyscenedetect_scene_boundary_dev_reference_environment_observation(
    host_profile: CVPerformanceHostProfile,
    temporal_provider_registry: object,
    *,
    record_id: str,
    captured_at_utc: str,
    build_profile_manifest_bytes: bytes,
) -> CVPerformanceEnvironmentRecord:
    vertical = (
        build_pyscenedetect_scene_boundary_preview_quality_vertical(
            temporal_provider_registry
        )
    )
    return build_synthetic_dev_reference_environment_observation(
        _pyscenedetect_scene_boundary_dev_reference_policy(),
        host_profile,
        vertical.capability_key,
        record_id=record_id,
        captured_at_utc=captured_at_utc,
        build_profile_manifest_bytes=build_profile_manifest_bytes,
    )


def issue_synthetic_pyscenedetect_scene_boundary_dev_reference_qualification(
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
        _pyscenedetect_scene_boundary_dev_reference_policy(),
        environment,
        build_profile_manifest_bytes=build_profile_manifest_bytes,
        issued_at_utc=issued_at_utc,
        valid_from_utc=valid_from_utc,
        valid_until_utc=valid_until_utc,
        owner_ref=owner_ref,
        reviewer_refs=reviewer_refs,
        supersedes_record_ref=supersedes_record_ref,
    )


def validate_synthetic_pyscenedetect_scene_boundary_dev_reference_environment(
    environment: CVPerformanceEnvironmentRecord,
    qualification: CVPerformanceEnvironmentQualificationRecord,
    *,
    build_profile_manifest_bytes: bytes,
    at_utc: str,
) -> None:
    validate_synthetic_dev_reference_environment(
        _pyscenedetect_scene_boundary_dev_reference_policy(),
        environment,
        qualification,
        build_profile_manifest_bytes=build_profile_manifest_bytes,
        at_utc=at_utc,
    )


def capture_synthetic_pyscenedetect_scene_boundary_dev_reference_baseline(
    source_record: CVQualityQualificationRecord,
    environment: CVPerformanceEnvironmentRecord,
    environment_qualification: CVPerformanceEnvironmentQualificationRecord,
    temporal_provider_registry: object,
    artifact_root: str | Path,
    *,
    build_profile_manifest_bytes: bytes,
    captured_at_utc: str,
) -> CVQualityBenchmarkBaseline:
    """Capture one qualified, still-unapproved PySceneDetect baseline."""

    validate_synthetic_pyscenedetect_scene_boundary_dev_reference_environment(
        environment,
        environment_qualification,
        build_profile_manifest_bytes=build_profile_manifest_bytes,
        at_utc=captured_at_utc,
    )
    vertical = (
        build_pyscenedetect_scene_boundary_preview_quality_vertical(
            temporal_provider_registry
        )
    )
    capability_identity = environment.workload_profile.capability_id
    if (
        vertical.capability_key != capability_identity
        or source_record.capability_key != capability_identity
    ):
        raise ValueError(
            "PySceneDetect DEV baseline capability does not match "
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
            "PySceneDetect DEV baseline predates its environment observation"
        )
    spec = build_synthetic_pyscenedetect_scene_boundary_benchmark_spec(
        vertical.capability_key
    )
    result = measure_synthetic_pyscenedetect_scene_boundary_preview(
        source_record,
        temporal_provider_registry,
        artifact_root,
    )
    return capture_quality_baseline(
        spec,
        result,
        environment_profile_ref=(
            SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_ENVIRONMENT_PROFILE_REF
        ),
        code_identity_ref=environment.host_profile.code_identity,
        build_manifest_ref=environment.build_profile_manifest_digest,
        settings_snapshot_ref=environment.workload_profile.settings_digest,
        captured_at_utc=captured_at_utc,
        metric_registry=vertical.metric_registry,
    )


def run_synthetic_pyscenedetect_scene_boundary_dev_reference_evaluation(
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
    """Evaluate opt-in PySceneDetect F1 after DEV attestation."""

    validate_synthetic_dev_reference_evaluation_binding(
        _pyscenedetect_scene_boundary_dev_reference_policy(),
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
    profile = (
        build_synthetic_pyscenedetect_scene_boundary_preview_threshold_profile(
            baseline
        )
    )
    vertical = (
        build_pyscenedetect_scene_boundary_preview_quality_vertical(
            temporal_provider_registry,
            threshold_profile=profile,
        )
    )
    spec = build_synthetic_pyscenedetect_scene_boundary_benchmark_spec(
        vertical.capability_key,
        threshold_profile_ref=profile.threshold_ref,
    )
    record = _synthetic_pyscenedetect_scene_boundary_runner(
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
            SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_ENVIRONMENT_PROFILE_REF
        ),
        model_manifest_refs=model_manifest_refs,
        settings_snapshot_ref=settings_snapshot_ref,
        reviewer_refs=reviewer_refs,
    )
    if (
        record.environment_profile_ref
        != SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_ENVIRONMENT_PROFILE_REF
        or record.assessment.threshold_profile_ref != profile.threshold_ref
    ):
        raise RuntimeError(
            "synthetic PySceneDetect preview scope contract was not "
            "preserved."
        )
    return replace(
        record,
        environment_qualification_ref=environment_qualification.record_ref,
        record_ref="",
    )


__all__ = [
    "SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_BACKGROUND_LOAD_PROFILE",
    "SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_BUILD_PROFILE",
    "SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_CAPABILITY_KEY",
    "SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_FIXTURE_ID",
    "SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_QUALIFICATION_POLICY_REF",
    "SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DEV_REFERENCE_WORKLOAD_ID",
    "SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_CASE_REFS",
    "SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_DATASET_SLICE_REF",
    "SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_EVALUATION_PROTOCOL_REF",
    "SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_EVALUATOR_REF",
    "SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_IMPLEMENTATION_REF",
    "SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_ENVIRONMENT_PROFILE_REF",
    "SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_PASS_REGRESSION_FACTOR",
    "SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_THRESHOLD_REF_PREFIX",
    "SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PREVIEW_WARN_REGRESSION_FACTOR",
    "SYNTHETIC_PYSCENEDETECT_SCENE_BOUNDARY_PROCESSOR_PARAMS_REF",
    "SyntheticPySceneDetectSceneBoundaryEvaluator",
    "build_synthetic_pyscenedetect_scene_boundary_dev_reference_"
    "environment_observation",
    "build_synthetic_pyscenedetect_scene_boundary_dev_reference_workload_profile",
    "build_synthetic_pyscenedetect_scene_boundary_benchmark_spec",
    "build_synthetic_pyscenedetect_scene_boundary_evaluator_registry",
    "build_synthetic_pyscenedetect_scene_boundary_preview_threshold_profile",
    "capture_synthetic_pyscenedetect_scene_boundary_dev_reference_baseline",
    "issue_synthetic_pyscenedetect_scene_boundary_dev_reference_qualification",
    "measure_synthetic_pyscenedetect_scene_boundary_preview",
    "run_synthetic_pyscenedetect_scene_boundary_dev_reference_evaluation",
    "synthetic_pyscenedetect_scene_boundary_processor_params",
    "synthetic_pyscenedetect_scene_boundary_runtime_identity_refs",
    "validate_synthetic_pyscenedetect_scene_boundary_dev_reference_environment",
]
