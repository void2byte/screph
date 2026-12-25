"""Read-only presentation of images and data actually retained in a CV run."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from PySide6.QtGui import QImage


@dataclass(frozen=True)
class ResultMaterial:
    direction: str
    port_key: str
    label: str
    kind: str
    image: QImage | None
    available: bool
    summary: str
    projection: dict
    table: dict

    @property
    def identity(self) -> tuple[str, str]:
        return self.direction, self.port_key


@dataclass(frozen=True)
class StepResult:
    trace_key: str
    stage_id: str
    stage_type: str
    title: str
    status: str
    elapsed_ms: Any
    coverage: Any
    reason: str
    warnings: tuple[str, ...]
    materials: tuple[ResultMaterial, ...]


def _material(value: Mapping, *, direction: str, image_key: str) -> ResultMaterial:
    image = value.get(image_key)
    valid = isinstance(image, QImage) and not image.isNull()
    debug = value.get("debug")
    projection = debug.get("preview_projection", {}) if isinstance(debug, Mapping) else {}
    table = value.get("table")
    return ResultMaterial(
        direction=direction,
        port_key=str(value.get("port_key") or ""),
        label=str(value.get("label") or value.get("port_key") or ""),
        kind=str(value.get("kind") or ""),
        # Qt implicit sharing freezes the value without another full trace allocation.
        image=QImage(image) if valid else None,
        available=value.get("available") is not False,
        summary=str(value.get("summary") or value.get("runtime_summary") or ""),
        projection=deepcopy(dict(projection)) if isinstance(projection, Mapping) else {},
        table=deepcopy(dict(table)) if isinstance(table, Mapping) else {},
    )


def collect_step_results(trace: object) -> tuple[StepResult, ...]:
    """Keep failures and non-raster outputs too; never run CV or infer pixels."""
    results = []
    for entry in trace if isinstance(trace, (tuple, list)) else ():
        if not isinstance(entry, Mapping):
            continue
        outputs = tuple(
            _material(payload, direction="output", image_key="preview_qimg")
            for payload in entry.get("output_payloads") or ()
            if isinstance(payload, Mapping)
        )
        inputs = tuple(
            _material(payload, direction="input", image_key="preview_qimg")
            for payload in entry.get("input_payloads") or ()
            if isinstance(payload, Mapping)
        )
        preview = _material(entry, direction="preview", image_key="qimg")
        # An input must never silently masquerade as this step's output.
        materials = outputs + ((preview,) if preview.image is not None or not outputs else ()) + inputs
        warnings = []
        for key in ("warnings", "compat_warnings", "issues"):
            for value in entry.get(key) or ():
                message = str(value.get("message") or value.get("code") or "") if isinstance(value, Mapping) else str(value)
                if message and message not in warnings:
                    warnings.append(message)
        results.append(StepResult(
            trace_key=str(entry.get("id") or f"@trace-{len(results)}"),
            stage_id=str(entry.get("id") or ""),
            stage_type=str(entry.get("type") or ""),
            title=str(entry.get("title") or ""),
            status=str(entry.get("runtime_state") or entry.get("status") or ""),
            elapsed_ms=entry.get("ms"),
            coverage=entry.get("mask_cov"),
            reason=str(entry.get("state_reason") or ""),
            warnings=tuple(warnings),
            materials=materials,
        ))
    return tuple(results)
