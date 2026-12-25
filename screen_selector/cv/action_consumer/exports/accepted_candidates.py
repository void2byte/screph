"""Export accepted Action CV candidates as selector-friendly artifacts."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from screen_selector.selector.domain.models import ElementType, ScreenElement
from screen_selector.selector.persistence.serializers import screen_element_to_dict

from ..domain.manifests import ActionCvArtifactLayout
from ..domain.models import ActionCvRun, ActionTargetCandidate, Rect, ReviewDecision
from ..review import ActionCvReviewStore
from .automation_context import ActionCvAutomationContextEnricher
from .project_graph import ActionCvProjectGraphPatchExporter
from .revision import current_review_revision, file_sha256

ACTION_CV_SCREEN_ELEMENTS_JSONL = "screen_elements.jsonl"
ACTION_CV_TARGETS_JSONL = "action_cv_targets.jsonl"
ACTION_CV_AUTOMATION_CONTEXT_PATCH_JSON = "automation_context_patch.json"
ACTION_CV_EXPORT_MANIFEST_JSON = "export_manifest.json"


@dataclass(frozen=True)
class ActionCvAcceptedCandidateExportResult:
    layout: ActionCvArtifactLayout
    accepted_total: int
    screen_elements_path: Path
    targets_path: Path
    automation_context_patch_path: Path
    manifest_path: Path
    project_graph_patch_path: Path
    review_revision: str
    automation_context_enriched_paths: tuple[Path, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted_total": self.accepted_total,
            "screen_elements_path": str(self.screen_elements_path),
            "targets_path": str(self.targets_path),
            "automation_context_patch_path": str(self.automation_context_patch_path),
            "manifest_path": str(self.manifest_path),
            "project_graph_patch_path": str(self.project_graph_patch_path),
            "review_revision": self.review_revision,
            "automation_context_enriched_paths": [
                str(path) for path in self.automation_context_enriched_paths
            ],
        }


@dataclass(frozen=True)
class ActionCvAcceptedCandidateExporter:
    layout: ActionCvArtifactLayout

    @classmethod
    def for_recording(
        cls,
        recording_dir: str | Path,
    ) -> "ActionCvAcceptedCandidateExporter":
        return cls(ActionCvArtifactLayout.for_recording(recording_dir))

    def export(self) -> ActionCvAcceptedCandidateExportResult:
        self.layout.ensure()
        self.layout.exports_dir.mkdir(parents=True, exist_ok=True)

        accepted = self._accepted_decisions()
        review_revision = current_review_revision(self.layout)
        runs = self._runs_by_candidate()
        screen_elements: list[dict[str, Any]] = []
        targets: list[dict[str, Any]] = []
        patches: list[dict[str, Any]] = []

        for decision in accepted:
            run, candidate = runs.get(decision.candidate_id, (None, None))
            if run is None or candidate is None:
                continue
            bbox = decision.bbox or candidate.bbox
            if bbox is None:
                continue
            element = _candidate_to_screen_element(decision, run, candidate, bbox)
            element_payload = screen_element_to_dict(element)
            screen_elements.append(element_payload)
            targets.append(_target_payload(decision, run, candidate, bbox, element_payload))
            patches.append(_automation_context_patch(decision, run, candidate, element_payload))

        screen_elements_path = self.layout.exports_dir / ACTION_CV_SCREEN_ELEMENTS_JSONL
        targets_path = self.layout.exports_dir / ACTION_CV_TARGETS_JSONL
        automation_context_patch_path = (
            self.layout.exports_dir / ACTION_CV_AUTOMATION_CONTEXT_PATCH_JSON
        )
        manifest_path = self.layout.exports_dir / ACTION_CV_EXPORT_MANIFEST_JSON

        _write_jsonl(screen_elements_path, screen_elements)
        _write_jsonl(targets_path, targets)
        _write_json(
            automation_context_patch_path,
            {
                "json_role": "action_cv_automation_context_patch",
                "accepted_total": len(targets),
                "review_revision": review_revision,
                "targets": patches,
            },
        )
        project_graph_patch = ActionCvProjectGraphPatchExporter(self.layout).export(
            screen_elements=screen_elements,
            targets_path=targets_path,
            export_manifest_path=manifest_path,
            review_revision=review_revision,
        )
        automation_enrichment = ActionCvAutomationContextEnricher(self.layout).enrich(
            targets_path=targets_path,
            export_manifest_path=manifest_path,
            review_revision=review_revision,
        )
        artifacts = {
            "screen_elements": ACTION_CV_SCREEN_ELEMENTS_JSONL,
            "targets": ACTION_CV_TARGETS_JSONL,
            "automation_context_patch": ACTION_CV_AUTOMATION_CONTEXT_PATCH_JSON,
            "project_graph_patch": project_graph_patch.patch_path.name,
        }
        try:
            _write_json(
                manifest_path,
                {
                    "json_role": "action_cv_export_manifest",
                    "schema_version": 2,
                    "commit_state": "committed",
                    "accepted_total": len(targets),
                    "review_revision": review_revision,
                    "artifacts": artifacts,
                    "artifact_sha256": {
                        name: file_sha256(self.layout.exports_dir / name)
                        for name in artifacts.values()
                    },
                },
            )
        except Exception:
            automation_enrichment.rollback()
            raise
        return ActionCvAcceptedCandidateExportResult(
            layout=self.layout,
            accepted_total=len(targets),
            screen_elements_path=screen_elements_path,
            targets_path=targets_path,
            automation_context_patch_path=automation_context_patch_path,
            manifest_path=manifest_path,
            project_graph_patch_path=project_graph_patch.patch_path,
            review_revision=review_revision,
            automation_context_enriched_paths=automation_enrichment.enriched_paths,
        )

    def _accepted_decisions(self) -> tuple[ReviewDecision, ...]:
        latest = ActionCvReviewStore(self.layout).latest_by_candidate()
        return tuple(
            decision
            for decision in latest.values()
            if str(decision.status or "").strip() == "accepted"
        )

    def _runs_by_candidate(
        self,
    ) -> dict[str, tuple[ActionCvRun | None, ActionTargetCandidate | None]]:
        result: dict[str, tuple[ActionCvRun | None, ActionTargetCandidate | None]] = {}
        for path in sorted(self.layout.runs_dir.glob("*/*.json")):
            if not path.name.startswith("run") and not path.name.startswith("plan_"):
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                run = ActionCvRun.from_dict(payload)
            except Exception:
                continue
            for candidate in run.candidates:
                if candidate.candidate_id:
                    result[candidate.candidate_id] = (run, candidate)
        return result


def _candidate_to_screen_element(
    decision: ReviewDecision,
    run: ActionCvRun,
    candidate: ActionTargetCandidate,
    bbox: Rect,
) -> ScreenElement:
    x1, y1, x2, y2 = _rect_bounds(bbox)
    target_kind = str(candidate.labels.get("target_kind") or "generic")
    return ScreenElement(
        x1=x1,
        y1=y1,
        x2=x2,
        y2=y2,
        id=f"action_cv_{candidate.candidate_id}",
        name=f"{decision.action_id} target",
        element_type=ElementType.GENERIC,
        description_human=decision.notes,
        properties={
            "source": "action_cv_consumer",
            "action_id": decision.action_id,
            "candidate_id": candidate.candidate_id,
            "decision_id": decision.decision_id,
            "run_id": run.run_id,
            "plan_id": run.plan_id,
            "frame_phase": candidate.frame_phase,
            "method": candidate.method,
            "score": candidate.score,
            "target_kind": target_kind,
            "bbox_space": bbox.space,
            "evidence": dict(candidate.evidence),
            "labels": dict(candidate.labels),
            "review": {
                "status": decision.status,
                "reviewer": decision.reviewer,
                "created_at": decision.created_at,
            },
        },
    )


def _target_payload(
    decision: ReviewDecision,
    run: ActionCvRun,
    candidate: ActionTargetCandidate,
    bbox: Rect,
    screen_element: dict[str, Any],
) -> dict[str, Any]:
    return {
        "json_role": "action_cv_exported_target",
        "action_id": decision.action_id,
        "candidate_id": candidate.candidate_id,
        "decision_id": decision.decision_id,
        "run_id": run.run_id,
        "plan_id": run.plan_id,
        "bbox": bbox.to_dict(),
        "score": candidate.score,
        "method": candidate.method,
        "frame_phase": candidate.frame_phase,
        "screen_element": screen_element,
    }


def _automation_context_patch(
    decision: ReviewDecision,
    run: ActionCvRun,
    candidate: ActionTargetCandidate,
    screen_element: dict[str, Any],
) -> dict[str, Any]:
    return {
        "action_id": decision.action_id,
        "target_candidate_id": candidate.candidate_id,
        "screen_element_id": screen_element.get("id", ""),
        "run_id": run.run_id,
        "plan_id": run.plan_id,
        "review_status": decision.status,
    }


def _rect_bounds(rect: Rect) -> tuple[int, int, int, int]:
    x1 = int(round(rect.x))
    y1 = int(round(rect.y))
    x2 = int(round(rect.x + rect.width))
    y2 = int(round(rect.y + rect.height))
    return x1, y1, max(x1, x2), max(y1, y2)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    _atomic_write_bytes(
        path,
        json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"),
    )


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    _atomic_write_bytes(
        path,
        "".join(
            json.dumps(row, ensure_ascii=False) + "\n" for row in rows
        ).encode("utf-8"),
    )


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
