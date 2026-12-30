"""Explicit optional entry point; importing the core never imports welding."""
from mode_plugins.api import PluginHandle, PluginSpec, ProcessingPolicy
from PySide6.QtCore import QT_TRANSLATE_NOOP


def install(host):
    from .widgets import WeldingWorkspace

    workspace = WeldingWorkspace(host)
    host.add_widget(workspace, slot="cv.workspace")
    host.add_action(workspace.open_action, slot="shell.file")
    host.add_action(workspace.save_action, slot="shell.file")
    from mode_plugins.platform_ui import with_platform_controls
    handle = PluginHandle(refresh=workspace.refresh, transition_blocker=workspace.transition_blocker,
                          shutdown=workspace.shutdown)
    return with_platform_controls(host, handle, "industrial", "welding",
                                  prepare=workspace.export_dialog, open_code=workspace.open_package_in_code)


def plugin() -> PluginSpec:
    from .platform_profiles import platforms
    return PluginSpec(
        id="welding", mode="industrial", context="welding",
        title=QT_TRANSLATE_NOOP("WeldingPlugin", "Сварочные роботы"),
        translation_context="WeldingPlugin", experimental=True,
        platforms=platforms(), default_platform="ros2",
        # General CV results remain with the CV owner. Only explicit review here
        # produces a welding decision; no common result is promoted implicitly.
        policy=ProcessingPolicy(allowed_steps=frozenset({
                                    "preprocess_grayscale", "preprocess_gaussian_blur",
                                    "preprocess_median_blur", "image_lighting", "canny",
                                    "hough_lines", "threshold_mask", "adaptive_threshold",
                                    "morph", "morphology", "invert_mask", "apply_mask_to_image",
                                    "contours_detect", "extract_contours", "find_contours",
                                    "filter_contours", "measure_distance", "measure_angle",
                                    "camera_undistort", "calibrated_plane_measure", "roi_extract",
                                }), allow_temporal_structure=False,
                                hidden_surfaces=frozenset({"industrial.workspace", "video.workspace",
                                                           "gui_automation.workspace"})),
        install=install,
    )
