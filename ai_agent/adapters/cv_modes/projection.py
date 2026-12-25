"""Project new domain actions; retained results keep their subject authority."""

from screen_selector.cv.image_mode_policy import domain_workspace_visible
from screen_selector.program_mode_runtime import build_program_mode_runtime_snapshot


NEW_DOMAIN_ACTIONS = frozenset({
    "create_plan_draft", "create_preset_plan_draft", "create_markup_refs",
})
DOMAINS = frozenset({"general", "gui_automation", "industrial", "uav", "ground_robotics"})


def domain_action_available(cv: object, kind: str) -> bool:
    parts = kind.split(".")
    if len(parts) != 3 or parts[0] != "cv" or parts[1] not in DOMAINS:
        return True
    if parts[2] not in NEW_DOMAIN_ACTIONS:
        # History, explanations, existing drafts and export use their exact
        # subject contract. Visibility must not replace their owner validation.
        return True
    snapshot = build_program_mode_runtime_snapshot(cv, context="Agent.domain_action_projection")
    mode = snapshot.get("program_mode")
    if not mode or not snapshot.get("aligned") or snapshot.get("errors"):
        return False
    if mode == "ground_robotics" or parts[1] == "ground_robotics":
        return False
    return domain_workspace_visible(mode, parts[1])
