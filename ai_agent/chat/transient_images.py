"""Immutable image bytes crossing the GUI/worker boundary, never chat storage."""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import json
from types import MappingProxyType
from typing import Any, Mapping

MESSAGE_PICTURE = "message_picture"  # the kind of what the person saw beside a message from another window
IMAGE_MODES = frozenset({"text_with_images", "selected_full_context"})


class AgentImageError(ValueError):
    pass


@dataclass(frozen=True)
class AgentTransientImage:
    image_id: str
    width: int
    height: int
    rgba: bytes = field(repr=False)
    source: Mapping[str, Any] = field(default_factory=dict)
    label: str = ""
    _digest: str = field(init=False, repr=False)
    _source_json: str = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if type(self.width) is not int or type(self.height) is not int or min(self.width, self.height) <= 0:
            raise ValueError("agent.image_invalid_size")
        if not isinstance(self.rgba, bytes) or len(self.rgba) != self.width * self.height * 4:
            raise ValueError("agent.image_invalid_pixels")
        object.__setattr__(self, "_digest", sha256(self.rgba).hexdigest())
        source_json = json.dumps(_plain(self.source), ensure_ascii=False, allow_nan=False)
        object.__setattr__(self, "_source_json", source_json)
        object.__setattr__(self, "source", _freeze(json.loads(source_json)))

    def reference(self) -> dict[str, Any]:
        return {
            "id": self.image_id, "storage": "memory", "media_kind": "image",
            "label": self.label, "width": self.width, "height": self.height,
            "source": json.loads(self._source_json), "sha256": self._digest,
            "sha256_kind": "rgba_pixels",
        }


def is_message_picture(reference: Mapping[str, Any]) -> bool:
    source = reference.get("source")
    return isinstance(source, Mapping) and source.get("kind") == MESSAGE_PICTURE


def approved_image_refs(attachment: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """What a turn may send. Sending a message allows its own pictures and no other image of the turn."""
    if not attachment.get("allow_images") or attachment.get("mode") not in IMAGE_MODES:
        return []
    refs = attachment.get("image_refs") or []
    if attachment.get("artifact_consent_granted") or not attachment.get("require_artifact_consent", True):
        return list(refs)
    return [ref for ref in refs if is_message_picture(ref)]


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


def _plain(value):
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value
