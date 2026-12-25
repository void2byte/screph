from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from PySide6.QtCore import QCoreApplication, QEvent, QT_TRANSLATE_NOOP, QSize
from PySide6.QtWidgets import QLabel, QPushButton, QHBoxLayout, QVBoxLayout, QWidget

from ui_common.assets import load_icon
from ui_common.palette import make_secondary
from vision.auto_tune.config import TuningMode, get_config

from ..app_mode import AppMode
from .llm_dialog import LLMProgressDialog, show_llm_error_dialog, show_llm_warning_dialog
from .preview import invoke_auto_tuner

logger = logging.getLogger(__name__)

_I18N_STRINGS = (
    QT_TRANSLATE_NOOP(
        "MethodSettingsAutoTune",
        "Выделите область или включите обработку всего изображения",
    ),
    QT_TRANSLATE_NOOP("MethodSettingsAutoTune", "Подбор параметров VLM"),
    QT_TRANSLATE_NOOP(
        "MethodSettingsAutoTune",
        "Модель подбирает параметры для {method}...",
    ),
    QT_TRANSLATE_NOOP("MethodSettingsAutoTune", "Подбор параметров отменён"),
    QT_TRANSLATE_NOOP(
        "MethodSettingsAutoTune",
        "Ошибка VLM при подборе параметров",
    ),
    QT_TRANSLATE_NOOP(
        "MethodSettingsAutoTune",
        "Ошибка подбора параметров: {error}",
    ),
    QT_TRANSLATE_NOOP("MethodSettingsAutoTune", "Предупреждение VLM"),
    QT_TRANSLATE_NOOP("MethodSettingsAutoTune", "Ошибка: {error}"),
    QT_TRANSLATE_NOOP("MethodSettingsAutoTune", "Не удалось подобрать параметры"),
    QT_TRANSLATE_NOOP("MethodSettingsAutoTune", "Подобрать VLM"),
    QT_TRANSLATE_NOOP(
        "MethodSettingsAutoTune",
        "Подобрать параметры текущей операции по выбранному изображению",
    ),
    QT_TRANSLATE_NOOP(
        "MethodSettingsAutoTune",
        "Подобрать параметры для {method} по текущему ROI/изображению",
    ),
    QT_TRANSLATE_NOOP(
        "MethodSettingsAutoTune",
        "Для этого метода автоподбор параметров пока не поддерживается",
    ),
    QT_TRANSLATE_NOOP("MethodSettingsAutoTune", "Метод не определён"),
    QT_TRANSLATE_NOOP("MethodSettingsAutoTune", "Подбираем параметры..."),
    QT_TRANSLATE_NOOP(
        "MethodSettingsAutoTune",
        "Не удалось применить параметры: {error}",
    ),
    QT_TRANSLATE_NOOP(
        "MethodSettingsAutoTune",
        "Не удалось применить подобранные параметры",
    ),
    QT_TRANSLATE_NOOP(
        "MethodSettingsAutoTune",
        "Подбор применён ({confidence}%). {explanation}",
    ),
)


@dataclass(frozen=True)
class MethodAutoTuneSuggestion:
    params: dict[str, Any] = field(default_factory=dict)
    confidence: float = 0.0
    explanation: str = ""
    warnings: tuple[str, ...] = ()


def _settings_manager_for_panel(panel):
    return getattr(getattr(panel, "mw", None), "settings_manager", None)


def resolve_auto_tune_mode_for_step_type(
    step_type: str,
    *,
    cv_mode: AppMode | str = AppMode.GENERAL,
) -> str:
    try:
        from screen_selector.cv.methods.core.registry import get_method_by_step_type

        method = get_method_by_step_type(step_type, cv_mode=cv_mode)
        if method is None:
            return ""
        return str(getattr(method, "name", "") or "").strip()
    except Exception:
        logger.debug(
            "Method settings auto-tune: failed to resolve step type=%s",
            step_type,
            exc_info=True,
        )
        return ""


def is_method_auto_tune_supported(panel, mode: str) -> bool:
    mode_key = str(mode or "").strip()
    if panel is None or not mode_key:
        return False
    try:
        from .ui import get_auto_tuner

        tuner = get_auto_tuner(panel)
        return bool(tuner is not None and tuner.is_supported(mode_key))
    except Exception:
        logger.debug(
            "Method settings auto-tune: support check failed mode=%s",
            mode_key,
            exc_info=True,
        )
        return False


