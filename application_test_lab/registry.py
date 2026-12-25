"""Finite scenario factory; application/ML code loads only for the selected test."""

from .context import ScenarioContext
from .execution import ImmediateExecution, ScenarioExecution


def create_execution(scenario_id: str, context: ScenarioContext, *, parameters=None, parent=None) -> ScenarioExecution:
    if scenario_id == "agent.codex-desktop.external":
        from .agent_codex_desktop import create

        return create(context, parameters, parent)
    if scenario_id == "app.llm-settings.ux":
        from .llm_settings_scenario import LLMSettingsUXExecution

        return LLMSettingsUXExecution(context, parent, parameters=parameters)
    if scenario_id == "experimental.shotcut-mcp-workflow":
        from .shotcut_mcp_film import create
        return create(context, parameters, parent)
    if scenario_id in {"experimental.plugin-authoring-workflow", "experimental.plugin-authoring-film"}:
        from .plugin_authoring_film import create, definitions
        if not definitions():
            raise ValueError("Plugin film experiments are not enabled for this session")
        return create(context, parameters, parent, scenario_id=scenario_id)
    if scenario_id in {"experimental.agent-project-workflow", "experimental.agent-project-film"}:
        from .canvas_map_demo import agent_project_film
        film = agent_project_film()
        if film is None:
            raise ValueError("The agent project film is not available in this session")
        return film.create(context, parameters, parent, scenario_id=scenario_id)
    if scenario_id in {"plugins.conformance.exercise", "plugins.conformance.absent"}:
        from .plugin_conformance_scenario import create
        return create(context, parameters, parent, scenario_id=scenario_id)
    if scenario_id in {"plugins.personal.connect", "plugins.personal.mount"}:
        from .plugin_scenario import create
        return create(context, parameters, parent, scenario_id=scenario_id)
    if scenario_id == "plugins.agent-authoring.external":
        from .plugin_authoring_scenario import create
        return create(context, parameters, parent)
    if scenario_id == "app.feedback.agent-tasks":
        from .feedback_agent_scenario import create
        return create(context, parameters, parent)
    if scenario_id == "experimental.wood-toolpaths":
        from .wood_toolpaths import create, definitions
        if not definitions():
            raise ValueError("Wood film experiments are not enabled for this session")
        return create(context, parameters, parent)
    if scenario_id in {"experimental.cnc-vision-authoring", "experimental.cnc-vision-verification", "experimental.cnc-vision-demonstration",
                       "experimental.camera-calibration-verification", "experimental.camera-calibration-demonstration", "experimental.cnc-runtime-module", "experimental.cnc-runtime-demonstration"}:
        from .cnc_vision import create, definitions
        if not definitions():
            raise ValueError("CNC vision experiments are not enabled for this session")
        return create(context, parameters, parent, scenario_id=scenario_id)
    if scenario_id in {"experimental.ros-quick-workflow", "experimental.ros-quick-demo"}:
        from .ros_quick import create, definitions
        if not definitions():
            raise ValueError("ROS quick experiments are not enabled for this session")
        return create(context, parameters, parent, scenario_id=scenario_id)
    if scenario_id == "experimental.ros-workflow":
        from .ros_film import experimental_definitions
        from .ros_film.workflow import create

        if not experimental_definitions():
            raise ValueError("ROS workflow experiments are not enabled for this session")
        return create(context, parameters or {}, parent)
    if scenario_id in {"experimental.ros-film", "experimental.ros-film-autotune-authoring", "experimental.ros-film-autotune-replay"}:
        from .ros_film import create, create_auto_tune, experimental_definitions

        if not experimental_definitions():
            raise ValueError("ROS film experiments are not enabled for this session")
        if scenario_id == "experimental.ros-film":
            return create(context, parameters or {}, parent)
        return create_auto_tune(context, parameters or {}, parent, scenario_id=scenario_id)
    if scenario_id == "app.program-mode.projection":
        from .program_mode_scenario import create

        return create(context, parameters, parent)
    if scenario_id == "experimental.intro-film-language":
        from .intro_film import experimental_definitions
        from .intro_film.language import FilmLanguageExecution

        if not experimental_definitions():
            raise ValueError("Introductory film experiments are not enabled for this session")
        return FilmLanguageExecution(context, parameters, parent)
    if scenario_id == "experimental.intro-film-agent-code":
        from .intro_film import experimental_definitions
        from .intro_film.agent_code import create

        if not experimental_definitions():
            raise ValueError("Introductory film experiments are not enabled for this session")
        return create(context, parameters or {}, parent)
    if scenario_id in {"experimental.intro-film-agent-authoring", "experimental.intro-film-agent-replay"}:
        from .intro_film import experimental_definitions
        from .intro_film.agent_recordings import AUTHORING_ID, create_authoring, create_replay

        if not experimental_definitions():
            raise ValueError("Introductory film experiments are not enabled for this session")
        factory = create_authoring if scenario_id == AUTHORING_ID else create_replay
        return factory(context, parameters or {}, parent)
    if scenario_id == "experimental.intro-film-parts":
        from .intro_film import create, experimental_definitions

        if not experimental_definitions():
            raise ValueError("Introductory film experiments are not enabled for this session")
        return create(context, parameters or {}, parent)
    if scenario_id == "app.ui-web-export":
        from .qt_web.scenario import QtWebExportExecution

        return QtWebExportExecution(context, parent, parameters=parameters)
    if scenario_id == "app.feedback.journey":
        from .feedback_scenario import FeedbackJourneyExecution

        return FeedbackJourneyExecution(context, parameters=parameters or {}, parent=parent)
    from .guided_tour.catalog import GUIDED_TOUR_SCENARIOS
    if scenario_id in {item.scenario_id for item in GUIDED_TOUR_SCENARIOS}:
        from .guided_tour.execution import GuidedTourExecution

        return GuidedTourExecution(context, parameters=parameters, parent=parent, scenario_id=scenario_id)
    if scenario_id == "capture.screen-responsiveness":
        from .capture_scenario import CaptureResponsivenessExecution

        return CaptureResponsivenessExecution(context, parent)
    if scenario_id == "capture.action-sequence":
        from .action_capture_scenario import ActionSequenceCaptureExecution

        return ActionSequenceCaptureExecution(context, parent, parameters=parameters)
    from .journeys.registry import IDS, create
    if scenario_id in IDS:
        return create(scenario_id, context, parameters or {}, parent)
    if scenario_id == "cv.authoring-to-detection.synthetic":
        from .authoring_cycle.execution import SyntheticObjectWorkflowExecution

        return SyntheticObjectWorkflowExecution(context, parameters=parameters, parent=parent)
    if scenario_id.startswith("canvas."):
        from .canvas.execution import CanvasScenarioExecution

        return CanvasScenarioExecution(scenario_id, context, parameters=parameters or {}, parent=parent)
    if scenario_id == "selector.dataset-visibility":
        from .dataset_visibility_scenario import DatasetVisibilityExecution

        return DatasetVisibilityExecution(context, parent=parent)
    if scenario_id == "selector.selection-autosave-canny":
        from .selection_autosave_scenario import SelectionAutosaveExecution

        return SelectionAutosaveExecution(context, parameters=parameters, parent=parent)
    if scenario_id in {"cv.image-workflow.coffee", "cv.image-workflow.camera"}:
        from .cv_image_scenario import CVImageWorkflowExecution

        return CVImageWorkflowExecution(context, image_id=scenario_id.rsplit(".", 1)[1], parent=parent)
    if scenario_id == "app.window-lifecycle":
        from .main_window_lifecycle_scenario import MainWindowLifecycleExecution

        return MainWindowLifecycleExecution(context, parent)
    if scenario_id == "app.settings.navigation":
        from .main_window_scenario import MainWindowNavigationExecution

        return MainWindowNavigationExecution(context, parent, parameters=parameters)
    if scenario_id == "app.icon-motion":
        from .icon_motion_scenario import IconMotionExecution

        return IconMotionExecution(context, parent)
    if scenario_id == "cv.panel.navigation":
        from .cv_panel_scenario import CVPanelNavigationExecution

        return CVPanelNavigationExecution(context, parent)
    if scenario_id == "cv.help.edges-practice":
        from .cv_practice_scenario import CVEdgesPracticeExecution

        return CVEdgesPracticeExecution(context, parent)
    if scenario_id == "cv.help.curriculum":
        from .cv_practice_curriculum_scenario import CVPracticeCurriculumExecution

        return CVPracticeCurriculumExecution(context, parent)
    if scenario_id in {f"learning.training-evaluation.{task}" for task in ("classification", "detection", "segmentation")}:
        from .learning_training_scenario import LearningTrainingEvaluationExecution

        return LearningTrainingEvaluationExecution(context, task=scenario_id.rsplit(".", 1)[1], parent=parent)
    if scenario_id in {"app.startup.composition", "voice.runtime.contract", "selector.canvas.contract", "selector.annotation.tools", "roi.workspace.contract"}:
        from . import core_scenarios

        callback = {
            "app.startup.composition": core_scenarios._startup,
            "voice.runtime.contract": core_scenarios._voice_runtime,
            "selector.canvas.contract": core_scenarios._selector_canvas,
            "selector.annotation.tools": core_scenarios._annotation_tools,
            "roi.workspace.contract": core_scenarios._roi_workspace,
        }[scenario_id]
        return ImmediateExecution(lambda: callback(context), parent)
    if scenario_id in {"learning.demo.dataset", "learning.canvas-region-to-dataset", "learning.roi-result-to-dataset", "learning.demo.edit-label", "learning.model.integration-ui"}:
        from . import learning_flows

        callback = {
            "learning.demo.dataset": learning_flows._demo_dataset,
            "learning.canvas-region-to-dataset": learning_flows._canvas_region_to_dataset,
            "learning.roi-result-to-dataset": learning_flows._roi_result_to_dataset,
            "learning.demo.edit-label": learning_flows._edit_label,
            "learning.model.integration-ui": learning_flows._model_integration_ui,
        }[scenario_id]
        return ImmediateExecution(lambda: callback(context), parent)
    if scenario_id.startswith("learning."):
        from .learning_workers import RuntimeProbeExecution, TrainingExecution, TrainingCandidateRuntimeExecution

        if scenario_id == "learning.runtime.probe":
            return RuntimeProbeExecution(context, parent)
        if scenario_id in {"learning.training.quick", "learning.training.f8-suite"}:
            return TrainingExecution(context, full_suite=scenario_id.endswith("f8-suite"), parent=parent)
        if scenario_id == "learning.training-candidate.automation-runtime":
            return TrainingCandidateRuntimeExecution(context, parent)
    raise KeyError(f"Unknown application test scenario: {scenario_id}")
