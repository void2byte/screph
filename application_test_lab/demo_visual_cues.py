"""Finite element enlargements selected from the current demonstration actions.

Targets are stable object names, optionally scoped to a named parent, or one
of the finite semantic names resolved by the presentation runtime. These cues
only present existing widgets; their boundary never performs application input.
"""
from dataclasses import dataclass

MINIMUM_ZOOM_SECONDS = 3.0


@dataclass(frozen=True)
class VisualCue:
    scene: str
    phase: str
    target: str
    scale: float = 1.6
    seconds: float = .6
    hold_seconds: float = 1.6
    parent: str | None = None

    def __post_init__(self):
        if self.phase != "after":
            raise ValueError("An element accent must follow its demonstrated action")


SCENE_VISUAL_CUES = {
    "demo.program-overview": (
        VisualCue("lighting_compare", "after", "lightingCompareMode", parent="lightingDialog"),
    ),
    "demo.setup-models-accounts": (
        VisualCue("model_roles", "after", "llmTaskModel_agent"),
        VisualCue("code_model", "after", "llmTaskModel_codegen"),
    ),
    "demo.context-feedback": (
        VisualCue("entry", "after", "feedbackQuickButton"),
        VisualCue("repick", "after", "semantic:feedback-context-button"),
    ),
    "demo.agent-skills": (
        VisualCue("roles", "after", "agentSkillsPreviewAgent", parent="agentSkillsSettingsTab"),
        VisualCue("empty_rule", "after", "agentSkillRuleApply", parent="agentSkillsSettingsTab"),
    ),
    "demo.documentation-surfaces": (
        VisualCue("processing-graph", "after", "CVGraphAddMethod"),
    ),
    "demo.canvas-project": (
        VisualCue("GT-020", "after", "ToolsPanelCreationIntentCombo"),
        VisualCue("GT-030", "after", "semantic:roi-mask-preview"),
    ),
    "demo.canvas-multiselect": (
        VisualCue("select", "after", "ToolsPanelModeButton_select"),
    ),
    "demo.canvas-profile-screph": (
        VisualCue("screph.select", "after", "ToolsPanelModeButton_universal"),
        VisualCue("screph.create", "after", "ToolsPanelActiveTool"),
    ),
    "demo.canvas-profile-click_create": (
        VisualCue("click_create.create", "after", "ToolsPanelActiveTool"),
        VisualCue("click_create.select", "after", "canvasInteractionSettings"),
    ),
    "demo.guided-tour": (
        VisualCue("GT-030", "after", "semantic:roi-mask-preview"),
        VisualCue("GT-040", "after", "learningCanvasTargetClass", parent="learningCanvasDatasetTargetBar"),
        VisualCue("GT-032", "after", "semantic:roi-mask-preview"),
    ),
    "demo.video-import": (
        VisualCue("GT-401", "after", "captureSourceSelection"),
        VisualCue("GT-402", "after", "timelineFrameNumber"),
    ),
    "demo.screen-capture": (
        VisualCue("GT-302", "after", "captureTargetCombo"),
        VisualCue("GT-303", "after", "semantic:capture-fps"),
        VisualCue("GT-304", "after", "timelineFrameNumber"),
    ),
    "demo.screen-capture-codex": (
        VisualCue("GT-402", "after", "captureTargetCombo"),
        VisualCue("GT-404", "after", "timelineFrameNumber"),
    ),
    "demo.canvas-comparison": (
        VisualCue("compare", "after", "canvasWorkspaceFitAll"),
    ),
    "demo.processing-panel": (
        VisualCue("GT-905", "after", "cvPreviewStep"),
        VisualCue("GT-906", "after", "cvPreviewPin"),
        VisualCue("GT-907", "after", "cvProcessingPreviewCalculate", parent="cvProcessingPreviewWindow"),
    ),
    "demo.cv-lighting": (
        VisualCue("lighting_tone", "after", "lighting_gamma", parent="lightingDialog"),
        VisualCue("lighting_compare", "after", "lightingCompareMode", parent="lightingDialog"),
    ),
    "demo.applied-capture": (
        VisualCue("capture.window", "after", "captureTargetCombo"),
        VisualCue("capture.fps", "after", "semantic:capture-fps"),
        VisualCue("capture.timeline", "after", "timelineFrameNumber"),
    ),
    "demo.sequence-scene-boundaries": (
        VisualCue("scene_configure", "after", "semantic:sequence-minimum-gap"),
        VisualCue("scene_baseline", "after", "sequence_result_status", parent="sequence_workspace"),
    ),
    "demo.applied-coins": (
        VisualCue("coins.configure", "after", "cvMethodPicker"),
        VisualCue("coins.result", "after", "semantic:roi-mask-preview"),
    ),
    "demo.applied-color": (
        VisualCue("color.chain", "after", "cvPreviewStep"),
        VisualCue("color.result", "after", "semantic:roi-mask-preview"),
    ),
    "demo.applied-document": (
        VisualCue("document.threshold", "after", "cvMethodPicker"),
        VisualCue("document.clean", "after", "semantic:cv-current-preview"),
    ),
    "demo.applied-learning": (
        VisualCue("applied-learning.label", "after", "learningDatasetSummary", parent="learningClassificationDatasetPanel"),
    ),
    "demo.applied-workspace": (
        VisualCue("workspace.logging", "after", "semantic:workspace-log-level"),
    ),
    "demo.cv-methods": (
        VisualCue("GT-202", "after", "cvParam_threshold1"),
        VisualCue("GT-207", "after", "semantic:cv-current-preview"),
    ),
    "demo.cv-practice-edges": (
        VisualCue("practice.complete", "after", "semantic:practice-result", scale=1.35),
    ),
    "demo.cv-practice-color": (
        VisualCue("practice.complete", "after", "semantic:practice-result", scale=1.35),
    ),
    "demo.cv-practice-threshold": (
        VisualCue("practice.complete", "after", "semantic:practice-result", scale=1.35),
    ),
    "demo.cv-pipeline": (
        VisualCue("GT-504", "after", "CVGraphFit"),
        VisualCue("GT-505", "after", "semantic:cv-current-preview"),
    ),
    "demo.datasets": (
        VisualCue("GT-104", "after", "learningDatasetSamplePreviewSummary", parent="learningDatasetSamplePreview"),
        VisualCue("GT-109", "after", "learningDatasetSummary", parent="learningClassificationDatasetPanel"),
    ),
    "demo.cv-code-method": (
        VisualCue("code.library", "after", "cvProgrammableSavedMethods", parent="cvProgrammableSettings_python_code"),
        VisualCue("code.result", "after", "semantic:roi-mask-preview"),
    ),
    "demo.cv-ai-method": (
        VisualCue("ai.configure", "after", "cvProgrammableModelSelector", parent="cvProgrammableSettings_ai_request"),
        VisualCue("ai.result", "after", "semantic:roi-text-preview"),
    ),
    "agent.annotation-demo.external": (
        VisualCue("saved", "after", "learningDetectionSummary", parent="learningDetectionDatasetPanel"),
    ),
    "demo.explorer-agent": (
        VisualCue("recipe", "after", "semantic:first-pipeline-step-title"),
    ),
}
