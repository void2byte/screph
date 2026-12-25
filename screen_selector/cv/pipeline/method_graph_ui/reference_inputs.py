"""Explicit secondary image inputs for GUI reference operations."""

REFERENCE_IMAGE_PORTS = {
    "template_match": ("template", "template_path"),
    "feature_match": ("reference", "reference_path"),
    "before_after_diff": ("reference", "reference_path"),
    "align_to_reference": ("reference", "reference_path"),
}
