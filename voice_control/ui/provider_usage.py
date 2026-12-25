"""Compact provider usage in voice settings and its detailed dialog.

Only locally captured audio time is available for most providers. Cached
ChatGPT account limits are shown separately from these local counters.
"""

from __future__ import annotations

from datetime import datetime
import time

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from voice_control.provider_usage import ProviderUsage, ProviderUsageStore



def _duration(seconds: float) -> str:
    seconds = max(0, round(seconds))
    if seconds < 60:
        return QCoreApplication.translate('VoiceProviderUsage', "{count} с").format(count=seconds)
    minutes = round(seconds / 60)
    if minutes < 60:
        return QCoreApplication.translate('VoiceProviderUsage', "{count} мин").format(count=minutes)
    hours, minutes = divmod(minutes, 60)
    return QCoreApplication.translate('VoiceProviderUsage', "{hours} ч {minutes} мин").format(hours=hours, minutes=minutes)


def _plain_label(text: str, parent=None) -> QLabel:
    label = QLabel(text, parent)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class ProviderUsageControl:
    """Formats cached/local usage without fetching provider data over network."""

    def __init__(
        self,
        combo: QComboBox,
        details_button: QPushButton,
        settings_manager,
        *,
        store: ProviderUsageStore | None = None,
    ) -> None:
        self.combo = combo
        self.details_button = details_button
        self.settings_manager = settings_manager
        self.store = store or ProviderUsageStore()
        self._provider_names: dict[str, str] = {}
        self._usages: dict[str, ProviderUsage] | None = None
        self._account_limits = ()
        details_button.clicked.connect(self.open_details)

    def refresh(self, provider_names: dict[str, str], *, read_account: bool = True) -> None:
        self._provider_names = provider_names
        try:
            self._usages = self.store.read_all()
        except (OSError, ValueError, TypeError):
            self._usages = None
        if read_account:
            self._account_limits = self._cached_chatgpt_limits()
        for provider_id, name in provider_names.items():
            index = self.combo.findData(provider_id)
            if index < 0:
                continue
            self.combo.setItemText(
                index,
                QCoreApplication.translate('VoiceProviderUsage', "{name} · {usage}").format(
                    name=name, usage=self._compact_usage(provider_id),
                ),
            )
        self.refresh_selected()

    def refresh_selected(self) -> None:
        provider_id = str(self.combo.currentData() or "")
        self.details_button.setText(
            QCoreApplication.translate('VoiceProviderUsage', "{usage}  ›").format(
                usage=self._compact_usage(provider_id),
            )
        )
        self.details_button.setAccessibleName(
            QCoreApplication.translate('VoiceProviderUsage', "Подробная статистика использования выбранного распознавателя")
        )
        self.details_button.setToolTip(
            QCoreApplication.translate('VoiceProviderUsage', "Показать подробную статистику выбранного распознавателя")
        )

    def _compact_usage(self, provider_id: str) -> str:
        if provider_id == "chatgpt" and self._account_limits:
            used = max(limit.used_percent for limit in self._account_limits)
            return QCoreApplication.translate('VoiceProviderUsage', "{percent:g}% лимита аккаунта").format(percent=used)
        if self._usages is None:
            return QCoreApplication.translate('VoiceProviderUsage', "нет статистики")
        usage = self._usages.get(provider_id, ProviderUsage())
        return QCoreApplication.translate('VoiceProviderUsage', "{duration} распознано").format(
            duration=_duration(usage.audio_seconds),
        )

    def _cached_chatgpt_limits(self):
        try:
            from llm.core.chatgpt import get_chatgpt_service
            from voice_control.screph_integration.settings_adapter import (
                ensure_screph_voice_settings_adapter,
            )

            backend = ensure_screph_voice_settings_adapter(
                self.settings_manager
            ).backend
            return get_chatgpt_service(backend).snapshot.limits
        except (ImportError, OSError, RuntimeError, ValueError, TypeError):
            return ()

    def open_details(self) -> None:
        # Re-read only when requested; the account service snapshot is cached.
        self.refresh(self._provider_names)
        provider_id = str(self.combo.currentData() or "")
        ProviderUsageDialog(
            provider_id=provider_id,
            provider_name=self._provider_names.get(provider_id, provider_id),
            usage=(self._usages or {}).get(provider_id, ProviderUsage()),
            local_data_available=self._usages is not None,
            account_limits=self._account_limits if provider_id == "chatgpt" else (),
            max_duration_seconds=self._max_duration(provider_id),
            parent=self.combo.window(),
        ).exec()

    def _max_duration(self, provider_id: str) -> int | None:
        if not provider_id:
            return None
        try:
            configured = int(self.settings_manager.get_setting(
                f"voice_recognition.{provider_id}.max_duration", 300
            ))
            return min(300, configured) if provider_id == "yandex" else configured
        except (AttributeError, TypeError, ValueError):
            return None


