"""Finite imports keep optional speech/ML/Code providers outside ordinary Canvas tests."""

from .base import LiveJourneyExecution
from .catalog import SCENARIOS

IDS = frozenset(item.scenario_id for item in SCENARIOS)


def create(identity, context, parameters, parent):
    if identity == "canvas.project-actions":
        from .canvas_project_actions import create_execution
        return create_execution(context, parameters=parameters, parent=parent)
    if identity == "selector.project-performance":
        from .project_performance import create_execution
        return create_execution(context, parameters=parameters, parent=parent)
    if identity == "selector.project-responsiveness":
        from .project_responsiveness import create_execution
        return create_execution(context, parameters=parameters, parent=parent)
    if identity == "selector.frame-edit-load":
        from .frame_edit_load import create_execution
        return create_execution(context, parameters=parameters, parent=parent)
    if identity == "agent.mcp-ui-load":
        from .agent_mcp_ui_load import create_execution
        return create_execution(context, parameters=parameters, parent=parent)
    if identity == "experimental.valve-agent-demo":
        from .valve_agent_demo import ValveAgentDemoExecution
        return ValveAgentDemoExecution(context, parameters=parameters, parent=parent)
    if identity == "cv.graph-authoring-workflow":
        from ..cv_graph_demo.workflow import GraphWorkflowExecution
        return GraphWorkflowExecution(context, parameters=parameters, parent=parent)
    if identity == "canvas.map-lesson-workflow":
        from ..canvas_map_demo.workflow import MapLessonExecution
        return MapLessonExecution(context, parameters=parameters, parent=parent)
    if identity == "cv.graph-composition":
        from .cv_graph_composition import create_execution
        return create_execution(context, parameters=parameters, parent=parent)
    if identity == "experimental.cv-frame-trials-demo":
        from .cv_frame_trials_demo import create_execution
        return create_execution(context, parameters=parameters, parent=parent)
    if identity == "cv.timeline-frame-trials":
        from .cv_frame_trials import create_execution
        return create_execution(context, parameters=parameters, parent=parent)
    if identity == "camera-calibration.mono-workflow":
        from .camera_calibration import create_execution
        return create_execution(context, parameters=parameters, parent=parent)
    if identity == "authoring.recorded-agent":
        from ..recorded_agent_demo.authoring import RecordedAgentAuthoringExecution
        return RecordedAgentAuthoringExecution(context, parameters=parameters, parent=parent)
    if identity == "settings.reset":
        from .settings_reset import preserve_settings_reset_fixture, settings_reset
        return LiveJourneyExecution(context, scenario_id=identity, parameters=parameters,
                                    journey=settings_reset, parent=parent, prepare=False,
                                    before_selector=preserve_settings_reset_fixture)
    if identity == "settings.history":
        from .settings_history import preserve_settings_history_fixture, settings_history
        return LiveJourneyExecution(context, scenario_id=identity, parameters=parameters,
                                    journey=settings_history, parent=parent, prepare=False,
                                    before_selector=preserve_settings_history_fixture)
    if identity == "settings.cv-open":
        from .cv_settings_open import cv_settings_open
        return LiveJourneyExecution(context, scenario_id=identity, parameters=parameters,
                                    journey=cv_settings_open, parent=parent, prepare=False)
    if identity == "runtime.selected-window":
        from .runtime_window import selected_window
        return LiveJourneyExecution(context, scenario_id=identity, parameters=parameters,
                                    journey=selected_window, parent=parent, prepare=False)
    if identity == "runtime.existing-python":
        from .runtime_python import existing_python
        return LiveJourneyExecution(context, scenario_id=identity, parameters=parameters,
                                    journey=existing_python, parent=parent, prepare=False)
    if identity == "selector.image-edit-markup":
        from .image_edit_markup import image_edit_markup
        return LiveJourneyExecution(context, scenario_id=identity, parameters=parameters,
                                    journey=image_edit_markup, parent=parent, prepare=False)
    if identity == "selector.markup-frame-transfer":
        from .markup_frame_transfer import create_execution
        return create_execution(context, parameters=parameters, parent=parent)
    if identity in {"capture.screen-snip", "capture.screen-snip-overlay"}:
        from .screen_snip import create_execution
        return create_execution(context, parameters=parameters, parent=parent,
                                overlay=identity == "capture.screen-snip-overlay")
    if identity == "capture.explicit-screenshot":
        from .single_shot import explicit_screenshot
        return LiveJourneyExecution(context, scenario_id=identity, parameters=parameters,
                                    journey=explicit_screenshot, parent=parent, prepare=False)
    if identity == "demo.explorer-agent":
        from .explorer_demo import ExplorerDemoExecution, explorer_demo
        return ExplorerDemoExecution(context, scenario_id=identity, parameters=parameters,
                                     journey=explorer_demo, parent=parent)
    if identity == "agent.sequence-owner":
        from .sequence_owner import sequence_owner
        return LiveJourneyExecution(context, scenario_id=identity, parameters=parameters,
                                    journey=sequence_owner, parent=parent)
    if identity == "agent.cv-action-presentation":
        from .agent_cv_presentation import agent_cv_presentation
        return LiveJourneyExecution(context, scenario_id=identity, parameters=parameters,
                                    journey=agent_cv_presentation, parent=parent)
    if identity == "agent.application-settings":
        from .application_agent import application_agent
        return LiveJourneyExecution(context, scenario_id=identity, parameters=parameters,
                                    journey=application_agent, parent=parent, prepare=False)
    if identity == "learning.model-catalog":
        from .learning_catalog import LearningCatalogExecution
        return LearningCatalogExecution(context, parameters=parameters, parent=parent)
    if identity == "capture.live-source":
        from .capture_live import CaptureLiveExecution
        return CaptureLiveExecution(context, parameters=parameters, parent=parent)
    if identity == "selector.workspace-layout":
        from .workspace_layout import create_execution
        return create_execution(context, parameters=parameters, parent=parent)
    if identity == "capture.timeline-layout":
        from .timeline_layout import create_execution
        return create_execution(context, parameters=parameters, parent=parent)
    if identity == "selector.ux-survey":
        from .ux_survey import create_execution
        return create_execution(context, parameters=parameters, parent=parent)
    if identity == "cv.segment-save":
        from .segment_save import segment_save
        return LiveJourneyExecution(context, scenario_id=identity, parameters=parameters, journey=segment_save, parent=parent)
    if identity == "cv.sam-preloader":
        from .sam_preloader import SAMPreloadExecution
        return SAMPreloadExecution(context, parameters=parameters, parent=parent)
    if identity == "demo.setup-models-accounts":
        from ..setup_tour.execution import SetupTourExecution
        return SetupTourExecution(context, parameters=parameters, parent=parent)
    if identity == "demo.documentation-surfaces":
        from ..documentation_tour.execution import DocumentationTourExecution
        return DocumentationTourExecution(context, parameters=parameters, parent=parent)
    if identity == "demo.agent-skills":
        from ..agent_skills_demo.execution import AgentSkillsDemoExecution
        return AgentSkillsDemoExecution(context, parameters=parameters, parent=parent)
    if identity == "demo.mcp-practice":
        from ..mcp_practice_demo.execution import McpPracticeDemoExecution
        return McpPracticeDemoExecution(context, parameters=parameters, parent=parent)
    if identity == "demo.context-feedback":
        from ..feedback_demo.execution import FeedbackDemoExecution
        return FeedbackDemoExecution(context, parameters=parameters, parent=parent)
    if identity == "code.workspace-recovery":
        from .code_recovery_execution import CodeWorkspaceRecoveryExecution
        return CodeWorkspaceRecoveryExecution(context, parameters=parameters, parent=parent)
    if identity == "demo.canvas-multiselect":
        from .canvas_multiselect import CanvasMultiSelectExecution, canvas_multiselect
        return CanvasMultiSelectExecution(context, scenario_id=identity, parameters=parameters,
                                          journey=canvas_multiselect, parent=parent)
    if identity.startswith("demo.canvas-profile-"):
        from .canvas_tool_tours import CanvasToolTourExecution, canvas_tool_tours
        return CanvasToolTourExecution(context, scenario_id=identity, parameters=parameters,
                                       journey=canvas_tool_tours, parent=parent)
    if identity == "demo.canvas-comparison":
        from .canvas_comparison import CanvasComparisonExecution, canvas_comparison
        return CanvasComparisonExecution(context, scenario_id=identity, parameters=parameters,
                                         journey=canvas_comparison, parent=parent)
    if identity == "demo.program-overview":
        from ..program_overview.execution import ProgramOverviewExecution
        return ProgramOverviewExecution(context, parameters=parameters, parent=parent)
    if identity == "demo.cv-lighting":
        from ..lighting_demo.execution import LightingDemoExecution
        return LightingDemoExecution(context, parameters=parameters, parent=parent)
    if identity == "demo.cv-graph":
        from ..cv_graph_demo.execution import GraphDemoExecution
        return GraphDemoExecution(context, parameters=parameters, parent=parent)
    if identity == "demo.canvas-project-map":
        from ..canvas_map_demo.execution import MapDemoExecution
        return MapDemoExecution(context, parameters=parameters, parent=parent)
    if identity in {"demo.applied-coins", "demo.applied-color", "demo.applied-document"}:
        from ..applied_cv_demo.execution import AppliedCVExecution
        return AppliedCVExecution(context, scenario_id=identity, parameters=parameters, parent=parent)
    if identity == "demo.applied-learning":
        from ..applied_learning_demo.execution import AppliedLearningExecution
        return AppliedLearningExecution(context, parameters=parameters, parent=parent)
    if identity == "demo.applied-code":
        from ..applied_code_demo.execution import AppliedCodeExecution
        return AppliedCodeExecution(context, parameters=parameters, parent=parent)
    if identity == "demo.sequence-scene-boundaries":
        from ..sequence_scene_demo.execution import SequenceSceneExecution
        return SequenceSceneExecution(context, parameters=parameters, parent=parent)
    if identity == "demo.applied-capture":
        from ..applied_capture_demo.execution import AppliedCaptureExecution
        return AppliedCaptureExecution(context, parameters=parameters, parent=parent)
    if identity == "demo.applied-workspace":
        from ..applied_workspace_demo.execution import AppliedWorkspaceExecution
        return AppliedWorkspaceExecution(context, parameters=parameters, parent=parent)
    if identity in {"demo.cv-code-method", "demo.cv-ai-method"}:
        from .custom_method_demo import CustomMethodDemoExecution, custom_method_demonstration
        return CustomMethodDemoExecution(context, scenario_id=identity, parameters=parameters,
                                         journey=custom_method_demonstration, parent=parent)
    if identity in {"demo.cv-practice-edges", "demo.cv-practice-color", "demo.cv-practice-threshold"}:
        from .cv_demonstration import CVDemonstrationExecution, cv_demonstration
        return CVDemonstrationExecution(context, scenario_id=identity, parameters=parameters,
                                        journey=cv_demonstration, parent=parent)
    if identity == "project.persistence-cycle":
        from .persistence import PersistenceCycleExecution, phase, observe_timeline_restore
        if parameters["phase"] == "cycle":
            return PersistenceCycleExecution(context, parameters=parameters, parent=parent)
        return LiveJourneyExecution(context, scenario_id=identity, parameters=parameters, journey=phase,
                                    parent=parent, prepare=False, retain_project=True,
                                    before_selector=observe_timeline_restore)
    if identity in {"canvas.coordinates", "canvas.keyboard-focus", "canvas.command-sequence"}:
        from .frames import coordinates, keyboard_focus, command_sequence
        callback = {"canvas.coordinates": coordinates, "canvas.keyboard-focus": keyboard_focus,
                    "canvas.command-sequence": command_sequence}[identity]
    elif identity == "canvas.stress":
        from .stress import stress
        callback = stress
    elif identity in {"cv.automatic-deferred", "cv.stale-completion"}:
        from .cv import automatic_deferred, stale_completion
        callback = automatic_deferred if identity == "cv.automatic-deferred" else stale_completion
    elif identity == "capture.sequence-path":
        from .capture_sequence_path import sequence_path
        # The journey imports its own series and keeps it in the isolated child.
        return LiveJourneyExecution(context, scenario_id=identity, parameters=parameters,
                                    journey=sequence_path, parent=parent, retain_project=True)
    elif identity == "cv.save-as-reopen":
        from .cv_save_as import save_as_reopen
        # The journey switches to the saved copy; the isolated child keeps it.
        return LiveJourneyExecution(context, scenario_id=identity, parameters=parameters,
                                    journey=save_as_reopen, parent=parent, retain_project=True)
    elif identity == "app.failure-recovery":
        from .recovery import failure_recovery
        callback = failure_recovery
    elif identity == "code.workspace-ux":
        from .code_workspace_ux import code_workspace_ux
        callback = code_workspace_ux
    elif identity == "code.canvas-navigation":
        from .code_canvas_navigation import code_canvas_navigation
        callback = code_canvas_navigation
    elif identity == "cv.revision-runtime":
        from .delivery import revision_runtime
        callback = revision_runtime
    elif identity == "learning.dataset-model-binding":
        from .models import dataset_binding
        callback = dataset_binding
    elif identity == "voice.recognition.external":
        from .speech import recognition
        callback = recognition
    elif identity == "code.codex.external":
        from .codex import native_codex
        callback = native_codex
    elif identity == "code.codex-agent.external":
        from .codegen_codex import codegen_codex_agent
        callback = codegen_codex_agent
    elif identity == "code.video-editor-cv.external":
        from .video_editor_cv import create_execution
        return create_execution(context, parameters, parent)
    elif identity == "code.video-editor-cv.run":
        from .video_editor_runtime import create_execution
        return create_execution(context, parameters, parent)
    elif identity == "code.handoff.external":
        from .handoff import code_handoff
        callback = code_handoff
    elif identity in {"llm.image.external", "cv.action-vision.external"}:
        from .llm_media import test_window_image, action_images
        callback = test_window_image if identity == "llm.image.external" else action_images
    elif identity == "llm.cancellation.external":
        from .llm_cancellation import cancellation
        callback = cancellation
    elif identity == "agent.context.external":
        from .agent_context import agent_context
        callback = agent_context
    elif identity == "agent.annotation-demo.external":
        from .agent_annotation import agent_annotation
        from .agent_annotation_execution import AgentAnnotationExecution
        return AgentAnnotationExecution(context, scenario_id=identity, parameters=parameters,
                                            journey=agent_annotation, parent=parent)
    elif identity == "agent.shotcut-project.external":
        from .shotcut_project import create_execution
        return create_execution(context, parameters, parent)
    elif identity == "shotcut.project-edit":
        from .shotcut_project_edit import create_execution
        return create_execution(context, parameters, parent)
    elif identity == "agent.delegated-workflow.external":
        from .delegated_workflow import delegated_workflow, DelegatedWorkflowExecution
        return DelegatedWorkflowExecution(context, scenario_id=identity, parameters=parameters,
                                          journey=delegated_workflow, parent=parent)
    elif identity == "agent.sequence-cv.external":
        from .sequence_agent import sequence_agent, SequenceAgentExecution
        return SequenceAgentExecution(context, scenario_id=identity, parameters=parameters,
                                      journey=sequence_agent, parent=parent)
    elif identity == "agent.explorer-items.external":
        from .explorer_items import explorer_items, ExplorerItemsExecution
        return ExplorerItemsExecution(context, scenario_id=identity, parameters=parameters,
                                      journey=explorer_items, parent=parent)
    elif identity in {"agent.chat.external", "agent.actions.external", "selector.semantic.external", "learning.agent.external"}:
        from .llm_consumers import agent, agent_actions, semantic, training
        callback = {"agent.chat.external": agent, "selector.semantic.external": semantic,
                    "agent.actions.external": agent_actions, "learning.agent.external": training}[identity]
    elif identity in {"llm.chatgpt.external", "llm.api.external", "llm.local.external", "cv.vision.external", "code.generation.external"}:
        from .llm_services import connection, vision, code_generation
        callback = vision if identity == "cv.vision.external" else code_generation if identity == "code.generation.external" else connection
    else:
        raise ValueError(f"Unknown journey: {identity}")
    return LiveJourneyExecution(context, scenario_id=identity, parameters=parameters, journey=callback, parent=parent)
