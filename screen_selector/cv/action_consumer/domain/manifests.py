"""Artifact layout and session manifest contracts for action CV consumer."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from screen_selector.selector.persistence.artifact_refs import (
    compact_artifact_part,
    sanitize_artifact_part,
)

from .models import ActionCvDiagnostic

ACTION_CV_SCHEMA_VERSION = 1
ACTION_CV_MANIFEST_ROLE = "action_cv_session_manifest"


def _safe_action_artifact_part(value: object, fallback: str = "item") -> str:
    cleaned = "".join(
        char if char.isalnum() or char in {"-", "_"} else "_"
        for char in str(value or "")
    )
    return cleaned.strip("_") or fallback


def compact_action_path_name(value: object, *, fallback: str = "item") -> str:
    """Return the canonical bounded directory name for an external Action CV id."""

    return compact_artifact_part(
        _safe_action_artifact_part(value, fallback),
        max_length=48,
    )


def compact_action_artifact_filename(
    value: object,
    *,
    extension: str,
    fallback: str = "artifact",
) -> str:
    """Return a bounded filename while keeping the complete id in JSON metadata."""

    extension_token = str(extension or "").strip().lstrip(".")
    name = str(value or "").strip() or fallback
    if extension_token:
        name = f"{name}.{extension_token}"
    return sanitize_artifact_part(name, fallback=fallback)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class ActionCvArtifactLayout:
    """Filesystem layout rooted at a recording session's `action_cv` folder."""

    root: Path

    @classmethod
    def for_recording(cls, recording_dir: Path | str) -> "ActionCvArtifactLayout":
        return cls(Path(recording_dir) / "action_cv")

    @property
    def manifest_path(self) -> Path:
        return self.root / "manifest.json"

    @property
    def input_dir(self) -> Path:
        return self.root / "input"

    @property
    def bundles_dir(self) -> Path:
        return self.root / "bundles"

    @property
    def jobs_dir(self) -> Path:
        return self.root / "jobs"

    @property
    def plans_dir(self) -> Path:
        return self.root / "plans"

    @property
    def runs_dir(self) -> Path:
        return self.root / "runs"

    @property
    def candidates_dir(self) -> Path:
        return self.root / "candidates"

    @property
    def review_dir(self) -> Path:
        return self.root / "review"

    @property
    def exports_dir(self) -> Path:
        return self.root / "exports"

    @property
    def diagnostics_dir(self) -> Path:
        return self.root / "diagnostics"

    @property
    def llm_dir(self) -> Path:
        return self.root / "llm"

    @property
    def llm_requests_dir(self) -> Path:
        return self.llm_dir / "requests"

    @property
    def llm_responses_dir(self) -> Path:
        return self.llm_dir / "responses"

    @property
    def llm_images_dir(self) -> Path:
        return self.llm_dir / "images"

    def bundle_path(self, action_id: object) -> Path:
        return self.bundles_dir / compact_action_artifact_filename(
            action_id,
            extension="json",
            fallback="bundle",
        )

    def action_input_dir(self, action_id: object) -> Path:
        return self.input_dir / compact_action_path_name(
            action_id,
            fallback="action",
        )

    def materialized_frame_path(
        self,
        *,
        action_id: object,
        phase: object,
        frame_id: object,
        frame_index: int,
        extension: str,
    ) -> Path:
        frame_name = (
            f"{_safe_action_artifact_part(phase, 'frame')}_"
            f"{_safe_action_artifact_part(frame_id, f'frame_{int(frame_index):06d}')}"
        )
        return self.action_input_dir(action_id) / compact_action_artifact_filename(
            frame_name,
            extension=extension,
            fallback="frame",
        )

    def plan_path(self, plan_id: object) -> Path:
        return self.plans_dir / compact_action_artifact_filename(
            plan_id,
            extension="json",
            fallback="plan",
        )

    def run_dir(self, action_id: object) -> Path:
        return self.runs_dir / compact_action_path_name(
            action_id,
            fallback="action",
        )

    def llm_request_path(self, request_id: object) -> Path:
        return self.llm_requests_dir / compact_action_artifact_filename(
            request_id,
            extension="json",
            fallback="request",
        )

    def llm_response_path(self, request_id: object) -> Path:
        return self.llm_responses_dir / compact_action_artifact_filename(
            f"{request_id}.response",
            extension="json",
            fallback="response",
        )

    def llm_image_path(
        self,
        *,
        action_id: object,
        phase: object,
        frame_id: object,
    ) -> Path:
        name = (
            f"{_safe_action_artifact_part(phase, 'frame')}_"
            f"{_safe_action_artifact_part(frame_id, 'frame')}"
        )
        return (
            self.llm_images_dir
            / compact_action_path_name(action_id, fallback="action")
            / compact_action_artifact_filename(
                name,
                extension="png",
                fallback="frame",
            )
        )

    def directories(self) -> tuple[Path, ...]:
        return (
            self.root,
            self.input_dir,
            self.bundles_dir,
            self.jobs_dir,
            self.plans_dir,
            self.runs_dir,
            self.candidates_dir,
            self.review_dir,
            self.exports_dir,
            self.diagnostics_dir,
            self.llm_requests_dir,
            self.llm_responses_dir,
            self.llm_images_dir,
        )

    def ensure(self) -> None:
        for directory in self.directories():
            directory.mkdir(parents=True, exist_ok=True)


@dataclass(frozen=True)
class ActionCvSessionManifest:
    session_id: str
    source_recording_dir: str = ""
    schema_version: int = ACTION_CV_SCHEMA_VERSION
    json_role: str = ACTION_CV_MANIFEST_ROLE
    created_at: str = field(default_factory=_utc_now)
    settings: dict[str, Any] = field(default_factory=dict)
    artifacts: dict[str, Any] = field(default_factory=dict)
    stats: dict[str, Any] = field(default_factory=dict)
    diagnostics: tuple[ActionCvDiagnostic, ...] = ()

    @classmethod
    def empty(
        cls,
        session_id: str,
        *,
        source_recording_dir: str = "",
    ) -> "ActionCvSessionManifest":
        return cls(session_id=session_id, source_recording_dir=source_recording_dir)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ActionCvSessionManifest":
        return cls(
            session_id=str(payload.get("session_id", "")),
            source_recording_dir=str(payload.get("source_recording_dir", "")),
            schema_version=int(
                payload.get("schema_version", ACTION_CV_SCHEMA_VERSION)
                or ACTION_CV_SCHEMA_VERSION
            ),
            json_role=str(payload.get("json_role", ACTION_CV_MANIFEST_ROLE)),
            created_at=str(payload.get("created_at", "")),
            settings=dict(payload.get("settings", {}) or {}),
            artifacts=dict(payload.get("artifacts", {}) or {}),
            stats=dict(payload.get("stats", {}) or {}),
            diagnostics=tuple(
                ActionCvDiagnostic.from_dict(dict(item))
                for item in payload.get("diagnostics", [])
                if isinstance(item, dict)
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "json_role": self.json_role,
            "schema_version": self.schema_version,
            "session_id": self.session_id,
            "source_recording_dir": self.source_recording_dir,
            "created_at": self.created_at,
            "settings": dict(self.settings),
            "artifacts": dict(self.artifacts),
            "stats": dict(self.stats),
            "diagnostics": [
                diagnostic.to_dict() for diagnostic in self.diagnostics
            ],
        }
