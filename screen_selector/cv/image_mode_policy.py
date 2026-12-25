"""Qt-free projection of image operations and domain workspaces.

Visibility never grants runtime, calibration, authority or workflow readiness.
The method registry remains the technical owner; these stable IDs only express
the subject of new work.
"""

from __future__ import annotations

from .app_mode import AppMode, parse_app_mode


IMAGE_MODE_POLICY_VERSION = "image-mode-policy.v1"
SHARED_IMAGE_MODES = tuple(AppMode)
GUI_IMAGE_MODES = (AppMode.GENERAL, AppMode.GUI_AUTOMATION)

_SHARED_IMAGE_METHODS = frozenset({
    "Edges", "Color", "Color-KMeans", "Seg-GrabCut", "Seg-Watershed",
    "Seg-Superpixels", "Seg-YOLO", "Hough-Lines", "Hough-Circles", "MSER",
    "Connected-Components", "Text / OCR", "Contours", "AdaptiveThreshold",
    "Template-Match", "Point-Region-Grow", "Shape-Analyze", "Feature-Match",
    "Before-After-Diff", "Align-To-Reference", "Target-Track-KLT",
    "Line-Rect-Layout", "Visual-ReID",
    "SAM-Mobile", "SAM-Fast", "SAM-Efficient",
    "Gradient-Statistics", "Local-Std", "Local-Entropy", "High-Frequency-Energy",
    "Intensity-Statistics",
})


def image_method_modes(method_name: str) -> tuple[AppMode, ...]:
    if method_name not in _SHARED_IMAGE_METHODS:
        return GUI_IMAGE_MODES
    # These step IDs have a distinct Industrial data/result contract. The
    # General frame editor uses the image operation; the Industrial workspace
    # can also be opened in General and owns its exact domain plan/registry.
    if method_name in {"Connected-Components", "Template-Match"}:
        return tuple(mode for mode in SHARED_IMAGE_MODES if mode is not AppMode.INDUSTRIAL)
    return SHARED_IMAGE_MODES


def domain_method_modes(domain: object, step_type: str) -> tuple[AppMode, ...]:
    subject = parse_app_mode(domain)
    # Shared IDs are semantically conflicting, not interchangeable. Keep
    # alternatives in the typed domain workspace instead of overwriting them.
    if step_type in {"connected_components", "template_match", "emit_result"}:
        return (subject,)
    return (AppMode.GENERAL, subject)


def domain_workspace_visible(mode: object, domain: object) -> bool:
    current, subject = parse_app_mode(mode), parse_app_mode(domain)
    return current is AppMode.GENERAL or current is subject


def task_output_modes(output_contract_id: str) -> tuple[str, ...]:
    modes = GUI_IMAGE_MODES if output_contract_id == "cv.output.ui_elements" else SHARED_IMAGE_MODES
    if output_contract_id == "cv.output.components":
        # This template references the image connected_components contract.
        # Industrial's same ID means a different typed domain operation.
        modes = tuple(mode for mode in modes if mode is not AppMode.INDUSTRIAL)
    return tuple(mode.value for mode in modes)
