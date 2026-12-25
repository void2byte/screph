"""GUI-owned launch-readiness value objects for Automation Manager.

These contracts describe whether one concrete GUI script launch can start.
They are not part of execution control contracts and contain no cross-mode policy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from screph_input.actuation import ActuationMode
from screph_input.preflight import (
    GuiActuationPreflight,
)

GUI_LAUNCH_READINESS_SCHEMA = "gui.automation.launch_readiness/0.2"
MAX_READINESS_TEXT = 2_000
MAX_READINESS_ISSUES = 16


def _bounded_text(value: Any, field: str, *, required: bool = False) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise ValueError(f"{field} must not be empty")
    if len(text) > MAX_READINESS_TEXT:
        raise ValueError(f"{field} exceeds {MAX_READINESS_TEXT} characters")
    return text


@dataclass(frozen=True, slots=True)
class GuiLaunchReadinessIssue:
    code: str
    component: str
    detail: str
    repair_hint: str = ""
    blocking: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "code", _bounded_text(self.code, "code", required=True)
        )
        object.__setattr__(
            self,
            "component",
            _bounded_text(self.component, "component", required=True),
        )
        object.__setattr__(
            self,
            "detail",
            _bounded_text(self.detail, "detail", required=True),
        )
        object.__setattr__(
            self,
            "repair_hint",
            _bounded_text(self.repair_hint, "repair_hint"),
        )
        if not isinstance(self.blocking, bool):
            raise TypeError("blocking must be a boolean")

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "component": self.component,
            "detail": self.detail,
            "repair_hint": self.repair_hint or None,
            "blocking": self.blocking,
        }


@dataclass(frozen=True, slots=True)
class GuiOcrReadiness:
    ready: bool
    required: bool
    language: str
    executable: str = ""
    version: str = ""
    available_languages: tuple[str, ...] = ()
    detail: str = ""
    repair_hint: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.ready, bool) or not isinstance(self.required, bool):
            raise TypeError("OCR ready/required must be booleans")
        object.__setattr__(
            self,
            "language",
            _bounded_text(self.language, "ocr.language", required=True),
        )
        object.__setattr__(
            self,
            "executable",
            _bounded_text(self.executable, "ocr.executable"),
        )
        object.__setattr__(self, "version", _bounded_text(self.version, "ocr.version"))
        languages = tuple(
            _bounded_text(value, "ocr.available_language", required=True)
            for value in self.available_languages
        )
        if len(languages) != len(set(languages)):
            raise ValueError("OCR available_languages contains duplicates")
        object.__setattr__(self, "available_languages", languages)
        object.__setattr__(self, "detail", _bounded_text(self.detail, "ocr.detail"))
        object.__setattr__(
            self,
            "repair_hint",
            _bounded_text(self.repair_hint, "ocr.repair_hint"),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "required": self.required,
            "language": self.language,
            "executable": self.executable or None,
            "version": self.version or None,
            "available_languages": list(self.available_languages),
            "detail": self.detail,
            "repair_hint": self.repair_hint or None,
        }


@dataclass(frozen=True, slots=True)
class GuiLaunchReadinessReport:
    script_path: str
    actuation_mode: ActuationMode
    actuation_readiness: GuiActuationPreflight
    python_executable: str = ""
    python_version: str = ""
    recording_path: str = ""
    recording_kind: str = "live"
    ocr_readiness: GuiOcrReadiness | None = None
    issues: tuple[GuiLaunchReadinessIssue, ...] = ()
    schema: str = GUI_LAUNCH_READINESS_SCHEMA

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "script_path",
            _bounded_text(self.script_path, "script_path", required=True),
        )
        object.__setattr__(self, "actuation_mode", ActuationMode(self.actuation_mode))
        if not isinstance(self.actuation_readiness, GuiActuationPreflight):
            raise TypeError("actuation_readiness must be GuiActuationPreflight")
        if self.actuation_readiness.mode is not self.actuation_mode:
            raise ValueError("actuation readiness belongs to another mode")
        object.__setattr__(
            self,
            "python_executable",
            _bounded_text(self.python_executable, "python_executable"),
        )
        object.__setattr__(
            self,
            "python_version",
            _bounded_text(self.python_version, "python_version"),
        )
        object.__setattr__(
            self,
            "recording_path",
            _bounded_text(self.recording_path, "recording_path"),
        )
        recording_kind = _bounded_text(
            self.recording_kind,
            "recording_kind",
            required=True,
        )
        if recording_kind not in {"live", "folder", "video", "invalid"}:
            raise ValueError(f"unsupported recording_kind: {recording_kind!r}")
        object.__setattr__(self, "recording_kind", recording_kind)
        if self.ocr_readiness is not None and not isinstance(
            self.ocr_readiness, GuiOcrReadiness
        ):
            raise TypeError("ocr_readiness must be GuiOcrReadiness or None")
        issues = tuple(self.issues)
        if len(issues) > MAX_READINESS_ISSUES:
            raise ValueError(f"launch readiness exceeds {MAX_READINESS_ISSUES} issues")
        if any(not isinstance(issue, GuiLaunchReadinessIssue) for issue in issues):
            raise TypeError("issues must contain GuiLaunchReadinessIssue values")
        object.__setattr__(self, "issues", issues)
        schema = _bounded_text(self.schema, "schema", required=True)
        if schema != GUI_LAUNCH_READINESS_SCHEMA:
            raise ValueError(f"unsupported launch readiness schema: {schema!r}")
        object.__setattr__(self, "schema", schema)

    @property
    def ready(self) -> bool:
        return self.actuation_readiness.ready and not any(
            issue.blocking for issue in self.issues
        )

    def as_dict(self) -> dict[str, Any]:
        actuation = self.actuation_readiness.as_dict()
        actuation["approval_required"] = self.actuation_mode is ActuationMode.LIVE
        return {
            "schema": self.schema,
            "ready": self.ready,
            "script_path": self.script_path,
            "python_executable": self.python_executable or None,
            "python_version": self.python_version or None,
            "recording_path": self.recording_path or None,
            "recording_kind": self.recording_kind,
            "ocr_readiness": (
                None if self.ocr_readiness is None else self.ocr_readiness.as_dict()
            ),
            "actuation_mode": self.actuation_mode.value,
            "actuation_readiness": actuation,
            "issues": [issue.as_dict() for issue in self.issues],
        }


def unchecked_gui_launch_readiness(script_path: str) -> dict[str, Any]:
    """Return the explicit initial state before the owner performs a probe."""

    return {
        "schema": GUI_LAUNCH_READINESS_SCHEMA,
        "ready": False,
        "status": "unchecked",
        "script_path": _bounded_text(script_path, "script_path", required=True),
        "python_executable": None,
        "python_version": None,
        "recording_path": None,
        "recording_kind": "live",
        "ocr_readiness": None,
        "actuation_mode": ActuationMode.DISABLED.value,
        "actuation_readiness": None,
        "issues": [],
    }


__all__ = [
    "GUI_LAUNCH_READINESS_SCHEMA",
    "GuiLaunchReadinessIssue",
    "GuiLaunchReadinessReport",
    "GuiOcrReadiness",
    "unchecked_gui_launch_readiness",
]
