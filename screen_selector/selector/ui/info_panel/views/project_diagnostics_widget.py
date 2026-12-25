"""Presentation of project save/load diagnostics in the inspector."""

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QTextEdit, QVBoxLayout, QWidget


class ProjectDiagnosticsWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._status = "empty"
        self._issue_count = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        self.summary_frame = QFrame(self)
        self.summary_frame.setObjectName("InfoPanelDiagnosticsSummary")
        summary_layout = QHBoxLayout(self.summary_frame)
        summary_layout.setContentsMargins(8, 6, 8, 6)
        summary_layout.setSpacing(8)
        self.status_label = QLabel(self.summary_frame)
        self.status_label.setObjectName("InfoPanelDiagnosticsStatus")
        self.issue_label = QLabel(self.summary_frame)
        self.issue_label.setObjectName("InfoPanelDiagnosticsIssues")
        summary_layout.addWidget(self.status_label)
        summary_layout.addWidget(self.issue_label)
        summary_layout.addStretch(1)
        layout.addWidget(self.summary_frame)
        self.text_view = QTextEdit(self)
        self.text_view.setReadOnly(True)
        self.text_view.setMinimumHeight(220)
        layout.addWidget(self.text_view)
        self.retranslate_ui()

    def set_text(self, text: str) -> None:
        self.text_view.setPlainText(str(text or ""))

    def set_summary(self, status: str, issue_count: int) -> None:
        self._status = str(status or "empty").strip().lower() or "empty"
        self._issue_count = max(0, int(issue_count or 0))
        self._update_summary()

    def _update_summary(self) -> None:
        status_label = {
            "ok": QCoreApplication.translate("MainInfoPanelView", "OK"),
            "partial": QCoreApplication.translate("MainInfoPanelView", "Есть предупреждения"),
            "failed": QCoreApplication.translate("MainInfoPanelView", "Ошибка"),
            "error": QCoreApplication.translate("MainInfoPanelView", "Ошибка"),
            "unknown": QCoreApplication.translate("MainInfoPanelView", "Неизвестно"),
            "empty": QCoreApplication.translate("MainInfoPanelView", "Нет данных"),
        }.get(self._status, QCoreApplication.translate("MainInfoPanelView", "Неизвестно"))
        self.status_label.setText(QCoreApplication.translate(
            "MainInfoPanelView", "Статус: {status}"
        ).format(status=status_label))
        self.issue_label.setText(QCoreApplication.translate(
            "MainInfoPanelView", "Проблем: {count}"
        ).format(count=self._issue_count))
        palette = {
            "ok": ("#153d2c", "#6ee7a8", "#d9fbe7"),
            "partial": ("#4a3412", "#f2c55c", "#fff1c9"),
            "failed": ("#4a1f24", "#f08088", "#ffe0e4"),
            "error": ("#4a1f24", "#f08088", "#ffe0e4"),
            "unknown": ("#293241", "#9fb2ce", "#edf2fa"),
            "empty": ("#252a32", "#8d98a8", "#eef2f6"),
        }
        bg, border, fg = palette.get(self._status, palette["unknown"])
        self.summary_frame.setStyleSheet("""
            QFrame#InfoPanelDiagnosticsSummary {{
                background: {bg};
                border: 1px solid {border};
                border-radius: 6px;
            }}
            QLabel#InfoPanelDiagnosticsStatus,
            QLabel#InfoPanelDiagnosticsIssues {{
                color: {fg};
                font-weight: 600;
            }}
            """.format(bg=bg, border=border, fg=fg))

    def retranslate_ui(self) -> None:
        self.text_view.setPlaceholderText(QCoreApplication.translate(
            "MainInfoPanelView", "Диагностика сохранения и загрузки появится здесь."
        ))
        self._update_summary()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
