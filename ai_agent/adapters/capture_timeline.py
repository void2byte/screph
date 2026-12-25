"""Pure planning helpers for Capture timeline selection actions."""

from __future__ import annotations

from typing import Any, Mapping

from ai_agent.contracts import ActionRequest, ActionResult, ActionSpec
from screph_process.messages import translate


CAPTURE_CREATE_TIMELINE_SELECTION_ACTION = "capture.create_timeline_selection"
CAPTURE_EDIT_TIMELINE_SELECTION_ACTION = "capture.edit_timeline_selection"
CAPTURE_REMOVE_TIMELINE_SELECTION_ACTION = "capture.remove_timeline_selection"
CAPTURE_FOCUS_TIMELINE_SELECTION_ACTION = "capture.focus_timeline_selection"


def timeline_selection_snapshot_mapping(
    selection: Mapping[str, Any],
) -> dict[str, Any]:
    committed = list(selection.get("committed_ranges") or [])
    active = dict(selection.get("active_selection") or {})
    committed_ids = {
        str(item.get("selection_id") or "")
        for item in committed
        if isinstance(item, Mapping) and str(item.get("selection_id") or "")
    }
    active_selection_id = str(active.get("selection_id") or "")
    if (
        bool(active.get("is_draft"))
        or not active_selection_id
        or active_selection_id not in committed_ids
    ):
        active_selection_id = ""
    return {
        "selections": [_snapshot_entry(item) for item in committed],
        "active_selection_id": active_selection_id,
    }


def timeline_snapshot_apply_error(
    selection: Mapping[str, Any], spec: ActionSpec
) -> ActionResult | None:
    active = dict(selection.get("active_selection") or {})
    if not bool(active.get("is_draft")):
        return None
    return ActionResult.blocked(
        kind=spec.kind,
        competence=spec.competence,
        code="agent.capture.timeline_selection_draft_active",
        message=translate(
            "AgentMessages",
            "Нельзя применять timeline snapshot, пока Capture содержит незавершенный draft "
            "selection.",
        ),
        details={"active_selection": active},
    )


def resolve_timeline_selection_creation(
    request: ActionRequest,
    spec: ActionSpec,
    *,
    frame_count: int,
    existing_selection: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, ActionResult | None]:
    if frame_count <= 0:
        return None, ActionResult.blocked(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.capture.no_frames",
            message=translate("AgentMessages", "Capture timeline пуст, selection создать нельзя."),
            details={"frame_count": frame_count},
        )
    draft_error = timeline_snapshot_apply_error(existing_selection, spec)
    if draft_error is not None:
        return None, draft_error
    payload = dict(request.input_payload or {})
    start_frame, error = _required_frame_number(payload, "start_frame", spec)
    if error is not None:
        return None, error
    end_frame, error = _required_frame_number(payload, "end_frame", spec)
    if error is not None:
        return None, error
    assert start_frame is not None
    assert end_frame is not None
    replace_existing, error = _replace_existing(payload, spec)
    if error is not None:
        return None, error
    assert replace_existing is not None
    if start_frame < 0 or end_frame < 0 or end_frame < start_frame:
        return None, _range_error(
            spec,
            "agent.capture.timeline_selection_range_invalid",
            translate(
                "AgentMessages",
                "Capture timeline selection требует 0 <= start_frame <= end_frame.",
            ),
            {"start_frame": start_frame, "end_frame": end_frame},
        )
    if end_frame >= frame_count:
        return None, _range_error(
            spec,
            "agent.capture.timeline_selection_out_of_bounds",
            translate("AgentMessages", "Границы capture timeline selection выходят за frame_count."),
            {
                "start_frame": start_frame,
                "end_frame": end_frame,
                "frame_count": frame_count,
            },
        )
    surviving = [] if replace_existing else list(
        existing_selection.get("committed_ranges") or []
    )
    if any(_ranges_overlap(start_frame, end_frame, entry) for entry in surviving):
        return None, ActionResult.blocked(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.capture.timeline_selection_overlaps",
            message=translate(
                "AgentMessages",
                "Новый capture timeline selection пересекается с существующим committed "
                "range.",
            ),
            details={
                "start_frame": start_frame,
                "end_frame": end_frame,
                "committed_ranges": surviving,
            },
        )
    existing_ids = {
        str(entry.get("selection_id") or "").strip()
        for entry in surviving
        if isinstance(entry, Mapping)
    }
    selection_id = str(payload.get("selection_id") or "").strip()
    if not selection_id:
        selection_id = allocate_agent_selection_id(existing_ids)
    elif selection_id in existing_ids:
        return None, ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.capture.timeline_selection_id_duplicate",
            message=translate(
                "AgentMessages",
                "selection_id уже принадлежит существующему timeline selection.",
            ),
            details={"selection_id": selection_id},
        )
    raw_tags = payload.get("tags") or []
    tags = (
        [str(item).strip() for item in raw_tags if str(item).strip()]
        if isinstance(raw_tags, (list, tuple))
        else []
    )
    return {
        "selection_id": selection_id,
        "start_frame": start_frame,
        "end_frame": end_frame,
        "source": "agent",
        "label": str(payload.get("label") or "").strip(),
        "tags": tags,
        "note": str(payload.get("note") or "").strip(),
        "replace_existing": replace_existing,
    }, None


