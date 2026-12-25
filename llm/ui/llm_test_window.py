
from ui_common.compact_icons import set_compact_icon

from ui_common.icons import set_icon_text
from ui_common import notifications

import json
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QThread, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from screen_selector.cv.auto_tune.llm_dialog import LLMProgressDialog
from vision.auto_tune.config import (
    AutoTuneConfig,
    CV_VLM_DEFAULT_TIMEOUT_MINUTES,
    CV_VLM_TRANSPORT_TIMEOUT_SECONDS,
)


class LLMTestWorker(QThread):
    finished = Signal(dict)

    def __init__(self, payload: dict, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.payload = payload

    def run(self):
        try:
            result = run_test_request(self.payload)
            self.finished.emit({"ok": True, **result})
        except Exception as e:
            self.finished.emit({"ok": False, "error": str(e)})


class SendOnEnterTextEdit(QTextEdit):
    send_requested = Signal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.modifiers() in (
                Qt.KeyboardModifier.NoModifier,
                Qt.KeyboardModifier.KeypadModifier,
            ):
                self.send_requested.emit()
                event.accept()
                return
        super().keyPressEvent(event)


def _load_json_secret(key: str, default: Any) -> Any:
    try:
        from secrets_config import get_secret

        raw = get_secret(key, "")
        if not raw:
            return default
        return json.loads(raw)
    except Exception:
        return default


def _save_json_secret(key: str, value: Any):
    try:
        from secrets_config import set_secret

        set_secret(key, json.dumps(value, ensure_ascii=False))
    except Exception:
        return


def run_test_request(
    payload: dict,
    *,
    progress: Callable[[str], None] | None = None,
    cancel_requested: Callable[[], bool] | None = None,
) -> dict:
    from llm.core.contracts import LLMInvokeRequest
    from llm.core.profiles import LLMProfileService
    from llm.core.service import invoke_llm

    profile_id = str(payload.get("profile_id") or "").strip()
    image_path = str(payload.get("image_path") or "").strip()
    client_request_id = f"screph-test-vlm-{uuid.uuid4()}" if image_path else None
    if progress is not None:
        progress(QCoreApplication.translate(
            "LlmMessages",
            "Проверяем тестовый профиль подключения.",
        ))
        if image_path:
            progress(
                QCoreApplication.translate(
                    "LlmMessages",
                    "Отправляем тестовый VLM-запрос; аварийный транспортный предел {} мин.",
                ).format(
                    int(CV_VLM_TRANSPORT_TIMEOUT_SECONDS // 60)
                )
            )
            progress(f"Client request id: {client_request_id}")
    response = invoke_llm(
        LLMInvokeRequest(
            profile_id=profile_id,
            feature="test",
            system_prompt=str(payload.get("system_prompt") or "").strip(),
            user_prompt=str(payload.get("user_prompt") or "").strip(),
            model_id=str(payload.get("model_id") or "").strip(),
            temperature=(
                float(payload.get("temperature"))
                if payload.get("temperature") is not None
                else None
            ),
            image_path=(image_path or None),
            timeout_seconds=(
                float(CV_VLM_TRANSPORT_TIMEOUT_SECONDS) if image_path else None
            ),
            retry_count=0 if image_path else None,
            cancel_requested=cancel_requested,
            client_request_id=client_request_id,
        ),
        profile_service=LLMProfileService(
            settings_manager=payload.get("settings_manager")
        ),
    )
    if progress is not None:
        progress(QCoreApplication.translate(
            "LlmMessages",
            "LLM вернул тестовый ответ за {:.1f} сек.",
        ).format(response.latency_ms / 1000.0))
        if response.request_id:
            progress(QCoreApplication.translate(
                "LlmMessages",
                "Request ID поставщика модели: {request_id}",
            ).format(request_id=response.request_id))
    return {
        "text": response.text,
        "warnings": list(response.warnings),
        "image_sent": bool(response.image_sent),
        "request_id": response.request_id or "",
    }


class LLMTestWindow(QWidget):
    def __init__(self, settings_tab: QWidget, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.settings_tab = settings_tab
        self.worker: Optional[LLMTestWorker] = None
        self.system_prompt_presets: list[dict[str, str]] = []
        self._build_ui()
        self._bind_settings_signals()
        self._load_system_prompt_presets()
        self._refresh_selected_model_line()

    def _build_ui(self):
        self.setWindowTitle(self.tr("Проверка модели"))
        self.resize(760, 620)
        layout = QVBoxLayout(self)

        self.selected_model_label = QLabel("")
        self.selected_model_label.setStyleSheet("color: #9ad0ff;")
        layout.addWidget(self.selected_model_label)

        self.system_edit = QTextEdit()
        self.system_edit.setPlaceholderText(self.tr("Системный промпт"))
        self.system_edit.setMaximumHeight(100)
        layout.addWidget(QLabel(self.tr("Система")))
        preset_row = QHBoxLayout()
        self.system_preset_combo = QComboBox()
        self.system_preset_combo.setEditable(True)
        self.system_preset_combo.currentIndexChanged.connect(
            self._on_system_preset_changed
        )
        preset_row.addWidget(self.system_preset_combo)
        self.add_system_preset_btn = QPushButton("+")
        self.add_system_preset_btn.setFixedWidth(32)
        self.add_system_preset_btn.setToolTip(self.tr("Добавить новый вариант"))
        set_icon_text(self.add_system_preset_btn, "", glyph="plus")
        self.add_system_preset_btn.clicked.connect(self._add_system_preset)
        preset_row.addWidget(self.add_system_preset_btn)
        self.save_system_preset_btn = QPushButton("💾")
        set_icon_text(self.save_system_preset_btn, self.save_system_preset_btn.text(), glyph='save')
        self.save_system_preset_btn.setFixedWidth(32)
        self.save_system_preset_btn.setToolTip(self.tr("Сохранить изменения текущего варианта"))
        self.save_system_preset_btn.setAccessibleName(self.save_system_preset_btn.toolTip())
        self.save_system_preset_btn.clicked.connect(self._save_current_system_preset)
        preset_row.addWidget(self.save_system_preset_btn)
        self.delete_system_preset_btn = QPushButton("🗑")
        set_icon_text(self.delete_system_preset_btn, self.delete_system_preset_btn.text(), glyph='trash')
        self.delete_system_preset_btn.setFixedWidth(32)
        self.delete_system_preset_btn.setToolTip(self.tr("Удалить текущий вариант"))
        self.delete_system_preset_btn.setAccessibleName(self.delete_system_preset_btn.toolTip())
        self.delete_system_preset_btn.clicked.connect(self._delete_system_preset)
        preset_row.addWidget(self.delete_system_preset_btn)
        preset_row.addStretch(1)
        layout.addLayout(preset_row)
        layout.addWidget(self.system_edit)

        self.user_edit = SendOnEnterTextEdit()
        self.user_edit.setPlaceholderText(self.tr("Введите текст запроса"))
        self.user_edit.setMinimumHeight(120)
        self.user_edit.send_requested.connect(self._send)
        layout.addWidget(QLabel(self.tr("Пользователь")))
        self.image_edit = QLineEdit()
        self.image_edit.setVisible(False)
        composer = QFrame()
        composer.setStyleSheet("QFrame { border: 1px solid #666; border-radius: 6px; }")
        composer_layout = QVBoxLayout(composer)
        composer_layout.setContentsMargins(6, 6, 6, 6)
        composer_layout.setSpacing(4)
        composer_layout.addWidget(self.user_edit)
        controls_row = QHBoxLayout()
        self.test_model_combo = QComboBox()
        self.test_model_combo.setMinimumWidth(280)
        controls_row.addWidget(self.test_model_combo)
        controls_row.addStretch()
        self.attach_image_btn = QPushButton("📎")
        set_icon_text(self.attach_image_btn, self.attach_image_btn.text(), glyph='attach')
        self.attach_image_btn.setToolTip(self.tr("Выбрать изображение"))
        self.attach_image_btn.setAccessibleName(self.attach_image_btn.toolTip())
        self.attach_image_btn.setFixedWidth(36)
        self.attach_image_btn.clicked.connect(self._pick_image)
        controls_row.addWidget(self.attach_image_btn)
        self.clear_image_btn = QPushButton("✖")
        set_icon_text(self.clear_image_btn, self.clear_image_btn.text(), glyph='close')
        self.clear_image_btn.setToolTip(self.tr("Очистить изображение"))
        self.clear_image_btn.setAccessibleName(self.clear_image_btn.toolTip())
        self.clear_image_btn.setFixedWidth(36)
        self.clear_image_btn.clicked.connect(self._clear_image)
        controls_row.addWidget(self.clear_image_btn)
        self.inline_send_btn = QPushButton("➤")
        self.inline_send_btn.setToolTip(self.tr("Отправить тестовый запрос"))
        set_icon_text(self.inline_send_btn, self.inline_send_btn.text(), glyph='send')
        self.inline_send_btn.setFixedWidth(40)
        self.inline_send_btn.clicked.connect(self._send)
        controls_row.addWidget(self.inline_send_btn)
        composer_layout.addLayout(controls_row)
        layout.addWidget(composer, 1)
        self.selected_image_label = QLabel(self.tr("Изображение не выбрано"))
        self.selected_image_label.setStyleSheet("color: #9ad0ff;")
        layout.addWidget(self.selected_image_label)
        self.image_preview = QLabel(self.tr("Превью изображения"))
        self.image_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_preview.setMinimumHeight(140)
        self.image_preview.setStyleSheet("border: 1px solid #666; border-radius: 4px;")
        layout.addWidget(self.image_preview)
        self.image_edit.textChanged.connect(self._update_image_preview)
        self.image_edit.textChanged.connect(self._update_selected_image_label)

        action_row = QHBoxLayout()
        self.send_btn = QPushButton(self.tr("Отправить тестовый запрос"), self)
        self.send_btn.clicked.connect(self._send)
        self.clear_btn = QPushButton(self)
        set_compact_icon(self.clear_btn, self.tr("Очистить ответ"), glyph="clear")
        self.clear_btn.clicked.connect(self._clear_output)
        action_row.addWidget(self.send_btn)
        action_row.addStretch(1)
        layout.addLayout(action_row)

        self.status_label = QLabel("")
        layout.addWidget(self.status_label)

        self.output_edit = QTextEdit()
        self.output_edit.setReadOnly(True)
        response_header = QHBoxLayout()
        response_header.setProperty("screph_keep_spread_row", True)
        response_header.addWidget(QLabel(self.tr("Ответ")), 1)
        response_header.addWidget(self.clear_btn)
        layout.addLayout(response_header)
        layout.addWidget(self.output_edit, 2)
        self._refresh_test_model_combo()

    def _load_system_prompt_presets(self):
        default_items = [
            {
                "name": QCoreApplication.translate("LlmMessages", "Базовый помощник"),
                "prompt": QCoreApplication.translate("LlmMessages", "Ты полезный помощник."),
            },
            {
                "name": QCoreApplication.translate("LlmMessages", "Анализ изображения"),
                "prompt": QCoreApplication.translate(
                    "LlmMessages",
                    "Ты эксперт по компьютерному зрению. Анализируй изображение и отвечай "
                    "структурированно.",
                ),
            },
            {
                "name": QCoreApplication.translate("LlmMessages", "Краткий ответ"),
                "prompt": QCoreApplication.translate(
                    "LlmMessages",
                    "Отвечай кратко, по делу, списком шагов.",
                ),
            },
        ]
        presets = _load_json_secret("LLM_SYSTEM_PROMPT_PRESETS", default_items)
        if not isinstance(presets, list) or not presets:
            presets = default_items
        normalized: list[dict[str, str]] = []
        for i, item in enumerate(presets):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or QCoreApplication.translate(
                "LlmMessages",
                "Вариант {value}",
            ).format(value=i + 1)).strip()
            prompt = str(item.get("prompt") or "").strip()
            if not prompt:
                continue
            normalized.append({"name": name, "prompt": prompt})
        if not normalized:
            normalized = default_items
        self.system_prompt_presets = normalized
        self.system_preset_combo.blockSignals(True)
        self.system_preset_combo.clear()
        for item in self.system_prompt_presets:
            self.system_preset_combo.addItem(item["name"])
        self.system_preset_combo.setCurrentIndex(0)
        self.system_preset_combo.blockSignals(False)
        self.system_edit.setPlainText(self.system_prompt_presets[0]["prompt"])

    def _persist_system_prompt_presets(self):
        _save_json_secret("LLM_SYSTEM_PROMPT_PRESETS", self.system_prompt_presets)

    def _on_system_preset_changed(self, index: int):
        if index < 0 or index >= len(self.system_prompt_presets):
            return
        self.system_edit.setPlainText(self.system_prompt_presets[index]["prompt"])

    def _add_system_preset(self):
        name = QCoreApplication.translate(
            "LlmMessages",
            "Вариант {value}",
        ).format(value=len(self.system_prompt_presets) + 1)
        prompt = self.system_edit.toPlainText().strip() or QCoreApplication.translate(
            "LlmMessages",
            "Ты полезный помощник.",
        )
        self.system_prompt_presets.append({"name": name, "prompt": prompt})
        self.system_preset_combo.addItem(name)
        self.system_preset_combo.setCurrentIndex(self.system_preset_combo.count() - 1)
        self._persist_system_prompt_presets()

    def _save_current_system_preset(self):
        index = self.system_preset_combo.currentIndex()
        if index < 0 or index >= len(self.system_prompt_presets):
            return
        current_name = self.system_preset_combo.currentText().strip()
        if not current_name:
            current_name = QCoreApplication.translate(
                "LlmMessages",
                "Вариант {value}",
            ).format(value=index + 1)
        self.system_prompt_presets[index]["name"] = current_name
        self.system_prompt_presets[index]["prompt"] = (
            self.system_edit.toPlainText().strip() or QCoreApplication.translate(
                "LlmMessages",
                "Ты полезный помощник.",
            )
        )
        self.system_preset_combo.setItemText(index, current_name)
        self._persist_system_prompt_presets()
        self.status_label.setText(self.tr("Системный вариант сохранён"))

    def _delete_system_preset(self):
        if len(self.system_prompt_presets) <= 1:
            notifications.warning(
                self,
                self.tr("Нельзя удалить"),
                self.tr("Должен остаться хотя бы один вариант системного сообщения."),
            )
            return
        index = self.system_preset_combo.currentIndex()
        if index < 0 or index >= len(self.system_prompt_presets):
            return
        self.system_prompt_presets.pop(index)
        self.system_preset_combo.removeItem(index)
        if self.system_preset_combo.count() > 0:
            self.system_preset_combo.setCurrentIndex(max(0, index - 1))
        self._persist_system_prompt_presets()

    def _bind_settings_signals(self):
        self.settings_tab.settings_changed.connect(self._refresh_test_model_combo)
        combos = (
            "test_profile_combo",
            "cv_profile_combo",
            "profile_combo",
        )
        for name in combos:
            combo = getattr(self.settings_tab, name, None)
            if combo is None:
                continue
            try:
                combo.currentIndexChanged.connect(self._refresh_selected_model_line)
                combo.currentIndexChanged.connect(self._refresh_test_model_combo)
            except Exception:
                pass
            try:
                combo.currentTextChanged.connect(self._refresh_selected_model_line)
                combo.currentTextChanged.connect(self._refresh_test_model_combo)
            except Exception:
                pass

    def _get_selected_model_line(self) -> str:
        profile_id, model = self._get_profile_and_model_for_test()
        return QCoreApplication.translate(
            "LlmMessages",
            "Выбрано для теста: {profile_id} / {model}",
        ).format(profile_id=profile_id or '—', model=model or '—')

    def _refresh_test_model_combo(self, *_args):
        current_value = self.test_model_combo.currentData()
        self.test_model_combo.blockSignals(True)
        self.test_model_combo.clear()
        self.test_model_combo.setEditable(False)
        profiles = []
        try:
            profiles = self.settings_tab.profile_service.list_profiles()
        except Exception:
            profiles = []
        seen = set()
        for row in self.settings_tab.connection_service.list_available_models(role="test", include_advanced=True):
            payload = {"profile_id": row.profile_id, "model_id": row.model_id}
            self.test_model_combo.addItem(row.display_label, payload)
            seen.add((row.profile_id, row.model_id))
        for profile in profiles:
            if profile.kind == "chatgpt" or (profile.id, profile.model) in seen:
                continue
            self.test_model_combo.addItem(
                f"{profile.label} ({profile.model})",
                {"profile_id": profile.id, "model_id": profile.model},
            )
        target = current_value
        if not target:
            selection = self.settings_tab.profile_service.get_role_selection("test")
            model = selection.model_id or next((p.model for p in profiles if p.id == selection.profile_id), "")
            target = {"profile_id": selection.profile_id, "model_id": model}
        if target.get("profile_id"):
            idx = self.test_model_combo.findData(target)
            if idx < 0:
                # Keep the exact choice after logout/catalog changes: no implicit paid API switch.
                self.test_model_combo.addItem(
                    self.tr("Недоступная модель: {model}").format(model=target.get("model_id") or target["profile_id"]),
                    target,
                )
                idx = self.test_model_combo.count() - 1
            self.test_model_combo.setCurrentIndex(idx)
        self.test_model_combo.blockSignals(False)
        self._refresh_selected_model_line()

    def _get_profile_and_model_for_test(self) -> tuple[str, str]:
        payload = self.test_model_combo.currentData()
        if not isinstance(payload, dict):
            return "", ""
        return str(payload.get("profile_id") or ""), str(payload.get("model_id") or "")

    def _refresh_selected_model_line(self, *_args):
        self.selected_model_label.setText(self._get_selected_model_line())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_image_preview(self.image_edit.text())

    def _pick_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Выбор изображения"),
            "",
            self.tr("Изображения (*.png *.jpg *.jpeg *.bmp *.webp)"),
        )
        if path:
            self.image_edit.setText(path)
            self._update_selected_image_label(path)
            self._update_image_preview(path)

    def _clear_image(self):
        self.image_edit.clear()
        self._update_selected_image_label("")
        self._update_image_preview("")

    def _update_selected_image_label(self, path: str):
        image_path = str(path or "").strip()
        if not image_path:
            self.selected_image_label.setText(self.tr("Изображение не выбрано"))
            return
        self.selected_image_label.setText(self.tr('Изображение: {0}').format(Path(image_path).name))

    def _update_image_preview(self, path: str):
        image_path = str(path or "").strip()
        if not image_path or not Path(image_path).exists():
            self.image_preview.setText(self.tr("Превью изображения"))
            self.image_preview.setPixmap(QPixmap())
            return
        pixmap = QPixmap(image_path)
        if pixmap.isNull():
            self.image_preview.setText(self.tr("Не удалось загрузить изображение"))
            self.image_preview.setPixmap(QPixmap())
            return
        scaled = pixmap.scaled(
            self.image_preview.width() - 8,
            self.image_preview.height() - 8,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.image_preview.setText("")
        self.image_preview.setPixmap(scaled)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "clear_btn"):
            set_compact_icon(self.clear_btn, self.tr("Очистить ответ"), glyph="clear")

    def _clear_output(self):
        self.output_edit.clear()
        self.status_label.clear()

    def _collect_payload(self) -> dict:
        profile_id, model = self._get_profile_and_model_for_test()

        return {
            "profile_id": profile_id,
            "model_id": model,
            "settings_manager": getattr(self.settings_tab, "settings_manager", None),
            "system_prompt": self.system_edit.toPlainText().strip(),
            "user_prompt": self.user_edit.toPlainText().strip(),
            "image_path": self.image_edit.text().strip(),
        }

    def _send(self):
        if not self.send_btn.isEnabled():
            return
        try:
            if hasattr(self.settings_tab, "save_settings"):
                self.settings_tab.save_settings()
        except Exception:
            pass

        payload = self._collect_payload()
        if str(payload.get("image_path") or "").strip():
            self._send_vlm_with_progress_dialog(payload)
            return
        self.send_btn.setEnabled(False)
        self.inline_send_btn.setEnabled(False)
        self.status_label.setText(self.tr("Запрос выполняется..."))
        self.worker = LLMTestWorker(payload, self)
        self.worker.finished.connect(self._on_result)
        self.worker.start()

    def _send_vlm_with_progress_dialog(self, payload: dict) -> None:
        self.send_btn.setEnabled(False)
        self.inline_send_btn.setEnabled(False)
        self.status_label.setText(self.tr("VLM-запрос выполняется..."))
        dialog = LLMProgressDialog(
            self,
            title=self.tr("Тест VLM"),
            message=self.tr("Модель анализирует тестовое изображение..."),
        )
        dialog.set_timeout_seconds(
            _vlm_attention_timeout_seconds(payload.get("settings_manager"))
        )
        ok, result = dialog.run_task(
            lambda progress=None, cancel_requested=None: run_test_request(
                payload,
                progress=progress,
                cancel_requested=cancel_requested,
            )
        )
        if ok:
            self._on_result({"ok": True, **dict(result)})
            return
        self._on_result({"ok": False, "error": str(result or QCoreApplication.translate(
            "LlmMessages",
            "VLM-запрос отменён",
        ))})

    def _on_result(self, result: dict):
        self.send_btn.setEnabled(True)
        self.inline_send_btn.setEnabled(True)
        if not result.get("ok"):
            self.status_label.setText(self.tr("Ошибка запроса"))
            notifications.warning(
                self,
                self.tr("Ошибка"),
                str(result.get("error") or self.tr("Неизвестная ошибка")),
            )
            return

        warnings = result.get("warnings") or []
        text = str(result.get("text") or "")
        image_path = self.image_edit.text().strip()
        image_sent = bool(result.get("image_sent"))
        chunks: list[str] = []
        if image_path:
            chunks.append(
                QCoreApplication.translate(
                    "LlmMessages",
                    "Изображение: {value}",
                ).format(
                    value=QCoreApplication.translate("LlmMessages", "отправлено в модель") if image_sent else QCoreApplication.translate(
                    "LlmMessages",
                    "не отправлено в модель",
                ),
                )
            )
        request_id = str(result.get("request_id") or "").strip()
        if request_id:
            chunks.append(QCoreApplication.translate(
                "LlmMessages",
                "Request ID поставщика модели: {request_id}",
            ).format(request_id=request_id))
        if warnings:
            chunks.append(QCoreApplication.translate("LlmMessages", "Предупреждения:\n") + "\n".join(f"- {w}" for w in warnings))
        chunks.append(QCoreApplication.translate("LlmMessages", "Ответ:\n") + text)
        self.output_edit.setPlainText("\n\n".join(chunks).strip())
        self.status_label.setText(self.tr("Готово"))


def _vlm_attention_timeout_seconds(settings_manager) -> float:
    try:
        config = AutoTuneConfig.load(settings_manager=settings_manager)
        timeout_minutes = float(
            getattr(config.llm, "timeout", CV_VLM_DEFAULT_TIMEOUT_MINUTES)
            or CV_VLM_DEFAULT_TIMEOUT_MINUTES
        )
    except Exception:
        timeout_minutes = CV_VLM_DEFAULT_TIMEOUT_MINUTES
    return max(1.0, min(120.0, timeout_minutes)) * 60.0
