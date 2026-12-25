"""Account sign-in card; blocking work stays in the existing Qt job controller."""

from __future__ import annotations

from ui_common.compact_icons import set_compact_icon
from ui_common.information_popover import InformationButton

from ui_common import notifications

import logging
import math
import time

from PySide6.QtCore import QEvent, QTimer, QUrl, Signal, Slot, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QGroupBox,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QToolButton,
)

from llm.core.chatgpt import ChatGPTState, get_chatgpt_service, close_chatgpt_services
from llm.core.errors import LLMError
from runtime.qt_jobs import QtJobController

logger = logging.getLogger(__name__)


class ChatGPTConnectionCard(QGroupBox):
    connection_changed = Signal()

    def __init__(self, settings_manager, parent=None, *, account_service=None, runtime_card=None) -> None:
        super().__init__(parent)
        self.setObjectName("llmChatGPTConnection")
        self._settings = settings_manager
        self._injected_service = account_service is not None
        self._service = account_service or get_chatgpt_service(settings_manager)
        self._state = self._service.snapshot
        self._error = ""
        self._jobs = QtJobController(self)
        self._jobs.finished.connect(self._finished)
        self._jobs.idle.connect(self._poll)
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._poll)
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.info_button = InformationButton(self)
        self.info_button.setObjectName("chatgptConnectionInformation")
        from .codex_account_profile import CodexAccountProfileWidget
        self.profile_card = CodexAccountProfileWidget(settings_manager, self)
        self.profile_card.profile_changed.connect(self._runtime_changed)
        self.status_label = QLabel(self)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        status_row = QHBoxLayout()
        status_row.setProperty("screph_keep_spread_row", True)
        status_row.addWidget(self.status_label, 1)
        status_row.addWidget(self.info_button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(status_row)
        self.limits_label = QLabel(self)
        self.limits_label.setObjectName("chatgptLimits")
        self.limits_label.setTextFormat(Qt.TextFormat.PlainText)
        self.limits_label.setWordWrap(True)
        self.login_button = QPushButton(self)
        self.device_button = QPushButton(self)
        self.refresh_button = QPushButton(self)
        self.logout_button = QPushButton(self)
        self.cancel_button = QPushButton(self)
        self.open_button = QPushButton(self)
        self.copy_button = QPushButton(self)
        self.usage_button = QPushButton(self)
        for button, name in (
            (self.login_button, "chatgptLogin"), (self.device_button, "chatgptDeviceLogin"),
            (self.refresh_button, "chatgptRefresh"), (self.logout_button, "chatgptLogout"),
            (self.cancel_button, "chatgptCancelLogin"), (self.open_button, "chatgptOpenLogin"),
            (self.copy_button, "chatgptCopyCode"),
            (self.usage_button, "chatgptUsage"),
        ):
            button.setObjectName(name)
        limits_row = QHBoxLayout()
        limits_row.setProperty("screph_keep_spread_row", True)
        limits_row.addWidget(self.limits_label, 1)
        limits_row.addWidget(self.refresh_button)
        limits_row.addWidget(self.usage_button)
        layout.addLayout(limits_row)
        for buttons in (
            (self.login_button, self.device_button, self.logout_button),
            (self.open_button, self.copy_button, self.cancel_button),
        ):
            row = QHBoxLayout()
            for button in buttons:
                row.addWidget(button)
            row.addStretch(1)
            layout.addLayout(row)
        action_order = (
            self.refresh_button, self.usage_button, self.login_button,
            self.device_button, self.logout_button, self.open_button,
            self.copy_button, self.cancel_button,
        )
        for previous, following in zip(action_order, action_order[1:]):
            self.setTabOrder(previous, following)
        self.profile_toggle = QToolButton(self)
        self.profile_toggle.setObjectName("chatgptAccountProfileToggle")
        self.profile_toggle.setCheckable(True)
        self.profile_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.profile_toggle.toggled.connect(self._expand_profile)
        layout.addWidget(self.profile_toggle)
        layout.addWidget(self.profile_card)
        self._expand_profile(False)
        self.login_button.clicked.connect(lambda: self._run("login"))
        self.device_button.clicked.connect(lambda: self._run("device"))
        self.refresh_button.clicked.connect(lambda: self._run("refresh"))
        self.logout_button.clicked.connect(lambda: self._run("logout"))
        self.cancel_button.clicked.connect(lambda: self._run("cancel"))
        self.open_button.clicked.connect(self._open_login)
        self.copy_button.clicked.connect(self._copy_code)
        self.usage_button.clicked.connect(self._open_usage)
        from runtime.dependencies.codex_widget import CodexRuntimeCard
        self.runtime_card = runtime_card if runtime_card is not None else CodexRuntimeCard(settings_manager, self)
        self.runtime_card.selection_changed.connect(self._runtime_changed)
        self.runtime_card.controller.changed.connect(self._render)
        self.runtime_card.controller.jobs.idle.connect(self._poll)
        if runtime_card is None:
            layout.addWidget(self.runtime_card)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(close_chatgpt_services)
        self.retranslate_ui()

    @property
    def account_state(self) -> ChatGPTState:
        return self._service.snapshot

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._timer.start()
        self._poll()

    def hideEvent(self, event) -> None:
        # Login remains owned by the account service while another settings page is shown.
        self._timer.stop()
        super().hideEvent(event)

    @Slot()
    def _poll(self) -> None:
        if self.runtime_card.controller.jobs.is_running:
            return
        if not self._injected_service and not self._jobs.is_running:
            self._service = get_chatgpt_service(self._settings)
        state = self._service.snapshot
        if state != self._state:
            self._state = state
            self._render()
            self.connection_changed.emit()
        # The countdown changes even when no new account snapshot arrives.
        # Rendering cached limits must not trigger a network request.
        self._render_limits()
        discovery = self.runtime_card.controller.discovery
        installation = discovery.installation if discovery else None
        selected = (installation and installation.executable == self._service.executable
                    and not self._service.runtime_error)
        needs_refresh = state.refresh_needed or (state.status == "unchecked" and (selected or self._injected_service))
        if needs_refresh and not self._jobs.is_running and self.isVisible():
            self._run("refresh")

    def _run(self, operation: str) -> None:
        if self._jobs.is_running or self.runtime_card.controller.jobs.is_running:
            logger.info("ChatGPT account operation blocked: operation=%s reason=busy", operation)
            self._render()
            return
        service = self._service
        discovery = self.runtime_card.controller.discovery
        installation = discovery.installation if discovery else None
        settings = self._settings
        injected_service = self._injected_service

        def execute(_request, token):
            account_service = service
            cancelled = lambda: token.is_cancelled
            try:
                if operation in {"login", "device"}:
                    if not injected_service:
                        from runtime.dependencies.codex import CodexRuntimeError
                        from runtime.dependencies.codex_discovery import activate_installation
                        try:
                            if installation is None:
                                raise CodexRuntimeError("Find or install Codex before signing in.")
                            activate_installation(settings, installation, checkpoint=token.checkpoint)
                        except CodexRuntimeError as exc:
                            raise LLMError(str(exc), code=exc.code) from exc
                        account_service = get_chatgpt_service(settings)
                    state = account_service.start_login(device=operation == "device", cancelled=cancelled)
                elif operation == "logout":
                    state = account_service.logout(cancelled=cancelled)
                elif operation == "cancel":
                    state = account_service.cancel_login(cancelled=cancelled)
                else:
                    state = account_service.refresh(cancelled=cancelled)
                return {"state": state, "error": ""}
            except LLMError as exc:
                return {"state": account_service.snapshot, "error": exc.code}

        self._error = ""
        logger.info("ChatGPT account operation started: operation=%s", operation)
        self._jobs.start(operation, execute, timeout_seconds=60)
        self._render()

    @Slot(object)
    def _finished(self, result) -> None:
        if not self._injected_service:
            self._service = get_chatgpt_service(self._settings)
        if result.ok:
            self._state = result.value["state"]
            self._error = result.value["error"]
        else:
            self._error = "operation_failed"
        error = self._error or self._state.error_code
        if error:
            logger.warning("ChatGPT account operation failed: operation=%s code=%s", result.request.operation, error)
        else:
            logger.info("ChatGPT account operation completed: operation=%s status=%s",
                        result.request.operation, self._state.status)
        self._render()
        self.runtime_card.controller.changed.emit()
        self.connection_changed.emit()
        if result.request.operation in {"login", "device"}:
            if error:
                notifications.warning(self, self.tr("Войти в ChatGPT"), self._error_message(error))
            elif self._state.login_url:
                self._open_login()

    @Slot()
    def _open_login(self) -> None:
        if not self._state.login_url:
            return
        if not QDesktopServices.openUrl(QUrl(self._state.login_url)):
            self._error = "browser_failed"
            logger.warning("ChatGPT sign-in browser launch failed: code=browser_failed")
            self._render()
            notifications.warning(self, self.tr("Войти в ChatGPT"), self._error_message(self._error))
        else:
            logger.info("ChatGPT sign-in browser opened")
            if self._error == "browser_failed":
                self._error = ""
                self._render()

    @Slot()
    def _open_usage(self) -> None:
        if not QDesktopServices.openUrl(QUrl("https://chatgpt.com/codex/settings/usage")):
            notifications.warning(self, self.tr("Лимиты и кредиты"), self.tr("Не удалось открыть страницу лимитов в браузере."))

    @Slot()
    def _copy_code(self) -> None:
        QApplication.clipboard().setText(self._state.user_code)

    @Slot()
    def _runtime_changed(self) -> None:
        self._service = get_chatgpt_service(self._settings)
        self._state = self._service.snapshot
        self._error = ""
        self._render()
        if self.isVisible():
            self._run("refresh")

    @Slot(bool)
    def _expand_profile(self, expanded: bool) -> None:
        self.profile_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.profile_card.setVisible(expanded)

    def retranslate_ui(self) -> None:
        self.setTitle(self.tr("ChatGPT / Codex — вход в аккаунт"))
        self.info_button.set_content(self.tr("О подключении ChatGPT и Codex"), self.tr(
            "Используйте доступные модели и лимиты вашего аккаунта ChatGPT. "
            "Вход выполняется в браузере. Параметры API temperature/max_tokens здесь не применяются."
        ))
        self.login_button.setText(self.tr("Войти в ChatGPT"))
        self.device_button.setText(self.tr("Войти по коду"))
        self.profile_toggle.setText(self.tr("Профиль и каталог аккаунта"))
        self.profile_toggle.setAccessibleName(self.profile_toggle.text())
        set_compact_icon(self.refresh_button, self.tr("Обновить модели и лимиты"), glyph="refresh")
        self.logout_button.setText(self.tr("Выйти"))
        self.cancel_button.setText(self.tr("Отменить вход"))
        self.open_button.setText(self.tr("Открыть страницу входа"))
        set_compact_icon(self.copy_button, self.tr("Копировать код авторизации"), glyph="copy")
        self.usage_button.setText(self.tr("Лимиты и кредиты"))
        self.usage_button.setToolTip(self.tr(
            "Открыть настройки использования ChatGPT. Убедитесь, что в браузере выбран тот же аккаунт, что и в Screph."
        ))
        self._render()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def _error_message(self, error: str) -> str:
        if error in {"shared_profile_tools_unavailable", "shared_profile_tools_conflict"}:
            return self.tr("Не удалось ограничить инструменты общего профиля для запроса Screph. Используйте отдельный профиль или Codex Desktop.")
        if error in {"account_profile_unavailable", "invalid_account_profile"}:
            return self.tr("Проверьте выбранный каталог аккаунта Codex. Он должен существовать и иметь абсолютный путь.")
        if error == "runtime_disabled":
            return self.tr("Codex отключён.") + " " + self._runtime_repair_message()
        if error == "runtime_unavailable":
            return self._runtime_repair_message()
        if error == "runtime_busy":
            return self.tr("Дождитесь завершения подготовки Codex и повторите вход.")
        if error == "runtime_incompatible":
            return self.tr("Выбранный файл Codex нельзя использовать.") + " " + self._runtime_repair_message()
        if error == "browser_failed":
            return self.tr("Не удалось открыть браузер. Повторите открытие страницы входа.")
        return self.tr("Ошибка подключения: {code}. Проверьте Codex и повторите вход.").format(code=error)

    def _runtime_repair_message(self) -> str:
        if "local" in self.runtime_card.available_sources:
            return self.tr("Скачайте рекомендуемую версию или выберите установленный файл в карточке Codex CLI для Screph.")
        return self.tr("Выберите установленный исполняемый файл в карточке Codex CLI для Screph.")

    @Slot()
    def _render(self) -> None:
        state = self._state
        runtime_busy = self.runtime_card.controller.jobs.is_running
        busy = self._jobs.is_running or runtime_busy
        discovery = self.runtime_card.controller.discovery
        available = bool(discovery and discovery.installation)
        pending = state.status == "login_pending"
        self.profile_card.setEnabled(not busy and not pending)
        self.login_button.setEnabled(available and not busy and not pending and not state.authenticated)
        self.device_button.setEnabled(self.login_button.isEnabled())
        self.logout_button.setEnabled(not busy and state.authenticated)
        self.refresh_button.setEnabled(available and not busy and not pending)
        self.cancel_button.setVisible(pending)
        self.cancel_button.setEnabled(not busy)
        self.open_button.setVisible(bool(state.login_url))
        self.copy_button.setVisible(bool(state.user_code))
        if runtime_busy:
            status = self.tr("Подготовка Codex…")
        elif busy:
            status = self.tr("Подключение…")
        elif state.authenticated:
            status = self.tr("{email} · {plan} · доступно моделей: {count}").format(
                email=state.email, plan=state.plan, count=len(state.models))
        elif pending:
            status = self.tr("Завершите вход в браузере. Код: {code}").format(code=state.user_code or "—")
        elif not available:
            status = self.tr("Для входа нужен Codex.") + " " + self._runtime_repair_message()
        else:
            status = self.tr("Вход в ChatGPT не выполнен.")
        error = self._error or state.error_code
        if error:
            status += "\n" + self._error_message(error)
        self.status_label.setText(status)
        self._render_limits()

    def _duration(self, minutes: int) -> str:
        days, remainder = divmod(minutes, 1440)
        hours, minutes = divmod(remainder, 60)
        if days:
            return self.tr("{days} д. {hours} ч {minutes} мин").format(days=days, hours=hours, minutes=minutes)
        if hours:
            return self.tr("{hours} ч {minutes} мин").format(hours=hours, minutes=minutes)
        return self.tr("{minutes} мин").format(minutes=minutes)

    def _render_limits(self) -> None:
        state = self._state
        now = time.time()
        lines = []
        for limit in state.limits:
            window = self._duration(limit.window_minutes) if limit.window_minutes else self.tr("период неизвестен")
            if limit.resets_at is None:
                reset = self.tr("время до сброса неизвестно")
            elif limit.resets_at <= now:
                # A timestamp passing is not evidence of refreshed server quota.
                reset = self.tr("срок сброса наступил — обновите лимиты")
            elif limit.resets_at - now < 60:
                reset = self.tr("до сброса менее минуты")
            else:
                reset = self.tr("до сброса {duration}").format(
                    duration=self._duration(math.ceil((limit.resets_at - now) / 60)))
            lines.append(self.tr("{name} · {window}: осталось {percent}% · {reset}").format(
                name=limit.name, window=window, percent=f"{min(100, max(0, 100 - limit.used_percent)):g}", reset=reset))
        if state.authenticated and (not lines or state.limits_error):
            lines.append(self.tr("Данные о лимитах пока недоступны."))
        credit = state.credit_usage
        if state.authenticated and credit.has_credits is not None:
            if credit.unlimited:
                lines.append(self.tr("Кредиты: без ограничения."))
            elif credit.balance is not None:
                lines.append(self.tr("Кредиты: {balance}.").format(balance=credit.balance))
            else:
                lines.append(self.tr("Кредиты доступны.") if credit.has_credits else self.tr("Доступных кредитов нет."))
            if state.usage_source == "credits":
                lines.append(self.tr("Включённое использование недоступно; можно продолжить за кредиты."))
            elif credit.spend_control_reached is True:
                lines.append(self.tr("Достигнуто ограничение расходов аккаунта."))
        text = "\n".join(lines)
        if text != self.limits_label.text():
            self.limits_label.setText(text)