def build_created_timeline_selection_snapshot(
    before_snapshot: Mapping[str, Any],
    selection_payload: Mapping[str, Any],
) -> dict[str, Any]:
    selections = [] if selection_payload["replace_existing"] else list(
        before_snapshot.get("selections") or []
    )
    selections.append(_snapshot_entry(selection_payload))
    return {
        "selections": selections,
        "active_selection_id": str(selection_payload["selection_id"]),
    }


def resolve_timeline_selection_mutation(
    request: ActionRequest,
    spec: ActionSpec,
    *,
    frame_count: int,
    before_snapshot: Mapping[str, Any],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, ActionResult | None]:
    payload = dict(request.input_payload or {})
    selection_id = str(payload.get("selection_id") or "").strip()
    if not selection_id:
        return None, None, ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.capture.timeline_selection_id_missing",
            message=translate(
                "AgentMessages",
                "Нужен selection_id существующего timeline selection.",
            ),
        )
    selections = [dict(item) for item in before_snapshot.get("selections") or []]
    target_index = next(
        (
            index
            for index, item in enumerate(selections)
            if str(item.get("selection_id") or "") == selection_id
        ),
        -1,
    )
    if target_index < 0:
        return None, None, ActionResult.blocked(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.capture.timeline_selection_not_found",
            message=translate(
                "AgentMessages",
                "Timeline selection {selection_id} не найден.",
            ).format(selection_id=selection_id),
            details={"selection_id": selection_id},
        )
    target = dict(selections[target_index])
    active_id = str(before_snapshot.get("active_selection_id") or "")
    if spec.kind == CAPTURE_REMOVE_TIMELINE_SELECTION_ACTION:
        del selections[target_index]
        if active_id == selection_id:
            active_id = str(selections[-1].get("selection_id") or "") if selections else ""
    elif spec.kind == CAPTURE_FOCUS_TIMELINE_SELECTION_ACTION:
        active_id = selection_id
    elif spec.kind == CAPTURE_EDIT_TIMELINE_SELECTION_ACTION:
        start_frame, error = _optional_frame_number(
            payload, "start_frame", target["start_frame"], spec
        )
        if error is not None:
            return None, None, error
        end_frame, error = _optional_frame_number(
            payload, "end_frame", target["end_frame"], spec
        )
        if error is not None:
            return None, None, error
        assert start_frame is not None
        assert end_frame is not None
        if start_frame < 0 or end_frame < start_frame:
            return None, None, _range_error(
                spec,
                "agent.capture.timeline_selection_range_invalid",
                translate(
                    "AgentMessages",
                    "Timeline selection требует 0 <= start_frame <= end_frame.",
                ),
                {"start_frame": start_frame, "end_frame": end_frame},
            )
        if end_frame >= frame_count:
            return None, None, _range_error(
                spec,
                "agent.capture.timeline_selection_out_of_bounds",
                translate("AgentMessages", "Границы timeline selection выходят за frame_count."),
                {
                    "start_frame": start_frame,
                    "end_frame": end_frame,
                    "frame_count": frame_count,
                },
            )
        if any(
            _ranges_overlap(start_frame, end_frame, item)
            for index, item in enumerate(selections)
            if index != target_index
        ):
            return None, None, ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code="agent.capture.timeline_selection_overlaps",
                message=translate(
                    "AgentMessages",
                    "Измененный timeline selection пересекается с другим диапазоном.",
                ),
                details={
                    "selection_id": selection_id,
                    "start_frame": start_frame,
                    "end_frame": end_frame,
                },
            )
        target.update({"start_frame": start_frame, "end_frame": end_frame})
        for key in ("label", "note"):
            if key in payload:
                target[key] = str(payload.get(key) or "").strip()
        if "tags" in payload:
            raw_tags = payload["tags"]
            if not isinstance(raw_tags, (list, tuple)):
                return None, None, ActionResult.failed(
                    kind=spec.kind,
                    competence=spec.competence,
                    code="agent.capture.timeline_selection_tags_invalid",
                    message=translate(
                        "AgentMessages",
                        "Timeline selection tags должны быть списком строк.",
                    ),
                )
            target["tags"] = [
                str(item).strip() for item in raw_tags if str(item).strip()
            ]
        selections[target_index] = target
    else:
        return None, None, ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.capture.timeline_selection_operation_unknown",
            message=translate(
                "AgentMessages",
                "Неизвестная timeline selection mutation: {kind}.",
            ).format(kind=spec.kind),
        )
    return {"selections": selections, "active_selection_id": active_id}, target, None


