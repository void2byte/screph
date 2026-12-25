from __future__ import annotations

import json
from typing import Any, Mapping


def build_industrial_plan_dry_run_diff(
    active_plan: object,
    dry_run: Mapping[str, Any],
) -> dict[str, Any]:
    """Build the bounded operator-facing diff for a transient plan dry-run."""
    proposed = _mapping(dry_run.get("plan"))
    if not proposed:
        return {}
    active = _to_mapping(active_plan)
    compared_fields = ("cv_mode", "spatial", "actions", "metadata")
    changed_fields = [
        field for field in compared_fields if active.get(field) != proposed.get(field)
    ]
    state = (
        "create"
        if not active
        else (
            "unchanged"
            if not changed_fields and active.get("plan_id") == proposed.get("plan_id")
            else "replace"
        )
    )
    parameter_rows = _bounded_industrial_plan_diff_rows(active, proposed)
    return {
        "available": True,
        "state": state,
        "active_plan_id": str(active.get("plan_id") or ""),
        "proposed_plan_id": str(proposed.get("plan_id") or ""),
        "active_action_count": len(list(active.get("actions") or [])),
        "proposed_action_count": len(list(proposed.get("actions") or [])),
        "changed_fields": changed_fields,
        "parameter_rows": parameter_rows,
        "parameter_change_count": len(parameter_rows),
        "parameter_rows_truncated": bool(
            parameter_rows and parameter_rows[-1].get("scope") == "truncated"
        ),
    }


def _bounded_industrial_plan_diff_rows(
    active: Mapping[str, Any],
    proposed: Mapping[str, Any],
    *,
    limit: int = 32,
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []

    def add(scope: str, field: str, before: object, after: object) -> None:
        if before == after:
            return
        rows.append(
            {
                "scope": str(scope or "plan"),
                "field": str(field or "value"),
                "before": _bounded_plan_diff_value(before),
                "after": _bounded_plan_diff_value(after),
            }
        )

    add("plan", "cv_mode", active.get("cv_mode"), proposed.get("cv_mode"))
    active_spatial = _mapping(active.get("spatial"))
    proposed_spatial = _mapping(proposed.get("spatial"))
    for key in sorted(set(active_spatial) | set(proposed_spatial)):
        add("plan.spatial", key, active_spatial.get(key), proposed_spatial.get(key))

    active_actions = {
        str(item.get("action_id") or f"index:{index}"): dict(item)
        for index, item in enumerate(list(active.get("actions") or []))
        if isinstance(item, Mapping)
    }
    proposed_actions = {
        str(item.get("action_id") or f"index:{index}"): dict(item)
        for index, item in enumerate(list(proposed.get("actions") or []))
        if isinstance(item, Mapping)
    }
    for action_id in sorted(set(active_actions) | set(proposed_actions)):
        before_action = active_actions.get(action_id)
        after_action = proposed_actions.get(action_id)
        scope = f"action:{action_id}"
        if before_action is None:
            add(scope, "state", "missing", "added")
            _append_action_parameter_rows(add, scope, {}, after_action or {})
            continue
        if after_action is None:
            add(scope, "state", "present", "removed")
            continue
        _append_action_parameter_rows(add, scope, before_action, after_action)

    safe_metadata_keys = (
        "preset_id",
        "task_card_hash",
        "pipeline_spec_hash_schema",
    )
    active_metadata = _mapping(active.get("metadata"))
    proposed_metadata = _mapping(proposed.get("metadata"))
    for key in safe_metadata_keys:
        add("plan.metadata", key, active_metadata.get(key), proposed_metadata.get(key))

    if len(rows) <= limit:
        return rows
    hidden = len(rows) - max(0, limit - 1)
    return [
        *rows[: max(0, limit - 1)],
        {
            "scope": "truncated",
            "field": "remaining_changes",
            "before": "",
            "after": str(hidden),
        },
    ]


def _append_action_parameter_rows(
    add: object,
    scope: str,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
) -> None:
    for key in ("action_type", "source_ref", "roi"):
        add(scope, key, before.get(key), after.get(key))
    before_params = _mapping(before.get("params"))
    after_params = _mapping(after.get("params"))
    for key in sorted(set(before_params) | set(after_params)):
        add(f"{scope}.params", key, before_params.get(key), after_params.get(key))

    before_steps = {
        str(item.get("step_id") or item.get("id") or f"index:{index}"): dict(item)
        for index, item in enumerate(list(before.get("steps") or []))
        if isinstance(item, Mapping)
    }
    after_steps = {
        str(item.get("step_id") or item.get("id") or f"index:{index}"): dict(item)
        for index, item in enumerate(list(after.get("steps") or []))
        if isinstance(item, Mapping)
    }
    for step_id in sorted(set(before_steps) | set(after_steps)):
        before_step = before_steps.get(step_id)
        after_step = after_steps.get(step_id)
        step_scope = f"{scope}.step:{step_id}"
        if before_step is None:
            add(step_scope, "state", "missing", "added")
            before_step = {}
        elif after_step is None:
            add(step_scope, "state", "present", "removed")
            continue
        after_step = after_step or {}
        for key in ("step_type", "type", "enabled"):
            add(step_scope, key, before_step.get(key), after_step.get(key))
        before_step_params = _mapping(before_step.get("params"))
        after_step_params = _mapping(after_step.get("params"))
        for key in sorted(set(before_step_params) | set(after_step_params)):
            add(
                f"{step_scope}.params",
                key,
                before_step_params.get(key),
                after_step_params.get(key),
            )


def _bounded_plan_diff_value(value: object, *, limit: int = 160) -> str:
    if value is None:
        return "none"
    if isinstance(value, (str, int, float, bool)):
        text = str(value)
    elif isinstance(value, Mapping):
        text = json.dumps(
            dict(value),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    elif isinstance(value, (list, tuple)):
        text = json.dumps(
            list(value),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    else:
        text = f"<{type(value).__name__}>"
    return text if len(text) <= limit else f"{text[: limit - 1]}…"


def _to_mapping(value: object) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        payload = to_dict()
        if isinstance(payload, Mapping):
            return dict(payload)
    return {}


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}
