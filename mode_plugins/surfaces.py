"""Finite owner surface identities; plugins never receive private widgets."""

# Public ID -> owner attribute. Attribute names are composition details only.
CV_BLOCK_SURFACES = {
    "cv.method_parameters": "method_params_group",
    "cv.automatic": "automatic_section",
    "cv.point_prompt": "point_prompt_group",
    "cv.pipeline": "pipeline_section",
    "cv.preview": "preview_section",
    "cv.overlay": "overlay_group",
    "cv.result_actions": "result_actions_section",
    "cv.diagnostics": "diagnostics_section",
    "cv.secondary": "secondary_controls_group",
    "cv.segments": "segments_group",
}

WORKSPACE_SURFACES = (
    "video.workspace", "general_image.workspace", "gui_automation.workspace",
    "industrial.workspace", "uav.workspace", "ground_robotics.workspace",
)


def apply_surface_policy(panel, hidden_surfaces):
    """Called after owner composition; does not write user visibility settings."""
    from screen_selector.cv.panel.panel_block import PanelBlock
    for identity, attribute in CV_BLOCK_SURFACES.items():
        block = getattr(panel, attribute, None)
        if isinstance(block, PanelBlock):
            block.set_extension_allowed(identity not in hidden_surfaces)


def available_surfaces(panel):
    from screen_selector.cv.panel.panel_block import PanelBlock
    return tuple(identity for identity, attribute in CV_BLOCK_SURFACES.items()
                 if isinstance(getattr(panel, attribute, None), PanelBlock))