def allocate_agent_selection_id(existing_ids: set[str]) -> str:
    suffix = 1
    while f"agent_sel_{suffix}" in existing_ids:
        suffix += 1
    return f"agent_sel_{suffix}"


def _snapshot_entry(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "selection_id": str(item.get("selection_id") or ""),
        "start_frame": int(item.get("start_frame") or 0),
        "end_frame": int(item.get("end_frame") or 0),
        "source": str(item.get("source") or "timeline"),
        "label": str(item.get("label") or ""),
        "tags": list(item.get("tags") or []),
        "note": str(item.get("note") or ""),
    }


def _ranges_overlap(start_frame: int, end_frame: int, entry: object) -> bool:
    if not isinstance(entry, Mapping):
        return False
    existing_start = _exact_int(entry.get("start_frame"))
    existing_end = _exact_int(entry.get("end_frame"))
    return (
        existing_start is not None
        and existing_end is not None
        and start_frame <= existing_end
        and end_frame >= existing_start
    )


def _required_frame_number(
    payload: Mapping[str, Any], key: str, spec: ActionSpec
) -> tuple[int | None, ActionResult | None]:
    if key not in payload:
        return None, ActionResult.failed(
            kind=spec.kind,
            competence=spec.competence,
            code="agent.capture.timeline_selection_range_missing",
            message=translate(
                "AgentMessages",
                "Нужны start_frame и end_frame для capture timeline selection.",
            ),
        )
    value = _exact_int(payload[key])
    if value is None:
        return None, _range_error(
            spec,
            "agent.capture.timeline_selection_range_invalid",
            translate(
                "AgentMessages",
                "Timeline selection frame bounds должны быть целыми числами.",
            ),
            {key: payload[key]},
        )
    return value, None


def _optional_frame_number(
    payload: Mapping[str, Any],
    key: str,
    current: object,
    spec: ActionSpec,
) -> tuple[int | None, ActionResult | None]:
    raw = payload[key] if key in payload else current
    value = _exact_int(raw)
    if value is None:
        return None, _range_error(
            spec,
            "agent.capture.timeline_selection_range_invalid",
            translate(
                "AgentMessages",
                "Timeline selection frame bounds должны быть целыми числами.",
            ),
            {key: raw},
        )
    return value, None


def _replace_existing(
    payload: Mapping[str, Any], spec: ActionSpec
) -> tuple[bool | None, ActionResult | None]:
    if "replace_existing" not in payload:
        return False, None
    value = payload["replace_existing"]
    if isinstance(value, bool):
        return value, None
    return None, ActionResult.failed(
        kind=spec.kind,
        competence=spec.competence,
        code="agent.capture.timeline_selection_replace_existing_invalid",
        message=translate("AgentMessages", "replace_existing должен быть boolean."),
        details={"replace_existing": value},
    )


def _exact_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        sign = text[0] if text[0] in {"+", "-"} else ""
        digits = text[1:] if sign else text
        if digits.isascii() and digits.isdigit():
            try:
                return int(text)
            except ValueError:
                return None
    return None


def _range_error(
    spec: ActionSpec,
    code: str,
    message: str,
    details: Mapping[str, Any],
) -> ActionResult:
    return ActionResult.failed(
        kind=spec.kind,
        competence=spec.competence,
        code=code,
        message=message,
        details=details,
    )
