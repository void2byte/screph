from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QPushButton,
    QPlainTextEdit,
    QVBoxLayout,
)

from ..models import serialize_pipeline_spec
from ..vlm_autotune import PipelineDraft, PipelineDraftDryRunResult


class PipelineDraftDialog(QDialog):
    def __init__(
        self,
        draft: PipelineDraft,
        dry_run: PipelineDraftDryRunResult | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._draft = draft
        self._dry_run = dry_run
        self.setWindowTitle(self.tr("VLM-черновик цепочки"))
        self.setMinimumSize(720, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        self.summary = QPlainTextEdit(self)
        self.summary.setReadOnly(True)
        self.summary.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.summary.setPlainText(self._build_summary())
        root.addWidget(self.summary, 1)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.copy_json_btn = QPushButton(self.tr("Скопировать JSON"), self)
        self.copy_json_btn.clicked.connect(self._copy_json)
        actions.addWidget(self.copy_json_btn)
        actions.addStretch()

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel,
            Qt.Orientation.Horizontal,
            self,
        )
        self.apply_btn = self.buttons.addButton(
            self.tr("Применить черновик"),
            QDialogButtonBox.ButtonRole.AcceptRole,
        )
        self.apply_btn.setEnabled(bool(draft.can_apply))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        actions.addWidget(self.buttons)
        root.addLayout(actions)

    def _build_summary(self) -> str:
        lines: list[str] = []
        lines.append(self.tr("Уверенность: {value}%").format(value=int(float(self._draft.confidence) * 100)))
        if self._draft.goal_summary:
            lines.append(self.tr("Цель: {text}").format(text=self._draft.goal_summary))
        if self._draft.explanation:
            lines.append(self.tr("Объяснение: {text}").format(text=self._draft.explanation))
        lines.append("")

        if self._draft.validation_errors:
            lines.append(self.tr("Ошибки валидации:"))
            lines.extend(f"- {item}" for item in self._draft.validation_errors)
            lines.append("")
        if self._draft.validation_warnings or self._draft.model_warnings:
            lines.append(self.tr("Предупреждения:"))
            lines.extend(f"- {item}" for item in self._draft.validation_warnings)
            lines.extend(f"- {item}" for item in self._draft.model_warnings)
            lines.append("")

        lines.append(self.tr("Шаги:"))
        for report in self._draft.step_reports:
            status = self.tr("принят") if report.accepted else self.tr("отклонён")
            step_title = report.title or report.requested_type
            lines.append(f"{report.index}. {step_title} [{report.requested_type}] - {status}")
            if report.params:
                lines.append("   params: " + json.dumps(report.params, ensure_ascii=False, sort_keys=True, default=str))
            if report.explanation:
                lines.append("   " + report.explanation)
            for warning in report.warnings:
                lines.append("   warning: " + warning)
            for error in report.errors:
                lines.append("   error: " + error)

        if self._dry_run is not None:
            lines.append("")
            lines.append(self.tr("Dry-run:"))
            if self._dry_run.ok:
                lines.append(self.tr("Успешно, выполнено шагов: {count}").format(count=self._dry_run.steps_run))
                if self._dry_run.warnings:
                    lines.extend(f"- {item}" for item in self._dry_run.warnings)
            else:
                lines.append(self.tr("Не выполнен: {error}").format(error=self._dry_run.error or "unknown"))
                lines.extend(f"- {item}" for item in self._dry_run.warnings)

        lines.append("")
        lines.append(self.tr("Диагностика:"))
        lines.append(self.tr("Validator: {value}").format(value=self._draft.validator_version))
        if self._draft.raw_response_hash:
            lines.append(self.tr("Raw response hash: {value}").format(value=self._draft.raw_response_hash))
        if self._draft.draft_spec_hash:
            lines.append(self.tr("Draft spec hash: {value}").format(value=self._draft.draft_spec_hash))

        return "\n".join(lines).strip()

    def _copy_json(self) -> None:
        payload: dict[str, Any] = {
            "draft": {
                "confidence": self._draft.confidence,
                "goal_summary": self._draft.goal_summary,
                "explanation": self._draft.explanation,
                "validation_errors": list(self._draft.validation_errors),
                "validation_warnings": list(self._draft.validation_warnings),
                "model_warnings": list(self._draft.model_warnings),
                "catalog_hash": self._draft.catalog_hash,
                "before_spec_hash": self._draft.before_spec_hash,
                "draft_spec_hash": self._draft.draft_spec_hash,
                "image_hash": self._draft.image_hash,
                "ui_mode_key": self._draft.ui_mode_key,
                "algo_mode_key": self._draft.algo_mode_key,
                "validator_version": self._draft.validator_version,
                "raw_response_hash": self._draft.raw_response_hash,
                "spec": serialize_pipeline_spec(self._draft.spec),
            },
            "dry_run": {
                "ok": bool(getattr(self._dry_run, "ok", False)),
                "error": str(getattr(self._dry_run, "error", "") or ""),
                "warnings": list(getattr(self._dry_run, "warnings", []) or []),
                "steps_run": int(getattr(self._dry_run, "steps_run", 0) or 0),
                "trace_summary": list(getattr(self._dry_run, "trace_summary", []) or []),
                "metrics_summary": dict(getattr(self._dry_run, "metrics_summary", {}) or {}),
            }
            if self._dry_run is not None
            else None,
        }
        QApplication.clipboard().setText(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=str)
        )
