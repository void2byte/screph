"""Explicit desktop composition for first-party Run and inspect targets."""

from __future__ import annotations

from pathlib import Path

from .catalog import RuntimeTargetCatalog
from .contracts import RuntimeCatalogContext
from .controller import RunInspectionController


def build_final_code_target_configuration(
    *,
    initial_script_path: str | Path | None,
    launch_spec=None,
    blocking_reason: str | None = None,
    scenario_id: str | None = None,
) -> dict[str, object]:
    """Return the exact Final Code identity stored in a catalog context."""

    if launch_spec is not None:
        configuration = {
            "file_path": launch_spec.subject.file_path,
            "subject_id": launch_spec.subject.subject_id,
            "subject_revision": launch_spec.subject.subject_revision,
            "subject_digest": launch_spec.subject.digest,
            "executable": launch_spec.executable,
            "argv": launch_spec.argv,
            "cwd": launch_spec.cwd,
        }
        if scenario_id is not None:
            configuration["scenario_id"] = str(scenario_id).strip()
        return configuration
    if blocking_reason:
        return {
            "file_path": (
                str(Path(initial_script_path).expanduser().resolve(strict=False))
                if initial_script_path
                else ""
            ),
            "blocking_reason": str(blocking_reason),
        }
    return {}


def build_default_runtime_target_catalog(
    *,
    settings_manager=None,
    gui_run_output_root: Path | None = None,
    capture_source_provider=None,
    cv_runtime_trace_snapshot=None,
    temporal_run_evidence_ref=None,
    temporal_processor_registry=None,
    temporal_run_service=None,
    temporal_project_binding=None,
    training_run_observer_ref=None,
    image_model_runtime_ref=None,
    image_model_python_executable=None,
    final_code_launch_spec=None,
    final_code_blocking_reason: str | None = None,
    final_code_project_id: str | None = None,
    final_code_project_revision: str | None = None,
    final_code_report_publisher=None,
    final_code_scenario_service=None,
    final_code_scenario_ref=None,
    final_code_start_guard=None,
) -> RuntimeTargetCatalog:
    """Compose installed first-party providers without discovery or fallback."""

    from automation_runtime.manager_gui.automation_manager.runtime_target import (
        GuiAutomationRuntimeTargetProvider,
    )
    from screen_selector.capture.application.runtime_preview_target import (
        CaptureSourcePreviewRuntimeTargetProvider,
    )
    from screen_selector.cv.pipeline.runtime_target import (
        CvRuntimeTraceTargetProvider,
    )
    from screen_selector.cv.result_store.runtime_target import (
        TemporalRuntimeTargetProvider,
    )
    from runtime.ml.model_target import (
        ImageModelRuntimeTargetProvider,
        persistent_inference_session_factory,
    )
    from runtime.ml.training_observer_target import (
        TrainingRunObserverRuntimeTargetProvider,
    )
    from ide_interaction.codegen.runtime_target import (
        FinalCodeRuntimeTargetProvider,
    )

    if final_code_scenario_ref is not None and final_code_scenario_service is None:
        raise ValueError(
            "final_code_scenario_ref requires final_code_scenario_service"
        )
    if final_code_scenario_ref is not None:
        from ide_interaction.codegen.final_code_scenarios import (
            FinalCodeScenarioProjectService,
        )
        from runtime.inspection import ArtifactPayloadRef

        if not isinstance(
            final_code_scenario_service,
            FinalCodeScenarioProjectService,
        ):
            raise TypeError(
                "final_code_scenario_service must be a "
                "FinalCodeScenarioProjectService"
            )
        if not isinstance(final_code_scenario_ref, ArtifactPayloadRef):
            raise TypeError(
                "final_code_scenario_ref must be an ArtifactPayloadRef"
            )
        if final_code_report_publisher is not None:
            raise ValueError(
                "stored Final Code scenario cannot accompany report_publisher"
            )
        if (
            final_code_launch_spec is None
            or final_code_project_id is None
            or final_code_project_revision is None
        ):
            raise ValueError(
                "stored Final Code scenario requires exact launch/project binding"
            )
        final_code_scenario_service.require_resolved(
            final_code_scenario_ref,
            launch_spec=final_code_launch_spec,
            project_id=final_code_project_id,
            project_revision=final_code_project_revision,
        )

    temporal_stream_provider = None
    if (
        temporal_processor_registry is not None
        and temporal_run_service is not None
        and temporal_project_binding is not None
    ):
        from screen_selector.cv.temporal.runtime_target import (
            TemporalStreamRuntimeTargetProvider,
        )

        temporal_stream_provider = TemporalStreamRuntimeTargetProvider(
            processor_registry=temporal_processor_registry,
            run_service=temporal_run_service,
            project_binding=temporal_project_binding,
            source_provider=capture_source_provider,
        )

    return RuntimeTargetCatalog(
        (
            CaptureSourcePreviewRuntimeTargetProvider(
                source_provider=capture_source_provider,
            ),
            CvRuntimeTraceTargetProvider(cv_runtime_trace_snapshot),
            TemporalRuntimeTargetProvider(
                temporal_run_evidence_ref,
                stream_provider=temporal_stream_provider,
            ),
            TrainingRunObserverRuntimeTargetProvider(
                training_run_observer_ref
            ),
            ImageModelRuntimeTargetProvider(
                runtime_ref=image_model_runtime_ref,
                source_provider=capture_source_provider,
                inference_session_factory=(
                    persistent_inference_session_factory(
                        image_model_python_executable
                    )
                    if image_model_python_executable is not None
                    else None
                ),
            ),
            FinalCodeRuntimeTargetProvider(
                final_code_launch_spec,
                project_id=(
                    final_code_project_id
                    if final_code_launch_spec is not None
                    else None
                ),
                project_revision=(
                    final_code_project_revision
                    if final_code_launch_spec is not None
                    else None
                ),
                blocking_reason=(
                    final_code_blocking_reason
                    if final_code_launch_spec is None
                    else None
                ),
                report_publisher=final_code_report_publisher,
                scenario_service=final_code_scenario_service,
                start_guard=final_code_start_guard,
            ),
            GuiAutomationRuntimeTargetProvider(
                settings_manager=settings_manager,
                run_output_root=gui_run_output_root,
            ),
        )
    )


