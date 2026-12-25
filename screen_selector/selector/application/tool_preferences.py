"""Bounded, Qt-free preferences for Selector tool activation history."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from itertools import islice
from typing import Any, Mapping

from screen_selector.selector.application.creation_tools import (
    CreationIntent,
    CreationSpec,
    creation_spec_for_mode,
)
from screen_selector.selector.domain.relation_types import RELATION_TYPE_SPECS

logger = logging.getLogger(__name__)

MAX_RECENT = 12
MAX_PINNED = 6
MAX_COUNTS = 64
MAX_INPUT_ENTRIES = 128
MAX_COUNT = 1_000_000
DECAY_THRESHOLD = 1024

_SIMPLE_MODES = frozenset(
    {"select", "universal", "move", "resize", "relation", "navigate"}
)
_MANUAL_RELATION_TYPES = frozenset(
    spec.edge_type.value for spec in RELATION_TYPE_SPECS if spec.manual_tool
)


@dataclass(frozen=True, slots=True)
class ToolPreset:
    mode: str
    relation_type: str = ""

    def __post_init__(self) -> None:
        mode = str(self.mode or "").strip()
        relation_type = str(self.relation_type or "").strip()
        if mode not in _SIMPLE_MODES and creation_spec_for_mode(mode) is None:
            raise ValueError(f"Unknown selector tool mode: {mode!r}")
        if mode in {"relation", "universal"}:
            if relation_type not in _MANUAL_RELATION_TYPES:
                raise ValueError(
                    f"Unknown manual relation type for {mode!r}: {relation_type!r}"
                )
        elif relation_type:
            raise ValueError(
                f"Relation type is only valid for relation/universal, got {mode!r}"
            )
        object.__setattr__(self, "mode", mode)
        object.__setattr__(self, "relation_type", relation_type)

    def to_payload(self) -> dict[str, str]:
        return {"mode": self.mode, "relation_type": self.relation_type}

    @classmethod
    def from_payload(cls, value: Any) -> "ToolPreset | None":
        if not isinstance(value, Mapping):
            return None
        try:
            return cls(value.get("mode", ""), value.get("relation_type", ""))
        except (TypeError, ValueError):
            return None


class ToolPreferences:
    """Pure bounded state for recent, pinned and frequent tool presets."""

    def __init__(
        self,
        *,
        recent: list[ToolPreset] | None = None,
        pinned: list[ToolPreset] | None = None,
        counts: Mapping[ToolPreset, int] | None = None,
        last_shapes: Mapping[str, str] | None = None,
        expanded: bool = False,
        click_create: bool = False,
    ) -> None:
        self.expanded = expanded is True
        # Experimental option of the universal tool: a click starts a shape.
        self.click_create = click_create is True
        self.recent = _dedupe_presets(recent or [])[:MAX_RECENT]
        self.pinned = _dedupe_presets(pinned or [])[:MAX_PINNED]
        self._counts: dict[ToolPreset, int] = {
            preset: max(0, min(int(count), MAX_COUNT))
            for preset, count in (counts or {}).items()
            if isinstance(preset, ToolPreset)
            and isinstance(count, int)
            and not isinstance(count, bool)
            and int(count) > 0
        }
        self._trim_counts()
        self.last_shapes = _normalize_last_shapes(last_shapes or {})

    @classmethod
    def from_payload(cls, value: Any) -> "ToolPreferences":
        if not isinstance(value, Mapping):
            _diagnose("tool preferences payload is not an object")
            return cls()

        recent = _parse_preset_list(value.get("recent"), "recent")
        pinned = _parse_preset_list(value.get("pinned"), "pinned")
        counts = _parse_counts(value.get("counts"))
        last_shapes = _normalize_last_shapes(value.get("last_shapes"))
        return cls(
            recent=recent,
            pinned=pinned,
            counts=counts,
            last_shapes=last_shapes,
            expanded=value.get("expanded") is True,
            click_create=value.get("click_create") is True,
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "recent": [preset.to_payload() for preset in self.recent],
            "pinned": [preset.to_payload() for preset in self.pinned],
            "counts": {
                _count_key(preset): count for preset, count in self._counts.items()
            },
            "last_shapes": dict(self.last_shapes),
            "expanded": self.expanded,
            "click_create": self.click_create,
        }

    def record_activation(self, preset: ToolPreset) -> None:
        if not isinstance(preset, ToolPreset):
            raise TypeError("preset must be ToolPreset")
        self.recent = [preset, *[item for item in self.recent if item != preset]][
            :MAX_RECENT
        ]
        self._counts[preset] = min(MAX_COUNT, self._counts.get(preset, 0) + 1)
        self._trim_counts()
        if max(self._counts.values(), default=0) >= DECAY_THRESHOLD:
            self._decay_counts()

    def frequent(self, limit: int = 6) -> list[ToolPreset]:
        limit = max(0, int(limit))
        recent_order = {preset: index for index, preset in enumerate(self.recent)}
        return [
            preset
            for preset, _count in sorted(
                self._counts.items(),
                key=lambda item: (-item[1], recent_order.get(item[0], MAX_RECENT)),
            )[:limit]
        ]

    def toggle_pin(self, preset: ToolPreset) -> bool:
        if not isinstance(preset, ToolPreset):
            raise TypeError("preset must be ToolPreset")
        if preset in self.pinned:
            self.pinned.remove(preset)
            return False
        if len(self.pinned) >= MAX_PINNED:
            return False
        self.pinned.append(preset)
        return True

    def move_pin(self, preset: ToolPreset, delta: int) -> bool:
        if not isinstance(preset, ToolPreset):
            raise TypeError("preset must be ToolPreset")
        try:
            index = self.pinned.index(preset)
        except ValueError:
            return False
        target = max(0, min(len(self.pinned) - 1, index + int(delta)))
        if target == index:
            return False
        item = self.pinned.pop(index)
        self.pinned.insert(target, item)
        return True

    def _trim_counts(self) -> None:
        if len(self._counts) <= MAX_COUNTS:
            return
        recent_order = {preset: index for index, preset in enumerate(self.recent)}
        keep = sorted(
            self._counts,
            key=lambda preset: (
                -self._counts[preset],
                recent_order.get(preset, MAX_RECENT),
            ),
        )[:MAX_COUNTS]
        self._counts = {preset: self._counts[preset] for preset in keep}

    def _decay_counts(self) -> None:
        self._counts = {
            preset: max(1, (count + 1) // 2) for preset, count in self._counts.items()
        }


def _dedupe_presets(values: list[ToolPreset]) -> list[ToolPreset]:
    result: list[ToolPreset] = []
    seen: set[ToolPreset] = set()
    for preset in values:
        if isinstance(preset, ToolPreset) and preset not in seen:
            result.append(preset)
            seen.add(preset)
    return result


def _parse_preset_list(value: Any, field: str) -> list[ToolPreset]:
    if value is None:
        return []
    if not isinstance(value, list):
        _diagnose(f"tool preferences {field} is not a list")
        return []
    result: list[ToolPreset] = []
    for item in value[:MAX_INPUT_ENTRIES]:
        preset = ToolPreset.from_payload(item)
        if preset is None:
            _diagnose(f"ignored invalid tool preference in {field}")
            continue
        result.append(preset)
    if len(value) > MAX_INPUT_ENTRIES:
        _diagnose(f"truncated oversized tool preferences {field}")
    return result


def _parse_counts(value: Any) -> dict[ToolPreset, int]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        _diagnose("tool preferences counts is not an object")
        return {}
    result: dict[ToolPreset, int] = {}
    for key, raw_count in islice(value.items(), MAX_INPUT_ENTRIES):
        if (
            not isinstance(key, str)
            or not isinstance(raw_count, int)
            or isinstance(raw_count, bool)
        ):
            _diagnose("ignored invalid tool preference count")
            continue
        mode, separator, relation_type = key.partition("::")
        if not separator:
            relation_type = ""
        preset = ToolPreset.from_payload({"mode": mode, "relation_type": relation_type})
        if preset is None or raw_count <= 0:
            _diagnose("ignored invalid tool preference count entry")
            continue
        result[preset] = min(raw_count, MAX_COUNT)
    if len(value) > MAX_INPUT_ENTRIES:
        _diagnose("truncated oversized tool preferences counts")
    return result


def _normalize_last_shapes(value: Any) -> dict[str, str]:
    if not isinstance(value, Mapping):
        if value is not None:
            _diagnose("tool preferences last_shapes is not an object")
        return {}
    result: dict[str, str] = {}
    for raw_intent, raw_shape in islice(value.items(), MAX_INPUT_ENTRIES):
        try:
            intent = CreationIntent(str(raw_intent))
            CreationSpec(intent, str(raw_shape))
        except (TypeError, ValueError):
            _diagnose("ignored invalid tool preference last_shape")
            continue
        result[intent.value] = str(raw_shape)
    if len(value) > MAX_INPUT_ENTRIES:
        _diagnose("truncated oversized tool preferences last_shapes")
    return result


def _count_key(preset: ToolPreset) -> str:
    return (
        f"{preset.mode}::{preset.relation_type}"
        if preset.relation_type
        else preset.mode
    )


def _diagnose(message: str) -> None:
    logger.warning("selector tool preferences: %s", message)


__all__ = ["ToolPreferences", "ToolPreset"]
