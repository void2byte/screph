"""Small, GUI-owned run output manifest.

This is intentionally not a generic artifact repository or event journal.  It
keeps one bounded diagnostic record beside artifacts produced by one local GUI
automation process.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

from utils.app_paths import get_runtime_file

RUN_MANIFEST_ROLE = "gui_automation_run_manifest"
RUN_MANIFEST_VERSION = "0.1.0"
MAX_STORED_EVENTS = 500
MAX_STORED_ARTIFACTS = 100
MAX_STORED_EVENT_BYTES = 8_192
MAX_LOG_BYTES = 1_048_576
MAX_LOG_LINE_BYTES = 8_192
_CHECKPOINT_INTERVAL = 25
_RUNTIME_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_LAUNCH_PARAM_KEYS = frozenset(
    {
        "actuation_mode",
        "allow_live_actuation",
        "interval",
        "ocr_lang",
        "ocr_required",
        "recording_loop",
        "recording_path",
        "speed_factor",
        "threshold",
        "timeout",
    }
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _runtime_id(value: str, field: str) -> str:
    normalized = str(value or "").strip()
    if not _RUNTIME_ID_RE.fullmatch(normalized):
        raise ValueError(f"invalid {field}: {normalized!r}")
    return normalized


class GuiRunOutput:
    """Own one run directory, bounded event summary, log and manifest."""

    def __init__(
        self,
        *,
        run_id: str,
        session_id: str,
        script_path: Path,
        launch_params: Mapping[str, Any],
        root: Optional[Path] = None,
    ):
        self.run_id = _runtime_id(run_id, "run_id")
        self.session_id = _runtime_id(session_id, "session_id")
        self.script_path = Path(script_path).resolve(strict=False)
        output_root = (
            (
                Path(root)
                if root is not None
                else get_runtime_file("automation_runtime", "runs")
            )
            .expanduser()
            .resolve(strict=False)
        )
        self.run_dir = output_root / self.run_id
        self.artifacts_dir = self.run_dir / "artifacts"
        self.manifest_path = self.run_dir / "manifest.json"
        self.log_path = self.run_dir / "runner.log"
        self._events: list[dict[str, Any]] = []
        self._artifacts: list[dict[str, Any]] = []
        self._artifact_paths: set[Path] = set()
        self._event_count = 0
        self._events_truncated = 0
        self._event_summaries_truncated = 0
        self._artifacts_truncated = 0
        self._log_bytes = 0
        self._log_truncated = False
        self._status = "starting"
        self._exit_code: Optional[int] = None
        self._termination_mode: Optional[str] = None
        self._started_at = _utc_now()
        self._ended_at: Optional[str] = None
        self._finalized = False
        self._lock = threading.RLock()
        self._launch_params = {
            key: self._safe_json_value(launch_params[key])
            for key in sorted(_LAUNCH_PARAM_KEYS)
            if key in launch_params
        }
        self._script_metadata = self._read_script_metadata()
        self.run_dir.mkdir(parents=True, exist_ok=False)
        self.artifacts_dir.mkdir()
        self._write_manifest_locked()

    @property
    def finalized(self) -> bool:
        with self._lock:
            return self._finalized

    @staticmethod
    def _safe_json_value(value: Any) -> Any:
        if value is None or isinstance(value, (bool, int)):
            return value
        if isinstance(value, float):
            return value if math.isfinite(value) else str(value)
        if isinstance(value, str):
            return value[:MAX_LOG_LINE_BYTES]
        return str(value)[:MAX_LOG_LINE_BYTES]

    def _read_script_metadata(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"path": os.fspath(self.script_path)}
        try:
            if self.script_path.is_file():
                payload.update(
                    {
                        "size_bytes": self.script_path.stat().st_size,
                        "sha256": _file_sha256(self.script_path),
                    }
                )
        except OSError:
            payload["metadata_error"] = "script metadata unavailable"
        return payload

    def mark_running(self) -> None:
        with self._lock:
            if self._finalized:
                return
            self._status = "running"
            self._write_manifest_locked()

    def record_log(self, line: str) -> None:
        encoded = (str(line).rstrip("\r\n") + "\n").encode(
            "utf-8",
            errors="replace",
        )
        if len(encoded) > MAX_LOG_LINE_BYTES:
            encoded = (
                encoded[: MAX_LOG_LINE_BYTES - 1]
                .decode("utf-8", errors="ignore").encode("utf-8") + b"\n"
            )
        with self._lock:
            if self._finalized or self._log_truncated:
                return
            remaining = MAX_LOG_BYTES - self._log_bytes
            if remaining <= 0:
                self._log_truncated = True
                return
            if len(encoded) > remaining:
                encoded = (
                    encoded[:remaining].decode("utf-8", errors="ignore").encode("utf-8")
                )
                self._log_truncated = True
            with self.log_path.open("ab") as handle:
                handle.write(encoded)
            self._log_bytes += len(encoded)

    def record_event(self, envelope: Mapping[str, Any]) -> None:
        event, summary_truncated = self._bounded_event_summary(envelope)
        with self._lock:
            if self._finalized:
                return
            self._event_count += 1
            if summary_truncated:
                self._event_summaries_truncated += 1
            if len(self._events) < MAX_STORED_EVENTS:
                self._events.append(event)
            else:
                self._events_truncated += 1
            if self._event_count % _CHECKPOINT_INTERVAL == 0:
                self._write_manifest_locked()

    @staticmethod
    def _bounded_event_summary(
        envelope: Mapping[str, Any],
    ) -> tuple[dict[str, Any], bool]:
        event = dict(envelope)
        try:
            encoded = json.dumps(
                event,
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        except (TypeError, ValueError):
            encoded = b""
        if encoded and len(encoded) <= MAX_STORED_EVENT_BYTES:
            return event, False

        payload = event.get("payload")
        payload_keys = (
            sorted(str(key) for key in payload)[:64]
            if isinstance(payload, Mapping)
            else []
        )
        summary = {
            key: event[key]
            for key in ("version", "session_id", "run_id", "seq", "type")
            if key in event
        }
        summary["payload"] = {
            "summary_truncated": True,
            "payload_keys": payload_keys,
        }
        return summary, True

    def register_artifact(self, path: Path, *, kind: str) -> bool:
        try:
            resolved = Path(path).resolve(strict=True)
            relative = resolved.relative_to(self.run_dir.resolve(strict=True))
        except (OSError, ValueError):
            return False
        if not resolved.is_file():
            return False
        with self._lock:
            if self._finalized or resolved in self._artifact_paths:
                return resolved in self._artifact_paths
            if len(self._artifacts) >= MAX_STORED_ARTIFACTS:
                self._artifacts_truncated += 1
                return False
            try:
                metadata = {
                    "kind": str(kind),
                    "path": relative.as_posix(),
                    "size_bytes": resolved.stat().st_size,
                    "sha256": _file_sha256(resolved),
                }
            except OSError:
                return False
            self._artifact_paths.add(resolved)
            self._artifacts.append(metadata)
            self._write_manifest_locked()
            return True

    def finalize(
        self,
        *,
        status: str,
        exit_code: Optional[int],
        termination_mode: Optional[str] = None,
    ) -> None:
        with self._lock:
            if self._finalized:
                return
            self._status = str(status)
            self._exit_code = None if exit_code is None else int(exit_code)
            self._termination_mode = (
                None if termination_mode is None else str(termination_mode)
            )
            self._ended_at = _utc_now()
            self._finalized = True
            self._write_manifest_locked()

    def _manifest_payload_locked(self) -> dict[str, Any]:
        return {
            "json_role": RUN_MANIFEST_ROLE,
            "schema_version": RUN_MANIFEST_VERSION,
            "run_id": self.run_id,
            "session_id": self.session_id,
            "status": self._status,
            "started_at": self._started_at,
            "ended_at": self._ended_at,
            "exit_code": self._exit_code,
            "termination_mode": self._termination_mode,
            "script": dict(self._script_metadata),
            "launch": dict(self._launch_params),
            "event_count": self._event_count,
            "events_truncated": self._events_truncated,
            "event_summaries_truncated": self._event_summaries_truncated,
            "events": list(self._events),
            "artifacts_truncated": self._artifacts_truncated,
            "artifacts": list(self._artifacts),
            "log": {
                "path": self.log_path.name,
                "size_bytes": self._log_bytes,
                "truncated": self._log_truncated,
            },
        }

    def _write_manifest_locked(self) -> None:
        payload = self._manifest_payload_locked()
        temporary_path = self.manifest_path.with_suffix(".json.tmp")
        temporary_path.write_text(
            json.dumps(
                payload,
                ensure_ascii=False,
                indent=2,
                allow_nan=False,
            ),
            encoding="utf-8",
        )
        temporary_path.replace(self.manifest_path)


__all__ = [
    "GuiRunOutput",
    "MAX_LOG_BYTES",
    "MAX_STORED_ARTIFACTS",
    "MAX_STORED_EVENT_BYTES",
    "MAX_STORED_EVENTS",
    "RUN_MANIFEST_ROLE",
    "RUN_MANIFEST_VERSION",
]
