"""Shared manual/startup update check surface in the personal account."""

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QPushButton, QCheckBox, QGroupBox, QApplication
from runtime.qt_jobs import QtJobController
from gui.program_changes.received_group import ReceivedChangesGroup
from gui.update_flow import UpdateFlowStatus
from ui_common import notifications
from gui.settings_schema import GUI_USER_DEFAULTS
from utils.update_service import get_update_manager_state, check_for_updates
import logging

logger = logging.getLogger(__name__)


class UpdateCheckController(QObject):
    """One check and settings authority shared by all update views."""

    changed = Signal()
    automatic_check_finished = Signal(object)

    def __init__(self, settings_manager, parent=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self.closed = False
        self.automatic = False
        self.result = None
        self.error = ""
        self.flow_message = ""
        self.auto_check = settings_manager.get_setting(
            "updates.auto_check_on_startup",
            GUI_USER_DEFAULTS["updates"]["auto_check_on_startup"],
            expected_type=bool,
        )
        self.jobs = QtJobController(self)
        self.jobs.finished.connect(self._check_finished)

    @property
    def running(self):
        return self.jobs.is_running

    def set_auto_check(self, checked):
        if self.settings_manager.set_setting("updates.auto_check_on_startup", bool(checked)) is False:
            self.changed.emit()
            return False
        self.auto_check = bool(checked)
        self.changed.emit()
        return True

    def check_updates(self, *, automatic=False):
        if self.closed or self.running:
            return False
        self.automatic = automatic
        self.result = None
        self.error = ""
        self.flow_message = ""
        self.jobs.start("check_updates", lambda _request, _token: check_for_updates())
        self.changed.emit()
        return True

    def _check_finished(self, result):
        if self.closed:
            return
        self.result = result.value if result.ok else None
        self.error = "" if result.ok else str(result.error.message if result.error else "")
        self.changed.emit()
        if self.automatic and self.result is not None:
            self.automatic_check_finished.emit(self.result)

    def set_flow_message(self, message):
        self.flow_message = message
        self.changed.emit()

    def cleanup(self):
        if self.closed:
            return
        self.closed = True
        self.jobs.cancel("Update controller is closing")


class AccountUpdatesWidget(QWidget):
    def __init__(self, settings_manager, parent=None, *, controller=None):
        super().__init__(parent)
        self._owns_controller = controller is None
        self.controller = controller or UpdateCheckController(settings_manager, self)
        layout = QVBoxLayout(self)
        # Updates group
        self.updates_group = QGroupBox(self.tr("Обновления"))
        updates_layout = QVBoxLayout()
        self.current_version_label = QLabel()
        self.current_version_label.setTextFormat(Qt.TextFormat.PlainText)
        self.current_version_label.setWordWrap(True)
        self.update_channel_label = QLabel()
        self.update_channel_label.setTextFormat(Qt.TextFormat.PlainText)
        self.update_channel_label.setWordWrap(True)
        self.update_manager_status_label = QLabel()
        self.update_manager_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.update_manager_status_label.setWordWrap(True)
        self.update_repository_label = QLabel()
        self.update_repository_label.setTextFormat(Qt.TextFormat.PlainText)
        self.update_repository_label.setWordWrap(True)
        self.auto_check_updates_checkbox = QCheckBox()
        self.auto_check_updates_checkbox.setChecked(
            self.controller.auto_check
        )
        self.open_update_manager_button = QPushButton(
            self.tr("Открыть менеджер обновлений")
        )
        updates_layout.addWidget(self.current_version_label)
        updates_layout.addWidget(self.update_channel_label)
        updates_layout.addWidget(self.update_manager_status_label)
        updates_layout.addWidget(self.update_repository_label)
        updates_layout.addWidget(self.auto_check_updates_checkbox)
        updates_layout.addWidget(self.open_update_manager_button)
        self.updates_group.setLayout(updates_layout)

        layout.addWidget(self.updates_group)
        self.received_changes = ReceivedChangesGroup(self)
        layout.addWidget(self.received_changes)
        layout.addStretch()
        self.check_updates_button = QPushButton(self.updates_group)
        self.check_updates_button.setObjectName("accountCheckUpdates")
        self.open_update_manager_button.setObjectName("accountInstallUpdate")
        self.auto_check_updates_checkbox.setObjectName("accountAutoCheckUpdates")
        self.check_result_label = QLabel(self.updates_group)
        self.check_result_label.setTextFormat(Qt.TextFormat.PlainText)
        self.check_result_label.setWordWrap(True)
        updates_layout.insertWidget(4, self.check_result_label)
        updates_layout.insertWidget(6, self.check_updates_button)
        self.check_updates_button.clicked.connect(lambda: self.controller.check_updates())
        self.open_update_manager_button.clicked.connect(self.on_open_update_manager_clicked)
        self.auto_check_updates_checkbox.toggled.connect(self._set_auto_check)
        self.controller.changed.connect(self._sync_state)
        self.retranslate_ui()

    def _set_auto_check(self, checked):
        if not self.controller.set_auto_check(checked):
            notifications.warning(self, self.tr("Обновления"), self.tr("Не удалось сохранить настройку обновлений"))

    def _sync_state(self):
        self.auto_check_updates_checkbox.blockSignals(True)
        self.auto_check_updates_checkbox.setChecked(self.controller.auto_check)
        self.auto_check_updates_checkbox.blockSignals(False)
        self.check_updates_button.setEnabled(not self.controller.running and not self.controller.closed)
        self._refresh_update_status()
        self._render_result()

    def _render_result(self):
        state = self.controller
        result = state.result
        if state.running:
            text = self.tr("Проверка обновлений…")
        elif state.flow_message:
            text = state.flow_message
        elif state.error:
            text = self.tr("Не удалось проверить обновления: {}").format(state.error)
        elif result is None:
            text = self.tr("Проверка обновлений ещё не выполнялась")
        elif not result.checked_successfully:
            text = self.tr("Не удалось проверить обновления: {}").format(result.error_message)
        elif result.is_update_available:
            detail = "; ".join(
                f"{item.title or item.package_name}: {item.current_version} → {item.available_version}"
                for item in result.available_updates
            )
            text = self.tr("Доступно обновление: {}").format(detail or result.latest_version)
        else:
            text = self.tr("Обновления не найдены. Текущая версия: {}").format(result.current_version)
        self.check_result_label.setText(text)

    def retranslate_ui(self):
        self.updates_group.setTitle(self.tr("Обновления"))
        self.check_updates_button.setText(self.tr("Проверить обновления"))
        self.open_update_manager_button.setText(self.tr("Открыть менеджер обновлений"))
        self.auto_check_updates_checkbox.setText(self.tr("Автоматически проверять обновления при старте"))
        self.received_changes.retranslate_ui()
        self._sync_state()

    def cleanup(self):
        if self._owns_controller:
            self.controller.cleanup()

    def _refresh_update_status(self):
        try:
            state = get_update_manager_state()
            self.current_version_label.setText(
                self.tr("Текущая версия: {}").format(state.version)
            )
            self.update_channel_label.setText(
                self.tr("Канал обновлений: {}").format(state.channel)
            )
            if state.maintenance_tool_path is not None:
                self.update_manager_status_label.setText(
                    self.tr("Менеджер обновлений найден: {}").format(
                        str(state.maintenance_tool_path)
                    )
                )
            else:
                self.update_manager_status_label.setText(
                    self.tr("Менеджер обновлений недоступен для этого запуска")
                )
            repository_url = state.update_repository_url or self.tr("не задан")
            self.update_repository_label.setText(
                self.tr("Репозиторий обновлений: {}").format(repository_url)
            )
            self.open_update_manager_button.setEnabled(state.is_available)
        except Exception as e:
            logger.error(f"Error while updating the update status: {e}")
            self.current_version_label.setText(self.tr("Текущая версия: недоступна"))
            self.update_channel_label.setText(self.tr("Канал обновлений: недоступен"))
            self.update_manager_status_label.setText(
                self.tr("Не удалось определить статус менеджера обновлений")
            )
            self.update_repository_label.setText(
                self.tr("Репозиторий обновлений: недоступен")
            )
            self.open_update_manager_button.setEnabled(False)

    def on_open_update_manager_clicked(self):
        app = QApplication.instance()
        controller = getattr(app, "_screph_controller", None) if app else None
        if controller is None or not hasattr(
            controller, "start_update_installation_flow"
        ):
            message = self.tr(
                "Контроллер безопасного обновления недоступен. "
                "Перезапустите приложение и повторите попытку."
            )
            logger.error("The secure update controller is unavailable. Restart the application and try again.")
            notifications.warning(self, self.tr("Обновления"), message)
            return

        result = controller.start_update_installation_flow(confirm=True)
        self.controller.set_flow_message(result.message)
        if result.status not in {
            UpdateFlowStatus.PREPARING,
            UpdateFlowStatus.STARTED,
        }:
            logger.warning(
                "Controlled update flow did not start: status=%s message=%s",
                result.status.value,
                result.message,
            )
