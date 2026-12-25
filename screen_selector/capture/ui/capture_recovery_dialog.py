"""Explicit, nonblocking choice of capture recovery after a native failure."""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QMessageBox, QTextEdit
from screph_process.platform_support import current_platform


class CaptureRecoveryDialog(QMessageBox):
    def __init__(self, message: str, backend_id: str | None, parent=None):
        super().__init__(parent)
        self.setObjectName("captureRecoveryDialog")
        self.setIcon(QMessageBox.Warning)
        self.setTextFormat(Qt.PlainText)
        self.setWindowModality(Qt.WindowModal)
        self.setDetailedText(message)
        self.backend_id = backend_id
        self.retry_button = self.addButton(self.tr("Повторить"), QMessageBox.AcceptRole)
        self.retry_button.setObjectName("captureRetryButton")
        self.alternative_button = None
        if backend_id is not None and current_platform() == "windows":
            self.alternative_button = self.addButton(self.tr("Резервный захват (GDI)"), QMessageBox.ActionRole)
            self.alternative_button.setObjectName("captureAlternativeButton")
        self.cancel_button = self.addButton(QMessageBox.Cancel)
        self.cancel_button.setObjectName("captureRecoveryCancelButton")
        self.details_button = next(button for button in self.buttons() if button not in (
            self.retry_button, self.alternative_button, self.cancel_button,
        ))
        self.details_button.setObjectName("captureErrorDetailsButton")
        self._details_text = self.findChild(QTextEdit)
        self.details_button.clicked.connect(self._translate_details_button)
        self.setDefaultButton(self.cancel_button)
        self.setEscapeButton(self.cancel_button)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Ошибка захвата экрана"))
        self.setText(self.tr("Запись экрана остановлена из-за ошибки захвата."))
        if current_platform() == "linux":
            explanation = self.tr("Проверьте доступ к сеансу X11 и повторите попытку. Другой способ захвата на Linux пока недоступен.")
        elif self.backend_id is None:
            explanation = self.tr("Повторите попытку. Резервный захват доступен для области экрана или монитора.")
        elif self.backend_id == "mss":
            explanation = self.tr("Резервный захват (GDI) не сработал. Можно повторить попытку или вернуться к основному способу.")
        else:
            explanation = self.tr("Можно повторить попытку или использовать резервный захват (GDI) для той же области или монитора. Он может работать медленнее.")
        self.setInformativeText(explanation + "\n\n" + self.tr("При успешном запуске новой записи текущая серия кадров будет заменена. Отмена сохранит её."))
        self.retry_button.setText(self.tr("Повторить"))
        self.cancel_button.setText(self.tr("Отмена"))
        if self.alternative_button is not None:
            self.alternative_button.setText(
                self.tr("Основной способ (WGC)") if self.backend_id == "mss"
                else self.tr("Резервный захват (GDI)")
            )
        self._translate_details_button()

    def _translate_details_button(self):
        self.details_button.setText(
            self.tr("Скрыть подробности") if self._details_text.isVisibleTo(self)
            else self.tr("Подробности")
        )

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.LanguageChange:
            self.retranslate_ui()

    def selected_backend(self) -> tuple[bool, str | None]:
        clicked = self.clickedButton()
        if clicked is self.retry_button:
            return True, self.backend_id
        if self.alternative_button is not None and clicked is self.alternative_button:
            return True, "windows-capture-desktop" if self.backend_id == "mss" else "mss"
        return False, None
