"""Tray preferences and read-only projections of the running application."""

from __future__ import annotations

from copy import deepcopy
from contextlib import ExitStack

from PySide6.QtCore import QSignalBlocker, Qt, QT_TRANSLATE_NOOP
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSpinBox,
    QVBoxLayout, QWidget,
)

from gui.base_tab import BaseTab
from gui.settings_injection import require_settings_manager
from gui.tray_preferences import QUICK_ACTION_IDS
from gui.tray_settings_view_model import (
    PAGE_PREFERENCE_KEYS, TraySettingsViewModel, page_specs,
)
from settings_modules.history_ui_actions import user_settings_action
from ui_common.scroll_area import install_scroll_area_content_guard
from ui_common.information_popover import InformationButton
from settings_modules.control_bindings import control
from screen_selector.tray.menu import quick_action_labels


class TrayAppTab(BaseTab):
    """One injected backend, one runtime owner, no tray-specific JSON bridge."""

    def __init__(self, settings_manager=None, parent=None):
        self.settings_manager = require_settings_manager(settings_manager, owner="TrayAppTab")
        super().__init__(parent, settings_manager=self.settings_manager)
        self._runtime = None
        self._applying = False
        self._failed_keys = set()
        self._error_reason = ""
        self._view_model = TraySettingsViewModel.load(self.settings_manager)
        self._baseline = deepcopy(self._view_model.values)
        self.setting_controls = {}
        self._labels = {}
        self._groups = {}
        self._buttons = {}
        self._checkbox_texts = {}
        self._combo_texts = {}
        self.setup_ui()
        self._apply_view_model_to_widgets()
        self.connect_signals()
        self.retranslate_ui()

    def _label(self, text, parent=None, *, caption=False):
        label = QLabel(parent)
        # A field caption keeps one line: wrapped in the narrow label column
        # of the form it lost its second line ("Middle mouse button:").
        label.setWordWrap(not caption)
        label.setTextFormat(Qt.TextFormat.PlainText)
        self._labels[label] = text
        return label

    def _group(self, name, title, layout):
        group = QGroupBox(self)
        group.setObjectName(name)
        self._groups[group] = title
        group.setLayout(layout)
        self.content_layout.addWidget(group)
        return group

    def _button(self, name, text, callback):
        button = QPushButton(self)
        button.setObjectName(name)
        self._buttons[button] = text
        button.clicked.connect(callback)
        return button

    def _form(self):
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        # Lists grow to the common width limit instead of each keeping the
        # width of its own longest item.
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return form

    def _combo(self, form, key, name, label, options, *, information=None):
        combo = QComboBox(self)
        combo.setObjectName(name)
        self._combo_texts[combo] = options
        for value, text in options:
            combo.addItem(self.tr(text), value)
        self.setting_controls[key] = combo
        caption = self._label(label, caption=True)
        caption.setBuddy(combo)
        if information is None:
            form.addRow(caption, combo)
        else:
            label_host = QWidget(self)
            label_layout = QHBoxLayout(label_host)
            label_layout.setContentsMargins(0, 0, 0, 0)
            label_layout.addWidget(caption)
            label_layout.addWidget(information)
            form.addRow(label_host, combo)
        return combo

    def _check(self, layout, key, name, text):
        check = QCheckBox(self)
        check.setObjectName(name)
        self._checkbox_texts[check] = text
        self.setting_controls[key] = check
        if isinstance(layout, QFormLayout):
            layout.addRow(check)
        else:
            layout.addWidget(check)
        return check

    def setup_ui(self):
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("traySettingsScroll")
        self.scroll.setWidgetResizable(True)
        content = QWidget(self.scroll)
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setSpacing(10)

        status = QVBoxLayout()
        self.status_label = QLabel(self)
        self.status_label.setObjectName("trayRuntimeStatus")
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        status.addWidget(self.status_label)
        row = QHBoxLayout()
        self.open_workspace_button = self._button("trayOpenWorkspace", QT_TRANSLATE_NOOP('TrayAppTab', "Открыть рабочее окно"), lambda: self._call_runtime("show_selector_window"))
        self.recover_hotkeys_button = self._button("trayRecoverHotkeys", QT_TRANSLATE_NOOP('TrayAppTab', "Повторить подключение клавиш"), lambda: self._call_runtime("recover_hotkeys"))
        status.addLayout(row)
        row.addWidget(self.open_workspace_button)
        row.addWidget(self.recover_hotkeys_button)
        row.addStretch(1)
        self._group("trayStatusGroup", QT_TRANSLATE_NOOP('TrayAppTab', "Состояние"), status)

        form = self._form()
        self.windows_info = InformationButton(self)
        self.windows_info.setObjectName("trayWindowsInfo")
        open_options = (("open_workspace", QT_TRANSLATE_NOOP('TrayAppTab', "Открыть рабочее окно")), ("open_settings", QT_TRANSLATE_NOOP('TrayAppTab', "Открыть настройки и инструменты")))
        self.primary_action_combo = self._combo(form, "tray.primary_action", "trayPrimaryAction", QT_TRANSLATE_NOOP('TrayAppTab', "Основное действие значка:"), open_options, information=self.windows_info)
        self.middle_action_combo = self._combo(form, "tray.middle_action", "trayMiddleAction", QT_TRANSLATE_NOOP('TrayAppTab', "Средняя кнопка мыши:"), (("none", QT_TRANSLATE_NOOP('TrayAppTab', "Без действия")), *open_options))
        self.startup_surface_combo = self._combo(form, "main.startup_surface", "trayStartupSurface", QT_TRANSLATE_NOOP('TrayAppTab', "При следующем запуске:"), (("both", QT_TRANSLATE_NOOP('TrayAppTab', "Оба окна")), ("workspace", QT_TRANSLATE_NOOP('TrayAppTab', "Рабочее окно")), ("settings", QT_TRANSLATE_NOOP('TrayAppTab', "Настройки и инструменты")), ("tray", QT_TRANSLATE_NOOP('TrayAppTab', "Только трей"))))
        self.paired_close_combo = self._combo(form, "main.paired_window_close", "trayPairedWindowClose", QT_TRANSLATE_NOOP('TrayAppTab', "При закрытии одного из окон:"), (("ask", QT_TRANSLATE_NOOP('TrayAppTab', "Спрашивать, закрыть ли второе")), ("both", QT_TRANSLATE_NOOP('TrayAppTab', "Закрывать оба окна")), ("single", QT_TRANSLATE_NOOP('TrayAppTab', "Закрывать только это окно"))))
        self.status_icon_checkbox = self._check(form, "tray.status_icon_enabled", "trayStatusIcon", QT_TRANSLATE_NOOP('TrayAppTab', "Показывать состояние на значке"))
        self.show_project_name_checkbox = self._check(form, "tray.show_project_name", "trayShowProjectName", QT_TRANSLATE_NOOP('TrayAppTab', "Показывать имя проекта в подсказке значка"))
        self.login_startup_checkbox = QCheckBox(self)
        self.login_startup_checkbox.setObjectName("trayLoginStartup")
        self._checkbox_texts[self.login_startup_checkbox] = QT_TRANSLATE_NOOP('TrayAppTab', "Запускать Screph при входе в Windows")
        form.addRow(self.login_startup_checkbox)
        self.login_status_label = QLabel(self)
        self.login_status_label.setObjectName("trayLoginStartupStatus")
        self.login_status_label.setWordWrap(True)
        self.login_status_label.setTextFormat(Qt.TextFormat.PlainText)
        form.addRow(self.login_status_label)
        self._group("trayWindowsGroup", QT_TRANSLATE_NOOP('TrayAppTab', "Значок, окна и запуск"), form)

        menu = self._form()
        self.menu_profile_combo = self._combo(menu, "tray.menu_profile", "trayMenuProfile", QT_TRANSLATE_NOOP('TrayAppTab', "Профиль меню:"), (("compact", QT_TRANSLATE_NOOP('TrayAppTab', "Компактное")), ("extended", QT_TRANSLATE_NOOP('TrayAppTab', "Расширенное"))))
        self.quick_actions_list = QListWidget(self)
        self.quick_actions_list.setObjectName("trayQuickActions")
        self.quick_actions_list.setMinimumHeight(self.quick_actions_list.fontMetrics().height() * 8 + 20)
        self.setting_controls["tray.quick_actions"] = self.quick_actions_list
        quick_label = self._label(QT_TRANSLATE_NOOP('TrayAppTab', "Быстрые действия (до шести):"), caption=True)
        quick_label.setBuddy(self.quick_actions_list)
        menu.addRow(quick_label, self.quick_actions_list)
        reorder = QHBoxLayout()
        menu.addRow(reorder)
        self.quick_up_button = self._button("trayQuickActionUp", QT_TRANSLATE_NOOP('TrayAppTab', "Выше"), lambda: self._move_quick_action(-1))
        self.quick_down_button = self._button("trayQuickActionDown", QT_TRANSLATE_NOOP('TrayAppTab', "Ниже"), lambda: self._move_quick_action(1))
        self.preview_button = self._button("trayMenuPreview", QT_TRANSLATE_NOOP('TrayAppTab', "Предпросмотр меню"), self._show_menu_preview)
        self.menu_reset_button = self._button("trayResetMenu", QT_TRANSLATE_NOOP('TrayAppTab', "Сбросить состав меню"), self._reset_menu)
        for button in (self.quick_up_button, self.quick_down_button, self.preview_button, self.menu_reset_button):
            reorder.addWidget(button)
        reorder.addStretch(1)
        self.recent_projects_checkbox = self._check(menu, "tray.recent_projects_enabled", "trayRecentProjects", QT_TRANSLATE_NOOP('TrayAppTab', "Показывать последние проекты"))
        self.recent_projects_spin = QSpinBox(self)
        self.recent_projects_spin.setObjectName("trayRecentProjectsLimit")
        self.recent_projects_spin.setRange(1, 5)
        self.setting_controls["tray.recent_projects_limit"] = self.recent_projects_spin
        limit_label = self._label(QT_TRANSLATE_NOOP('TrayAppTab', "Число последних проектов:"), caption=True)
        limit_label.setBuddy(self.recent_projects_spin)
        menu.addRow(limit_label, self.recent_projects_spin)
        menu.addRow(self._label(QT_TRANSLATE_NOOP('TrayAppTab', "Открытие рабочего окна, настройки трея, выход и остановка активной записи закреплены. Доступность быстрых действий зависит от режима и компонентов программы. Предпросмотр не выполняет команды.")))
        self._group("trayMenuGroup", QT_TRANSLATE_NOOP('TrayAppTab', "Меню и быстрый доступ"), menu)

        hotkeys = QVBoxLayout()
        self.hotkeys_status_label = QLabel(self)
        self.hotkeys_status_label.setObjectName("trayHotkeyStatus")
        self.hotkeys_status_label.setWordWrap(True)
        self.hotkeys_status_label.setTextFormat(Qt.TextFormat.PlainText)
        hotkeys.addWidget(self.hotkeys_status_label)
        self.hotkey_bindings_label = QLabel(self)
        self.hotkey_bindings_label.setObjectName("trayHotkeyBindings")
        self.hotkey_bindings_label.setWordWrap(True)
        self.hotkey_bindings_label.setTextFormat(Qt.TextFormat.PlainText)
        self.hotkey_bindings_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        hotkeys.addWidget(self.hotkey_bindings_label)
        self.hotkeys_settings_button = self._button("trayOpenHotkeys", QT_TRANSLATE_NOOP('TrayAppTab', "Изменить глобальные назначения…"), lambda: self._call_runtime("show_hotkeys_settings"))
        hotkeys.addWidget(self.hotkeys_settings_button)
        hotkeys.addWidget(self._label(QT_TRANSLATE_NOOP('TrayAppTab', "Назначения редактируются в общей странице горячих клавиш. Сохранённое сочетание и подтверждённое подключение к ОС могут различаться.")))
        self._group("trayHotkeysGroup", QT_TRANSLATE_NOOP('TrayAppTab', "Глобальные горячие клавиши"), hotkeys)

        notifications = self._form()
        self.notification_mode_combo = self._combo(notifications, "notifications.tray_mode", "trayNotificationMode", QT_TRANSLATE_NOOP('TrayAppTab', "Показывать уведомления:"), (("selected", QT_TRANSLATE_NOOP('TrayAppTab', "Выбранные категории")), ("attention", QT_TRANSLATE_NOOP('TrayAppTab', "Только требующие внимания"))))
        self.only_when_hidden_checkbox = self._check(notifications, "notifications.only_when_hidden", "trayOnlyWhenHidden", QT_TRANSLATE_NOOP('TrayAppTab', "Информационные уведомления — только при скрытом окне"))
        for key, name, text in (
            ("notifications.show_on_startup", "trayNotifyStartup", QT_TRANSLATE_NOOP('TrayAppTab', "Запуск программы")),
            ("notifications.show_on_recording", "trayNotifyRecording", QT_TRANSLATE_NOOP('TrayAppTab', "Управление записью")),
            ("notifications.show_on_capture", "trayNotifyCapture", QT_TRANSLATE_NOOP('TrayAppTab', "Снимок экрана")),
            ("notifications.show_on_save", "trayNotifySave", QT_TRANSLATE_NOOP('TrayAppTab', "Сохранение снимка")),
            ("notifications.show_on_updates", "trayNotifyUpdates", QT_TRANSLATE_NOOP('TrayAppTab', "Обновления программы")),
        ):
            self._check(notifications, key, name, text)
        self.test_notification_button = self._button("trayTestNotification", QT_TRANSLATE_NOOP('TrayAppTab', "Показать пробное уведомление"), lambda: self._call_runtime("test_notification"))
        notifications.addRow(self.test_notification_button)
        notifications.addRow(self._label(QT_TRANSLATE_NOOP('TrayAppTab', "Фильтры применяются к следующему событию. Звуком и временем показа управляет ОС. Пробное уведомление проверяет запрос к транспорту, а не прочтение сообщения.")))
        self._group("trayNotificationsGroup", QT_TRANSLATE_NOOP('TrayAppTab', "Уведомления"), notifications)

        related = self._form()
        for section, text in (("hotkeys", QT_TRANSLATE_NOOP('TrayAppTab', "Горячие клавиши")), ("files", QT_TRANSLATE_NOOP('TrayAppTab', "Файлы и ручное сохранение")), ("capture", QT_TRANSLATE_NOOP('TrayAppTab', "Захват")), ("mode", QT_TRANSLATE_NOOP('TrayAppTab', "Режим программы")), ("components", QT_TRANSLATE_NOOP('TrayAppTab', "Компоненты и среды"))):
            related.addRow(self._button("trayRelated_" + section, text, lambda _checked=False, section=section: self._call_runtime("show_related_settings", section)))
        related.addRow(self._label(QT_TRANSLATE_NOOP('TrayAppTab', "Сброс возвращает предпочтения этой страницы: значок, запуск, меню и уведомления. Глобальные назначения, запуск при входе в Windows, проекты и данные сохраняются.")))
        self.reset_button = self._button("trayResetPreferences", QT_TRANSLATE_NOOP('TrayAppTab', "Вернуть настройки трея по умолчанию"), self._reset_preferences)
        related.addRow(self.reset_button)
        self._group("trayRelatedGroup", QT_TRANSLATE_NOOP('TrayAppTab', "Связанные настройки"), related)

        self.save_error_label = QLabel(self)
        self.save_error_label.setObjectName("traySettingsSaveError")
        self.save_error_label.setWordWrap(True)
        self.save_error_label.setTextFormat(Qt.TextFormat.PlainText)
        self.content_layout.addWidget(self.save_error_label)
        self.retry_save_button = self._button("trayRetrySave", QT_TRANSLATE_NOOP('TrayAppTab', "Повторить сохранение"), self._retry_save)
        self.content_layout.addWidget(self.retry_save_button)
        self.discard_button = self._button("trayDiscardDraft", QT_TRANSLATE_NOOP('TrayAppTab', "Загрузить сохранённые значения"), self._discard_draft)
        self.content_layout.addWidget(self.discard_button)
        self.content_layout.addStretch(1)
        self.scroll.setWidget(content)
        install_scroll_area_content_guard(self.scroll, content)
        self.layout.addWidget(self.scroll)

    def connect_signals(self):
        for key, widget in self.setting_controls.items():
            callback = lambda *_args, key=key: self._on_preference_changed(key)
            if isinstance(widget, QCheckBox):
                widget.toggled.connect(callback)
            elif isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(callback)
            elif isinstance(widget, QSpinBox):
                widget.valueChanged.connect(callback)
            else:
                widget.itemChanged.connect(callback)
        self.login_startup_checkbox.toggled.connect(self._set_login_startup)

    def _quick_action_labels(self):
        return quick_action_labels()

    def _quick_actions(self):
        return [self.quick_actions_list.item(i).data(Qt.ItemDataRole.UserRole)
                for i in range(self.quick_actions_list.count())
                if self.quick_actions_list.item(i).checkState() == Qt.CheckState.Checked]

    def _set_quick_actions(self, values):
        labels = self._quick_action_labels()
        selected = set(values)
        with QSignalBlocker(self.quick_actions_list):
            self.quick_actions_list.clear()
            for key in [*values, *(key for key in QUICK_ACTION_IDS if key not in selected)]:
                item = QListWidgetItem(labels[key], self.quick_actions_list)
                item.setData(Qt.ItemDataRole.UserRole, key)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if key in selected else Qt.CheckState.Unchecked)

    def settings_control_accessors(self):
        accessors = {key: control(widget) for key, widget in self.setting_controls.items() if key != "tray.quick_actions"}
        accessors["tray.quick_actions"] = (self._quick_actions, self._set_quick_actions, self.quick_actions_list, page_specs()["tray.quick_actions"].validate)
        return accessors

    def preference_values(self):
        return {key: deepcopy(accessor[0]()) for key, accessor in self.settings_control_accessors().items()}

    def _apply_view_model_to_widgets(self):
        self.project_preferences(self._view_model.values, update_baseline=False)

    def project_preferences(self, patch, *, update_baseline=True):
        model = self._view_model.with_values(patch)
        accessors = self.settings_control_accessors()
        with ExitStack() as stack:
            for key in patch:
                stack.enter_context(QSignalBlocker(self.setting_controls[key]))
            for key, value in patch.items():
                accessors[key][1](deepcopy(value))
        self._view_model = model
        if update_baseline:
            self._baseline.update(deepcopy(patch))
        self._refresh_save_status()

    @user_settings_action
    def _on_preference_changed(self, key):
        if not self._applying:
            self._save_keys([key])

    def _save_keys(self, keys):
        draft = self.preference_values()
        keys = tuple(keys)
        try:
            self._view_model = TraySettingsViewModel.validated(draft)
            current = TraySettingsViewModel.load(self.settings_manager).values
            if any(current[key] != self._baseline[key] and current[key] != draft[key] for key in keys):
                self._error_reason = "conflict"
                self._failed_keys.update(keys)
                self._refresh_save_status()
                return False
            self._applying = True
            saved = self._view_model.persist(self.settings_manager, keys)
            if saved:
                self._baseline.update({key: deepcopy(draft[key]) for key in keys})
                self._failed_keys.difference_update(keys)
                self._error_reason = "" if not self._failed_keys else "save"
                if self._runtime is not None:
                    self._runtime.apply_preferences()
            else:
                self._failed_keys.update(keys)
                self._error_reason = "save"
        except ValueError:
            self._failed_keys.update(keys)
            self._error_reason = "validation"
            saved = False
        finally:
            self._applying = False
        self._refresh_save_status()
        self.refresh_runtime()
        return saved

    def preferences_applied(self, patch):
        """After Agent/history projection: acknowledge just the addressed values."""
        self._view_model = self._view_model.with_values(patch)
        self._baseline.update(deepcopy(patch))
        self._failed_keys.difference_update(patch)
        if not self._failed_keys:
            self._error_reason = ""
        if self._runtime is not None:
            self._runtime.apply_preferences()
        self._refresh_save_status()

    def load_config(self, _config_data=None):
        loaded = TraySettingsViewModel.load(self.settings_manager)
        draft = self.preference_values()
        pending = {key for key, value in draft.items() if value != self._baseline[key]} | self._failed_keys
        self.project_preferences({key: value for key, value in loaded.values.items() if key not in pending})
        self.refresh_runtime()

    def get_config(self):
        draft = self.preference_values()
        pending = {key for key, value in draft.items() if value != self._baseline[key]} | self._failed_keys
        if pending and not self._save_keys(pending):
            raise RuntimeError(self.save_error_label.text())
        return {}

    @user_settings_action
    def _retry_save(self):
        draft = self.preference_values()
        pending = {key for key, value in draft.items() if value != self._baseline[key]} | self._failed_keys
        return self._save_keys(pending) if pending else True

    def _discard_draft(self):
        # Reading dirty session values is never a receipt for a failed disk save.
        if self._error_reason != "save":
            self._failed_keys.clear()
            self._error_reason = ""
        self._view_model = TraySettingsViewModel.load(self.settings_manager)
        self._baseline = deepcopy(self._view_model.values)
        self._apply_view_model_to_widgets()

    @user_settings_action
    def _reset_preferences(self):
        defaults = TraySettingsViewModel.defaults().values
        self.project_preferences({key: defaults[key] for key in PAGE_PREFERENCE_KEYS}, update_baseline=False)
        return self._save_keys(PAGE_PREFERENCE_KEYS)

    @user_settings_action
    def _reset_menu(self):
        keys = ("tray.menu_profile", "tray.quick_actions")
        defaults = TraySettingsViewModel.defaults().values
        self.project_preferences({key: defaults[key] for key in keys}, update_baseline=False)
        return self._save_keys(keys)

    @user_settings_action
    def _move_quick_action(self, direction):
        row = self.quick_actions_list.currentRow()
        if row < 0:
            return
        item = self.quick_actions_list.item(row)
        key = item.data(Qt.ItemDataRole.UserRole)
        selected = self._quick_actions()
        if key not in selected:
            return
        index = selected.index(key)
        target = index + direction
        if 0 <= target < len(selected):
            selected[index], selected[target] = selected[target], selected[index]
            self._set_quick_actions(selected)
            self.quick_actions_list.setCurrentRow(target)
            self._save_keys(["tray.quick_actions"])

    def _refresh_save_status(self):
        if not hasattr(self, "save_error_label"):
            return
        messages = {
            "save": self.tr("Не удалось подтвердить сохранение на диск. Повторите сохранение; введённые значения сохранены в форме."),
            "conflict": self.tr("Настройки изменены в другом окне. Загрузите сохранённые значения перед повторным изменением."),
            "validation": self.tr("Проверьте значения: быстрых действий должно быть не больше шести, без повторов."),
        }
        self.save_error_label.setText(messages.get(self._error_reason, ""))
        self.save_error_label.setVisible(bool(self._error_reason))
        self.retry_save_button.setVisible(bool(self._failed_keys) and self._error_reason != "conflict")
        self.discard_button.setVisible(bool(self._failed_keys))
        self.recent_projects_spin.setEnabled(self.recent_projects_checkbox.isChecked())
        selected = self.notification_mode_combo.currentData() == "selected"
        for key, widget in self.setting_controls.items():
            if key.startswith("notifications.show_on_"):
                widget.setEnabled(selected)

    def set_runtime(self, runtime):
        if self._runtime is runtime:
            self.refresh_runtime()
            return
        if self._runtime is not None:
            self._runtime.state_changed.disconnect(self.refresh_runtime)
            self._runtime.preferences_changed.disconnect(self._external_preferences_changed)
        self._runtime = runtime
        if runtime is not None:
            runtime.state_changed.connect(self.refresh_runtime)
            runtime.preferences_changed.connect(self._external_preferences_changed)
        self.refresh_runtime()

    def _external_preferences_changed(self, *_args):
        if not self._applying:
            self.load_config()

    def _call_runtime(self, method, *args):
        if self._runtime is not None:
            result = getattr(self._runtime, method)(*args)
            self.refresh_runtime()
            return result

    def _set_login_startup(self, enabled):
        if self._runtime is not None:
            status = self._runtime.set_login_startup(enabled)
            self._project_login_status(status)

    def _project_login_status(self, status):
        with QSignalBlocker(self.login_startup_checkbox):
            self.login_startup_checkbox.setChecked(bool(status.get("enabled", False)))
        self.login_startup_checkbox.setEnabled(bool(status.get("supported", False)))
        error = status.get("error", "")
        if error:
            text = self.tr("Регистрация запуска: {error}").format(error=error)
        elif status.get("supported"):
            text = self.tr("Запуск при входе зарегистрирован") if status.get("enabled") else self.tr("Запуск при входе не зарегистрирован")
        else:
            text = self.tr("Запуск при входе недоступен в этой среде")
        self.login_status_label.setText(text)

    def refresh_runtime(self, *_args):
        available = self._runtime is not None
        snapshot = self._runtime.settings_snapshot() if available else {}
        availability = snapshot.get("quick_action_availability", {})
        quick_labels = self._quick_action_labels()
        with QSignalBlocker(self.quick_actions_list):
            for index in range(self.quick_actions_list.count()):
                item = self.quick_actions_list.item(index)
                key = item.data(Qt.ItemDataRole.UserRole)
                state = availability.get(key, {})
                unavailable = state.get("available") is False
                suffix = self.tr(" (недоступно)") if unavailable else ""
                item.setText(quick_labels[key] + suffix)
                item.setToolTip(str(state.get("reason", "")) if unavailable else "")
        yes, no = self.tr("доступен"), self.tr("недоступен")
        self.status_label.setText(self.tr("Трей: {tray}\nУведомления ОС: {messages}\nОкна: {window}\nЗахват: {recording}\nРежим программы: {mode}").format(
            tray=yes if snapshot.get("tray_available") else no,
            messages=yes if snapshot.get("messages_available") else no,
            window=snapshot.get("window_state", self.tr("нет данных")),
            recording=snapshot.get("recording_text", self.tr("нет данных")),
            mode=snapshot.get("program_mode", self.tr("нет данных")),
        ))
        error = snapshot.get("hotkey_error", "")
        self.hotkeys_status_label.setText(self.tr("Подключение к ОС: {state}{error}").format(state=snapshot.get("hotkey_state", self.tr("нет данных")), error=("\n" + str(error)) if error else ""))
        bindings = snapshot.get("hotkey_bindings", {})
        lines = []
        for key, value in bindings.items():
            if isinstance(value, dict):
                label, sequence = value.get("label", key), value.get("sequence", "")
            else:
                label, sequence = key, value
            lines.append(self.tr("{action}: {sequence}").format(action=label, sequence=sequence or self.tr("не назначено")))
        self.hotkey_bindings_label.setText("\n".join(lines) if lines else self.tr("Нет действующих глобальных назначений"))
        for button in (self.open_workspace_button, self.hotkeys_settings_button, self.preview_button):
            button.setEnabled(available)
        self.recover_hotkeys_button.setEnabled(available and bool(error))
        self.test_notification_button.setEnabled(available and bool(snapshot.get("messages_available")))
        self._project_login_status(self._runtime.login_startup_status() if available else {})
        for button in self._buttons:
            if button.objectName().startswith("trayRelated_"):
                button.setEnabled(available)

    def _show_menu_preview(self):
        if self._runtime is not None:
            self._preview_menu = self._runtime.build_menu_preview(self)
            self._preview_menu.aboutToHide.connect(self._preview_menu.deleteLater)
            self._preview_menu.popup(QCursor.pos())

    def retranslate_ui(self):
        if not hasattr(self, "setting_controls"):
            return
        self.windows_info.set_content(
            self.tr("Значок, окна и запуск"),
            self.tr("Основное действие одинаково для одиночного и двойного щелчка. Скрытие в трей сохраняет окно и запись. Закрытие последнего рабочего окна проходит обычную проверку выхода.")
            + "\n\n"
            + self.tr("Начальное представление применяется при следующем запуске. Если трей недоступен, Screph откроет доступное окно."),
        )
        for group, text in self._groups.items():
            group.setTitle(self.tr(text))
        for label, text in self._labels.items():
            label.setText(self.tr(text))
        for button, text in self._buttons.items():
            button.setText(self.tr(text))
            button.setAccessibleName(self.tr(text))
        for checkbox, text in self._checkbox_texts.items():
            checkbox.setText(self.tr(text))
            checkbox.setAccessibleName(self.tr(text))
        for combo, options in self._combo_texts.items():
            with QSignalBlocker(combo):
                for index, (_value, text) in enumerate(options):
                    combo.setItemText(index, self.tr(text))
        if self.quick_actions_list.count():
            labels = self._quick_action_labels()
            with QSignalBlocker(self.quick_actions_list):
                for index in range(self.quick_actions_list.count()):
                    item = self.quick_actions_list.item(index)
                    item.setText(labels[item.data(Qt.ItemDataRole.UserRole)])
        self.quick_actions_list.setAccessibleName(self.tr("Выбор и порядок быстрых действий"))
        self._refresh_save_status()
        self.refresh_runtime()
