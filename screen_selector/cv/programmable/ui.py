"""Shared settings widget for programmable CV operations."""

from __future__ import annotations

from copy import deepcopy
from functools import partial
import hashlib
import json
from typing import Any
import weakref

from PySide6.QtCore import QEvent, QSignalBlocker, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QPlainTextEdit, QVBoxLayout, QWidget,
    QSpinBox,
)

from llm.ui.role_model_selector import RoleLlmModelSelector
from runtime.qt_jobs import JobStatus
from ui_common.agent_dialogs import mark_human_only

from .editor_dialog import CodeMethodEditorDialog
from .ui_ports import ContractPortMatrix
from .contracts import AI_INPUT_KINDS, AI_OUTPUT_KINDS, KINDS
from .ui_jobs import CodeGenerationJob
from .voice_input import VoiceTranscriptController


def _shutdown_destroyed_widget(widget_ref, *_args) -> None:
    widget = widget_ref()
    if widget is not None:
        widget.shutdown()


class ProgrammableOperationSettingsWidget(QWidget):
    """Editable, local draft for one programmable CV operation configuration."""

    params_changed = Signal(dict)
    save_requested = Signal(str, dict)

    def __init__(self, operation_type: str, params: dict, *, panel=None, parent=None,
                 wide_layout=False) -> None:
        super().__init__(parent or panel)
        if operation_type not in {"python_code", "ai_request"}:
            raise ValueError("Unsupported programmable method type")
        self._operation_type = operation_type
        self._wide_layout = wide_layout
        self._panel = panel
        self._params = self._default_params(params)
        self._closed = False
        self._loading = False
        self._ports_edited = False
        self._source_editors = []
        self.setObjectName(f"cvProgrammableSettings_{operation_type}")
        self.destroyed.connect(partial(_shutdown_destroyed_widget, weakref.ref(self)))
        self._build_ui()
        self._load_params()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)
        self._form = QFormLayout()
        self._form.setContentsMargins(0, 0, 0, 0)
        self._form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        root.addLayout(self._form)

        self.title_edit = QLineEdit(self)
        self.title_edit.setObjectName("cvProgrammableTitle")
        self.instruction_edit = QPlainTextEdit(self)
        self.instruction_edit.setObjectName("cvProgrammableInstruction")
        self.instruction_edit.setMinimumHeight(90)
        if self._wide_layout:
            metrics = self.instruction_edit.fontMetrics()
            padding = 2 * (self.instruction_edit.frameWidth()
                           + self.instruction_edit.document().documentMargin())
            self.instruction_edit.setMinimumHeight(round(3 * metrics.lineSpacing() + padding))
            self.instruction_edit.setMaximumHeight(round(5 * metrics.lineSpacing() + padding))
        self.instruction_edit.setPlaceholderText(self._instruction_placeholder())
        self._form.addRow(self.tr("Название"), self.title_edit)
        self._form.addRow(self._instruction_label(), self.instruction_edit)

        self.input_ports = ContractPortMatrix(
            kinds=KINDS if self._operation_type == "python_code" else AI_INPUT_KINDS,
            inputs=True, allow_lists=self._operation_type == "python_code", parent=self,
        )
        self.output_ports = ContractPortMatrix(
            kinds=KINDS if self._operation_type == "python_code" else AI_OUTPUT_KINDS, inputs=False, parent=self,
        )
        if self._wide_layout:
            ports = QWidget(self)
            port_layout = QHBoxLayout(ports)
            port_layout.setContentsMargins(0, 0, 0, 0)
            port_layout.addWidget(self.input_ports, 1)
            port_layout.addWidget(self.output_ports, 1)
            self._form.addRow(ports)
        else:
            self._form.addRow(self.tr("Входы и выходы"), self.input_ports)
            self._form.addRow("", self.output_ports)

        self.model_selector = RoleLlmModelSelector(
            self, role="codegen" if self._operation_type == "python_code" else "agent",
            settings_manager=self._settings_manager(),
            empty_label=self.tr("Модель не выбрана"), disable_when_empty=True,
            tooltip=self.tr("Выбор сохраняется только в этой операции."),
        )
        self.model_selector.setObjectName("cvProgrammableModelSelector")
        self.model_selector.set_local_selection((
            str(self._params.get("profile_id") or ""), str(self._params.get("model_id") or ""),
        ))
        self._form.addRow(self.tr("Модель"), self.model_selector)

        self.timeout_seconds = QDoubleSpinBox(self)
        self.timeout_seconds.setObjectName("cvProgrammableTimeoutSeconds")
        self.timeout_seconds.setRange(
            0.1 if self._operation_type == "python_code" else 1.0,
            300.0,
        )
        self.timeout_seconds.setDecimals(1)
        self.timeout_seconds.setSuffix(self.tr(" с"))
        self.memory_limit = QSpinBox(self)
        self.memory_limit.setObjectName("cvProgrammableMemoryLimit")
        self.memory_limit.setRange(128, 8192)
        self.memory_limit.setSuffix(self.tr(" МБ"))
        self._form.addRow(self.tr("Лимит времени"), self.timeout_seconds)
        if self._operation_type == "python_code":
            self._form.addRow(self.tr("Лимит памяти"), self.memory_limit)

        if self._operation_type == "python_code":
            buttons = QWidget(self)
            row = QHBoxLayout(buttons)
            row.setContentsMargins(0, 0, 0, 0)
            self.edit_source_button = QPushButton(self.tr("Открыть код"), buttons)
            self.edit_source_button.setObjectName("cvProgrammableEditSource")
            self.generate_button = QPushButton(self.tr("Сгенерировать код"), buttons)
            self.generate_button.setObjectName("cvProgrammableGenerate")
            self.cancel_generate_button = QPushButton(self.tr("Отменить"), buttons)
            self.cancel_generate_button.setObjectName("cvProgrammableCancelGenerate")
            self.cancel_generate_button.hide()
            row.addWidget(self.edit_source_button)
            row.addWidget(self.generate_button)
            row.addWidget(self.cancel_generate_button)
            self._form.addRow(self.tr("Код"), buttons)
            self.edit_source_button.clicked.connect(self._open_editor)
            self.generate_button.clicked.connect(self._generate)
            self.cancel_generate_button.clicked.connect(self._cancel_generation)
            self._generation = CodeGenerationJob(self)
            self._generation.finished.connect(self._on_generation_finished)
        else:
            self._generation = None

        self.allow_upload = QCheckBox(self.tr("Разрешить отправку изображений и масок модели"), self)
        self.allow_upload.setObjectName("cvProgrammableAllowImageUpload")
        self.trusted_code = QCheckBox(self.tr("Исходный код проверен мной"), self)
        self.trusted_code.setObjectName("cvProgrammableTrustedCode")
        mark_human_only(self.allow_upload)
        mark_human_only(self.trusted_code)
        if self._operation_type == "ai_request":
            self.memory_limit.hide()
            self.trusted_code.hide()
            self._form.addRow("", self.allow_upload)
        else:
            self.allow_upload.hide()
            self._form.addRow("", self.trusted_code)

        voice_row = QWidget(self)
        voice_layout = QHBoxLayout(voice_row)
        voice_layout.setContentsMargins(0, 0, 0, 0)
        self.voice_button = QPushButton(self.tr("Голосовой ввод"), voice_row)
        self.voice_button.setObjectName("cvProgrammableVoiceInput")
        voice_layout.addWidget(self.voice_button)
        voice_layout.addStretch(1)
        self._form.addRow("", voice_row)
        self._voice = VoiceTranscriptController(self._voice_runtime(), self)
        self.voice_button.setEnabled(self._voice.available)
        self.voice_button.clicked.connect(self._toggle_voice)
        self._voice.transcript_ready.connect(self._insert_transcript)
        self._voice.status_changed.connect(self._on_voice_status)

        save_row = QWidget(self)
        save_layout = QHBoxLayout(save_row)
        save_layout.setContentsMargins(0, 0, 0, 0)
        self.save_button = QPushButton(self.tr("Сохранить как операцию"), save_row)
        self.save_button.setObjectName("cvProgrammableSave")
        save_layout.addStretch(1)
        save_layout.addWidget(self.save_button)
        self._form.addRow(self.tr("Пользовательские операции"), save_row)
        self.save_button.clicked.connect(self._request_save)
        self.status = QLabel(self)
        self.status.setObjectName("cvProgrammableStatus")
        self.status.setWordWrap(True)
        root.addWidget(self.status)

        for control in (self.title_edit, self.instruction_edit, self.timeout_seconds,
                        self.memory_limit):
            signal = getattr(control, "textChanged", None) or getattr(control, "toggled", None) or getattr(control, "currentIndexChanged", None)
            if signal is not None:
                signal.connect(self._emit_changed)
        self.timeout_seconds.valueChanged.connect(self._emit_changed)
        self.memory_limit.valueChanged.connect(self._emit_changed)
        for control in (self.allow_upload if self._operation_type == "ai_request" else self.trusted_code,):
            signal = getattr(control, "textChanged", None) or getattr(control, "toggled", None) or getattr(control, "currentIndexChanged", None)
            if signal is not None:
                signal.connect(self._emit_changed)
        self.model_selector.selection_changed.connect(self._model_changed)

        self.input_ports.changed.connect(self._on_ports_changed)
        self.output_ports.changed.connect(self._on_ports_changed)

        self._preset_error = ""
        self._load_preset = QComboBox(self)
        self._load_preset.setObjectName("cvProgrammableSavedMethods")
        self._load_preset.addItem(self.tr("Выберите сохранённую операцию"), "")
        self._refresh_presets()
        self._load_preset.currentIndexChanged.connect(self._load_preset_selected)
        self._form.addRow(self.tr("Сохранённые операции"), self._load_preset)
        if self._preset_error:
            self._set_status(self._preset_error)

    def _default_params(self, params: dict) -> dict:
        from .contracts import default_params
        result = default_params(self._operation_type)
        result.update(deepcopy(dict(params or {})))
        return result

    def _load_params(self) -> None:
        self._loading = True
        self._ports_edited = False
        try:
            contract = self._params.get("contract")
            raw_contract = dict(contract) if isinstance(contract, dict) else {}
            inputs = raw_contract.get("inputs")
            outputs = raw_contract.get("outputs")
            inputs = list(inputs) if isinstance(inputs, (list, tuple)) and all(isinstance(item, dict) for item in inputs) else []
            outputs = list(outputs) if isinstance(outputs, (list, tuple)) and all(isinstance(item, dict) for item in outputs) else []
            for widget, value in ((self.title_edit, self._params.get("title", "")), (self.instruction_edit, self._params.get("instruction", ""))):
                widget.blockSignals(True); widget.setPlainText(str(value or "")) if isinstance(widget, QPlainTextEdit) else widget.setText(str(value or "")); widget.blockSignals(False)
            self.input_ports.set_ports(inputs)
            self.output_ports.set_ports(outputs)
            self._sync_port_editing()
            self.model_selector.set_local_selection((
                str(self._params.get("profile_id") or ""),
                str(self._params.get("model_id") or ""),
            ))
            for control, value in ((self.allow_upload, bool(self._params.get("allow_image_upload", False))),
                                   (self.trusted_code, bool(self._params.get("trusted_code", False))),
                                   (self.timeout_seconds, float(self._params.get("timeout_seconds") or 10.0)),
                                   (self.memory_limit, int(self._params.get("memory_limit_mb") or 1024))):
                control.blockSignals(True)
                control.setChecked(value) if isinstance(control, QCheckBox) else control.setValue(value)
                control.blockSignals(False)
            self._set_status(self.tr("Настройте операцию. Запуск доступен в панели компьютерного зрения."))
        finally:
            self._loading = False

    def _sync_port_editing(self) -> None:
        from .contracts import ContractError, source_ports
        declared = {}
        source = self._params.get("source")
        if self._operation_type == "python_code" and source:
            try:
                declared = source_ports(source)
            except ContractError as exc:
                self._set_status(str(exc))
        for side, matrix in (("inputs", self.input_ports), ("outputs", self.output_ports)):
            matrix.setEnabled(side not in declared)
            matrix.setToolTip(
                self.tr("Эти порты задаёт код. Измените {name} в редакторе и сохраните код.").format(name=side.upper())
                if side in declared else ""
            )

    def get_params(self) -> dict:
        result = deepcopy(self._params)
        result.update({"title": self.title_edit.text().strip(), "instruction": self.instruction_edit.toPlainText(),
                       "profile_id": self.model_selector.selected_profile_id(), "model_id": self.model_selector.selected_model_id(),
                       "allow_image_upload": self.allow_upload.isChecked(), "trusted_code": self.trusted_code.isChecked(),
                       "timeout_seconds": float(self.timeout_seconds.value())})
        if self._operation_type == "python_code":
            result["memory_limit_mb"] = int(self.memory_limit.value())
        if self._ports_edited:
            result["contract"] = {
                "version": 1,
                "inputs": self.input_ports.ports(),
                "outputs": self.output_ports.ports(),
            }
        return result

    def _contract_error(self, params: dict) -> str:
        try:
            from .contracts import resolve_contract
            resolve_contract(params, self._operation_type)
        except Exception as exc:
            return str(exc)
        return ""

    def set_params(self, params: dict) -> None:
        self._params = self._default_params(params)
        self._load_params()
        self._emit_changed()

    def _on_ports_changed(self) -> None:
        if not self._loading:
            self._ports_edited = True
            if self._operation_type == "python_code":
                with QSignalBlocker(self.trusted_code):
                    self.trusted_code.setChecked(False)
        self._emit_changed()

    def _emit_changed(self, *_args) -> None:
        if not self._closed and not self._loading:
            params = self.get_params()
            if self._params.get("source"):
                try:
                    from .contracts import validate_published_source
                    validate_published_source(params)
                except Exception as exc:
                    self._set_status(self.tr("Входы или выходы изменены: проверьте и сохраните код снова. {error}").format(error=exc))
            self.params_changed.emit(params)

    def _model_changed(self, _selection: object) -> None:
        self._emit_changed()

    def _open_editor(self, *, source: str | None = None) -> None:
        if source is None and self._source_editors:
            dialog = self._source_editors[-1]
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()
            return
        dialog = CodeMethodEditorDialog(
            source if source is not None else str(self._params.get("source") or ""), self,
            commit_source=self._publish_source,
            commit_revision=lambda: self._draft_digest(self.get_params()))
        self._source_editors.append(dialog)
        def finished(_result):
            if dialog in self._source_editors:
                self._source_editors.remove(dialog)
            dialog.deleteLater()
        dialog.finished.connect(finished)
        # Keep Agent review/Stop usable while this owner document is open.
        # Publication already travels through commit_source; no modal return
        # value is needed to grant authority or read a possibly stale buffer.
        dialog.show()

    def _publish_source(self, source: str) -> bool:
        current = self.get_params()
        try:
            from .contracts import publish_source, validate_published_source
            if source == current.get("source"):
                try:
                    validate_published_source(current)
                except Exception:
                    pass
                else:
                    return True
            published = dict(publish_source(current, source))
            if (source != current.get("source")
                    or published["source_contract_digest"] != current.get("source_contract_digest")):
                published["trusted_code"] = False
                with QSignalBlocker(self.trusted_code):
                    self.trusted_code.setChecked(False)
            self._params = published
            self._load_params()
        except Exception as exc:
            self._set_status(self.tr("Не удалось сохранить код: {error}").format(error=exc))
            return False
        self._set_status(self.tr("Код сохранён. Входы и выходы обновлены."))
        self._emit_changed()
        return True

    def _generate(self) -> None:
        if self._generation is None or self._generation.is_running:
            return
        current = self.get_params()
        error = self._contract_error(current)
        if error:
            self._set_status(self.tr("Исправьте порты: {error}").format(error=error))
            return
        self._params = current
        self._generation_draft = self._draft_digest(current)
        try:
            from .model_route import prepare_route
            route = prepare_route(
                current, settings_manager=self._settings_manager(), role="codegen",
            )
            self._generation.start_generation(instruction=str(current["instruction"]), contract=dict(current["contract"]),
                source=str(current.get("source") or ""), route=route, params=current)
        except Exception as exc:
            self._set_status(self.tr("Генерация недоступна: {error}").format(error=exc)); return
        self.generate_button.setEnabled(False); self.cancel_generate_button.show()
        self._set_status(self.tr("Генерация кода выполняется."))

    def _cancel_generation(self) -> None:
        if self._generation is not None:
            self._generation.cancel(self.tr("Генерация отменена пользователем."))

    def _on_generation_finished(self, result) -> None:
        if self._closed:
            return
        self.cancel_generate_button.hide()
        self.generate_button.setEnabled(True)
        if result.status is not JobStatus.SUCCEEDED:
            self._set_status(self.tr("Код не сгенерирован: {error}").format(error=getattr(getattr(result, "error", None), "message", self.tr("операция отменена")))); return
        value = dict(result.value or {})
        if self._generation_draft != self._draft_digest(self.get_params()):
            self._set_status(self.tr("Настройки изменились во время генерации; полученный код не сохранён."))
            return
        source = str(value.get("source") or "")
        if not source:
            self._set_status(self.tr("Сервис не вернул исходный код.")); return
        self._set_status(self.tr("Код создан. Проверьте его в редакторе перед сохранением."))
        self._open_editor(source=source)

    def _insert_transcript(self, text: str) -> None:
        cursor = self.instruction_edit.textCursor(); cursor.insertText(text if not self.instruction_edit.toPlainText().strip() else " " + text)
        self.voice_button.setText(self.tr("Голосовой ввод"))

    def _toggle_voice(self) -> None:
        if self._voice.toggle():
            self.voice_button.setText(
                self.tr("Завершить запись") if self._voice.active else self.tr("Голосовой ввод")
            )

    def _on_voice_status(self, value: str) -> None:
        self._set_status(value)
        if not self._voice.active:
            self.voice_button.setText(self.tr("Голосовой ввод"))

    def _request_save(self) -> None:
        name = self.title_edit.text().strip()
        if not name:
            self._set_status(self.tr("Укажите название пользовательской операции.")); return
        params = self.get_params()
        error = self._contract_error(params)
        if error:
            self._set_status(self.tr("Исправьте порты: {error}").format(error=error))
            return
        self.save_requested.emit(name, params)

    def _refresh_presets(self) -> None:
        try:
            from .library import ProgrammableOperationLibrary
            presets = ProgrammableOperationLibrary().list_presets()
        except Exception as exc:
            presets = ()
            self._preset_error = self.tr("Не удалось загрузить сохранённые операции: {error}").format(error=exc)
        self._load_preset.blockSignals(True)
        while self._load_preset.count() > 1:
            self._load_preset.removeItem(1)
        for preset in presets:
            if preset.operation_type == self._operation_type:
                self._load_preset.addItem(str(preset.title), str(preset.id))
        self._load_preset.blockSignals(False)

    def _load_preset_selected(self, index: int) -> None:
        ident = str(self._load_preset.itemData(index) or "")
        if not ident:
            return
        try:
            from .library import ProgrammableOperationLibrary
            preset = ProgrammableOperationLibrary().load(ident)
            params = dict(preset.params)
            # Saved code and upload permission are reviewed for each editing
            # session, never silently re-enabled by a loaded configuration.
            params["trusted_code"] = False
            params["allow_image_upload"] = False
            self.set_params(params)
            self._set_status(self.tr("Загружена сохранённая операция: {title}").format(title=preset.title))
        except Exception as exc:
            self._set_status(self.tr("Не удалось загрузить операцию: {error}").format(error=exc))

    def record_saved_preset(self, title: str) -> None:
        self._preset_error = ""
        self._refresh_presets()
        self._set_status(self.tr("Сохранена пользовательская операция: {title}").format(title=title))

    def _set_status(self, value: str) -> None:
        self.status.setText(str(value or ""))

    def _instruction_label(self) -> str:
        if self._operation_type == "python_code":
            return self.tr("Задача для кода")
        return self.tr("Инструкция для модели")

    def _instruction_placeholder(self) -> str:
        if self._operation_type == "python_code":
            return self.tr("Опишите задачу для кода.")
        return self.tr("Что нужно проверить на изображении? Например, сравните снимки и опишите изменения.")

    def _settings_manager(self):
        return getattr(getattr(self._panel, "mw", None), "settings_manager", None)

    def _voice_runtime(self):
        return getattr(self._panel, "voice_session_runtime", None) or getattr(getattr(self._panel, "mw", None), "voice_session_runtime", None)

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        from shiboken6 import isValid
        for dialog in tuple(self._source_editors):
            if isValid(dialog):
                dialog.close()
        self._source_editors.clear()
        try:
            self._voice.shutdown()
        except RuntimeError:
            # Qt may have already destroyed a child before the parent's
            # destroyed notification reaches this Python wrapper.
            pass
        if self._generation is not None:
            try:
                self._generation.shutdown()
            except RuntimeError:
                pass

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Параметры операции"))
        self.instruction_edit.setPlaceholderText(self._instruction_placeholder())
        self.voice_button.setText(
            self.tr("Завершить запись") if self._voice.active else self.tr("Голосовой ввод")
        )
        self.save_button.setText(self.tr("Сохранить как операцию"))
        self._load_preset.setItemText(0, self.tr("Выберите сохранённую операцию"))
        labels = {
            self.title_edit: self.tr("Название"), self.instruction_edit: self._instruction_label(),
            self.model_selector: self.tr("Модель"), self.timeout_seconds: self.tr("Лимит времени"),
            self.memory_limit: self.tr("Лимит памяти"), self.input_ports: self.tr("Входы и выходы"),
            self.save_button.parentWidget(): self.tr("Пользовательские операции"), self._load_preset: self.tr("Сохранённые операции"),
        }
        for field, text in labels.items():
            label = self._form.labelForField(field)
            if label is not None:
                label.setText(text)
        self.input_ports.retranslate_ui()
        self.output_ports.retranslate_ui()
        self._sync_port_editing()
        self.model_selector.setToolTip(self.tr("Выбор сохраняется только в этой операции."))
        if self._operation_type == "python_code":
            self.edit_source_button.setText(self.tr("Открыть код"))
            self.generate_button.setText(self.tr("Сгенерировать код"))
            self.cancel_generate_button.setText(self.tr("Отменить"))
            code_label = self._form.labelForField(self.edit_source_button.parentWidget())
            if code_label is not None:
                code_label.setText(self.tr("Код"))
        else:
            self.allow_upload.setText(self.tr("Разрешить отправку изображений и масок модели"))
        self.timeout_seconds.setSuffix(self.tr(" с"))
        self.memory_limit.setSuffix(self.tr(" МБ"))
        self.trusted_code.setText(self.tr("Исходный код проверен мной"))

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    @staticmethod
    def _draft_digest(params: dict) -> str:
        return hashlib.sha256(json.dumps(params, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)
