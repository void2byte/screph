"""Disk-backed review decisions for Action CV candidates."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterable
from uuid import uuid4

from ..domain.manifests import ActionCvArtifactLayout
from ..domain.models import Rect, ReviewDecision

ACTION_CV_REVIEW_DECISIONS_JSONL = "decisions.jsonl"
ACTION_CV_REVIEW_STATUS_ACCEPTED = "accepted"
ACTION_CV_REVIEW_STATUS_REJECTED = "rejected"


@dataclass(frozen=True)
class ActionCvReviewStore:
    layout: ActionCvArtifactLayout

    @classmethod
    def for_recording(cls, recording_dir: str | Path) -> "ActionCvReviewStore":
        return cls(ActionCvArtifactLayout.for_recording(recording_dir))

    @property
    def decisions_path(self) -> Path:
        return self.layout.review_dir / ACTION_CV_REVIEW_DECISIONS_JSONL

    def list_decisions(self) -> tuple[ReviewDecision, ...]:
        return tuple(self._read_decisions())

    def decisions_for_action(self, action_id: str) -> tuple[ReviewDecision, ...]:
        normalized = str(action_id or "")
        return tuple(
            decision
            for decision in self._read_decisions()
            if decision.action_id == normalized
        )

    def latest_by_candidate(self) -> dict[str, ReviewDecision]:
        result: dict[str, ReviewDecision] = {}
        for decision in self._read_decisions():
            if decision.candidate_id:
                result[decision.candidate_id] = decision
        return result

    def accept(
        self,
        *,
        action_id: str,
        candidate_id: str,
        bbox: Rect | None = None,
        reviewer: str = "human",
        notes: str = "",
    ) -> ReviewDecision:
        return self.append_decision(
            action_id=action_id,
            candidate_id=candidate_id,
            status=ACTION_CV_REVIEW_STATUS_ACCEPTED,
            bbox=bbox,
            reviewer=reviewer,
            notes=notes,
        )

    def reject(
        self,
        *,
        action_id: str,
        candidate_id: str,
        reviewer: str = "human",
        notes: str = "",
    ) -> ReviewDecision:
        return self.append_decision(
            action_id=action_id,
            candidate_id=candidate_id,
            status=ACTION_CV_REVIEW_STATUS_REJECTED,
            reviewer=reviewer,
            notes=notes,
        )

    def append_decision(
        self,
        *,
        action_id: str,
        candidate_id: str,
        status: str,
        bbox: Rect | None = None,
        reviewer: str = "human",
        notes: str = "",
        metadata: dict | None = None,
    ) -> ReviewDecision:
        decision = ReviewDecision(
            decision_id=f"review-{uuid4().hex}",
            action_id=str(action_id or ""),
            candidate_id=str(candidate_id or ""),
            status=str(status or ""),
            reviewer=str(reviewer or "human"),
            bbox=bbox,
            notes=str(notes or ""),
            created_at=datetime.now(UTC).isoformat(),
            metadata=dict(metadata or {}),
        )
        self._append(decision)
        return decision

    def _append(self, decision: ReviewDecision) -> None:
        self.decisions_path.parent.mkdir(parents=True, exist_ok=True)
        with self.decisions_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(decision.to_dict(), ensure_ascii=False))
            stream.write("\n")

    def _read_decisions(self) -> Iterable[ReviewDecision]:
        path = self.decisions_path
        if not path.exists():
            return ()
        decisions: list[ReviewDecision] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                payload = json.loads(line)
            except Exception:
                continue
            if not isinstance(payload, dict):
                continue
            try:
                decisions.append(ReviewDecision.from_dict(payload))
            except Exception:
                continue
        return tuple(decisions)
