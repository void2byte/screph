"""Named map views for common tasks. Each preset is only a View filter."""

from __future__ import annotations

from dataclasses import replace

from screen_selector.selector.application.canvas.project_map.model import NODE_KINDS, View

_HOPS = View().hops
# name -> (shown node kinds, steps from the centre). Data leads from a frame to a trained model in five or six.
PRESETS: dict[str, tuple[frozenset[str], int]] = {
    "frames": (frozenset({"frame"}), _HOPS),
    "markup": (frozenset({"frame", "element", "feature", "group", "project"}), _HOPS),
    "timeline": (frozenset({"frame", "clip", "clip_group", "project"}), _HOPS),
    "tracking": (frozenset({"frame", "element", "track", "observation"}), _HOPS),
    "learning": (frozenset({"frame", "element", "dataset", "dataset_model", "class", "sample", "annotation",
                            "dataset_version", "training_run", "trained_model"}), 6),
    "cv": (frozenset({"frame", "element", "cv_binding", "method", "cv_result"}), _HOPS),
    "all": (NODE_KINDS, _HOPS),
}


def preset_view(view: View, name: str) -> View:
    shown, hops = PRESETS[name]
    hidden = NODE_KINDS - shown
    focus = view.focus if view.focus is None or view.focus.kind not in hidden else None
    return replace(view, hidden_nodes=hidden, hidden_links=frozenset(), focus=focus, offset=0, hops=hops)


def active_preset(view: View) -> str | None:
    if view.hidden_links:
        return None
    return next((name for name, (shown, _) in PRESETS.items() if NODE_KINDS - shown == view.hidden_nodes), None)
