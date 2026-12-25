"""Top-level keyboard settings page backed by the live binding service."""

from gui.base_tab import BaseTab
from gui.hotkeys_editor import HotkeysEditor
from settings_modules.history_ui_actions import user_settings_action


class HotkeysSettingsTab(BaseTab):
    def __init__(
        self,
        settings_manager,
        shortcut_service,
        rows_provider,
        *,
        reserved_labels=None,
        global_controller=None,
        parent=None,
    ):
        super().__init__(parent, settings_manager=settings_manager)
        self.settings_manager = settings_manager
        self.shortcut_service = shortcut_service
        self._rows_provider = rows_provider
        self._reserved_labels = reserved_labels or (lambda: {})
        self._applying = False
        self._stale = False
        self._loaded = shortcut_service.bindings()
        self._loaded_enabled = shortcut_service.global_enabled
        self._global_controller = None
        self.editor = HotkeysEditor(self)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.addWidget(self.editor)
        self.editor.set_rows(self._rows_provider())
        self.editor.set_bindings(self._loaded)
        self.editor.set_global_enabled(self._loaded_enabled)
        self.editor.draft_changed.connect(self._refresh)
        self.editor.apply_requested.connect(self._apply_user_changes)
        self.editor.discard_requested.connect(self.load_config)
        self.editor.test_global_button.clicked.connect(self._start_global_test)
        self.editor.cancel_global_test_button.clicked.connect(self._cancel_global_test)
        shortcut_service.changed.connect(self._external_change)
        self.set_global_controller(global_controller)
        self._refresh()

    def _labels(self):
        return {
            **self._reserved_labels(),
            **{row.action_id: row.label for row in self._rows_provider()},
        }

    def select_global_scope(self):
        self.editor.select_global_scope()

    def set_global_controller(self, controller):
        if self._global_controller is not None:
            self._global_controller.changed.disconnect(self._refresh_global_status)
        self._global_controller = controller
        if controller is not None:
            controller.changed.connect(self._refresh_global_status)
        self._refresh_global_status()

    def _refresh_global_status(self):
        state = {}
        if self._global_controller is None:
            text = self.tr("Подключение глобальных сочетаний ещё не создано.")
            error = ""
        else:
            state = self._global_controller.snapshot()
            error = state["error"]
            if state["pending"]:
                text = self.tr("Глобальные сочетания: ожидается подтверждение ОС.")
            elif state["status"] == "disabled":
                text = self.tr("Глобальные сочетания отключены.")
            elif state["status"] == "ready":
                text = self.tr("Глобальные сочетания подключены.")
            elif state["backend_status"] == "unsupported":
                text = self.tr("Глобальные сочетания недоступны в этой системе или сессии.")
            elif error:
                text = self.tr("Не удалось подключить глобальные сочетания. Предыдущее подтверждённое назначение сохранено.")
            else:
                text = self.tr("Глобальные сочетания пока не подключены.")
        self.editor.global_status.setText(text)
        self.editor.global_status.setToolTip(error)
        active = state.get("diagnostic_active", False)
        self.editor.test_global_button.setEnabled(
            not active and state.get("enabled", False) and not state.get("pending", False)
            and state.get("backend_status") == "ready"
            and any(state.get("effective", {}).values())
        )
        self.editor.cancel_global_test_button.setEnabled(active)
        diagnostic = state.get("diagnostic", {})
        diagnostic_state = diagnostic.get("state")
        if diagnostic_state == "waiting":
            message = self.tr("В течение 10 секунд нажмите действующее глобальное сочетание. Проверка не выполняет команду.")
        elif diagnostic_state == "observed":
            label = self._labels().get(diagnostic.get("action_id"), "")
            message = self.tr("Нажатие получено: «{action}». Команда не выполнялась.").format(action=label)
        elif diagnostic_state == "timeout":
            message = self.tr("За время проверки нажатие не получено.")
        elif diagnostic_state == "cancelled":
            message = self.tr("Проверка отменена.")
        else:
            message = ""
        self.editor.diagnostic_status.setText(message)

    def _start_global_test(self):
        if self._global_controller is not None:
            self._global_controller.start_diagnostic()
        self._refresh_global_status()

    def _cancel_global_test(self):
        if self._global_controller is not None:
            self._global_controller.cancel_diagnostic()
        self._refresh_global_status()

    def _issue_text(self, issue):
        labels = self._labels()
        names = [
            labels.get(key, self.tr("Служебная команда")) for key in issue.action_ids
        ]
        if issue.reason == "conflict":
            return self.tr("{sequence}: конфликт между «{first}» и «{second}».").format(
                sequence=issue.sequence, first=names[0], second=names[1]
            )
        if issue.reason == "reserved":
            return self.tr(
                "{sequence} зарезервировано для действия «{action}»."
            ).format(sequence=issue.sequence, action=names[1])
        if issue.reason == "unsupported":
            return self.tr("«{action}»: выберите поддерживаемое глобальное сочетание из списка.").format(action=names[0])
        return self.tr(
            "«{action}»: задайте одно сочетание с основной клавишей или очистите поле."
        ).format(action=names[0])

    def _refresh(self):
        draft = self.editor.bindings()
        _, issues = self.shortcut_service.validate(draft)
        dirty = (
            draft != self._loaded
            or self.editor.global_enabled.isChecked() != self._loaded_enabled
            or self.shortcut_service.persistence_failed
            or bool(self.shortcut_service.load_issues)
        )
        problems = {}
        for issue in issues:
            for action_id in issue.action_ids:
                problems[action_id] = self._issue_text(issue)
        if self._stale:
            text = self.tr(
                "Назначения изменены в другом окне. Отмените черновик, чтобы загрузить текущие значения."
            )
        elif issues:
            text = "\n".join(self._issue_text(issue) for issue in issues[:4])
        elif self.shortcut_service.persistence_failed:
            text = self.tr(
                "Операция сохранения получила ошибку. Повторите применение, чтобы подтвердить сохранение назначений и переключателя на диск."
            )
        elif self.shortcut_service.load_issues:
            text = self.tr(
                "В сохранённых сочетаниях есть ошибки. Используются значения по умолчанию; примените проверенные назначения, чтобы исправить настройки."
            )
        elif dirty:
            text = self.tr("Изменения ещё не применены.")
        else:
            text = ""
        self.editor.set_feedback(
            text,
            can_apply=not issues and not self._stale,
            dirty=dirty or self._stale,
            issues=problems,
        )

    @user_settings_action
    def _apply_user_changes(self):
        return self.apply_changes()

    def apply_changes(self):
        if self._stale:
            return False
        self._applying = True
        try:
            saved, issues = self.shortcut_service.apply(
                self.editor.bindings(), global_enabled=self.editor.global_enabled.isChecked()
            )
        finally:
            self._applying = False
        if saved:
            self._loaded = self.shortcut_service.bindings()
            self._loaded_enabled = self.shortcut_service.global_enabled
            self.editor.set_bindings(self._loaded)
            self.editor.set_global_enabled(self._loaded_enabled)
        self._refresh()
        return saved and not issues

    def get_config(self):
        if (
            self.editor.bindings() != self._loaded
            or self.editor.global_enabled.isChecked() != self._loaded_enabled
            or self.shortcut_service.persistence_failed
            or self.shortcut_service.load_issues
            or self._stale
        ):
            if not self.apply_changes():
                raise ValueError(self.editor.status.text())
        return {}

    def load_config(self, _config=None):
        self._loaded = self.shortcut_service.bindings()
        self._loaded_enabled = self.shortcut_service.global_enabled
        self._stale = False
        self.editor.set_bindings(self._loaded)
        self.editor.set_global_enabled(self._loaded_enabled)
        self._refresh()

    def _external_change(self):
        if self._applying:
            return
        if (self.editor.bindings() == self._loaded
                and self.editor.global_enabled.isChecked() == self._loaded_enabled):
            self.load_config()
        else:
            self._stale = True
            self._refresh()

    def retranslate_ui(self):
        if hasattr(self, "editor"):
            self.editor.retranslate_ui()
            self.editor.set_rows(self._rows_provider())
            self._refresh()
            self._refresh_global_status()
