"""Public projection of one explicitly selected Screph markup row. No file resolution."""

from __future__ import annotations

import hashlib
import json
import re


def describe_element(row: dict) -> dict:
    """Keep authored geometry, method identity and numeric settings. Never export paths or scripts."""
    box = (row.get("geometry") or {}).get("bbox")
    result = {"id": str(row["uuid_val"]), "name": str(row.get("name") or row["id"])}
    if box and all(type(box.get(k)) in (int, float) for k in ("x", "y", "w", "h")):
        result["xywh"] = [box[k] for k in ("x", "y", "w", "h")]
    binding = (row.get("properties") or {}).get("cv_compute_binding")
    if binding:
        # Client packages hold this module without screen_selector.
        raw = json.dumps(binding, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        result.update(method=binding.get("mode") or binding.get("ui_mode"),
                      binding_sha256=hashlib.sha256(raw.encode()).hexdigest(),
                      parameters={k: v for k, v in (binding.get("params") or {}).items()
                                  if type(v) in (int, float, bool) and re.fullmatch(r"[a-zA-Z0-9_]{1,64}", k)})
        digest = str(row["properties"].get("geometry_source_sha256") or "").removeprefix("sha256:")
        if re.fullmatch(r"[a-fA-F0-9]{64}", digest):
            result["source_sha256"] = digest
    return result


class FrameMarkupTrace:
    """Public request for one observation. Retain only declared IDs and unambiguous frame regions.

    Adapters record each lookup, including misses, and each placement used for a crop.
    A full-frame lookup or two different areas has no single zoom rectangle.
    """

    def __init__(self, elements, *, width: int, height: int):
        if any(type(n) is not int or n <= 0 for n in (width, height)):
            raise ValueError("markup.invalid_frame")
        self._width, self._height = width, height
        self._allowed = frozenset(element["id"] for element in elements)
        if any(type(key) is not str or not key for key in self._allowed):
            raise ValueError("markup.invalid_element")
        self._used = {}

    def record(self, element_id: str, xywh=None) -> None:
        if type(element_id) is not str or element_id not in self._allowed:
            raise ValueError("markup.undeclared_element")
        area = None
        if xywh is not None:
            x, y, width, height = xywh
            if any(type(n) is not int for n in (x, y, width, height)) or min(width, height) <= 0:
                raise ValueError("markup.invalid_region")
            left, top = max(x, 0), max(y, 0)
            right, bottom = min(x + width, self._width), min(y + height, self._height)
            if left < right and top < bottom:
                area = (left, top, right - left, bottom - top)
        if self._used.setdefault(element_id, area) != area:
            self._used[element_id] = None

    def request(self) -> dict:
        return dict(element_ids=list(self._used),
                    regions={key: list(area) for key, area in self._used.items() if area is not None})
