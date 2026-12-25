"""Source-runtime chat routing control; route state belongs to the session."""

from PySide6.QtCore import QEvent, QSignalBlocker
from PySide6.QtWidgets import QComboBox


class SupportChatServerSelector(QComboBox):
    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.setObjectName("supportChatServerSelector")
        self.addItem("", "remote")
        self.addItem("", "local")
        self.currentIndexChanged.connect(self._selected)
        session.server_target_changed.connect(self.sync)
        session.busy_changed.connect(self.sync)
        session.delivery_changed.connect(self.sync)
        self.retranslate_ui()

    def _selected(self, index):
        self.session.set_server_target(self.itemData(index))
        self.sync()

    def sync(self, *_args):
        with QSignalBlocker(self):
            self.setCurrentIndex(self.findData(self.session.server_target))
        self.setVisible(self.session.server_switch_available)
        self.setEnabled(self.session.can_switch_server)
        if self.session.can_switch_server:
            text = self.tr(
                "Сервер только для чата. Рабочий: screph.com; локальный: 127.0.0.1:8000. "
                "У каждого сервера своя переписка."
            )
        else:
            text = self.tr(
                "Дождитесь завершения запроса. Если отправка не подтверждена, "
                "сначала повторите её или сохраните отдельно."
            )
        self.setToolTip(text)

    def retranslate_ui(self):
        with QSignalBlocker(self):
            self.setItemText(0, self.tr("Рабочий сервер"))
            self.setItemText(1, self.tr("Локальный сервер"))
        self.setAccessibleName(self.tr("Сервер чата с разработчиком"))
        self.sync()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
