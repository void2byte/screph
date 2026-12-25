"""Read Action CV artifacts into the shared LLM/CV decision debug payload."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..domain.manifests import (
    ActionCvArtifactLayout,
    compact_action_artifact_filename as _compact_artifact_filename,
    compact_action_path_name as _compact_path_name,
)


def build_action_cv_llm_debug_payload(
    recording_dir: str | Path,
    action_id: str,
    *,
    latest_plan_id: str = "",
    latest_run_id: str = "",
) -> dict[str, dict[str, Any]]:
    """Build a debug payload from request, response, plan, trace and candidates."""

    layout = ActionCvArtifactLayout.for_recording(recording_dir)
    normalized_action_id = str(action_id or "").strip()
    queue_item = _queue_item(layout, normalized_action_id)
    response = _queue_ref_json(layout, queue_item, "response")
    response_payload = response[1] if response is not None else None
    run_payload = _run_payload(
        layout,
        normalized_action_id,
        latest_run_id=latest_run_id,
    )

    plan = _latest_plan(
        layout,
        normalized_action_id,
        latest_plan_id=latest_plan_id,
        response_payload=response_payload,
        run_payload=run_payload,
    )
    trace = _latest_method_trace(
        layout,
        normalized_action_id,
        latest_run_id=latest_run_id,
        run_payload=run_payload,
    )
    candidates = _latest_candidates(
        layout,
        normalized_action_id,
        latest_run_id=latest_run_id,
        run_payload=run_payload,
    )
    return {
        "request": _entry(_queue_ref_json(layout, queue_item, "request")),
        "response": _entry(response),
        "plan": _entry(plan),
        "runtime_trace": _entry(trace),
        "candidates": _entry(candidates),
    }


def _queue_item(
    layout: ActionCvArtifactLayout,
    action_id: str,
) -> dict[str, Any]:
    path = layout.diagnostics_dir / "llm_planning_queue.json"
    payload = _read_json(path)
    if not isinstance(payload, dict):
        return {}
    for item in payload.get("items", []):
        if not isinstance(item, dict):
            continue
        if str(item.get("action_id") or "").strip() == action_id:
            return dict(item)
    return {}


def _queue_ref_json(
    layout: ActionCvArtifactLayout,
    queue_item: dict[str, Any],
    key: str,
) -> tuple[Path | None, Any] | None:
    path = _resolve_ref(layout.root, str(queue_item.get(key) or ""))
    if path is None:
        return None
    payload = _read_json(path)
    return (path, payload) if payload is not None else None


def _latest_plan(
    layout: ActionCvArtifactLayout,
    action_id: str,
    *,
    latest_plan_id: str = "",
    response_payload: dict[str, Any] | None = None,
    run_payload: dict[str, Any] | None = None,
) -> tuple[Path | None, Any] | None:
    if isinstance(run_payload, dict):
        refs = run_payload.get("artifact_refs")
        if isinstance(refs, dict):
            path = _resolve_ref(layout.root, str(refs.get("plan") or ""))
            payload = _read_json(path)
            if payload is not None:
                return path, payload
    if latest_plan_id:
        for filename in _unique_names(
            _compact_artifact_filename(latest_plan_id, extension="json"),
            f"{_safe_name(latest_plan_id)}.json",
        ):
            path = layout.plans_dir / filename
            payload = _read_json(path)
            if payload is not None:
                return path, payload
    if isinstance(response_payload, dict):
        raw_plan = response_payload.get("plan")
        if isinstance(raw_plan, dict):
            return None, raw_plan
    return None


def _latest_method_trace(
    layout: ActionCvArtifactLayout,
    action_id: str,
    *,
    latest_run_id: str = "",
    run_payload: dict[str, Any] | None = None,
) -> tuple[Path | None, Any] | None:
    if run_payload is None:
        run_payload = _run_payload(layout, action_id, latest_run_id=latest_run_id)
    trace_ref = ""
    if run_payload is not None:
        refs = run_payload.get("artifact_refs")
        if isinstance(refs, dict):
            trace_ref = str(refs.get("method_trace") or "")
    trace_path = _resolve_ref(layout.root, trace_ref)
    if trace_path is not None:
        payload = _read_json(trace_path)
        if payload is not None:
            return trace_path, payload
    return None


def _latest_candidates(
    layout: ActionCvArtifactLayout,
    action_id: str,
    *,
    latest_run_id: str = "",
    run_payload: dict[str, Any] | None = None,
) -> tuple[Path | None, Any] | None:
    if run_payload is None:
        run_payload = _run_payload(layout, action_id, latest_run_id=latest_run_id)
    candidates_ref = ""
    if run_payload is not None:
        refs = run_payload.get("artifact_refs")
        if isinstance(refs, dict):
            candidates_ref = str(refs.get("candidates") or "")
    candidates_path = _resolve_ref(layout.root, candidates_ref)
    if candidates_path is not None:
        return candidates_path, _read_jsonl(candidates_path)
    return None


def _run_payload(
    layout: ActionCvArtifactLayout,
    action_id: str,
    *,
    latest_run_id: str = "",
) -> dict[str, Any] | None:
    if not latest_run_id:
        return None
    for run_dir_name in _unique_names(
        _compact_path_name(action_id),
        _safe_name(action_id),
    ):
        run_dir = layout.runs_dir / run_dir_name
        for run_file_name in _unique_names(
            _compact_artifact_filename(latest_run_id, extension="json"),
            f"{_safe_name(latest_run_id)}.json",
        ):
            payload = _read_json(run_dir / run_file_name)
            if isinstance(payload, dict):
                return payload
    return None


def _read_json(path: Path | None) -> Any:
    if path is None or not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            payload = json.loads(line)
            if isinstance(payload, dict):
                rows.append(payload)
    except Exception:
        return rows
    return rows


def _resolve_ref(layout_root: Path, raw_ref: str) -> Path | None:
    raw = str(raw_ref or "").strip()
    if not raw:
        return None
    path = Path(raw)
    if not path.is_absolute():
        path = layout_root / path
    return path if path.exists() else None


def _entry(item: tuple[Path | None, Any] | None) -> dict[str, Any]:
    if item is None:
        return {}
    path, payload = item
    entry: dict[str, Any] = {"payload": payload}
    if path is not None:
        entry["path"] = str(path)
    return entry


def _safe_name(value: str) -> str:
    cleaned = "".join(
        char if char.isalnum() or char in {"-", "_"} else "_"
        for char in str(value or "")
    )
    return cleaned.strip("_") or "item"
def _unique_names(*values: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(str(value) for value in values if str(value)))
