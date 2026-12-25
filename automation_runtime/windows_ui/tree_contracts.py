"""Immutable, bounded current UI metadata. Paths and handles are observations."""
from __future__ import annotations

from dataclasses import dataclass
import math

from .contracts import MAX_SELECTOR_UTF16_CODE_UNITS, _utf16_code_unit_length


@dataclass(frozen=True)
class UiWindowInfo:
    process_id: int
    native_window_handle: int


@dataclass(frozen=True)
class UiTreeNode:
    index: int
    parent_index: int | None
    path: tuple[int, ...]
    control_type: str
    automation_id: str
    name: str
    class_name: str
    bounds: tuple[float, float, float, float] | None
    is_enabled: bool
    is_offscreen: bool
    is_selected: bool | None
    labels_truncated: bool
    vertically_scrollable: bool | None = None
    vertical_scroll_percent: float | None = None
    horizontally_scrollable: bool | None = None

    @classmethod
    def from_dict(cls, value: dict) -> UiTreeNode:
        if not isinstance(value, dict):
            raise ValueError("Invalid tree node")
        index, parent, path = value["index"], value["parent_index"], value["path"]
        if (type(index) is not int or index < 0
                or parent is not None and (type(parent) is not int or not 0 <= parent < index)
                or not isinstance(path, list)
                or not all(type(item) is int and item >= 0 for item in path)):
            raise ValueError("Invalid tree path")
        labels = [value[key] for key in ("control_type", "automation_id", "name", "class_name")]
        if any(not isinstance(label, str) or "\x00" in label
               or _utf16_code_unit_length(label) > MAX_SELECTOR_UTF16_CODE_UNITS for label in labels):
            raise ValueError("Invalid tree labels")
        if not labels[0].startswith("ControlType.") or not labels[0][12:].isalpha():
            raise ValueError("Invalid tree control type")
        bounds = value["bounds"]
        if bounds is not None:
            if (not isinstance(bounds, list) or len(bounds) != 4
                    or not all(type(item) in (int, float) and math.isfinite(item) for item in bounds)
                    or bounds[2] <= 0 or bounds[3] <= 0):
                raise ValueError("Invalid tree bounds")
            bounds = tuple(float(item) for item in bounds)
        if (any(type(value[key]) is not bool for key in ("is_enabled", "is_offscreen", "labels_truncated"))
                or value["is_selected"] is not None and type(value["is_selected"]) is not bool):
            raise ValueError("Invalid tree state")
        scrollable, percent = value.get("vertically_scrollable"), value.get("vertical_scroll_percent")
        horizontal = value.get("horizontally_scrollable")
        if horizontal is not None and type(horizontal) is not bool:
            raise ValueError("Invalid horizontal scroll metadata")
        if scrollable is None:
            if percent is not None or horizontal is not None:
                raise ValueError("Scroll percent requires scroll metadata")
        elif (type(scrollable) is not bool or type(percent) not in (int, float) or not math.isfinite(percent)
              or scrollable and not 0 <= percent <= 100
              or not scrollable and percent != -1):
            raise ValueError("Invalid vertical scroll metadata")
        return cls(index, parent, tuple(path), *labels, bounds,
                   value["is_enabled"], value["is_offscreen"], value["is_selected"], value["labels_truncated"],
                   scrollable, float(percent) if percent is not None else None, horizontal)


@dataclass(frozen=True)
class UiTreeResult:
    status: str
    window: UiWindowInfo | None = None
    nodes: tuple[UiTreeNode, ...] = ()
    reason: str = ""

    @property
    def complete(self) -> bool:
        """The ControlView traversal completed within the requested scope/limits."""
        return self.status == "complete"

    @classmethod
    def from_dict(cls, value: dict, *, max_nodes: int, max_depth: int) -> UiTreeResult:
        status = value["status"]
        if status not in {"complete", "not_found", "ambiguous", "incomplete", "unavailable", "timeout", "cancelled"}:
            raise ValueError("Invalid tree status")
        reason = value.get("reason", "")
        if not isinstance(reason, str) or len(reason) > 255:
            raise ValueError("Invalid tree reason")
        rows, info = value.get("nodes", []), value.get("window")
        if not isinstance(rows, list) or len(rows) > max_nodes:
            raise ValueError("Invalid tree size")
        window = None
        if info is not None:
            if (not isinstance(info, dict) or type(info.get("process_id")) is not int
                    or info["process_id"] <= 0 or type(info.get("native_window_handle")) is not int
                    or info["native_window_handle"] < 0):
                raise ValueError("Invalid current window identity")
            window = UiWindowInfo(info["process_id"], info["native_window_handle"])
        nodes = tuple(UiTreeNode.from_dict(row) for row in rows)
        paths = set()
        for index, node in enumerate(nodes):
            if node.index != index or len(node.path) > max_depth or node.path in paths:
                raise ValueError("Invalid tree ordering")
            paths.add(node.path)
            if index == 0:
                if node.parent_index is not None or node.path or node.control_type != "ControlType.Window":
                    raise ValueError("Invalid tree root")
            elif (node.parent_index is None or not node.path
                  or node.path[:-1] != nodes[node.parent_index].path):
                raise ValueError("Invalid tree parent")
        if (status == "complete" and (window is None or not nodes)
                or nodes and window is None
                or status not in {"complete", "incomplete"} and (nodes or window is not None)):
            raise ValueError("Invalid tree result scope")
        return cls(status, window, nodes, reason)
