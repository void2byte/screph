"""Apply Action CV exports to automation-context artifacts."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..domain.manifests import ActionCvArtifactLayout


@dataclass(frozen=True)
class ActionCvAutomationContextEnrichmentResult:
    accepted_total: int
    enriched_paths: tuple[Path, ...] = ()
    rollback_snapshot: ActionCvAutomationContextSnapshot | None = field(
        default=None,
        repr=False,
        compare=False,
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted_total": self.accepted_total,
            "enriched_paths": [str(path) for path in self.enriched_paths],
        }

    def rollback(self) -> None:
        if self.rollback_snapshot is not None:
            self.rollback_snapshot.restore()


@dataclass
class ActionCvAutomationContextSnapshot:
    """Recoverable snapshot of the automation-context files touched by Action CV."""

    originals: dict[Path, bytes | None]

    @classmethod
    def capture(
        cls,
        paths: tuple[Path, ...],
    ) -> "ActionCvAutomationContextSnapshot":
        return cls(
            {
                path: path.read_bytes() if path.is_file() else None
                for path in paths
            }
        )

    def restore(self) -> None:
        errors: list[str] = []
        for path, payload in self.originals.items():
            try:
                if payload is None:
                    path.unlink(missing_ok=True)
                else:
                    _atomic_write_bytes(path, payload)
            except Exception as exc:
                errors.append(f"{path}: {exc}")
        if errors:
            raise RuntimeError(
                "Failed to restore automation context: " + "; ".join(errors)
            )


@dataclass
class ActionCvAutomationContextClearPlan:
    layout: ActionCvArtifactLayout
    snapshot: ActionCvAutomationContextSnapshot
    applied: bool = False

    def apply(self) -> tuple[Path, ...]:
        if self.applied:
            return ()
        changed: list[Path] = []
        try:
            task_trace_path, agent_context_path, manifest_path = _context_paths(
                self.layout
            )
            for path in (task_trace_path, agent_context_path):
                if _clear_steps_file(path):
                    changed.append(path)
            if _clear_automation_manifest(manifest_path):
                changed.append(manifest_path)
        except Exception:
            self.snapshot.restore()
            raise
        self.applied = True
        return tuple(changed)

    def rollback(self) -> None:
        if not self.applied:
            return
        self.snapshot.restore()
        self.applied = False


@dataclass(frozen=True)
class ActionCvAutomationContextEnricher:
    layout: ActionCvArtifactLayout

    def enrich(
        self,
        *,
        targets_path: Path,
        export_manifest_path: Path,
        review_revision: str = "",
    ) -> ActionCvAutomationContextEnrichmentResult:
        targets = tuple(_read_jsonl(targets_path))
        targets_by_action = _targets_by_action(targets)
        enriched: list[Path] = []
        paths = _context_paths(self.layout)
        snapshot = ActionCvAutomationContextSnapshot.capture(paths)

        try:
            task_trace_path, agent_context_path, manifest_path = paths
            if _enrich_steps_file(
                task_trace_path,
                targets_by_action,
                targets_path=targets_path,
                export_manifest_path=export_manifest_path,
                agent_safe=False,
                review_revision=review_revision,
            ):
                enriched.append(task_trace_path)

            if _enrich_steps_file(
                agent_context_path,
                targets_by_action,
                targets_path=targets_path,
                export_manifest_path=export_manifest_path,
                agent_safe=True,
                review_revision=review_revision,
            ):
                enriched.append(agent_context_path)

            if _enrich_automation_manifest(
                manifest_path,
                accepted_total=len(targets),
                targets_path=targets_path,
                export_manifest_path=export_manifest_path,
                review_revision=review_revision,
            ):
                enriched.append(manifest_path)
        except Exception:
            snapshot.restore()
            raise

        return ActionCvAutomationContextEnrichmentResult(
            accepted_total=len(targets),
            enriched_paths=tuple(enriched),
            rollback_snapshot=snapshot,
        )

    def prepare_clear(self) -> ActionCvAutomationContextClearPlan:
        paths = _context_paths(self.layout)
        return ActionCvAutomationContextClearPlan(
            layout=self.layout,
            snapshot=ActionCvAutomationContextSnapshot.capture(paths),
        )


def _enrich_steps_file(
    path: Path,
    targets_by_action: dict[str, tuple[dict[str, Any], ...]],
    *,
    targets_path: Path,
    export_manifest_path: Path,
    agent_safe: bool,
    review_revision: str,
) -> bool:
    payload = _read_json(path)
    if not isinstance(payload, dict):
        return False
    steps = payload.get("steps")
    if not isinstance(steps, list):
        return False

    accepted_total = sum(len(targets) for targets in targets_by_action.values())
    for step in steps:
        if not isinstance(step, dict):
            continue
        action_id = str(step.get("action_id") or "").strip()
        targets = targets_by_action.get(action_id, ())
        if targets:
            step["action_cv"] = _step_enrichment(
                targets,
                targets_path=targets_path,
                export_manifest_path=export_manifest_path,
                agent_safe=agent_safe,
            )
        elif "action_cv" in step:
            step.pop("action_cv", None)

    payload["action_cv_enrichment"] = {
        "schema_version": 1,
        "status": "applied" if accepted_total else "no_targets",
        "accepted_total": accepted_total,
        "targets_ref": _recording_ref(path, targets_path),
        "export_manifest_ref": _recording_ref(path, export_manifest_path),
        "agent_safe": bool(agent_safe),
        "review_revision": str(review_revision or ""),
    }
    _write_json(path, payload)
    return True


def _step_enrichment(
    targets: tuple[dict[str, Any], ...],
    *,
    targets_path: Path,
    export_manifest_path: Path,
    agent_safe: bool,
) -> dict[str, Any]:
    return {
        "status": "exported",
        "targets": [
            _target_projection(
                target,
                targets_path=targets_path,
                export_manifest_path=export_manifest_path,
                agent_safe=agent_safe,
            )
            for target in targets
        ],
    }


def _target_projection(
    target: dict[str, Any],
    *,
    targets_path: Path,
    export_manifest_path: Path,
    agent_safe: bool,
) -> dict[str, Any]:
    screen_element = target.get("screen_element")
    if not isinstance(screen_element, dict):
        screen_element = {}
    screen_element_id = str(screen_element.get("id") or "").strip()
    projection = {
        "candidate_id": str(target.get("candidate_id") or "").strip(),
        "screen_element_id": screen_element_id,
        "bbox": dict(target.get("bbox") or {}),
        "score": target.get("score"),
        "method": str(target.get("method") or "").strip(),
        "frame_phase": str(target.get("frame_phase") or "").strip(),
        "run_id": str(target.get("run_id") or "").strip(),
        "plan_id": str(target.get("plan_id") or "").strip(),
        "target_ref": _recording_ref(targets_path, targets_path),
        "export_manifest_ref": _recording_ref(
            export_manifest_path,
            export_manifest_path,
        ),
    }
    if not agent_safe:
        projection["screen_element"] = screen_element
    return projection


def _enrich_automation_manifest(
    path: Path,
    *,
    accepted_total: int,
    targets_path: Path,
    export_manifest_path: Path,
    review_revision: str,
) -> bool:
    payload = _read_json(path)
    if not isinstance(payload, dict):
        return False
    artifacts = payload.setdefault("artifacts", {})
    if isinstance(artifacts, dict):
        artifacts["action_cv_targets"] = _path_relative_to(
            targets_path,
            path.parent,
        )
        artifacts["action_cv_export_manifest"] = _path_relative_to(
            export_manifest_path,
            path.parent,
        )
    payload["action_cv_enrichment"] = {
        "schema_version": 1,
        "status": "applied" if accepted_total else "no_targets",
        "accepted_total": accepted_total,
        "review_revision": str(review_revision or ""),
    }
    _write_json(path, payload)
    return True


def _targets_by_action(
    targets: tuple[dict[str, Any], ...],
) -> dict[str, tuple[dict[str, Any], ...]]:
    result: dict[str, list[dict[str, Any]]] = {}
    for target in targets:
        action_id = str(target.get("action_id") or "").strip()
        candidate_id = str(target.get("candidate_id") or "").strip()
        if action_id and candidate_id:
            result.setdefault(action_id, []).append(target)
    return {key: tuple(value) for key, value in result.items()}


def _recording_ref(base_path: Path, target_path: Path) -> str:
    recording_root = _recording_root(base_path)
    return _path_relative_to(target_path, recording_root)


def _recording_root(path: Path) -> Path:
    parts = path.parts
    for index, part in enumerate(parts):
        if part == "action_cv" or part == "automation_context":
            return Path(*parts[:index])
    return path.parent


def _path_relative_to(path: Path, root: Path) -> str:
    try:
        return Path(os.path.relpath(path, root)).as_posix()
    except ValueError:
        return path.as_posix()


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError(f"Invalid automation-context JSON: {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"Automation-context JSON root must be an object: {path}")
    return payload


def _read_jsonl(path: Path) -> tuple[dict[str, Any], ...]:
    if not path.exists():
        return ()
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except Exception:
            continue
        if isinstance(payload, dict):
            rows.append(payload)
    return tuple(rows)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    _atomic_write_bytes(
        path,
        json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"),
    )


def _context_paths(
    layout: ActionCvArtifactLayout,
) -> tuple[Path, Path, Path]:
    recording_dir = layout.root.parent
    return (
        recording_dir / "automation_context/derived/task_trace.json",
        recording_dir / "automation_context/agent/context.json",
        recording_dir / "automation_context/manifest.json",
    )


def _clear_steps_file(path: Path) -> bool:
    payload = _read_json(path)
    if payload is None:
        return False
    steps = payload.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if isinstance(step, dict):
                step.pop("action_cv", None)
    payload["action_cv_enrichment"] = {
        "schema_version": 1,
        "status": "reset",
        "accepted_total": 0,
        "review_revision": "",
    }
    _write_json(path, payload)
    return True


def _clear_automation_manifest(path: Path) -> bool:
    payload = _read_json(path)
    if payload is None:
        return False
    artifacts = payload.get("artifacts")
    if isinstance(artifacts, dict):
        artifacts.pop("action_cv_targets", None)
        artifacts.pop("action_cv_export_manifest", None)
    payload["action_cv_enrichment"] = {
        "schema_version": 1,
        "status": "reset",
        "accepted_total": 0,
        "review_revision": "",
    }
    _write_json(path, payload)
    return True


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_text = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    temporary = Path(temporary_text)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
