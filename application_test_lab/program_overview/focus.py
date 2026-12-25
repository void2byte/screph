"""Finite narration-time cursor targets; never dispatch product operations."""

FOCUS_KEYS = frozenset({
    "creation_intent", "structure_tabs", "processing_scope", "explicit_run",
    "voice_annotation", "voice_task",
})


def resolve_target(selector, key):
    if key not in FOCUS_KEYS:
        raise ValueError(f"Unknown overview focus target: {key}")
    if key == "creation_intent":
        from PySide6.QtWidgets import QComboBox
        return selector.findChild(QComboBox, "ToolsPanelCreationIntentCombo")
    targets = {
        "structure_tabs": lambda: selector.info_panel_widget.element_tree_tabs.tabBar(),
        "processing_scope": lambda: selector.cv_panel_widget.apply_to_full_image_chk,
        "explicit_run": lambda: selector.cv_panel_widget.apply_now_btn,
        "voice_annotation": lambda: selector.tools_panel.voice_annotate_btn,
        "voice_task": lambda: selector.tools_panel.agent_voice_task_btn,
    }
    return targets[key]()


def show_focus(ex, keys):
    """Reveal controls while speech is playing, using the existing visibility guard.

    Missing controls fail explicitly; pointing at an ancestor is not evidence
    that a hidden control was shown. No clicks, requests or settings writes.
    """
    evidence = []
    for key in keys:
        target = resolve_target(ex.selector, key)
        if target is None:
            raise RuntimeError(f"Overview control is unavailable: {key}")
        yield from ex.navigation._point(target)
        if not target.isVisible():
            raise RuntimeError(f"Overview control is hidden: {key}")
        evidence.append({"target": key, "object_name": target.objectName()})
    return evidence