class ProviderUsageDialog(QDialog):
    def __init__(
        self,
        *,
        provider_id: str,
        provider_name: str,
        usage: ProviderUsage,
        local_data_available: bool,
        account_limits: tuple,
        max_duration_seconds: int | None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("voiceProviderUsageDialog")
        self.setWindowTitle(QCoreApplication.translate('VoiceProviderUsage', "Использование: {name}").format(name=provider_name))
        self.setMinimumWidth(430)
        layout = QVBoxLayout(self)

        local_group = QGroupBox(QCoreApplication.translate('VoiceProviderUsage', "На этом устройстве"), self)
        local_form = QFormLayout(local_group)
        if local_data_available:
            local_form.addRow(QCoreApplication.translate('VoiceProviderUsage', "Записано аудио:"), _plain_label(_duration(usage.audio_seconds)))
            local_form.addRow(QCoreApplication.translate('VoiceProviderUsage', "Сеансов распознавания:"), _plain_label(str(usage.sessions)))
            local_form.addRow(QCoreApplication.translate('VoiceProviderUsage', "Успешно / ошибки / отмены:"), _plain_label(
                f"{usage.completed} / {usage.failed} / {usage.cancelled}"
            ))
            if usage.last_at is not None:
                local_form.addRow(QCoreApplication.translate('VoiceProviderUsage', "Последний сеанс распознавания:"), _plain_label(
                    datetime.fromtimestamp(usage.last_at).strftime("%d.%m.%Y %H:%M")
                ))
        else:
            local_form.addRow(_plain_label(QCoreApplication.translate('VoiceProviderUsage', "Не удалось прочитать локальную статистику.")))
        if max_duration_seconds is not None:
            local_form.addRow(QCoreApplication.translate('VoiceProviderUsage', "Лимит одной записи:"), _plain_label(_duration(max_duration_seconds)))
        layout.addWidget(local_group)
        layout.addWidget(_plain_label(QCoreApplication.translate('VoiceProviderUsage',
            "Время аудио подсчитано Screph на этом устройстве. Это не расход средств и не квота сервиса."
        )))

        quota_group = QGroupBox(QCoreApplication.translate('VoiceProviderUsage', "Лимиты поставщика распознавания"), self)
        quota_layout = QVBoxLayout(quota_group)
        if provider_id == "chatgpt":
            quota_layout.addWidget(_plain_label(QCoreApplication.translate('VoiceProviderUsage',
                "Показано последнее полученное состояние всего аккаунта ChatGPT, "
                "включая другие сценарии использования. Данные могут устареть."
            )))
            if account_limits:
                now = time.time()
                for limit in account_limits:
                    window = _duration(limit.window_minutes * 60) if limit.window_minutes else QCoreApplication.translate('VoiceProviderUsage', "период неизвестен")
                    if limit.resets_at is None:
                        reset = QCoreApplication.translate('VoiceProviderUsage', "сброс неизвестен")
                    elif limit.resets_at <= now:
                        reset = QCoreApplication.translate('VoiceProviderUsage', "срок сброса прошёл; обновите данные аккаунта")
                    else:
                        reset = datetime.fromtimestamp(limit.resets_at).strftime("%d.%m.%Y %H:%M")
                    quota_layout.addWidget(_plain_label(
                        QCoreApplication.translate('VoiceProviderUsage', "{name} ({window}): использовано {used:g}%, осталось {remaining:g}%; сброс: {reset}").format(
                            name=limit.name,
                            window=window,
                            used=limit.used_percent,
                            remaining=max(0, 100 - limit.used_percent),
                            reset=reset,
                        )
                    ))
            else:
                quota_layout.addWidget(_plain_label(QCoreApplication.translate('VoiceProviderUsage',
                    "Данные о лимитах аккаунта пока недоступны. Обновите подключение ChatGPT в карточке ниже."
                )))
        else:
            quota_layout.addWidget(_plain_label(QCoreApplication.translate('VoiceProviderUsage',
                "Поставщик распознавания не передаёт Screph сведения о расходе квоты. Проверьте её в кабинете поставщика."
            )))
        layout.addWidget(quota_group)

        if provider_id == "openai":
            self._add_litellm_history(layout)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _add_litellm_history(self, layout: QVBoxLayout) -> None:
        from voice_control.utils.litellm_transcription_usage import (
            LiteLLMTranscriptionUsageStore,
        )

        try:
            summary = LiteLLMTranscriptionUsageStore().summarize()
        except OSError:
            return
        if not summary.event_count:
            return
        group = QGroupBox(QCoreApplication.translate('VoiceProviderUsage', "Журнал LiteLLM на этом устройстве"), self)
        form = QFormLayout(group)
        form.addRow(QCoreApplication.translate('VoiceProviderUsage', "Запросов:"), _plain_label(str(summary.event_count)))
        form.addRow(QCoreApplication.translate('VoiceProviderUsage', "Аудио:"), _plain_label(_duration(summary.duration_seconds)))
        form.addRow(QCoreApplication.translate('VoiceProviderUsage', "Ошибок:"), _plain_label(str(summary.error_count)))
        if summary.total_tokens:
            form.addRow(QCoreApplication.translate('VoiceProviderUsage', "Токенов:"), _plain_label(str(summary.total_tokens)))
        if summary.cost_event_count:
            form.addRow(QCoreApplication.translate('VoiceProviderUsage', "Оценка стоимости:"), _plain_label(f"${summary.cost_usd:.4f}"))
        layout.addWidget(group)
