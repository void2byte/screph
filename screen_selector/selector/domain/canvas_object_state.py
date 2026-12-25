"""Strict project persistence contract for selector canvas object state."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from screen_selector.selector.domain.selection_subject import (
    SelectionSubjectKind,
)


_PROJECT_KINDS = (
    SelectionSubjectKind.ELEMENT,
    SelectionSubjectKind.FEATURE,
    SelectionSubjectKind.EDGE,
)


@dataclass(frozen=True)
class CanvasObjectProjectState:
    hidden_ids: tuple[tuple[SelectionSubjectKind, tuple[str, ...]], ...]
    locked_objects: tuple[tuple[SelectionSubjectKind, str], ...]
    last_roi_element_id: str | None

    @classmethod
    def create(
        cls,
        *,
        hidden_by_kind: Mapping[SelectionSubjectKind, set[str]],
        locked_objects: set[tuple[SelectionSubjectKind, str]],
        last_roi_element_id: str | None = None,
    ) -> "CanvasObjectProjectState":
        hidden_ids = tuple(
            (kind, tuple(sorted(str(item) for item in hidden_by_kind[kind])))
            for kind in _PROJECT_KINDS
        )
        locked = tuple(
            sorted(
                (
                    (kind, str(object_id))
                    for kind, object_id in locked_objects
                ),
                key=lambda item: (item[0].value, item[1]),
            )
        )
        normalized_roi_id = (
            _parse_id(last_roi_element_id, "last_roi_element_id")
            if last_roi_element_id is not None
            else None
        )
        return cls(
            hidden_ids=hidden_ids,
            locked_objects=locked,
            last_roi_element_id=normalized_roi_id,
        )

    @classmethod
    def from_payload(
        cls,
        payload: object,
        *,
        valid_ids: Mapping[SelectionSubjectKind, set[str]],
    ) -> "CanvasObjectProjectState":
        if not isinstance(payload, dict):
            raise ValueError("canvas_object_state must be an object.")
        required_keys = {"hidden_ids", "locked_objects"}
        allowed_keys = required_keys | {"last_roi_element_id"}
        if not required_keys.issubset(payload) or not set(payload).issubset(allowed_keys):
            raise ValueError(
                "canvas_object_state must contain hidden_ids and locked_objects, "
                "with optional last_roi_element_id."
            )
        raw_hidden = payload["hidden_ids"]
        if not isinstance(raw_hidden, dict):
            raise ValueError(
                "canvas_object_state.hidden_ids must be an object."
            )
        expected_kind_names = {kind.value for kind in _PROJECT_KINDS}
        if set(raw_hidden) != expected_kind_names:
            raise ValueError(
                "canvas_object_state.hidden_ids must define element, "
                "feature and edge."
            )

        hidden_by_kind: dict[SelectionSubjectKind, set[str]] = {}
        for kind in _PROJECT_KINDS:
            hidden_by_kind[kind] = _parse_id_list(
                raw_hidden[kind.value],
                context=f"hidden_ids.{kind.value}",
                valid_ids=valid_ids[kind],
            )

        raw_locked = payload["locked_objects"]
        if not isinstance(raw_locked, list):
            raise ValueError(
                "canvas_object_state.locked_objects must be an array."
            )
        locked: set[tuple[SelectionSubjectKind, str]] = set()
        for index, item in enumerate(raw_locked):
            if not isinstance(item, dict) or set(item) != {"kind", "id"}:
                raise ValueError(
                    "locked_objects entries must contain only kind and id."
                )
            try:
                kind = SelectionSubjectKind(str(item["kind"]))
            except ValueError as exc:
                raise ValueError(
                    f"Unsupported locked object kind at index {index}."
                ) from exc
            if kind not in _PROJECT_KINDS:
                raise ValueError(
                    f"Unsupported locked object kind at index {index}."
                )
            object_id = _parse_id(item["id"], f"locked_objects[{index}].id")
            if object_id not in valid_ids[kind]:
                raise ValueError(
                    f"Unknown {kind.value} object id in locked_objects: "
                    f"{object_id}"
                )
            key = kind, object_id
            if key in locked:
                raise ValueError(
                    "Duplicate locked object: "
                    f"{kind.value}:{object_id}"
                )
            locked.add(key)
        last_roi_element_id = payload.get("last_roi_element_id")
        if last_roi_element_id is not None:
            last_roi_element_id = _parse_id(
                last_roi_element_id,
                "last_roi_element_id",
            )
            if last_roi_element_id not in valid_ids[SelectionSubjectKind.ELEMENT]:
                raise ValueError(
                    "Unknown element id in last_roi_element_id: "
                    f"{last_roi_element_id}"
                )
        return cls.create(
            hidden_by_kind=hidden_by_kind,
            locked_objects=locked,
            last_roi_element_id=last_roi_element_id,
        )

    def to_payload(self) -> dict[str, object]:
        hidden_map = dict(self.hidden_ids)
        return {
            "hidden_ids": {
                kind.value: list(hidden_map[kind])
                for kind in _PROJECT_KINDS
            },
            "locked_objects": [
                {"kind": kind.value, "id": object_id}
                for kind, object_id in self.locked_objects
            ],
            "last_roi_element_id": self.last_roi_element_id,
        }


def _parse_id_list(
    value: object,
    *,
    context: str,
    valid_ids: set[str],
) -> set[str]:
    if not isinstance(value, list):
        raise ValueError(f"canvas_object_state.{context} must be an array.")
    result: set[str] = set()
    for index, raw_id in enumerate(value):
        object_id = _parse_id(raw_id, f"{context}[{index}]")
        if object_id in result:
            raise ValueError(f"Duplicate object id in {context}: {object_id}")
        if object_id not in valid_ids:
            raise ValueError(f"Unknown object id in {context}: {object_id}")
        result.add(object_id)
    return result


def _parse_id(value: object, context: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(
            f"canvas_object_state.{context} must be a non-empty string."
        )
    if value != value.strip():
        raise ValueError(
            f"canvas_object_state.{context} cannot contain outer spaces."
        )
    return value
