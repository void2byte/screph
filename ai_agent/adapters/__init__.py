"""Agent competence adapter factories."""

from __future__ import annotations

from .base import (
    AgentAdapter,
    MissingAttachmentAgentAdapter,
)


_ADAPTER_EXPORTS = {
    "AutomationRuntimeAgentAdapter": ".automation_runtime",
    "CaptureAgentAdapter": ".capture",
    "CodegenAgentAdapter": ".codegen",
    "CrashSupportAgentAdapter": ".account_crash_support",
    "CVAgentAdapter": ".cv",
    "I18nDocsAgentAdapter": ".account_crash_support",
    "LLMDiagnosticsAgentAdapter": ".llm_diagnostics",
    "ModelTrainingAgentPort": ".model_training",
    "ModelTrainingAgentPortError": ".model_training",
    "ProjectDataAgentAdapter": ".project_data",
    "RuntimeDependenciesAgentAdapter": ".runtime_dependencies",
    "SelectorCommandsAgentAdapter": ".selector_commands",
    "SettingsDependenciesAgentAdapter": ".settings_dependencies",
    "TreeModulesAgentAdapter": ".tree_modules",
    "UpdatesAgentAdapter": ".account_crash_support",
    "VoiceAgentAdapter": ".voice",
}


def build_default_adapters(*, settings_manager=None) -> dict[str, AgentAdapter]:
    from .account_crash_support import (
        CrashSupportAgentAdapter,
        I18nDocsAgentAdapter,
        UpdatesAgentAdapter,
    )
    from .automation_runtime import AutomationRuntimeAgentAdapter
    from .codegen import CodegenAgentAdapter
    from .runtime_dependencies import RuntimeDependenciesAgentAdapter
    from .llm_diagnostics import LLMDiagnosticsAgentAdapter
    from .settings_dependencies import SettingsDependenciesAgentAdapter
    from .voice import VoiceAgentAdapter
    from .demonstrations import DemonstrationsAgentAdapter
    from .user_input import UserInputAgentAdapter
    from .application_surfaces import ApplicationSurfacesAgentAdapter
    from .application_program_mode import ApplicationProgramModeAgentAdapter
    from .editor_documents import EditorDocumentsAgentAdapter
    from .plugins import PluginsAgentAdapter
    from .plugin_diagnostics import PluginDiagnosticsAgentAdapter
    from .run_inspection import RunInspectionAgentAdapter
    from .workspace_presentation import WorkspacePresentationAgentAdapter
    from .workspace_drafts import WorkspaceDraftsAgentAdapter

    return {
        "application_surfaces": ApplicationSurfacesAgentAdapter(settings_manager=settings_manager),
        "application_program_mode": ApplicationProgramModeAgentAdapter(settings_manager=settings_manager),
        "editor_documents": EditorDocumentsAgentAdapter(),
        "plugins": PluginsAgentAdapter(settings_manager=settings_manager),
        "plugin_diagnostics": PluginDiagnosticsAgentAdapter(),
        "runtime_workbench": RunInspectionAgentAdapter(),
        "workspace_presentation": WorkspacePresentationAgentAdapter(settings_manager=settings_manager),
        "workspace_drafts": WorkspaceDraftsAgentAdapter(settings_manager=settings_manager),
        "user_input": UserInputAgentAdapter(),
        "demonstrations": DemonstrationsAgentAdapter(settings_manager=settings_manager),
        "cv_auto_tune": MissingAttachmentAgentAdapter(
            key="cv_auto_tune", competence="cv", required_attachment="cv",
        ),
        "selector_commands": MissingAttachmentAgentAdapter(
            key="selector_commands", competence="canvas", required_attachment="selector_canvas",
        ),
        "canvas_regions": MissingAttachmentAgentAdapter(
            key="canvas_regions", competence="canvas", required_attachment="selector_canvas",
        ),
        "canvas_crops": MissingAttachmentAgentAdapter(
            key="canvas_crops", competence="canvas", required_attachment="selector_canvas",
        ),
        "canvas_geometry": MissingAttachmentAgentAdapter(
            key="canvas_geometry", competence="canvas", required_attachment="selector_canvas",
        ),
        "canvas_annotations": MissingAttachmentAgentAdapter(
            key="canvas_annotations", competence="canvas", required_attachment="selector_canvas",
        ),
        "canvas_features": MissingAttachmentAgentAdapter(
            key="canvas_features", competence="canvas", required_attachment="selector_canvas",
        ),
        "canvas_relations": MissingAttachmentAgentAdapter(
            key="canvas_relations", competence="canvas", required_attachment="selector_canvas",
        ),
        "canvas_history": MissingAttachmentAgentAdapter(
            key="canvas_history", competence="canvas", required_attachment="selector_canvas",
        ),
        "canvas_project_map": MissingAttachmentAgentAdapter(
            key="canvas_project_map", competence="canvas", required_attachment="selector_canvas",
        ),
        "canvas_markup_transfer": MissingAttachmentAgentAdapter(
            key="canvas_markup_transfer", competence="canvas", required_attachment="selector_canvas",
        ),
        "project_workflow": MissingAttachmentAgentAdapter(
            key="project_workflow", competence="project_data", required_attachment="selector_canvas",
        ),
        "project_target": MissingAttachmentAgentAdapter(
            key="project_target", competence="project_data", required_attachment="cv",
        ),
        "cv": MissingAttachmentAgentAdapter(
            key="cv",
            competence="cv",
            required_attachment="cv",
        ),
        "cv_reference_image": MissingAttachmentAgentAdapter(
            key="cv_reference_image", competence="cv", required_attachment="cv",
        ),
        "codegen": CodegenAgentAdapter(settings_manager=settings_manager),
        "voice": VoiceAgentAdapter(settings_manager=settings_manager),
        "capture": MissingAttachmentAgentAdapter(
            key="capture",
            competence="capture",
            required_attachment="capture",
        ),
        "timeline_authoring": MissingAttachmentAgentAdapter(
            key="timeline_authoring", competence="capture", required_attachment="capture",
        ),
        "learning_dataset": MissingAttachmentAgentAdapter(
            key="learning_dataset", competence="model_training", required_attachment="main_window",
        ),
        "learning_workspace": MissingAttachmentAgentAdapter(
            key="learning_workspace", competence="model_training", required_attachment="main_window",
        ),
        "image_edit": MissingAttachmentAgentAdapter(
            key="image_edit", competence="canvas", required_attachment="selector_main_window",
        ),
        "screen_snip": MissingAttachmentAgentAdapter(
            key="screen_snip", competence="capture", required_attachment="selector_main_window",
        ),
        "action_recording": MissingAttachmentAgentAdapter(
            key="action_recording", competence="capture", required_attachment="selector_main_window",
        ),
        "tree_modules": MissingAttachmentAgentAdapter(
            key="tree_modules",
            competence="tree_modules",
            required_attachment="selector_canvas",
        ),
        "project_data": MissingAttachmentAgentAdapter(
            key="project_data",
            competence="project_data",
            required_attachment="selector_canvas",
        ),
        "automation_runtime": AutomationRuntimeAgentAdapter(
            settings_manager=settings_manager,
        ),
        "settings_dependencies": SettingsDependenciesAgentAdapter(
            settings_manager=settings_manager,
        ),
        "runtime_dependencies": RuntimeDependenciesAgentAdapter(
            settings_manager=settings_manager,
        ),
        "llm_diagnostics": LLMDiagnosticsAgentAdapter(
            settings_manager=settings_manager,
        ),
        "updates": UpdatesAgentAdapter(
            settings_manager=settings_manager,
        ),
        "crash_support": CrashSupportAgentAdapter(
            settings_manager=settings_manager,
        ),
        "i18n_docs": I18nDocsAgentAdapter(
            settings_manager=settings_manager,
        ),
    }


def __getattr__(name: str):
    module_name = _ADAPTER_EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    from importlib import import_module

    module = import_module(module_name, __name__)
    value = getattr(module, name)
    globals()[name] = value
    return value


__all__ = [
    "AgentAdapter",
    "AutomationRuntimeAgentAdapter",
    "CaptureAgentAdapter",
    "CodegenAgentAdapter",
    "CrashSupportAgentAdapter",
    "CVAgentAdapter",
    "I18nDocsAgentAdapter",
    "LLMDiagnosticsAgentAdapter",
    "MissingAttachmentAgentAdapter",
    "ModelTrainingAgentPort",
    "ModelTrainingAgentPortError",
    "ProjectDataAgentAdapter",
    "RuntimeDependenciesAgentAdapter",
    "SelectorCommandsAgentAdapter",
    "SettingsDependenciesAgentAdapter",
    "TreeModulesAgentAdapter",
    "UpdatesAgentAdapter",
    "VoiceAgentAdapter",
    "build_default_adapters",
]
