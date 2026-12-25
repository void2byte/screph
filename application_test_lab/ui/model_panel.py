"""Separate test-only model limits and safe usage display."""

from dataclasses import asdict
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QFormLayout, QGroupBox, QLabel, QSpinBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from ..model_budget import ModelLimits


class ModelLimitsEditor(QGroupBox):
    limits_changed = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.editors = {}
        self._loading = False
        form = QFormLayout(self)
        limits = ModelLimits()
        self.disable_spending_limits = QCheckBox(self)
        self.disable_spending_limits.setObjectName("testModelLimitsDisabled")
        self.disable_spending_limits.setChecked(not limits.enabled)
        form.addRow(self.disable_spending_limits)
        for key, bounds in (
            ("total_tokens", (0, 2_147_483_647)),
            ("output_tokens", (0, 2_147_483_647)),
            ("requests", (1, 10_000)),
            ("request_seconds", (10, 3_600)),
            ("native_request_seconds", (10, 7_200)),
            ("audio_seconds", (3, 60)),
            ("window_tokens", (0, 2_147_483_647)),
            ("daily_tokens", (0, 2_147_483_647)),
            ("window_seconds", (1, 86_400)),
        ):
            editor = QSpinBox(self)
            editor.setObjectName(f"testModelLimit_{key}")
            editor.setRange(*bounds)
            if key in {"total_tokens", "output_tokens", "window_tokens", "daily_tokens"}:
                editor.setSpecialValueText(self.tr("Без локального лимита"))
            editor.setValue(getattr(limits, key))
            editor.valueChanged.connect(self._emit_limits_changed)
            self.editors[key] = editor
            form.addRow(QLabel(self), editor)
        self.disable_spending_limits.toggled.connect(self._apply_spending_limits_state)
        self.disable_spending_limits.toggled.connect(self._emit_limits_changed)
        self.help = QLabel(self)
        self.help.setObjectName("testModelLimitHelp")
        self.help.setWordWrap(True)
        form.addRow(self.help)
        self.retranslate_ui()
        self._apply_spending_limits_state(self.disable_spending_limits.isChecked())

    def retranslate_ui(self):
        self.setTitle(self.tr("Локальные лимиты моделей"))
        labels = {
            "total_tokens": self.tr("Всего токенов"),
            "output_tokens": self.tr("Токенов на ответ"),
            "requests": self.tr("Запросов, включая речь"),
            "request_seconds": self.tr("Секунд на запрос"),
            "native_request_seconds": self.tr("Секунд на задачу агента"),
            "audio_seconds": self.tr("Секунд аудио на сессию"),
            "window_tokens": self.tr("Токенов в скользящем окне"),
            "daily_tokens": self.tr("Фактических токенов за день"),
            "window_seconds": self.tr("Секунд скользящего окна"),
        }
        for key, label in labels.items():
            self.layout().labelForField(self.editors[key]).setText(label)
            if key in {"total_tokens", "output_tokens", "window_tokens", "daily_tokens"}:
                self.editors[key].setSpecialValueText(self.tr("Без локального лимита"))
        self.disable_spending_limits.setText(self.tr("Полностью отключить локальные лимиты расхода"))
        self.help.setText(self.tr("Скользящее окно учитывает подтверждённые и зарезервированные токены за указанный интервал. Ноль отключает его локальный потолок. Полное отключение сохраняет технические тайм-ауты и ограничение длительности аудио."))
        self.help.setText(self.help.text() + " " + self.tr("Суточный счётчик учитывает только фактический расход и обнуляется в полночь по местному времени. Расход сохраняется между запусками лаборатории."))

    def limits(self):
        values = {key: editor.value() for key, editor in self.editors.items()}
        values["enabled"] = not self.disable_spending_limits.isChecked()
        return ModelLimits(**values).validated()

    def load(self, limits):
        self._loading = True
        try:
            self.disable_spending_limits.setChecked(not limits.enabled)
            for key, value in asdict(limits).items():
                if key in self.editors:
                    self.editors[key].setValue(value)
        finally:
            self._loading = False
        self._apply_spending_limits_state(self.disable_spending_limits.isChecked())

    def _apply_spending_limits_state(self, disabled: bool) -> None:
        for key in ("total_tokens", "output_tokens", "requests", "window_tokens", "window_seconds", "daily_tokens"):
            self.editors[key].setEnabled(not disabled)

    def _emit_limits_changed(self, _value=None) -> None:
        if not self._loading:
            try:
                limits = self.limits()
            except ValueError:
                # Intermediate edits may temporarily put output above total;
                # validate on submission without raising through a Qt signal.
                return
            self.limits_changed.emit(limits)


class ModelUsagePanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self.summary = QLabel(self)
        self.summary.setWordWrap(True)
        self.note = QLabel(self)
        self.note.setWordWrap(True)
        self.account = QLabel(self)
        self.account.setWordWrap(True)
        self.table = QTreeWidget(self)
        self.table.setObjectName("testModelUsage")
        self.table.setRootIsDecorated(False)
        layout.addWidget(self.summary)
        layout.addWidget(self.account)
        layout.addWidget(self.table)
        layout.addWidget(self.note)
        self.usage = {}
        self.retranslate_ui()

    def retranslate_ui(self):
        self.table.setHeaderLabels([self.tr("Подключение"), self.tr("Модель"), self.tr("Вход"),
                                   self.tr("Выход"), self.tr("Учтено"), self.tr("Учёт"), self.tr("Статус")])
        self.note.setText(self.tr("API и локальные модели: лимит ответа и запрет повторов. ChatGPT: прерывание по доступным данным о расходе, объёму ответа и времени. Речь ограничена длительностью. Оценка не является счётом провайдера или остатком квоты аккаунта."))
        self.update_usage(self.usage)

    def update_usage(self, usage):
        self.usage = dict(usage)
        self.table.clear()
        for row in usage.get("records", []):
            values = [str(row.get(key, "")) for key in
                ("channel", "model", "prompt_tokens", "completion_tokens", "charged_tokens", "usage_status", "status")]
            values[0] = {"local": self.tr("Локальная"), "api": "API", "chatgpt": "ChatGPT"}.get(values[0], values[0])
            values[5] = {"reported": self.tr("Данные провайдера"), "estimated": self.tr("Оценка / резерв"),
                         "audio-unavailable": self.tr("Токены речи недоступны")}.get(values[5], values[5])
            values[6] = {"running": self.tr("Выполняется"), "completed": self.tr("Завершён"),
                         "interrupted": self.tr("Прерван"), "finished": self.tr("Завершён")}.get(values[6], values[6])
            QTreeWidgetItem(self.table, values)
        limits = usage.get("limits") or {}
        account = usage.get("chatgpt_limits") or []
        self.account.setText(self.tr("Лимиты ChatGPT: {limits}").format(limits="; ".join(
            self.tr("{name}: использовано {percent}% за {minutes} мин").format(
                name=row["name"], percent=row["used_percent"], minutes=row["window_minutes"])
            for row in account) or self.tr("недоступны")))
        spending_limits_enabled = limits.get("enabled", True)
        token_limit = limits.get("total_tokens", 0)
        rolling = usage.get("rolling") or {}
        rolling_limit = rolling.get("limit_tokens", 0)
        if spending_limits_enabled:
            rolling_note = self.tr("Скользящее окно: {tokens}/{limit} токенов за {seconds} с.").format(
                tokens=rolling.get("tokens", 0),
                limit=rolling_limit or self.tr("без локального лимита"),
                seconds=rolling.get("seconds", 0),
            )
        else:
            rolling_note = self.tr("Локальные лимиты расхода отключены.")
        if rolling.get("ceilings_removed", False):
            rolling_note += " " + self.tr("Потолки локальных лимитов сняты до конца запуска.")
        daily = usage.get("daily") or {}
        if daily:
            rolling_note += " " + self.tr("За {date}: {tokens}/{limit} фактических токенов.").format(
                date=daily.get("date", ""), tokens=daily.get("tokens", 0),
                limit=daily.get("limit_tokens") or self.tr("без локального лимита"))
        self.summary.setText(self.tr("Запросы: {requests}/{max_requests}. Токены: подтверждено {actual}, учтено с резервом {charged}/{limit}. {reason}\n{rolling}").format(
            requests=usage.get("requests", 0), max_requests=limits.get("requests", "—"),
            actual=usage.get("actual_tokens", 0), charged=usage.get("charged_tokens", 0),
            limit=token_limit or self.tr("без локального лимита"), reason=usage.get("stopped", ""),
            rolling=rolling_note))
