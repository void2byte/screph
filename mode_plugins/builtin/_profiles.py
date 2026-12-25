"""Pure descriptor helpers, independent from Selector and Qt imports."""
FULL_CAPABILITIES = frozenset({
    "feature.author", "feature.apply", "feature.edit", "feature.relate",
    "feature.view", "cv.workspace", "selection_area.auto_owner", "windows_ui.automation",
})
REGION_CAPABILITIES = frozenset({"feature.apply", "feature.edit", "feature.view", "cv.workspace"})
FEATURE_KINDS = ("pixel", "region", "pattern", "region_grid", "static_diff", "target")


def workflow_profile(status):
    return {key: status[key] for key in (
        "surface", "maturity", "workflow_ready", "blocked_reason", "safety_note",
    )}
