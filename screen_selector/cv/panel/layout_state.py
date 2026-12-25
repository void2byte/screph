"""Qt-free persisted layout contract for the CV panel."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


PANEL_LAYOUT_KEY = "cv_panel.layout"
SECTION_IDS = frozenset(
    {
        "capture",
        "auto_tune",
        "method_params",
        "automatic",
        "point_prompt",
        "pipeline",
        "mode_tools",
        "preview",
        "overlay",
        "diagnostics",
        "secondary",
        "segments",
    }
)
STAGE_IDS = frozenset({"pipeline", "mode_tools", "preview", "diagnostics"})
ARRANGEMENTS = frozenset({"auto", "columns", "stacked"})
SECTION_MODES = frozenset({"open", "collapsed", "hidden"})


def _valid_positive_int(value: Any, maximum: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= maximum


def valid_panel_layout(value: Any) -> bool:
    """Return whether *value* satisfies the complete persisted layout contract."""
    if not isinstance(value, Mapping):
        return False
    if any(key not in {"sections", "heights", "columns", "arrangement"} for key in value):
        return False
    if "sections" in value:
        sections = value["sections"]
        if not isinstance(sections, Mapping):
            return False
        if any(key not in SECTION_IDS for key in sections):
            return False
        if any(not isinstance(state, str) or state not in SECTION_MODES for state in sections.values()):
            return False
    if "heights" in value:
        heights = value["heights"]
        if not isinstance(heights, Mapping):
            return False
        if any(key not in STAGE_IDS for key in heights):
            return False
        if any(not _valid_positive_int(height, 10000) for height in heights.values()):
            return False
    if "columns" in value:
        columns = value["columns"]
        if (
            not isinstance(columns, list)
            or len(columns) != 2
            or any(not _valid_positive_int(width, 100000) for width in columns)
        ):
            return False
    if "arrangement" in value:
        arrangement = value["arrangement"]
        if not isinstance(arrangement, str) or arrangement not in ARRANGEMENTS:
            return False
    return True
