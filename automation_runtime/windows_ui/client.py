"""Read-only find/wait API usable without Selector or a Qt application."""
from __future__ import annotations

import math
import time

from .contracts import FindResult, UiLocator, UiMatch, UiSelector
from .tree_contracts import UiTreeResult
from .transport import query, query_tree


class WindowsUiClient:
    def __init__(self, *, query_handler=query, tree_query_handler=query_tree):
        self._query = query_handler
        self._tree_query = tree_query_handler

    def inspect_tree(self, window: UiSelector, *, timeout: float = 3.0,
                     max_nodes: int = 512, max_depth: int = 12, cancel=None) -> UiTreeResult:
        """Observe one current same-process ControlView tree; never perform input.

        A complete traversal is not an atomic snapshot or proof of visibility.
        Partial nodes are diagnostic evidence only: require result.complete.
        """
        if not isinstance(window, UiSelector):
            raise TypeError("inspect_tree requires a UiSelector")
        if window.control_type != "ControlType.Window" or not (window.has_identity or window.class_name.strip()):
            raise ValueError("Tree inspection requires an identified application window")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("UI query timeout must be in (0, 60] seconds")
        if type(max_nodes) is not int or not 1 <= max_nodes <= 2048:
            raise ValueError("Tree node limit must be an integer in [1, 2048]")
        if type(max_depth) is not int or not 0 <= max_depth <= 32:
            raise ValueError("Tree depth limit must be an integer in [0, 32]")
        if cancel is not None:
            cancel()
        response = self._tree_query(window.to_dict(), timeout=timeout, max_nodes=max_nodes,
                                    max_depth=max_depth, cancel=cancel)
        if cancel is not None:
            cancel()
        try:
            result = UiTreeResult.from_dict(response, max_nodes=max_nodes, max_depth=max_depth)
            if result.nodes:
                root = result.nodes[0]
                if any(getattr(root, key) != value for key, value in window.to_dict().items()):
                    raise ValueError("Tree window identity changed")
            return result
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            return UiTreeResult("unavailable", reason="invalid_response")

    def find(self, locator: UiLocator, *, timeout: float = 3.0, cancel=None) -> FindResult:
        if not isinstance(locator, UiLocator):
            raise TypeError("find requires a UiLocator")
        if not math.isfinite(timeout) or timeout <= 0 or timeout > 60:
            raise ValueError("UI query timeout must be in (0, 60] seconds")
        if cancel is not None:
            cancel()
        response = self._query(locator.to_dict(), timeout=timeout, cancel=cancel)
        if cancel is not None:
            cancel()
        try:
            status = response["status"]
            if status not in {"matched", "not_found", "ambiguous", "unavailable", "cancelled", "timeout", "incomplete"}:
                raise ValueError("Invalid query status")
            rows = response.get("candidates", [])
            if not isinstance(rows, list) or len(rows) > 2:
                raise ValueError("Invalid candidates")
            candidates = tuple(UiMatch.from_dict(row) for row in rows)
            if (status == "matched" and len(candidates) != 1
                    or status == "not_found" and candidates):
                raise ValueError("Invalid match count")
            return FindResult(status, candidates, str(response.get("reason", "")))
        except (KeyError, TypeError, ValueError, AttributeError):
            return FindResult("unavailable", reason="invalid_response")

    def wait_for(self, locator: UiLocator, *, timeout: float = 10.0,
                 interval: float = 0.25, require_ready: bool = True, cancel=None) -> FindResult:
        """Wait for exactly one match, optionally enabled and visible. Never input."""
        if not math.isfinite(timeout) or timeout <= 0 or not math.isfinite(interval) or interval <= 0:
            raise ValueError("Wait timeout and interval must be finite and positive")
        deadline = time.monotonic() + timeout
        last_reason = "element_not_found"
        while True:
            if cancel is not None:
                cancel()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return FindResult("timeout", reason=last_reason)
            result = self.find(locator, timeout=min(3.0, remaining), cancel=cancel)
            if result.matched and (not require_ready or
                                   result.target.is_enabled and not result.target.is_offscreen):
                return result
            if result.status in {"ambiguous", "unavailable", "cancelled", "incomplete"}:
                return result
            last_reason = result.reason or "element_not_ready"
            wake = min(deadline, time.monotonic() + interval)
            while time.monotonic() < wake:
                if cancel is not None:
                    cancel()
                time.sleep(min(0.05, max(0, wake - time.monotonic())))