def build_run_inspection_controller(
    *,
    program_mode: object,
    initial_script_path: str | Path | None = None,
    project_id: str | None = None,
    project_revision: str | None = None,
    settings_manager=None,
    gui_run_output_root: Path | None = None,
    capture_source_provider=None,
    cv_runtime_trace_snapshot=None,
    temporal_run_evidence_ref=None,
    temporal_processor_registry=None,
    temporal_run_service=None,
    temporal_project_binding=None,
    training_run_observer_ref=None,
    image_model_runtime_ref=None,
    image_model_configuration=None,
    image_model_python_executable=None,
    final_code_launch_spec=None,
    final_code_blocking_reason: str | None = None,
    final_code_report_publisher=None,
    final_code_scenario_service=None,
    final_code_scenario_ref=None,
    final_code_start_guard=None,
    source=None,
) -> RunInspectionController:
    mode_value = getattr(program_mode, "value", program_mode)
    normalized_mode = str(mode_value or "").strip().lower()
    if not normalized_mode:
        raise ValueError("program_mode must be provided explicitly")
    target_configurations = {}
    if initial_script_path:
        target_configurations["screph.gui_automation.script"] = {
            "script_path": str(Path(initial_script_path).expanduser().resolve(strict=False))
        }
    if (
        image_model_runtime_ref is not None
        and image_model_configuration is None
    ):
        raise ValueError(
            "image_model_runtime_ref requires image_model_configuration"
        )
    if (
        image_model_python_executable is not None
        and image_model_runtime_ref is None
    ):
        raise ValueError(
            "image_model_python_executable requires image_model_runtime_ref"
        )
    if image_model_configuration is not None:
        target_configurations["screph.ml.image_model_preview"] = dict(
            image_model_configuration
        )
    final_code_configuration = build_final_code_target_configuration(
        initial_script_path=initial_script_path,
        launch_spec=final_code_launch_spec,
        blocking_reason=final_code_blocking_reason,
        scenario_id=(
            str(final_code_scenario_ref.metadata.get("scenario_id") or "")
            if final_code_scenario_ref is not None
            else None
        ),
    )
    if final_code_configuration:
        target_configurations["screph.codegen.final_code"] = (
            final_code_configuration
        )
    context = RuntimeCatalogContext(
        program_mode=normalized_mode,
        project_id=project_id,
        project_revision=project_revision,
        source=source,
        target_configurations=target_configurations,
    )
    return RunInspectionController(
        build_default_runtime_target_catalog(
            settings_manager=settings_manager,
            gui_run_output_root=gui_run_output_root,
            capture_source_provider=capture_source_provider,
            cv_runtime_trace_snapshot=cv_runtime_trace_snapshot,
            temporal_run_evidence_ref=temporal_run_evidence_ref,
            temporal_processor_registry=temporal_processor_registry,
            temporal_run_service=temporal_run_service,
            temporal_project_binding=temporal_project_binding,
            training_run_observer_ref=training_run_observer_ref,
            image_model_runtime_ref=image_model_runtime_ref,
            image_model_python_executable=image_model_python_executable,
            final_code_launch_spec=final_code_launch_spec,
            final_code_blocking_reason=final_code_blocking_reason,
            final_code_project_id=project_id,
            final_code_project_revision=project_revision,
            final_code_report_publisher=final_code_report_publisher,
            final_code_scenario_service=final_code_scenario_service,
            final_code_scenario_ref=final_code_scenario_ref,
            final_code_start_guard=final_code_start_guard,
        ),
        context,
    )


__all__ = [
    "build_default_runtime_target_catalog",
    "build_final_code_target_configuration",
    "build_run_inspection_controller",
]