def suggest_method_params(
    panel,
    mode: str,
    *,
    current_params: Optional[dict[str, Any]] = None,
    user_goal: Optional[str] = None,
    owner=None,
    status_callback: Optional[Callable[[str], None]] = None,
) -> tuple[bool, MethodAutoTuneSuggestion | dict[str, Any]]:
    mode_key = str(mode or "").strip()
    if panel is None or not mode_key:
        return False, {"error": "unsupported_method"}

    from .ui import get_auto_tuner, prepare_tuning_images

    tuner = get_auto_tuner(panel)
    if tuner is None:
        return False, {"error": "tuner_unavailable"}
    if not tuner.is_supported(mode_key):
        return False, {"error": "unsupported_method"}

    try:
        image, request_image, _context_image = prepare_tuning_images(panel)
    except Exception as exc:
        logger.debug("Method settings auto-tune: failed to prepare image", exc_info=exc)
        image, request_image = None, None

    if image is None or getattr(image, "size", 0) == 0:
        message = QCoreApplication.translate('MethodSettingsAutoTune', "Выделите область или включите обработку всего изображения")
        if callable(status_callback):
            status_callback(message)
        return False, {"error": "no_image"}

    try:
        config = get_config(_settings_manager_for_panel(panel))
    except Exception as exc:
        logger.debug("Method settings auto-tune: failed to load config", exc_info=exc)
        return False, {"error": "config_unavailable", "details": str(exc)}

    uses_vlm = config.mode is TuningMode.LLM_ONLY

    def _task(progress=None, cancel_requested=None):
        return invoke_auto_tuner(
            tuner, image=image, mode=mode_key,
            current_params=dict(current_params or {}),
            request_image=request_image,
            user_goal=user_goal,
            progress_callback=progress,
            cancel_requested=cancel_requested,
        )

    result = None
    if uses_vlm:
        dialog = LLMProgressDialog(
            owner or panel,
            title=QCoreApplication.translate('MethodSettingsAutoTune', "Подбор параметров VLM"),
            message=QCoreApplication.translate('MethodSettingsAutoTune', "Модель подбирает параметры для {method}...").format(
                method=mode_key
            ),
        )
        dialog.set_timeout_seconds(
            float(getattr(config.llm, "timeout", 0.0) or 0.0) * 60.0
        )
        success, payload = dialog.run_task(_task)
        if not success:
            if dialog.was_cancelled:
                if callable(status_callback):
                    status_callback(QCoreApplication.translate('MethodSettingsAutoTune', "Подбор параметров отменён"))
                return False, {"error": "cancelled"}
            show_llm_error_dialog(
                owner or panel,
                str(payload),
                QCoreApplication.translate('MethodSettingsAutoTune', "Ошибка VLM при подборе параметров"),
            )
            if callable(status_callback):
                status_callback(QCoreApplication.translate('MethodSettingsAutoTune', "Ошибка подбора параметров: {error}").format(error=payload))
            return False, {"error": "vlm_failed", "details": str(payload)}
        result = payload
        warnings = list(getattr(result, "warnings", []) or [])
        if warnings:
            show_llm_warning_dialog(
                owner or panel,
                "\n".join(str(item) for item in warnings),
                QCoreApplication.translate('MethodSettingsAutoTune', "Предупреждение VLM"),
            )
    else:
        try:
            result = _task()
        except Exception as exc:
            logger.debug(
                "Method settings auto-tune: heuristic tuning failed mode=%s",
                mode_key,
                exc_info=exc,
            )
            if callable(status_callback):
                status_callback(QCoreApplication.translate('MethodSettingsAutoTune', "Ошибка: {error}").format(error=exc))
            return False, {"error": "tune_failed", "details": str(exc)}
    confidence = float(getattr(result, "confidence", 0.0) or 0.0) if result else 0.0
    if result is None or confidence < 0.1:
        explanation = str(getattr(result, "explanation", "") or "")
        message = explanation or QCoreApplication.translate('MethodSettingsAutoTune', "Не удалось подобрать параметры")
        if callable(status_callback):
            status_callback(message)
        return False, {"error": "low_confidence", "details": message}

    suggestion = MethodAutoTuneSuggestion(
        params=dict(getattr(result, "params", {}) or {}),
        confidence=max(0.0, min(1.0, confidence)),
        explanation=str(getattr(result, "explanation", "") or ""),
        warnings=tuple(str(item) for item in (getattr(result, "warnings", []) or [])),
    )
    return True, suggestion


