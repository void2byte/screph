from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any


@dataclass(frozen=True)
class UavWorkspaceJobSnapshot:
    panel_state: tuple[tuple[str, Any], ...]
    context_revision: str


@dataclass(frozen=True)
class UavWorkspaceJobResult:
    operation: str
    payload: dict[str, Any]
    panel_state: tuple[tuple[str, Any], ...]


def capture_uav_workspace_job_snapshot(panel: object) -> UavWorkspaceJobSnapshot:
    from screen_selector.cv.panel.uav_workspace import (
        _current_uav_calibration,
        _current_uav_max_telemetry_gap_ms,
        _current_uav_plan_for_provider,
        _current_uav_telemetry,
        get_current_uav_inputs,
    )

    state = {
        "uav_cv_plan": _current_uav_plan_for_provider(panel),
        "uav_cv_input_bundle": get_current_uav_inputs(panel),
        "uav_cv_telemetry_bundle": deepcopy(_current_uav_telemetry(panel)),
        "uav_cv_calibration_bundle": deepcopy(_current_uav_calibration(panel)),
        "uav_cv_allow_side_effect_steps": bool(
            getattr(panel, "uav_cv_allow_side_effect_steps", False)
            or getattr(panel, "uav_allow_side_effect_steps", False)
        ),
        "uav_cv_run_id": str(
            getattr(panel, "uav_cv_run_id", None)
            or getattr(panel, "uav_run_id", None)
            or ""
        ),
        "uav_cv_store_root": str(
            getattr(panel, "uav_cv_store_root", None)
            or getattr(panel, "uav_store_root", None)
            or ""
        ),
        "uav_cv_session_id": str(
            getattr(panel, "uav_cv_session_id", None)
            or getattr(panel, "uav_session_id", None)
            or "uav_session"
        ),
        "uav_cv_max_telemetry_time_gap_ms": _current_uav_max_telemetry_gap_ms(panel),
    }
    return UavWorkspaceJobSnapshot(
        panel_state=tuple(state.items()),
        context_revision=uav_workspace_job_context_revision(panel),
    )


def uav_workspace_job_context_revision(panel: object) -> str:
    from screen_selector.cv.panel.uav_workspace import (
        _current_uav_calibration,
        _current_uav_max_telemetry_gap_ms,
        _current_uav_plan,
        _current_uav_telemetry,
        get_current_uav_inputs,
    )

    plan = _current_uav_plan(panel)
    inputs = get_current_uav_inputs(panel)
    telemetry = _current_uav_telemetry(panel)
    calibration = _current_uav_calibration(panel)
    payload = {
        "plan": _stable_contract_value(plan),
        "inputs": _input_identity(inputs),
        "telemetry": _stable_contract_value(telemetry),
        "calibration": _stable_contract_value(calibration),
        "allow_side_effect_steps": bool(
            getattr(panel, "uav_cv_allow_side_effect_steps", False)
            or getattr(panel, "uav_allow_side_effect_steps", False)
        ),
        "store_root": str(
            getattr(panel, "uav_cv_store_root", None)
            or getattr(panel, "uav_store_root", None)
            or ""
        ),
        "session_id": str(
            getattr(panel, "uav_cv_session_id", None)
            or getattr(panel, "uav_session_id", None)
            or "uav_session"
        ),
        "max_telemetry_time_gap_ms": _current_uav_max_telemetry_gap_ms(panel),
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def execute_uav_workspace_job(
    snapshot: UavWorkspaceJobSnapshot,
    operation: str,
) -> UavWorkspaceJobResult:
    from screen_selector.cv.panel.uav_workspace import (
        load_latest_uav_cv_run,
        run_uav_cv_plan,
        run_uav_cv_preflight,
    )

    surrogate = SimpleNamespace(**dict(snapshot.panel_state))
    normalized = str(operation or "").strip()
    if normalized == "preflight":
        payload = run_uav_cv_preflight(surrogate)
    elif normalized == "run_plan":
        payload = run_uav_cv_plan(surrogate)
    elif normalized == "load_latest":
        payload = load_latest_uav_cv_run(surrogate)
    else:
        raise ValueError(f"Unknown UAV workspace job operation: {operation!r}")
    return UavWorkspaceJobResult(
        operation=normalized,
        payload=dict(payload or {}),
        panel_state=tuple(
            (name, value)
            for name, value in vars(surrogate).items()
            if name.startswith("uav_") or name.startswith("uav_cv_")
        ),
    )


def apply_uav_workspace_job_result(
    panel: object,
    result: UavWorkspaceJobResult,
) -> dict[str, Any]:
    if not isinstance(result, UavWorkspaceJobResult):
        raise TypeError("UAV workspace job returned an invalid result.")
    for name, value in result.panel_state:
        setattr(panel, name, value)
    return dict(result.payload)


def _input_identity(inputs: object) -> Any:
    frames = getattr(inputs, "frames", None)
    if not isinstance(frames, dict):
        return _stable_contract_value(inputs)
    return {
        str(source_ref): {
            "content_hash": str(getattr(frame, "content_hash", "") or ""),
            "frame_id": str(getattr(frame, "frame_id", "") or ""),
            "frame_index": getattr(frame, "frame_index", None),
            "timestamp_ms": getattr(frame, "timestamp_ms", None),
            "media_ref": str(getattr(frame, "media_ref", "") or ""),
        }
        for source_ref, frame in frames.items()
    }


def _stable_contract_value(value: object) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        return _stable_contract_value(to_dict())
    if isinstance(value, dict):
        return {str(key): _stable_contract_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_stable_contract_value(item) for item in value]
    return str(value)
