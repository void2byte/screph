from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, unquote


ANNOTATION_TARGET_REF_PREFIX = "annotation_target:"


@dataclass(frozen=True)
class AnnotationTargetRef:
    target_kind: str
    target_id: str
    owner_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def id(self) -> str:
        return encode_annotation_target_ref(self.target_kind, self.target_id)


@dataclass
class AnnotationTargetProxy:
    id: str
    target_kind: str
    target_id: str
    description_human: str = ""


def encode_annotation_target_ref(target_kind: str, target_id: str | None) -> str:
    kind = quote(str(target_kind or "").strip(), safe="")
    target = quote(str(target_id or "").strip(), safe="")
    return f"{ANNOTATION_TARGET_REF_PREFIX}{kind}:{target}"


def parse_annotation_target_ref(value: str | None) -> AnnotationTargetRef | None:
    text = str(value or "").strip()
    if not text.startswith(ANNOTATION_TARGET_REF_PREFIX):
        return None
    payload = text[len(ANNOTATION_TARGET_REF_PREFIX) :]
    if ":" not in payload:
        return None
    kind, target = payload.split(":", 1)
    kind = unquote(kind).strip()
    target_id = unquote(target).strip()
    if not kind or not target_id:
        return None
    return AnnotationTargetRef(target_kind=kind, target_id=target_id)


def is_annotation_target_ref(value: str | None) -> bool:
    return parse_annotation_target_ref(value) is not None
