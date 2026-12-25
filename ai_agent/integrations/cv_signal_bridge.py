"""CV-specific signal ingestion for the agent runtime."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

logger = logging.getLogger(__name__)

_PANEL_BRIDGE_ATTRIBUTE = "ai_agent_cv_signal_bridge"
_SOURCE = "cv"


def install_cv_signal_bridge(cv_panel: object, runtime: object) -> "CVAgentSignalBridge":
    """Install one agent bridge per processing panel."""
    if cv_panel is None:
        raise ValueError("CV agent signal bridge requires a processing panel")
    if runtime is None or not callable(getattr(runtime, "publish_event", None)):
        raise TypeError("CV agent signal bridge requires runtime.publish_event()")

    existing = getattr(cv_panel, _PANEL_BRIDGE_ATTRIBUTE, None)
    if existing is not None:
        if not isinstance(existing, CVAgentSignalBridge):
            raise TypeError(
                f"{_PANEL_BRIDGE_ATTRIBUTE} is occupied by an incompatible object"
            )
        if existing.runtime is not runtime:
            raise RuntimeError(
                "CV agent signal bridge is already installed for another runtime"
            )
        existing.connect()
        return existing

    bridge = CVAgentSignalBridge(cv_panel=cv_panel, runtime=runtime)
    setattr(cv_panel, _PANEL_BRIDGE_ATTRIBUTE, bridge)
    bridge.connect()
    return bridge


@dataclass
class CVAgentSignalBridge:
    cv_panel: object
    runtime: object
    _connections: list[tuple[object, Callable[..., None], str]] = field(
        default_factory=list,
        init=False,
    )
    _connected: bool = field(default=False, init=False)

    @property
    def connected(self) -> bool:
        return self._connected

    def publish_ground_robotics_context_updated(
        self,
        payload: object = None,
    ) -> None:
        self._guard_builder(
            "agent.cv.ground_robotics.context_updated",
            lambda: self._publish(
                "agent.cv.ground_robotics.context_updated",
                _ground_robotics_context_updated_event_payload(payload),
            ),
        )

    def connect(self) -> None:
        if self._connected:
            return

        panel = self.cv_panel
        self._connect_required(
            panel,
            "result_ready",
            "agent.cv.run_finished",
            self._on_result_ready,
        )
        self._connect_optional_aliases(
            panel,
            ("ground_robotics_cv_diagnostic_raised", "ground_robotics_diagnostic_raised"),
            "agent.cv.diagnostic_raised",
            self._on_ground_robotics_diagnostic_raised,
        )
        self._connect_optional_aliases(
            panel,
            ("ground_robotics_cv_artifact_ready", "ground_robotics_artifact_ready"),
            "agent.cv.artifact_ready",
            self._on_ground_robotics_artifact_ready,
        )
        self._connect_optional_aliases(
            panel,
            ("ground_robotics_cv_review_required", "ground_robotics_review_required"),
            "agent.cv.review_required",
            self._on_ground_robotics_review_required,
        )
        self._connect_optional(
            getattr(panel, "mode_box", None),
            "currentIndexChanged",
            "agent.cv.mode_changed",
            self._on_mode_changed,
        )
        self._connect_optional(
            getattr(panel, "single_method_box", None),
            "currentIndexChanged",
            "agent.cv.mode_changed",
            self._on_mode_changed,
        )
        self._connect_optional(
            getattr(panel, "method_params_editor", None),
            "params_changed",
            "agent.cv.method_params_changed",
            self._on_method_params_changed,
        )
        self._connect_optional(
            getattr(panel, "pipeline_linear_editor", None),
            "changed",
            "agent.cv.linear_pipeline_changed",
            self._on_linear_pipeline_changed,
        )
        self._connect_optional(
            getattr(panel, "pipeline_graph_editor", None),
            "changed",
            "agent.cv.method_flow_changed",
            self._on_method_flow_changed,
        )
        self._connect_optional(
            panel,
            "destroyed",
            "agent.cv.bridge_destroyed",
            self._on_panel_destroyed,
        )
        self._connected = True

    def disconnect(self) -> None:
        for signal, handler, label in reversed(self._connections):
            disconnect = getattr(signal, "disconnect", None)
            if not callable(disconnect):
                logger.error(
                    "CV agent signal has no disconnect(): %s",
                    label,
                )
                continue
            try:
                disconnect(handler)
            except Exception:
                logger.exception(
                    "Failed to disconnect CV agent signal handler: %s",
                    label,
                )
        self._connections.clear()
        self._connected = False

    def _connect_required(
        self,
        source: object,
        signal_name: str,
        label: str,
        handler: Callable[..., None],
    ) -> None:
        if not self._connect_signal(source, signal_name, label, handler):
            raise TypeError(f"Processing panel signal is unavailable: {signal_name}")

    def _connect_optional(
        self,
        source: object | None,
        signal_name: str,
        label: str,
        handler: Callable[..., None],
    ) -> bool:
        if source is None:
            return False
        return self._connect_signal(source, signal_name, label, handler)

    def _connect_optional_aliases(
        self,
        source: object | None,
        signal_names: tuple[str, ...],
        label: str,
        handler: Callable[..., None],
    ) -> bool:
        connected = False
        for signal_name in signal_names:
            connected = (
                self._connect_optional(source, signal_name, label, handler)
                or connected
            )
        return connected

    def _connect_signal(
        self,
        source: object,
        signal_name: str,
        label: str,
        handler: Callable[..., None],
    ) -> bool:
        signal = getattr(source, signal_name, None)
        connector = getattr(signal, "connect", None)
        if not callable(connector):
            return False
        connector(handler)
        self._connections.append((signal, handler, label))
        return True

    def _on_result_ready(self, payload: object = None, *_args: Any) -> None:
        def _publish() -> None:
            summary = _result_summary(payload)
            failed = bool(summary.pop("failed"))
            self._publish(
                "agent.cv.run_failed" if failed else "agent.cv.run_finished",
                summary,
            )

        self._guard_builder("agent.cv.result_ready", _publish)

    def _on_ground_robotics_diagnostic_raised(
        self,
        payload: object = None,
        *_args: Any,
    ) -> None:
        self._guard_builder(
            "agent.cv.diagnostic_raised",
            lambda: self._publish(
                "agent.cv.diagnostic_raised",
                _ground_robotics_diagnostic_event_payload(payload),
            ),
        )

    def _on_ground_robotics_artifact_ready(
        self,
        payload: object = None,
        *_args: Any,
    ) -> None:
        self._guard_builder(
            "agent.cv.artifact_ready",
            lambda: self._publish(
                "agent.cv.artifact_ready",
                _ground_robotics_artifact_event_payload(payload),
            ),
        )

    def _on_ground_robotics_review_required(
        self,
        payload: object = None,
        *_args: Any,
    ) -> None:
        self._guard_builder(
            "agent.cv.review_required",
            lambda: self._publish(
                "agent.cv.review_required",
                _ground_robotics_review_required_event_payload(payload),
            ),
        )

    def _on_mode_changed(self, *_args: Any) -> None:
        self._guard_builder(
            "agent.cv.mode_changed",
            lambda: self._publish(
                "agent.cv.mode_changed",
                _mode_summary(self.cv_panel),
            ),
        )

    def _on_method_params_changed(
        self,
        mode: object = "",
        params: object = None,
        *_args: Any,
    ) -> None:
        self._guard_builder(
            "agent.cv.method_params_changed",
            lambda: self._publish(
                "agent.cv.method_params_changed",
                _params_summary(mode, params),
            ),
        )

    def _on_linear_pipeline_changed(self, *_args: Any) -> None:
        self._guard_builder(
            "agent.cv.linear_pipeline_changed",
            lambda: self._publish(
                "agent.cv.linear_pipeline_changed",
                _linear_pipeline_summary(self.cv_panel),
            ),
        )

    def _on_method_flow_changed(self, *_args: Any) -> None:
        self._guard_builder(
            "agent.cv.method_flow_changed",
            lambda: self._publish(
                "agent.cv.method_flow_changed",
                _method_flow_summary(self.cv_panel),
            ),
        )

    def _on_panel_destroyed(self, *_args: Any) -> None:
        self.disconnect()

    def _guard_builder(self, event_kind: str, callback: Callable[[], None]) -> None:
        try:
            callback()
        except Exception:
            logger.exception(
                "CV agent event builder failed: %s",
                event_kind,
            )

    def _publish(self, kind: str, payload: Mapping[str, Any]) -> None:
        enriched_payload = dict(payload)
        mode_context = _mode_context_summary(self.cv_panel)
        if mode_context:
            enriched_payload.update(mode_context)
        self.runtime.publish_event(
            kind=kind,
            source=_SOURCE,
            payload=enriched_payload,
            subject="cv_panel",
            metadata={"integration": "cv_signal_bridge"},
        )


def _result_summary(payload: object) -> dict[str, Any]:
    if payload is None:
        data: Mapping[str, Any] = {}
    elif isinstance(payload, Mapping):
        data = payload
    else:
        raise TypeError("CV result_ready payload must be a mapping")

    metrics_value = data.get("metrics")
    if metrics_value is None:
        metrics: Mapping[str, Any] = {}
    elif isinstance(metrics_value, Mapping):
        metrics = metrics_value
    else:
        raise TypeError("CV result metrics must be a mapping")

    status = _scalar_text(metrics.get("status"))
    error = _scalar_text(metrics.get("error"))
    error_code = _scalar_text(
        metrics.get("error_code") or metrics.get("code")
    )
    failed = bool(error or error_code) or status.lower() in {
        "runtime_error",
        "error",
        "failed",
    }
    return {
        "failed": failed,
        "status": status,
        "error": error,
        "error_code": error_code,
        "method": _scalar_text(metrics.get("method") or metrics.get("mode")),
        "runtime": _scalar_text(metrics.get("runtime")),
        "duration_ms": _safe_number(
            metrics.get("duration_ms", metrics.get("elapsed_ms"))
        ),
        "mask_available": data.get("mask") is not None,
        "contour_count": _safe_count(data.get("contours")),
        "detection_count": _safe_count(data.get("detections")),
        "element_count": _safe_count(data.get("elements")),
        "text_length": len(str(data.get("text") or "")),
    }


def _ground_robotics_diagnostic_event_payload(payload: object) -> dict[str, Any]:
    data = _required_mapping(payload, "Ground robotics diagnostic payload")
    return {
        "cv_mode": "ground_robotics",
        "run_id": _scalar_text(data.get("run_id")),
        "source_id": _scalar_text(data.get("source_id")),
        "artifact_ref": _scalar_text(data.get("artifact_ref")),
        "code": _scalar_text(data.get("code") or data.get("diagnostic_code")),
        "severity": _scalar_text(data.get("severity") or data.get("level")),
        "message": _scalar_text(data.get("message")),
        "validity_state": _scalar_text(data.get("validity_state")),
        "requires_review": bool(data.get("requires_review", False)),
    }


def _ground_robotics_artifact_event_payload(payload: object) -> dict[str, Any]:
    data = _required_mapping(payload, "Ground robotics artifact payload")
    return {
        "cv_mode": "ground_robotics",
        "run_id": _scalar_text(data.get("run_id")),
        "source_id": _scalar_text(data.get("source_id")),
        "artifact_key": _scalar_text(data.get("artifact_key") or data.get("key")),
        "artifact_ref": _scalar_text(data.get("artifact_ref") or data.get("ref")),
        "artifact_role": _scalar_text(data.get("artifact_role") or data.get("role")),
        "format": _scalar_text(data.get("format")),
        "media_type": _scalar_text(data.get("media_type")),
        "frame_id": _scalar_text(data.get("frame_id")),
        "topic": _scalar_text(data.get("topic")),
        "review_required": bool(data.get("review_required", False)),
        "publishes_control": bool(data.get("publishes_control", False)),
    }


def _ground_robotics_review_required_event_payload(payload: object) -> dict[str, Any]:
    data = _required_mapping(payload, "Ground robotics review-required payload")
    artifact_refs = [
        _scalar_text(item)
        for item in list(data.get("artifact_refs") or [])
        if _scalar_text(item)
    ]
    candidate_refs = [
        _scalar_text(item)
        for item in list(data.get("markup_candidate_refs") or [])
        if _scalar_text(item)
    ]
    artifact_ref = _scalar_text(data.get("artifact_ref"))
    if artifact_ref:
        artifact_refs.append(artifact_ref)
    candidate_ref = _scalar_text(data.get("markup_candidate_ref"))
    if candidate_ref:
        candidate_refs.append(candidate_ref)
    return {
        "cv_mode": "ground_robotics",
        "run_id": _scalar_text(data.get("run_id")),
        "source_id": _scalar_text(data.get("source_id")),
        "reason": _scalar_text(data.get("reason")),
        "artifact_refs": artifact_refs[:50],
        "markup_candidate_refs": candidate_refs[:50],
        "artifact_count": len(artifact_refs),
        "markup_candidate_count": len(candidate_refs),
    }


def _ground_robotics_context_updated_event_payload(payload: object) -> dict[str, Any]:
    data = _required_mapping(payload or {}, "Ground robotics context-updated payload")
    return {
        "cv_mode": "ground_robotics",
        "source_id": _scalar_text(data.get("source_id")),
        "sensor_bundle_ref": _scalar_text(data.get("sensor_bundle_ref")),
        "context_ref": _scalar_text(
            data.get("context_ref") or data.get("sensor_context_ref")
        ),
        "update_reason": _scalar_text(data.get("update_reason") or "sensor_context"),
    }


def _mode_summary(panel: object) -> dict[str, Any]:
    from screen_selector.cv.panel.constants import (
        get_current_algo_mode_key,
        get_current_algo_ui_mode,
    )

    editor = getattr(panel, "pipeline_editor", None)
    runtime_mode = ""
    getter = getattr(editor, "get_runtime_mode_key", None)
    if callable(getter):
        runtime_mode = _scalar_text(getter())
    return {
        "ui_mode": _scalar_text(get_current_algo_ui_mode(panel)),
        "method": _scalar_text(get_current_algo_mode_key(panel)),
        "runtime_mode": runtime_mode,
    }


def _params_summary(mode: object, params: object) -> dict[str, Any]:
    if not isinstance(params, Mapping):
        raise TypeError("CV method params signal payload must be a mapping")
    keys = sorted(str(key) for key in params)
    return {
        "mode": _scalar_text(mode),
        "param_count": len(keys),
        "param_keys": keys[:100],
        "truncated": len(keys) > 100,
    }


def _linear_pipeline_summary(panel: object) -> dict[str, Any]:
    editor = getattr(panel, "pipeline_linear_editor", None)
    getter = getattr(editor, "get_spec", None)
    if not callable(getter):
        raise RuntimeError("CV linear pipeline editor has no get_spec()")
    spec = getter()
    steps = list(getattr(spec, "steps", []) or [])
    return {
        "step_count": len(steps),
        "enabled_step_count": sum(
            1 for step in steps if bool(getattr(step, "enabled", True))
        ),
        "step_types": [
            _scalar_text(getattr(step, "type", "")) for step in steps[:50]
        ],
        "truncated": len(steps) > 50,
    }


def _method_flow_summary(panel: object) -> dict[str, Any]:
    editor = getattr(panel, "pipeline_graph_editor", None)
    getter = getattr(editor, "get_graph_spec", None)
    if not callable(getter):
        raise RuntimeError("Processing graph editor has no get_graph_spec()")
    graph = getter()
    nodes = list(getattr(graph, "nodes", []) or [])
    edges = list(getattr(graph, "edges", []) or [])
    return {
        "node_count": len(nodes),
        "edge_count": len(edges),
        "node_types": [
            _scalar_text(
                getattr(node, "node_type", getattr(node, "type", ""))
            )
            for node in nodes[:50]
        ],
        "truncated": len(nodes) > 50,
    }


def _mode_context_summary(panel: object) -> dict[str, Any]:
    ground_robotics = _ground_robotics_mode_context_summary(panel)
    if ground_robotics:
        return ground_robotics
    return _industrial_mode_context_summary(panel)


def _industrial_mode_context_summary(panel: object) -> dict[str, Any]:
    plan = _resolve_context_object(
        panel,
        attrs=(
            "industrial_cv_plan",
            "industrial_plan",
            "current_industrial_plan",
            "active_industrial_plan",
        ),
        getters=("get_industrial_plan", "get_current_industrial_plan"),
    )
    run = _resolve_context_object(
        panel,
        attrs=(
            "industrial_cv_run",
            "industrial_run",
            "current_industrial_run",
            "last_industrial_run",
        ),
        getters=("get_industrial_run", "get_current_industrial_run"),
    )
    if plan is None and run is None:
        return {}
    try:
        from screen_selector.cv.industrial.agent_provider import (
            IndustrialCvAgentProvider,
        )

        snapshot = IndustrialCvAgentProvider().build_snapshot(
            plan=plan,
            run=run,
        )
    except Exception:
        logger.exception("agent.cv.mode_context_summary_failed")
        return {}
    industrial = (
        snapshot.get("industrial")
        if isinstance(snapshot.get("industrial"), Mapping)
        else {}
    )
    runtime = (
        snapshot.get("runtime")
        if isinstance(snapshot.get("runtime"), Mapping)
        else {}
    )
    pipeline = (
        snapshot.get("pipeline")
        if isinstance(snapshot.get("pipeline"), Mapping)
        else {}
    )
    return {
        "cv_mode": _scalar_text(snapshot.get("cv_mode")),
        "context_revision": _scalar_text(snapshot.get("context_revision")),
        "plan_ref": _context_ref(plan, "plan"),
        "run_ref": _context_ref(run, "run"),
        "summary": {
            "action_count": int(industrial.get("action_count") or 0),
            "action_types": [
                _scalar_text(item)
                for item in list(industrial.get("action_types") or [])[:50]
            ],
            "validation_codes": [
                _scalar_text(item)
                for item in list(pipeline.get("validation_codes") or [])[:50]
            ],
            "runtime_state": _scalar_text(runtime.get("state")),
            "diagnostic_codes": [
                _scalar_text(item)
                for item in list(runtime.get("diagnostic_codes") or [])[:50]
            ],
            "measurement_count": int(
                dict(industrial.get("measurement_summary") or {}).get("count") or 0
            ),
            "tolerance_count": int(
                dict(industrial.get("tolerance_summary") or {}).get("count") or 0
            ),
            "terminal_export_types": [
                _scalar_text(item)
                for item in list(industrial.get("terminal_export_types") or [])[:50]
            ],
        },
    }


def _ground_robotics_mode_context_summary(panel: object) -> dict[str, Any]:
    run = _resolve_context_object(
        panel,
        attrs=(
            "ground_robotics_cv_run",
            "ground_robotics_run",
            "current_ground_robotics_run",
            "last_ground_robotics_run",
        ),
        getters=(
            "get_ground_robotics_run",
            "get_current_ground_robotics_run",
            "current_ground_robotics_run",
        ),
    )
    sensor_context = _resolve_context_object(
        panel,
        attrs=(
            "ground_robotics_cv_sensor_context",
            "ground_robotics_sensor_context",
            "ground_robotics_cv_context",
            "ground_robotics_context",
            "current_ground_robotics_sensor_context",
        ),
        getters=(
            "get_ground_robotics_sensor_context",
            "get_ground_robotics_cv_context",
            "get_current_ground_robotics_sensor_context",
            "current_ground_robotics_sensor_context",
        ),
    )
    review = _resolve_context_object(
        panel,
        attrs=(
            "ground_robotics_cv_review_decision",
            "ground_robotics_review_decision",
            "ground_robotics_cv_review_draft",
            "ground_robotics_review_draft",
        ),
        getters=(
            "get_ground_robotics_review",
            "get_current_ground_robotics_review",
            "current_ground_robotics_review",
        ),
    )
    plan = _resolve_context_object(
        panel,
        attrs=(
            "ground_robotics_cv_plan",
            "ground_robotics_plan",
            "current_ground_robotics_plan",
            "active_ground_robotics_plan",
        ),
        getters=(
            "get_ground_robotics_plan",
            "get_current_ground_robotics_plan",
            "current_ground_robotics_plan",
        ),
    )
    export = _resolve_context_object(
        panel,
        attrs=(
            "ground_robotics_cv_export_manifest",
            "ground_robotics_export_manifest",
            "ground_robotics_cv_export_draft",
            "ground_robotics_export_draft",
        ),
        getters=(
            "get_ground_robotics_export",
            "get_current_ground_robotics_export",
            "get_ground_robotics_export_draft",
            "get_current_ground_robotics_export_draft",
            "current_ground_robotics_export",
        ),
    )
    if (
        run is None
        and sensor_context is None
        and review is None
        and plan is None
        and export is None
    ):
        return {}
    try:
        from screen_selector.cv.ground_robotics.agent_provider import (
            GroundRoboticsCvAgentProvider,
        )

        snapshot = GroundRoboticsCvAgentProvider().build_snapshot(
            run=run if isinstance(run, Mapping) else _to_mapping(run),
            sensor_context=(
                sensor_context
                if isinstance(sensor_context, Mapping)
                else _to_mapping(sensor_context)
            ),
            review=review if isinstance(review, Mapping) else _to_mapping(review),
            plan=plan if isinstance(plan, Mapping) else _to_mapping(plan),
            export=export if isinstance(export, Mapping) else _to_mapping(export),
        )
    except Exception:
        logger.exception("agent.cv.ground_robotics_context_summary_failed")
        return {}
    ground = (
        snapshot.get("ground_robotics")
        if isinstance(snapshot.get("ground_robotics"), Mapping)
        else {}
    )
    run_summary = (
        ground.get("run") if isinstance(ground.get("run"), Mapping) else {}
    )
    time_contract = (
        ground.get("time_contract")
        if isinstance(ground.get("time_contract"), Mapping)
        else {}
    )
    transform_contract = (
        ground.get("transform_contract")
        if isinstance(ground.get("transform_contract"), Mapping)
        else {}
    )
    markup = (
        ground.get("markup") if isinstance(ground.get("markup"), Mapping) else {}
    )
    plan_summary = (
        ground.get("plan") if isinstance(ground.get("plan"), Mapping) else {}
    )
    pipeline = (
        snapshot.get("pipeline")
        if isinstance(snapshot.get("pipeline"), Mapping)
        else {}
    )
    export_summary = (
        ground.get("export") if isinstance(ground.get("export"), Mapping) else {}
    )
    return {
        "cv_mode": _scalar_text(snapshot.get("cv_mode")),
        "context_revision": _scalar_text(snapshot.get("context_revision")),
        "plan_ref": _context_ref(plan, "plan"),
        "run_ref": _context_ref(run, "run"),
        "export_ref": _context_ref(export, "export"),
        "sensor_bundle_ref": _scalar_text(ground.get("sensor_bundle_ref")),
        "summary": {
            "plan_id": _scalar_text(plan_summary.get("plan_id")),
            "plan_action_count": int(plan_summary.get("action_count") or 0),
            "plan_step_count": int(plan_summary.get("step_count") or 0),
            "plan_validation_codes": [
                _scalar_text(item)
                for item in list(pipeline.get("validation_codes") or [])[:50]
            ],
            "export_artifact_count": int(export_summary.get("artifact_count") or 0),
            "export_review_ref_count": int(
                export_summary.get("review_ref_count") or 0
            ),
            "export_projection_ref": _scalar_text(
                export_summary.get("projection_manifest_ref")
            ),
            "export_publishes_control": bool(
                export_summary.get("publishes_control", False)
            ),
            "runtime_state": _scalar_text(run_summary.get("status")),
            "source_id": _scalar_text(run_summary.get("source_id")),
            "artifact_count": int(run_summary.get("artifact_count") or 0),
            "diagnostic_count": int(run_summary.get("diagnostic_count") or 0),
            "obstacle_count": int(run_summary.get("obstacle_count") or 0),
            "track_count": int(run_summary.get("track_count") or 0),
            "traversability_count": int(
                run_summary.get("traversability_count") or 0
            ),
            "localization_state": _scalar_text(
                run_summary.get("localization_state")
                or ground.get("localization_state")
            ),
            "map_state": _scalar_text(run_summary.get("map_state")),
            "stream_count": len(list(ground.get("stream_summary") or [])),
            "sync_status": _scalar_text(time_contract.get("sync_status")),
            "clock_domain_count": len(list(time_contract.get("clock_domains") or [])),
            "missing_tf_edges": len(list(transform_contract.get("missing_edges") or [])),
            "stale_tf_edges": len(list(transform_contract.get("stale_edges") or [])),
            "calibration_status": _scalar_text(ground.get("calibration_status")),
            "markup_candidate_count": int(markup.get("candidate_count") or 0),
            "review_state": _scalar_text(ground.get("review_state")),
        },
    }


def _resolve_context_object(
    panel: object,
    *,
    attrs: tuple[str, ...],
    getters: tuple[str, ...],
) -> object | None:
    for attr in attrs:
        value = getattr(panel, attr, None)
        if value is not None:
            return value
    for getter_name in getters:
        getter = getattr(panel, getter_name, None)
        if not callable(getter):
            continue
        try:
            value = getter()
        except Exception:
            logger.exception(
                "agent.cv.mode_context_getter_failed getter=%s",
                getter_name,
            )
            continue
        if value is not None:
            return value
    return None


def _context_ref(value: object | None, kind: str) -> str:
    if value is None:
        return ""
    if isinstance(value, Mapping):
        for key in (f"{kind}_ref", "ref", "artifact_ref"):
            ref = _scalar_text(value.get(key))
            if ref:
                return ref
        for key in (f"{kind}_id", "id"):
            identifier = _scalar_text(value.get(key))
            if identifier:
                return f"{kind}:{identifier}"
        return ""
    for attr in (f"{kind}_ref", "ref", "artifact_ref"):
        ref = _scalar_text(getattr(value, attr, ""))
        if ref:
            return ref
    metadata = getattr(value, "metadata", None)
    if isinstance(metadata, Mapping):
        for key in (f"{kind}_ref", "ref", "artifact_ref"):
            ref = _scalar_text(metadata.get(key))
            if ref:
                return ref
    identifier = _scalar_text(getattr(value, f"{kind}_id", ""))
    return f"{kind}:{identifier}" if identifier else ""


def _to_mapping(value: object | None) -> Mapping[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, Mapping):
        return value
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        payload = to_dict()
        if isinstance(payload, Mapping):
            return payload
    return None


def _required_mapping(value: object, label: str) -> Mapping[str, Any]:
    mapping = _to_mapping(value)
    if mapping is None:
        raise TypeError(f"{label} must be a mapping")
    return mapping


def _safe_count(value: object) -> int:
    if value is None:
        return 0
    try:
        return max(0, int(len(value)))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def _safe_number(value: object) -> int | float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    return None


def _scalar_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (str, int, float, bool)):
        return str(value)
    raise TypeError(f"CV agent metadata must be scalar, got {type(value).__name__}")