class _StatusSink:
    def __init__(self, callback: Callable[[str], None]):
        self._callback = callback

    def setText(self, text: str) -> None:
        self._callback(str(text or ""))


class MethodAutoTuneControls(QWidget):
    def __init__(
        self,
        *,
        panel,
        mode_getter: Callable[[], str],
        current_params_getter: Callable[[], dict[str, Any]],
        apply_params: Callable[[dict[str, Any]], bool | None],
        after_apply: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._panel = panel
        self._mode_getter = mode_getter
        self._current_params_getter = current_params_getter
        self._apply_params = apply_params
        self._after_apply = after_apply
        self.mw = getattr(panel, "mw", None)
        self.metrics_label = _StatusSink(self._set_status)
        self._auto_tune_prompt_text = ""
        self._auto_tune_prompt_mode = "off"
        self._auto_tune_prompt_revision = 0
        self._auto_tune_prompt_voice_widget = None
        self._auto_tune_prompt_voice_session_handle = None
        self._auto_tune_prompt_voice_session_id = None
        self._auto_tune_prompt_changed_callback = None
        self._auto_tune_prompt_controls_force_visible = True

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        root.addLayout(row)

        self.auto_tune_btn = QPushButton(QCoreApplication.translate('MethodSettingsAutoTune', "Подобрать VLM"), self)
        self.auto_tune_btn.setToolTip(
            QCoreApplication.translate('MethodSettingsAutoTune', "Подобрать параметры текущей операции по выбранному изображению")
        )
        self.auto_tune_btn.clicked.connect(self._on_auto_tune_clicked)
        row.addWidget(self.auto_tune_btn)

        self.auto_tune_prompt_mode_btn = QPushButton(self)
        self.auto_tune_prompt_mode_btn.setFixedHeight(28)
        self.auto_tune_prompt_mode_btn.setMinimumWidth(58)
        self.auto_tune_prompt_mode_btn.setMaximumWidth(58)
        self.auto_tune_prompt_mode_btn.clicked.connect(self._on_prompt_mode_clicked)
        row.addWidget(self.auto_tune_prompt_mode_btn)

        self.auto_tune_prompt_mic_btn = QPushButton(self)
        self.auto_tune_prompt_mic_btn.setFixedSize(28, 28)
        self.auto_tune_prompt_mic_btn.clicked.connect(self._on_prompt_mic_clicked)
        row.addWidget(self.auto_tune_prompt_mic_btn)

        row.addStretch(1)

        self.status_label = QLabel("", self)
        self.status_label.setWordWrap(True)
        make_secondary(self.status_label, "font-size: 11px;")
        root.addWidget(self.status_label)

        try:
            voice_icon = load_icon("voice_annotation_action.svg")
            if not voice_icon.isNull():
                self.auto_tune_prompt_mic_btn.setIcon(voice_icon)
                self.auto_tune_prompt_mic_btn.setIconSize(QSize(18, 18))
            else:
                self.auto_tune_prompt_mic_btn.setText(
                    QCoreApplication.translate("MethodSettingsAutoTune", "Микрофон")
                )
        except Exception:
            self.auto_tune_prompt_mic_btn.setText(
                QCoreApplication.translate("MethodSettingsAutoTune", "Микрофон")
            )

        self.refresh_controls()
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        # Text-only: refresh_controls may enable a button disabled by an active run.
        self.auto_tune_btn.setText(
            QCoreApplication.translate("MethodSettingsAutoTune", "Подобрать VLM")
        )
        self.auto_tune_btn.setAccessibleName(self.auto_tune_btn.text())
        if self._auto_tune_prompt_controls_force_visible:
            tooltip = QCoreApplication.translate(
                "MethodSettingsAutoTune",
                "Подобрать параметры для {method} по текущему ROI/изображению",
            ).format(method=self._mode())
        else:
            tooltip = QCoreApplication.translate(
                "MethodSettingsAutoTune",
                "Для этого метода автоподбор параметров пока не поддерживается",
            )
        self.auto_tune_btn.setToolTip(tooltip)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "status_label"):
            self.retranslate_ui()

    def _mode(self) -> str:
        try:
            return str(self._mode_getter() or "").strip()
        except Exception:
            logger.debug("Method settings auto-tune: mode getter failed", exc_info=True)
            return ""

    def _set_status(self, text: str) -> None:
        try:
            self.status_label.setText(str(text or ""))
        except Exception:
            pass

    def refresh_controls(self) -> None:
        mode = self._mode()
        supported = is_method_auto_tune_supported(self._panel, mode)
        self.auto_tune_btn.setEnabled(supported)
        self._auto_tune_prompt_controls_force_visible = bool(supported)
        if supported:
            self.auto_tune_btn.setToolTip(
                QCoreApplication.translate('MethodSettingsAutoTune', "Подобрать параметры для {method} по текущему ROI/изображению").format(
                    method=mode
                )
            )
        else:
            self.auto_tune_btn.setToolTip(
                QCoreApplication.translate('MethodSettingsAutoTune', "Для этого метода автоподбор параметров пока не поддерживается")
            )
        try:
            from .ui import _update_auto_tune_prompt_controls

            _update_auto_tune_prompt_controls(self)
        except Exception:
            logger.debug(
                "Method settings auto-tune: failed to refresh prompt controls",
                exc_info=True,
            )

    def _on_prompt_mode_clicked(self) -> None:
        from .ui import cycle_auto_tune_prompt_mode

        cycle_auto_tune_prompt_mode(self)
        self.refresh_controls()

    def _on_prompt_mic_clicked(self) -> None:
        from .ui import start_auto_tune_prompt_dictation

        start_auto_tune_prompt_dictation(
            self,
            allow_without_auto_tune_controls=True,
            on_prompt_changed=lambda _text: self.refresh_controls(),
        )

    def _on_auto_tune_clicked(self) -> None:
        mode = self._mode()
        if not mode:
            self._set_status(QCoreApplication.translate('MethodSettingsAutoTune', "Метод не определён"))
            return

        from .ui import (
            _consume_auto_tune_prompt_if_needed,
            _snapshot_auto_tune_prompt,
        )

        request_prompt, request_mode, request_revision = _snapshot_auto_tune_prompt(self)
        try:
            current_params = dict(self._current_params_getter() or {})
        except Exception as exc:
            logger.debug(
                "Method settings auto-tune: current params getter failed",
                exc_info=exc,
            )
            current_params = {}

        self.auto_tune_btn.setEnabled(False)
        self._set_status(QCoreApplication.translate('MethodSettingsAutoTune', "Подбираем параметры..."))
        try:
            ok, payload = suggest_method_params(
                self._panel,
                mode,
                current_params=current_params,
                user_goal=request_prompt,
                owner=self.window() or self,
                status_callback=self._set_status,
            )
        finally:
            self.refresh_controls()

        if not ok:
            if isinstance(payload, dict) and payload.get("error") == "unsupported_method":
                self._set_status(
                    QCoreApplication.translate('MethodSettingsAutoTune', "Для этого метода автоподбор параметров пока не поддерживается")
                )
            return

        suggestion = payload
        assert isinstance(suggestion, MethodAutoTuneSuggestion)
        try:
            applied = self._apply_params(dict(suggestion.params or {}))
        except Exception as exc:
            logger.debug(
                "Method settings auto-tune: apply params callback failed",
                exc_info=exc,
            )
            self._set_status(QCoreApplication.translate('MethodSettingsAutoTune', "Не удалось применить параметры: {error}").format(error=exc))
            return

        if applied is False:
            self._set_status(QCoreApplication.translate('MethodSettingsAutoTune', "Не удалось применить подобранные параметры"))
            return

        _consume_auto_tune_prompt_if_needed(
            self,
            request_prompt=request_prompt,
            request_mode=request_mode,
            request_revision=request_revision,
        )
        conf_pct = int(float(suggestion.confidence) * 100)
        explanation = str(suggestion.explanation or "").strip()
        self._set_status(
            QCoreApplication.translate('MethodSettingsAutoTune', "Подбор применён ({confidence}%). {explanation}").format(
                confidence=conf_pct,
                explanation=explanation,
            ).strip()
        )
        try:
            if callable(self._after_apply):
                self._after_apply()
        except Exception:
            logger.debug("Method settings auto-tune: after apply callback failed", exc_info=True)
        self.refresh_controls()


__all__ = [
    "MethodAutoTuneControls",
    "MethodAutoTuneSuggestion",
    "is_method_auto_tune_supported",
    "resolve_auto_tune_mode_for_step_type",
    "suggest_method_params",
]
