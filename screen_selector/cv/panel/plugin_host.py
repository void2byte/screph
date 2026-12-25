"""CV workspace grants presentation separately from mode policy eligibility."""
from application_plugins.workspace_host import install_workspace_host
from application_plugins.workspace_ui import WorkspaceSurface
from mode_plugins.surfaces import CV_BLOCK_SURFACES
from mode_plugins.owner_adapter import owner_service
from .panel_block import PanelBlock


def install_cv_plugins(panel, *, contributions=None):
    surfaces = []
    for identity, attribute in CV_BLOCK_SURFACES.items():
        block = getattr(panel, attribute, None)
        if isinstance(block, PanelBlock):
            surfaces.append(WorkspaceSurface(identity, block.title(),
                lambda block=block: not block.isHidden(), block.set_plugin_allowed,
                block.title, block.setTitle, block.isEnabled))
    services = {name: lambda guard, name=name: owner_service(panel, name, guard=guard)
                for name in ("selector.authoring", "cv.authoring", "cv.results", "project.target")}
    settings = getattr(panel.mw, "settings_manager", None)
    if settings is not None:
        from gui.settings_plugin_port import build_plugin_services as appearance_services
        services.update(appearance_services(settings))
        from llm.core import LLMProfileService
        from llm.plugin_vision_port import PluginVisionAdvicePort
        services["llm.vision_advice"] = lambda guard: PluginVisionAdvicePort(
            LLMProfileService(settings), guard)
    return install_workspace_host(panel, workspace_kind="cv", services=services,
                                  surfaces=surfaces, panel_layout=panel.layout(), contributions=contributions,
                                  port_access={"selector.authoring": "read_write_reviewed_markup",
                                               "cv.authoring": "read_write_pipeline",
                                               "cv.results": "read_only_published_result",
                                               "llm.vision_advice": "bounded_image_advice",
                                               "project.target": "read_write_target",
                                               "settings.appearance": "read_only_appearance"})


__all__ = ["install_cv_plugins"]
