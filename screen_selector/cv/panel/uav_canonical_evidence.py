from __future__ import annotations

from typing import Any, Callable, Mapping

import numpy as np
from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from .candidate_source_preview import CandidateSourcePreviewPanel


class UavCanonicalEvidencePanel(QWidget):
    """Bounded evidence view for one selector-owned UAV canonical target."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._summary: dict[str, Any] = {}
        self._artifact_rows: list[dict[str, Any]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.package_label = QLabel(self)
        self.package_label.setWordWrap(True)
        self.package_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.package_label)

        self.source_preview = CandidateSourcePreviewPanel(self)
        layout.addWidget(self.source_preview)

        self.artifact_combo = QComboBox(self)
        self.artifact_combo.currentIndexChanged.connect(
            self._show_current_artifact
        )
        layout.addWidget(self.artifact_combo)

        self.details_view = QPlainTextEdit(self)
        self.details_view.setReadOnly(True)
        self.details_view.setMaximumBlockCount(64)
        self.details_view.setFixedHeight(94)
        layout.addWidget(self.details_view)
        self.setVisible(False)

    def set_evidence(
        self,
        summary: Mapping[str, Any],
        *,
        image_resolver: Callable[[str], np.ndarray | None],
    ) -> None:
        self._summary = dict(summary or {})
        available = bool(self._summary.get("available"))
        self.setVisible(available)
        if not available:
            self.package_label.setText(
                QCoreApplication.translate(
                    "UavCanonicalEvidencePanel",
                    "No UAV canonical markup evidence selected",
                )
            )
            self.source_preview.set_preview({}, image_resolver=image_resolver)
            self.artifact_combo.clear()
            self.details_view.clear()
            return

        self.package_label.setText(_package_text(self._summary))
        self.source_preview.set_preview(
            _mapping(self._summary.get("source_preview")),
            image_resolver=image_resolver,
        )
        self._artifact_rows = [
            dict(item)
            for item in list(self._summary.get("artifact_statuses") or [])
            if isinstance(item, Mapping)
        ]
        self.artifact_combo.blockSignals(True)
        self.artifact_combo.clear()
        for item in self._artifact_rows:
            self.artifact_combo.addItem(
                _artifact_label(item),
                str(item.get("artifact_ref") or ""),
            )
        self.artifact_combo.setVisible(bool(self._artifact_rows))
        self.artifact_combo.setCurrentIndex(0 if self._artifact_rows else -1)
        self.artifact_combo.blockSignals(False)
        self._show_current_artifact()

    def current_artifact_status(self) -> dict[str, Any]:
        index = self.artifact_combo.currentIndex()
        if index < 0 or index >= len(self._artifact_rows):
            return {}
        return dict(self._artifact_rows[index])

    def _show_current_artifact(self, *_args: object) -> None:
        if not self._summary:
            self.details_view.clear()
            return
        self.details_view.setPlainText(
            _details_text(self._summary, self.current_artifact_status())
        )


def _package_text(summary: Mapping[str, Any]) -> str:
    blockers = ",".join(str(item) for item in summary.get("blockers") or [])
    return QCoreApplication.translate(
        "UavCanonicalEvidencePanel",
        "state={state}; target={target_kind}:{target_ref}; type={type_id}; "
        "candidate={candidate}; run={run_id}; frame={frame_id}; evidence={evidence}; "
        "health={health}; blockers={blockers}",
    ).format(
        state=summary.get("state") or "unknown",
        target_kind=summary.get("target_kind") or "unknown",
        target_ref=summary.get("target_ref") or "none",
        type_id=summary.get("type_id") or "unknown",
        candidate=summary.get("markup_candidate_id") or "none",
        run_id=summary.get("run_id") or "none",
        frame_id=summary.get("frame_id") or "none",
        evidence=int(summary.get("evidence_ref_count") or 0),
        health=summary.get("artifact_health") or "unknown",
        blockers=blockers or "none",
    )


def _artifact_label(status: Mapping[str, Any]) -> str:
    return QCoreApplication.translate(
        "UavCanonicalEvidencePanel",
        "{kind}: {status} — {artifact}",
    ).format(
        kind=status.get("kind") or "artifact",
        status=status.get("status") or "unknown",
        artifact=status.get("artifact_ref") or "none",
    )


def _details_text(
    summary: Mapping[str, Any],
    artifact: Mapping[str, Any],
) -> str:
    metadata = _mapping(artifact.get("metadata"))
    return QCoreApplication.translate(
        "UavCanonicalEvidencePanel",
        "canonical_ref={canonical_ref}\n"
        "candidate_ref={candidate_ref}\n"
        "action={action_id}; evidence={evidence_kind}:{evidence_id}\n"
        "artifact={artifact_ref}; status={artifact_status}; suffix={suffix}; bytes={bytes}",
    ).format(
        canonical_ref=_compact_ref(_mapping(summary.get("markup_ref"))),
        candidate_ref=_compact_ref(
            _mapping(summary.get("markup_candidate_ref"))
        ),
        action_id=summary.get("action_id") or "none",
        evidence_kind=summary.get("evidence_kind") or "unknown",
        evidence_id=summary.get("evidence_id") or "none",
        artifact_ref=artifact.get("artifact_ref") or "none",
        artifact_status=artifact.get("status") or "none",
        suffix=metadata.get("suffix") or "none",
        bytes=metadata.get("byte_size")
        if metadata.get("byte_size") is not None
        else "unknown",
    )


def _compact_ref(ref: Mapping[str, Any]) -> str:
    if not ref:
        return "none"
    return f"{ref.get('target_kind') or 'unknown'}:{ref.get('target_ref') or 'none'}"


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}
