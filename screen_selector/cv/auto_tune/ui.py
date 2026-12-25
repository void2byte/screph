"""
GUI module of CV auto-tune.

Gathers the logic of the CV auto-tuning panel: VLM model selection, partial
heuristic mode, user prompt, voice dictation, progress dialogs and debug
output. Low-level connections stay in llm.core, because it is the shared
LiteLLM transport layer.
"""

from ui_common import notifications

from html import escape
import hashlib
import json
import logging
import time
from typing import Optional
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QImage, QTextCursor, QTextDocument, QTextImageFormat

from ui_common.assets import load_icon
from llm.core.connections import LLMAvailableModel, LLMConnectionService
from llm.core.profiles import LLMProfileService
from screen_selector.cv.contracts import CVPanelLike
from screen_selector.cv.methods.core.output_modes import normalize_output_modes
from screen_selector.cv.panel.constants import (
    UI_MODE_SINGLE_METHOD,
    get_current_algo_mode_key,
    get_current_algo_ui_mode,
    set_current_algo_mode,
)
from screen_selector.cv.panel.settings_access import (
    cv_panel_show_llm_debug_panel_for_panel,
)
from screen_selector.cv.panel.mode import update_visible_groups_for_mode
from screen_selector.cv.llm_debug import build_auto_tune_llm_debug_payload
from screen_selector.selector.domain.selection_area import (
    is_geometry_only_selection_area,
)
from screen_selector.cv.utils.source_image_guard import require_real_source_image
from utils.qt_threading import require_qt_gui_thread
from voice_control.session import (
    SessionTerminal,
    VoiceTerminalStatus,
)
from .apply_params import apply_auto_tuned_params
from .preview import invoke_auto_tuner
from .request_dispatcher import AutoTuneDispatchRequest, AutoTuneRequestDispatcher

logger = logging.getLogger(__name__)

_AUTO_TUNE_SUPPORTED_MODES = {
    "Edges",
    "Color",
    "Color-KMeans",
    "Text / OCR",
    "Seg-GrabCut",
    "Seg-Watershed",
    "Hough-Lines",
    "Hough-Circles",
    "Contours",
    "Connected-Components",
    "MSER",
}

_PROMPT_MODE_OFF = "off"
_PROMPT_MODE_ONCE = "once"
_PROMPT_MODE_PINNED = "pinned"
_MODEL_CATALOG_CACHE_TTL_SECONDS = 30.0
_PANEL_MODEL_PROFILE_ROLE = Qt.ItemDataRole.UserRole + 1
_PANEL_MODEL_SOURCE_ROLE = Qt.ItemDataRole.UserRole + 2


def _delegate_algorithm_enabled(panel: CVPanelLike) -> bool:
    try:
        if hasattr(panel, "delegate_algo_chk"):
            return bool(panel.delegate_algo_chk.isChecked())
    except Exception:
        pass
    return False


def should_show_llm_debug_panel(panel: CVPanelLike) -> bool:
    try:
        return bool(cv_panel_show_llm_debug_panel_for_panel(panel))
    except Exception:
        pass
    return False


def _config_uses_vlm_auto_tune(config) -> bool:
    try:
        mode_value = str(
            getattr(getattr(config, "mode", None), "value", None)
            or getattr(config, "mode", "")
            or ""
        )
        llm = getattr(config, "llm", None)
        return mode_value == "llm_only" and bool(getattr(llm, "enabled", False))
    except Exception:
        return False


def _auto_tune_prompt_controls_enabled(
    panel: CVPanelLike,
    config=None,
) -> bool:
    if bool(getattr(panel, "_auto_tune_prompt_controls_force_visible", False)):
        try:
            if config is None:
                config, _ = _resolve_auto_tune_config(panel)
        except Exception:
            return False
        return _config_uses_vlm_auto_tune(config)

    if not is_panel_auto_tune_supported(panel):
        return False

    try:
        if config is None:
            config, _ = _resolve_auto_tune_config(panel)
    except Exception:
        return False

    if not _config_uses_vlm_auto_tune(config):
        return False

    return _manual_auto_tune_target_available(panel)


def _selected_roi_available(panel: CVPanelLike) -> bool:
    try:
        mw = getattr(panel, "mw", None)
        canvas = getattr(mw, "canvas_controller", None)
        subject = getattr(canvas, "selection_subject", None)
        selection_manager = getattr(mw, "selection_manager", None)
        if selection_manager is None or canvas is None:
            return False
        selected_id = getattr(subject, "id", None)
        if not selected_id:
            return False
        getter = getattr(selection_manager, "get_element_by_id", None)
        element = getter(selected_id) if callable(getter) else None
        if element is None:
            return False
        if is_geometry_only_selection_area(element):
            return False
        source_result = require_real_source_image(
            panel,
            operation="auto_tune_selected_roi_available",
            check_selected_area=False,
        )
        if not source_result.ok:
            return False
        return element.width > 0 and element.height > 0
    except Exception:
        return False


def _full_image_target_available(panel: CVPanelLike) -> bool:
    try:
        checkbox = getattr(panel, "apply_to_full_image_chk", None)
        if checkbox is None or not checkbox.isChecked():
            return False
        source_result = require_real_source_image(
            panel,
            operation="auto_tune_full_image_target_available",
            check_selected_area=False,
        )
        return bool(source_result.ok)
    except Exception:
        return False


def _manual_auto_tune_target_available(panel: CVPanelLike) -> bool:
    return _selected_roi_available(panel) or _full_image_target_available(panel)


def is_panel_auto_tune_supported(panel: CVPanelLike) -> bool:
    try:
        return (
            get_current_algo_ui_mode(panel) == UI_MODE_SINGLE_METHOD
            and get_current_algo_mode_key(panel) in _AUTO_TUNE_SUPPORTED_MODES
        )
    except Exception:
        return False


def _update_auto_tune_button_visibility(panel: CVPanelLike) -> None:
    button = getattr(panel, "auto_tune_btn", None)
    if button is None:
        return
    should_show = (
        is_panel_auto_tune_supported(panel)
        and _manual_auto_tune_target_available(panel)
    )
    button.setVisible(should_show)


def _sync_llm_debug_toggle_from_settings(panel: CVPanelLike) -> None:
    try:
        checkbox = getattr(panel, "llm_debug_toggle_chk", None)
        if checkbox is None:
            return
        expected = should_show_llm_debug_panel(panel)
        if bool(checkbox.isChecked()) == expected:
            return
        checkbox.blockSignals(True)
        checkbox.setChecked(expected)
        checkbox.blockSignals(False)
    except Exception:
        pass


def _settings_manager_for_panel(panel: CVPanelLike):
    scoped = getattr(panel, "auto_tune_settings_manager", None)
    if scoped is not None:
        return scoped
    return getattr(getattr(panel, "mw", None), "settings_manager", None)


def _profile_service_for_panel(panel: CVPanelLike) -> LLMProfileService:
    return LLMProfileService(settings_manager=_settings_manager_for_panel(panel))


def _connection_service_for_panel(panel: CVPanelLike) -> LLMConnectionService:
    return LLMConnectionService(profile_service=_profile_service_for_panel(panel))


def _invalidate_panel_cv_model_catalog_cache(panel: CVPanelLike) -> None:
    for attr_name in (
        "_auto_tune_model_catalog_signature",
        "_auto_tune_model_catalog_checked_at",
        "_auto_tune_model_catalog_rows",
    ):
        try:
            if hasattr(panel, attr_name):
                delattr(panel, attr_name)
        except Exception:
            pass


def _panel_cv_model_catalog_signature(panel: CVPanelLike) -> str:
    profile_service = _profile_service_for_panel(panel)
    try:
        profiles = sorted(
            profile_service.list_profiles(),
            key=lambda item: str(item.id or "").lower(),
        )
    except Exception:
        profiles = []
    payload = [
        {
            "id": str(profile.id or ""),
            "kind": str(profile.kind or ""),
            "model": str(profile.model or ""),
            "api_base": str(profile.api_base or ""),
            "enabled": bool(profile.enabled),
            "has_api_key": bool(profile_service.profile_has_api_key(profile.id)),
        }
        for profile in profiles
    ]
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def _set_metrics_text_safely(panel: CVPanelLike, text: str) -> None:
    try:
        label = getattr(panel, "metrics_label", None)
        if label is not None:
            label.setText(str(text or ""))
    except Exception:
        logger.debug("Failed to update auto-tune metrics label", exc_info=True)


def _normalize_auto_tune_prompt_text(text: str | None) -> str:
    return " ".join(str(text or "").split()).strip()


def _auto_tune_prompt_mode(panel: CVPanelLike) -> str:
    mode = str(
        getattr(panel, "_auto_tune_prompt_mode", _PROMPT_MODE_OFF) or _PROMPT_MODE_OFF
    ).strip().lower()
    if mode not in {_PROMPT_MODE_OFF, _PROMPT_MODE_ONCE, _PROMPT_MODE_PINNED}:
        return _PROMPT_MODE_OFF
    return mode


def _auto_tune_prompt_text(panel: CVPanelLike) -> str:
    return _normalize_auto_tune_prompt_text(
        getattr(panel, "_auto_tune_prompt_text", "") or ""
    )


def _auto_tune_prompt_revision(panel: CVPanelLike) -> int:
    try:
        return int(getattr(panel, "_auto_tune_prompt_revision", 0) or 0)
    except Exception:
        return 0


def _set_auto_tune_prompt_text(
    panel: CVPanelLike,
    text: str | None,
    *,
    refresh: bool = True,
    bump_revision: bool = True,
) -> str:
    normalized = _normalize_auto_tune_prompt_text(text)
    setattr(panel, "_auto_tune_prompt_text", normalized)
    if bump_revision:
        setattr(panel, "_auto_tune_prompt_revision", _auto_tune_prompt_revision(panel) + 1)
    if refresh:
        refresh_panel_auto_tune_ui(panel)
    return normalized


def _set_auto_tune_prompt_mode(
    panel: CVPanelLike,
    mode: str,
    *,
    refresh: bool = True,
) -> str:
    normalized = str(mode or _PROMPT_MODE_OFF).strip().lower()
    if normalized not in {_PROMPT_MODE_OFF, _PROMPT_MODE_ONCE, _PROMPT_MODE_PINNED}:
        normalized = _PROMPT_MODE_OFF
    setattr(panel, "_auto_tune_prompt_mode", normalized)
    if refresh:
        refresh_panel_auto_tune_ui(panel)
    return normalized


def _auto_tune_prompt_mode_button_text(panel: CVPanelLike) -> str:
    mode = _auto_tune_prompt_mode(panel)
    text_map = {
        _PROMPT_MODE_OFF: QCoreApplication.translate("AutoTuneUI", "Выкл"),
        _PROMPT_MODE_ONCE: QCoreApplication.translate("AutoTuneUI", "1 раз"),
        _PROMPT_MODE_PINNED: QCoreApplication.translate("AutoTuneUI", "Закр."),
    }
    return text_map.get(mode, text_map[_PROMPT_MODE_OFF])


def _auto_tune_prompt_mode_summary(panel: CVPanelLike) -> str:
    mode = _auto_tune_prompt_mode(panel)
    summary_map = {
        _PROMPT_MODE_OFF: QCoreApplication.translate("AutoTuneUI", "выкл"),
        _PROMPT_MODE_ONCE: QCoreApplication.translate("AutoTuneUI", "1 раз"),
        _PROMPT_MODE_PINNED: QCoreApplication.translate("AutoTuneUI", "закреплён"),
    }
    return summary_map.get(mode, summary_map[_PROMPT_MODE_OFF])


def _auto_tune_prompt_preview(panel: CVPanelLike, max_chars: int = 80) -> str:
    text = _auto_tune_prompt_text(panel)
    if not text:
        return ""
    if len(text) <= max_chars:
        return text
    return text[: max(0, max_chars - 1)].rstrip() + "…"


def _active_auto_tune_prompt(panel: CVPanelLike) -> Optional[str]:
    text = _auto_tune_prompt_text(panel)
    if not text or _auto_tune_prompt_mode(panel) == _PROMPT_MODE_OFF:
        return None
    return text


def _snapshot_auto_tune_prompt(panel: CVPanelLike) -> tuple[Optional[str], str, int]:
    return (
        _active_auto_tune_prompt(panel),
        _auto_tune_prompt_mode(panel),
        _auto_tune_prompt_revision(panel),
    )


def _consume_auto_tune_prompt_if_needed(
    panel: CVPanelLike,
    *,
    request_prompt: Optional[str],
    request_mode: str,
    request_revision: int,
) -> None:
    if request_mode != _PROMPT_MODE_ONCE:
        return
    normalized_request_prompt = _normalize_auto_tune_prompt_text(request_prompt)
    if not normalized_request_prompt:
        return
    if _auto_tune_prompt_revision(panel) != int(request_revision or 0):
        return
    if _auto_tune_prompt_mode(panel) != _PROMPT_MODE_ONCE:
        return
    if _auto_tune_prompt_text(panel) != normalized_request_prompt:
        return
    _set_auto_tune_prompt_text(panel, "", refresh=False)
    _set_auto_tune_prompt_mode(panel, _PROMPT_MODE_OFF, refresh=False)
    refresh_panel_auto_tune_ui(panel)


def _auto_tune_prompt_hash(text: Optional[str]) -> str:
    normalized = _normalize_auto_tune_prompt_text(text)
    if not normalized:
        return ""
    return hashlib.sha1(
        normalized.encode("utf-8"),
        usedforsecurity=False,
    ).hexdigest()[:12]


def _auto_tune_prompt_mode_tooltip(panel: CVPanelLike) -> str:
    current_state = QCoreApplication.translate(
        "AutoTuneUI",
        "Текущее состояние: {state}.",
    ).format(state=_auto_tune_prompt_mode_summary(panel))
    current_prompt = _auto_tune_prompt_preview(panel)
    prompt_line = (
        QCoreApplication.translate("AutoTuneUI", "Текущий prompt: {prompt}").format(
            prompt=current_prompt
        )
        if current_prompt
        else QCoreApplication.translate("AutoTuneUI", "Текущий prompt не задан.")
    )
    return "\n".join(
        [
            current_state,
            QCoreApplication.translate(
                "AutoTuneUI",
                "Режим prompt: Выкл — не использовать.",
            ),
            QCoreApplication.translate(
                "AutoTuneUI",
                "Один раз — добавить к ближайшему VLM-запросу и очистить.",
            ),
            QCoreApplication.translate(
                "AutoTuneUI",
                "Закрепить — добавлять к следующим VLM-запросам, пока режим не будет выключен.",
            ),
            "",
            prompt_line,
        ]
    )


def _auto_tune_prompt_mic_tooltip(panel: CVPanelLike) -> str:
    current_prompt = _auto_tune_prompt_preview(panel)
    prompt_line = (
        QCoreApplication.translate("AutoTuneUI", "Текущий prompt: {prompt}").format(
            prompt=current_prompt
        )
        if current_prompt
        else QCoreApplication.translate("AutoTuneUI", "Текущий prompt не задан.")
    )
    return "\n".join(
        [
            QCoreApplication.translate(
                "AutoTuneUI",
                "Надиктовать дополнительный prompt для VLM auto-tune.",
            ),
            QCoreApplication.translate(
                "AutoTuneUI",
                "Новый текст заменит текущий prompt этой панели.",
            ),
            QCoreApplication.translate(
                "AutoTuneUI",
                "Если режим сейчас выключен, после успешной диктовки автоматически включится режим 'Один раз'.",
            ),
            QCoreApplication.translate(
                "AutoTuneUI",
                "Фактическое применение зависит от режима рядом.",
            ),
            "",
            QCoreApplication.translate("AutoTuneUI", "Режим: {mode}").format(
                mode=_auto_tune_prompt_mode_summary(panel)
            ),
            prompt_line,
        ]
    )


def _update_auto_tune_prompt_controls(panel: CVPanelLike) -> None:
    mode_button = getattr(panel, "auto_tune_prompt_mode_btn", None)
    mic_button = getattr(panel, "auto_tune_prompt_mic_btn", None)
    edit_button = getattr(panel, "auto_tune_prompt_edit_btn", None)
    prompt_text = _auto_tune_prompt_text(panel)
    mode = _auto_tune_prompt_mode(panel)
    has_prompt = bool(prompt_text)
    controls_visible = _auto_tune_prompt_controls_enabled(panel)

    if edit_button is not None:
        edit_button.setVisible(controls_visible)
        edit_button.setAccessibleName(QCoreApplication.translate("AutoTuneUI", "Запрос"))
        edit_button.setToolTip(QCoreApplication.translate(
            "AutoTuneUI", "Ввести или изменить текст задачи для VLM"
        ))
    dialog = getattr(panel, "_auto_tune_prompt_dialog", None)
    if dialog is not None:
        _translate_auto_tune_prompt_dialog(dialog)

    if mode_button is not None:
        mode_button.setVisible(controls_visible)
        mode_button.setText(_auto_tune_prompt_mode_button_text(panel))
        mode_button.setToolTip(_auto_tune_prompt_mode_tooltip(panel))
        style_map = {
            _PROMPT_MODE_OFF: (
                "QPushButton { padding: 0 10px; }"
            ),
            _PROMPT_MODE_ONCE: (
                "QPushButton { padding: 0 10px; border: 1px solid #d19a66; color: palette(button-text); }"
            ),
            _PROMPT_MODE_PINNED: (
                "QPushButton { padding: 0 10px; border: 1px solid palette(highlight); color: palette(button-text); }"
            ),
        }
        mode_button.setStyleSheet(style_map.get(mode, style_map[_PROMPT_MODE_OFF]))

    if mic_button is not None:
        mic_button.setVisible(controls_visible and mode != _PROMPT_MODE_OFF)
        mic_button.setToolTip(_auto_tune_prompt_mic_tooltip(panel))
        mic_button.setStyleSheet(
            "QPushButton { border: 1px solid palette(highlight); background-color: palette(alternate-base); }"
            if has_prompt
            else ""
        )

    if not controls_visible:
        widget = getattr(panel, "_auto_tune_prompt_voice_widget", None)
        try:
            if widget is not None and widget.isVisible():
                widget.close()
        except Exception:
            pass


def cycle_auto_tune_prompt_mode(panel: CVPanelLike) -> str:
    mode_order = (_PROMPT_MODE_OFF, _PROMPT_MODE_ONCE, _PROMPT_MODE_PINNED)
    current = _auto_tune_prompt_mode(panel)
    try:
        current_index = mode_order.index(current)
    except ValueError:
        current_index = 0
    next_mode = mode_order[(current_index + 1) % len(mode_order)]
    _set_auto_tune_prompt_mode(panel, next_mode, refresh=False)
    refresh_panel_auto_tune_ui(panel)
    if next_mode != _PROMPT_MODE_OFF and not _auto_tune_prompt_text(panel):
        _set_metrics_text_safely(
            panel,
            QCoreApplication.translate(
                "AutoTuneUI",
                "Режим prompt изменён: {mode}. Введите задачу кнопкой «Запрос» или надиктуйте через микрофон.",
            ).format(mode=_auto_tune_prompt_mode_summary(panel)),
        )
    return next_mode


def _apply_captured_auto_tune_prompt(panel: CVPanelLike, text: str) -> str:
    normalized = _set_auto_tune_prompt_text(panel, text, refresh=False)
    if not normalized:
        return ""
    if _auto_tune_prompt_mode(panel) == _PROMPT_MODE_OFF:
        _set_auto_tune_prompt_mode(panel, _PROMPT_MODE_ONCE, refresh=False)
    refresh_panel_auto_tune_ui(panel)
    mode = _auto_tune_prompt_mode(panel)
    message = (
        QCoreApplication.translate(
            "AutoTuneUI",
            "Prompt записан: будет применён к ближайшему VLM-запросу.",
        )
        if mode == _PROMPT_MODE_ONCE
        else QCoreApplication.translate(
            "AutoTuneUI",
            "Prompt записан и закреплён для следующих VLM-запросов.",
        )
    )
    _set_metrics_text_safely(panel, message)
    return normalized


def _translate_auto_tune_prompt_dialog(dialog) -> None:
    dialog.setWindowTitle(QCoreApplication.translate("AutoTuneUI", "Запрос для VLM"))
    dialog.setLabelText(QCoreApplication.translate("AutoTuneUI", "Опишите задачу обработки изображения:"))
    dialog.setOkButtonText(QCoreApplication.translate("AutoTuneUI", "Применить"))
    dialog.setCancelButtonText(QCoreApplication.translate("AutoTuneUI", "Отмена"))


def edit_auto_tune_prompt(panel: CVPanelLike):
    """Edit the existing request draft without starting dictation or inference."""
    from PySide6.QtWidgets import QInputDialog

    dialog = getattr(panel, "_auto_tune_prompt_dialog", None)
    if dialog is not None:
        dialog.raise_()
        dialog.activateWindow()
        return dialog
    dialog = QInputDialog(panel)
    dialog.setObjectName("CVAutoTunePromptDialog")
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.setWindowModality(Qt.WindowModality.WindowModal)
    dialog.setInputMode(QInputDialog.InputMode.TextInput)
    dialog.setOption(QInputDialog.InputDialogOption.UsePlainTextEditForTextInput)
    dialog.setTextValue(_auto_tune_prompt_text(panel))
    _translate_auto_tune_prompt_dialog(dialog)
    available = dialog.screen().availableGeometry()
    dialog.resize(min(600, max(1, available.width() - 32)),
                  min(240, max(1, available.height() - 32)))
    panel._auto_tune_prompt_dialog = dialog

    def accept_text(text):
        if _normalize_auto_tune_prompt_text(text):
            _apply_captured_auto_tune_prompt(panel, text)
        else:
            _set_auto_tune_prompt_text(panel, "", refresh=False)
            _set_auto_tune_prompt_mode(panel, _PROMPT_MODE_OFF)

    dialog.textValueSelected.connect(accept_text)
    dialog.finished.connect(lambda _result: setattr(panel, "_auto_tune_prompt_dialog", None))
    dialog.open()
    return dialog


def _clear_auto_tune_prompt_voice_widget(panel: CVPanelLike) -> None:
    handle = getattr(panel, "_auto_tune_prompt_voice_session_handle", None)
    session_id = getattr(panel, "_auto_tune_prompt_voice_session_id", None)
    try:
        setattr(panel, "_auto_tune_prompt_voice_widget", None)
        setattr(panel, "_auto_tune_prompt_voice_session_handle", None)
        setattr(panel, "_auto_tune_prompt_voice_session_id", None)
        setattr(panel, "_auto_tune_prompt_changed_callback", None)
    except Exception:
        pass
    if (
        handle is not None
        and session_id is not None
        and str(getattr(handle, "session_id", "")) == str(session_id)
    ):
        try:
            if not handle.state.is_terminal:
                handle.cancel()
        except Exception:
            logger.exception("Failed to cancel abandoned auto-tune voice session")


def _schedule_auto_tune_prompt_recording_start(
    panel: CVPanelLike,
    widget,
    *,
    request_id: int | None = None,
    attempt: int = 0,
) -> None:
    del request_id, attempt
    if getattr(panel, "_auto_tune_prompt_voice_session_id", None) is not None:
        return
    handle = widget.start_voice_session(
        consumer_request_id=f"auto-tune:{uuid4().hex}",
    )
    if handle is None:
        _set_metrics_text_safely(
            panel,
            QCoreApplication.translate(
                "AutoTuneUI",
                "Не удалось запустить голосовую сессию prompt.",
            ),
        )
        return
    setattr(panel, "_auto_tune_prompt_voice_session_handle", handle)
    setattr(
        panel,
        "_auto_tune_prompt_voice_session_id",
        str(handle.session_id),
    )


def start_auto_tune_prompt_dictation(
    panel: CVPanelLike,
    *,
    allow_without_auto_tune_controls: bool = False,
    on_prompt_changed=None,
) -> None:
    if not require_qt_gui_thread("start auto-tune prompt dictation", logger):
        return
    try:
        setattr(
            panel,
            "_auto_tune_prompt_changed_callback",
            on_prompt_changed if callable(on_prompt_changed) else None,
        )
    except Exception:
        pass

    if (
        not allow_without_auto_tune_controls
        and not _auto_tune_prompt_controls_enabled(panel)
    ):
        try:
            setattr(panel, "_auto_tune_prompt_changed_callback", None)
        except Exception:
            pass
        _set_metrics_text_safely(
            panel,
            QCoreApplication.translate(
                "AutoTuneUI",
                "Голосовой prompt доступен только для активного VLM auto-tune.",
            ),
        )
        refresh_panel_auto_tune_ui(panel)
        return

    widget = getattr(panel, "_auto_tune_prompt_voice_widget", None)
    try:
        if widget is not None and widget.isVisible():
            widget.raise_()
            widget.activateWindow()
            _schedule_auto_tune_prompt_recording_start(panel, widget)
            return
    except Exception:
        _clear_auto_tune_prompt_voice_widget(panel)

    try:
        from voice_control.voice_annotation_widget import VoiceAnnotationWidget
    except Exception as exc:
        logger.warning("Failed to import VoiceAnnotationWidget for auto-tune prompt: %s", exc)
        try:
            setattr(panel, "_auto_tune_prompt_changed_callback", None)
        except Exception:
            pass
        _set_metrics_text_safely(
            panel,
            QCoreApplication.translate(
                "AutoTuneUI",
                "Не удалось открыть голосовой ввод prompt: {error}",
            ).format(error=exc),
        )
        return

    owner = getattr(panel, "mw", None) or panel
    session_runtime = getattr(owner, "voice_session_runtime", None)
    if session_runtime is None:
        setattr(panel, "_auto_tune_prompt_changed_callback", None)
        _set_metrics_text_safely(
            panel,
            QCoreApplication.translate(
                "AutoTuneUI",
                "Голосовой runtime не был подключён.",
            ),
        )
        return
    widget = VoiceAnnotationWidget(
        parent=owner,
        settings_manager=getattr(owner, "settings_manager", None),
        session_runtime=session_runtime,
    )
    setattr(panel, "_auto_tune_prompt_voice_widget", widget)
    setattr(panel, "_auto_tune_prompt_voice_session_handle", None)
    setattr(panel, "_auto_tune_prompt_voice_session_id", None)

    capture_state = {"accepted": False}

    def _accept_prompt(text: str) -> None:
        if capture_state["accepted"]:
            return
        normalized = _normalize_auto_tune_prompt_text(text)
        if not normalized:
            return
        capture_state["accepted"] = True
        _apply_captured_auto_tune_prompt(panel, normalized)
        try:
            callback = getattr(panel, "_auto_tune_prompt_changed_callback", None)
            setattr(panel, "_auto_tune_prompt_changed_callback", None)
        except Exception:
            callback = None
        try:
            widget.close()
        except Exception:
            pass
        try:
            if callable(callback):
                callback(normalized)
        except Exception:
            logger.debug("Auto-tune prompt changed callback failed", exc_info=True)

    def _remember_session(handle) -> None:
        setattr(panel, "_auto_tune_prompt_voice_session_handle", handle)
        setattr(
            panel,
            "_auto_tune_prompt_voice_session_id",
            str(handle.session_id),
        )

    def _accept_terminal(event) -> None:
        if not isinstance(event, SessionTerminal):
            return
        expected_session_id = getattr(
            panel,
            "_auto_tune_prompt_voice_session_id",
            None,
        )
        if (
            expected_session_id is None
            or str(event.metadata.session_id) != expected_session_id
        ):
            logger.warning(
                (
                    "Ignoring stale auto-tune voice terminal: "
                    "expected=%s actual=%s"
                ),
                expected_session_id,
                event.metadata.session_id,
            )
            return
        setattr(panel, "_auto_tune_prompt_voice_session_handle", None)
        setattr(panel, "_auto_tune_prompt_voice_session_id", None)
        if event.status in {
            VoiceTerminalStatus.COMPLETED,
            VoiceTerminalStatus.COMPLETED_EMPTY,
        }:
            _accept_prompt(event.final_text)
        elif event.status is VoiceTerminalStatus.FAILED:
            detail = (
                event.failure.message
                if event.failure is not None
                else QCoreApplication.translate(
                    "AutoTuneUI",
                    "Неизвестная ошибка голосовой сессии",
                )
            )
            _set_metrics_text_safely(
                panel,
                QCoreApplication.translate(
                    "AutoTuneUI",
                    "Ошибка диктовки prompt: {detail}",
                ).format(detail=detail),
            )
        try:
            widget.close()
        except Exception:
            logger.debug(
                "Failed to close terminal auto-tune voice widget",
                exc_info=True,
            )

    widget.voice_session_started.connect(_remember_session)
    widget.voice_session_terminal.connect(_accept_terminal)
    widget.destroyed.connect(lambda *_args: _clear_auto_tune_prompt_voice_widget(panel))

    try:
        widget.open_as_window(stay_on_top=True)
        _schedule_auto_tune_prompt_recording_start(panel, widget)
    except Exception as exc:
        logger.warning("Failed to open prompt dictation widget: %s", exc, exc_info=True)
        _clear_auto_tune_prompt_voice_widget(panel)
        try:
            widget.close()
            widget.deleteLater()
        except Exception:
            logger.debug(
                "Failed to dispose abandoned auto-tune voice widget",
                exc_info=True,
            )
        _set_metrics_text_safely(
            panel,
            QCoreApplication.translate(
                "AutoTuneUI",
                "Не удалось открыть окно диктовки prompt: {error}",
            ).format(error=exc),
        )


def _load_auto_tune_config(panel: CVPanelLike | None = None):
    from vision.auto_tune.config import get_config, TuningMode

    settings_manager = _settings_manager_for_panel(panel)
    return get_config(settings_manager), TuningMode


def _resolve_auto_tune_config(panel: CVPanelLike):
    return _load_auto_tune_config(panel)


def _config_mode_value(config) -> str:
    mode = str(
        getattr(getattr(config, "mode", None), "value", None)
        or getattr(config, "mode", "llm_only")
        or "llm_only"
    )
    return "heuristic" if mode == "heuristic" else "llm_only"


def _cv_role_profile_id(panel: CVPanelLike) -> str:
    try:
        return _profile_service_for_panel(panel).get_role_profile_id("cv")
    except Exception:
        return ""


def _cv_role_model_id(panel: CVPanelLike) -> str:
    try:
        return _profile_service_for_panel(panel).get_role_model_id("cv")
    except Exception:
        return ""


def _cv_role_profile(panel: CVPanelLike):
    try:
        return _profile_service_for_panel(panel).resolve_profile(feature="cv")
    except Exception:
        return None


def _cv_role_profile_and_model(panel: CVPanelLike):
    try:
        return _profile_service_for_panel(panel).resolve_profile_and_model(feature="cv")
    except Exception:
        return None, ""


def _list_panel_cv_models(panel: CVPanelLike) -> list[LLMAvailableModel]:
    profile_service = _profile_service_for_panel(panel)
    signature = _panel_cv_model_catalog_signature(panel)
    cached_signature = str(
        getattr(panel, "_auto_tune_model_catalog_signature", "") or ""
    )
    cached_at = float(getattr(panel, "_auto_tune_model_catalog_checked_at", 0.0) or 0.0)
    cached_rows = getattr(panel, "_auto_tune_model_catalog_rows", None)
    if (
        isinstance(cached_rows, list)
        and signature == cached_signature
        and (time.monotonic() - cached_at) < _MODEL_CATALOG_CACHE_TTL_SECONDS
    ):
        rows = list(cached_rows)
    else:
        rows = []
        try:
            rows = list(_connection_service_for_panel(panel).list_available_models(role="cv"))
        except Exception:
            if isinstance(cached_rows, list):
                rows = list(cached_rows)
            else:
                rows = []
        panel._auto_tune_model_catalog_signature = signature
        panel._auto_tune_model_catalog_checked_at = time.monotonic()
        panel._auto_tune_model_catalog_rows = list(rows)

    seen: set[tuple[str, str]] = set()
    try:
        for row in rows:
            seen.add((row.profile_id, row.model_id))
    except Exception:
        seen = set()

    try:
        role_selection = profile_service.get_role_selection("cv")
    except Exception:
        role_selection = None

    selected_profile_id = str(getattr(role_selection, "profile_id", "") or "").strip()
    selected_model_id = str(getattr(role_selection, "model_id", "") or "").strip()
    if selected_profile_id and not selected_model_id:
        try:
            profile, effective_model_id = profile_service.resolve_profile_and_model(
                feature="cv"
            )
        except Exception:
            profile, effective_model_id = None, ""
        if profile is not None and str(getattr(profile, "id", "") or "") == selected_profile_id:
            selected_model_id = str(effective_model_id or "").strip()
    if selected_profile_id and selected_model_id and (selected_profile_id, selected_model_id) not in seen:
        try:
            profile = profile_service.get_profile(selected_profile_id)
        except Exception:
            profile = None
        if profile is not None:
            rows.append(
                LLMAvailableModel(
                    role="cv",
                    connection_id="selected_role",
                    provider_label=str(profile.label or profile.id),
                    profile_id=profile.id,
                    model_id=selected_model_id,
                    display_label=f"{selected_model_id} · {profile.label or profile.id}",
                    source="selected_role",
                    authenticated=False,
                    configured=True,
                    warning=QCoreApplication.translate(
                        "AutoTuneUI",
                        "Сохранённая модель сейчас недоступна в каталоге.",
                    ),
                )
            )
            seen.add((profile.id, selected_model_id))

    if not rows:
        try:
            profiles = profile_service.list_profiles()
        except Exception:
            profiles = []
        for profile in profiles:
            model_id = str(profile.model or "").strip()
            if not profile.enabled or not model_id:
                continue
            if (profile.id, model_id) in seen:
                continue
            rows.append(
                LLMAvailableModel(
                    role="cv",
                    connection_id="saved_profile",
                    provider_label=str(profile.label or profile.id),
                    profile_id=profile.id,
                    model_id=model_id,
                    display_label=f"{model_id} · {profile.label or profile.id}",
                    source="saved_profile",
                    authenticated=False,
                    configured=True,
                    warning=QCoreApplication.translate(
                        "AutoTuneUI",
                        "Доступ к модели ещё не проверен.",
                    ),
                )
            )
    return rows


def _sync_panel_auto_tune_model_combo(panel: CVPanelLike) -> None:
    combo = getattr(panel, "auto_tune_model_combo", None)
    if combo is None:
        return

    rows = _list_panel_cv_models(panel)
    try:
        role_selection = _profile_service_for_panel(panel).get_role_selection("cv")
    except Exception:
        role_selection = None
    selected_profile_id = str(getattr(role_selection, "profile_id", "") or "").strip()
    selected_model_id = str(getattr(role_selection, "model_id", "") or "").strip()
    if not selected_profile_id:
        selected_profile_id = _cv_role_profile_id(panel)
    if not selected_model_id:
        profile, effective_model_id = _cv_role_profile_and_model(panel)
        selected_model_id = str(effective_model_id or _cv_role_model_id(panel) or "")
        if not selected_profile_id and profile is not None:
            selected_profile_id = str(getattr(profile, "id", "") or "")
    current_profile_id = selected_profile_id or str(
        combo.itemData(combo.currentIndex(), _PANEL_MODEL_PROFILE_ROLE) or ""
    ).strip()
    current_model_id = selected_model_id or str(combo.currentData() or "").strip()

    combo.blockSignals(True)
    combo.clear()

    if not rows:
        combo.addItem(
            QCoreApplication.translate("AutoTuneUI", "VLM не настроен"),
            "",
        )
        combo.setItemData(0, "", _PANEL_MODEL_PROFILE_ROLE)
        combo.setItemData(0, "empty", _PANEL_MODEL_SOURCE_ROLE)
        combo.setToolTip(
            QCoreApplication.translate(
                "AutoTuneUI",
                "Настройте ключ и CV-модель в настройках VLM.",
            )
        )
        combo.setEnabled(False)
        combo.blockSignals(False)
        return

    combo.setEnabled(True)
    combo.setToolTip(
        QCoreApplication.translate(
            "AutoTuneUI",
            "Выбор VLM-модели для CV auto-tune. Список берётся из доступных LiteLLM-подключений.",
        )
    )
    for row in rows:
        display_label = str(row.display_label or f"{row.model_id} · {row.provider_label}")
        combo.addItem(display_label, row.model_id)
        item_index = combo.count() - 1
        combo.setItemData(item_index, row.profile_id, _PANEL_MODEL_PROFILE_ROLE)
        combo.setItemData(item_index, row.source, _PANEL_MODEL_SOURCE_ROLE)
        combo.setItemData(item_index, row.warning or None, Qt.ItemDataRole.ToolTipRole)

    selected_index = -1
    for idx in range(combo.count()):
        item_profile_id = str(combo.itemData(idx, _PANEL_MODEL_PROFILE_ROLE) or "").strip()
        item_model_id = str(combo.itemData(idx, Qt.ItemDataRole.UserRole) or combo.itemText(idx)).strip()
        if item_profile_id == current_profile_id and item_model_id == current_model_id:
            selected_index = idx
            break
    if selected_index < 0 and current_model_id:
        selected_index = combo.findData(current_model_id)
    if selected_index < 0 and combo.count():
        selected_index = 0
    if selected_index >= 0:
        combo.setCurrentIndex(selected_index)
    combo.blockSignals(False)


def _on_panel_auto_tune_model_changed(panel: CVPanelLike, _index: int | None = None) -> None:
    combo = getattr(panel, "auto_tune_model_combo", None)
    if combo is None:
        return
    settings_manager = _settings_manager_for_panel(panel)
    if settings_manager is None:
        return

    index = combo.currentIndex()
    profile_id = str(combo.itemData(index, _PANEL_MODEL_PROFILE_ROLE) or "").strip()
    model_id = str(combo.currentData() or "").strip()
    if not profile_id or not model_id:
        return

    try:
        _profile_service_for_panel(panel).set_role_selection("cv", profile_id, model_id)
    except Exception:
        logger.debug("Failed to persist CV auto-tune model selection", exc_info=True)
        return

    _invalidate_auto_tune_runtime_cache(panel)
    sync_open_auto_tune_settings_views(
        panel,
        refresh_cv=True,
        refresh_llm=False,
    )
    refresh_panel_auto_tune_ui(panel)


def _auto_tune_config_signature(config, panel: CVPanelLike | None = None) -> str:
    try:
        payload = config.to_dict()
        if isinstance(payload, dict):
            payload["_cv_profile_id"] = _cv_role_profile_id(panel) if panel is not None else ""
            payload["_cv_model_id"] = _cv_role_model_id(panel) if panel is not None else ""
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)
    except Exception:
        llm = getattr(config, "llm", None)
        return "|".join(
            [
                _config_mode_value(config),
                _cv_role_profile_id(panel) if panel is not None else "",
                _cv_role_model_id(panel) if panel is not None else "",
                str(getattr(llm, "enabled", False)),
                str(getattr(llm, "timeout", "")),
                str(getattr(llm, "delegate_algorithm_selection", False)),
                str(getattr(llm, "include_full_image_context", False)),
            ]
        )


def _mode_ui_metadata(panel: CVPanelLike, config):
    if _config_mode_value(config) == "heuristic":
        return (
            "",
            QCoreApplication.translate("AutoTuneUI", "эвристики (частично)"),
            QCoreApplication.translate(
                "AutoTuneUI",
                "Эвристический auto-tune реализован частично и может давать неполные параметры.",
            ),
        )
    return (
        "",
        QCoreApplication.translate("AutoTuneUI", "VLM"),
        QCoreApplication.translate(
            "AutoTuneUI",
            "Автоподбор CV сейчас выполняется только через VLM.",
        ),
    )


def _sync_auto_tune_mode_combo_from_config(panel: CVPanelLike, config) -> None:
    try:
        combo = getattr(panel, "auto_tune_mode_combo", None)
        if combo is None:
            return
        selected_mode = _config_mode_value(config)
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(QCoreApplication.translate("AutoTuneUI", "VLM"), "llm_only")
        combo.addItem(
            QCoreApplication.translate("AutoTuneUI", "Эвристики (частично)"),
            "heuristic",
        )
        index = combo.findData(selected_mode)
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.blockSignals(False)
        combo.setToolTip(
            QCoreApplication.translate(
                "AutoTuneUI",
                "Выберите VLM для анализа изображения моделью или эвристики для локального частичного подбора.",
            )
        )
        combo.setVisible(True)
    except Exception:
        logger.debug("Failed to sync auto-tune mode combo from config", exc_info=True)


def _invalidate_auto_tune_runtime_cache(panel: CVPanelLike) -> None:
    try:
        setattr(panel, "_auto_tuner", None)
        if hasattr(panel, "_auto_tune_config_signature"):
            delattr(panel, "_auto_tune_config_signature")
    except Exception:
        logger.debug("Failed to invalidate cached auto-tune runtime", exc_info=True)


def _sync_delegate_checkbox_from_config(panel: CVPanelLike, config) -> None:
    try:
        checkbox = getattr(panel, "delegate_algo_chk", None)
        if checkbox is None:
            return
        expected = bool(getattr(config.llm, "delegate_algorithm_selection", False))
        if bool(checkbox.isChecked()) == expected:
            return
        checkbox.blockSignals(True)
        checkbox.setChecked(expected)
        checkbox.blockSignals(False)
    except Exception:
        pass


def _cv_model_summary(panel: CVPanelLike, config) -> tuple[str, bool]:
    profile, model_id = _cv_role_profile_and_model(panel)
    if profile is None or not model_id:
        return QCoreApplication.translate("AutoTuneUI", "CV-модель: не назначена"), True

    summary = QCoreApplication.translate(
        "AutoTuneUI",
        "CV-модель: {model} · {label}",
    ).format(
        model=str(model_id or QCoreApplication.translate("AutoTuneUI", "без модели")),
        label=str(profile.label or profile.id or QCoreApplication.translate("AutoTuneUI", "без имени")),
    )
    return summary, not bool(getattr(profile, "enabled", True))


def _current_output_modes_to_preserve(panel: CVPanelLike) -> tuple[str, ...]:
    try:
        editor = getattr(panel, "method_params_editor", None)
        if editor is None:
            return ()
        current_params = editor.get_params()
        if not isinstance(current_params, dict):
            return ()
        return normalize_output_modes(current_params.get("output_mode"), default=())
    except Exception:
        return ()


def _full_image_context_enabled(panel: CVPanelLike) -> bool:
    try:
        config, _ = _resolve_auto_tune_config(panel)
        return bool(getattr(config.llm, "include_full_image_context", False))
    except Exception:
        return False


def _get_full_canvas_image(panel: CVPanelLike):
    try:
        from ..utils.roi import qimage_to_numpy_bgr

        base = require_real_source_image(
            panel,
            operation="auto_tune_full_canvas_context",
            check_selected_area=False,
        )
        if base.ok:
            return qimage_to_numpy_bgr(base.pixmap.toImage())
    except Exception:
        pass
    return None


def _compose_context_request_image(primary_image, context_image):
    if primary_image is None or context_image is None:
        return primary_image

    try:
        import cv2
        import numpy as np

        def _ensure_bgr_uint8(image):
            prepared = image
            if not isinstance(prepared, np.ndarray) or prepared.size == 0:
                return None
            if prepared.dtype != np.uint8:
                prepared = np.clip(prepared, 0, 255).astype(np.uint8)
            if prepared.ndim == 2:
                prepared = cv2.cvtColor(prepared, cv2.COLOR_GRAY2BGR)
            elif prepared.ndim == 3 and prepared.shape[2] == 4:
                prepared = cv2.cvtColor(prepared, cv2.COLOR_BGRA2BGR)
            elif prepared.ndim != 3 or prepared.shape[2] != 3:
                return None
            return prepared

        def _resize(image, max_width: int, max_height: int, upscale_limit: float = 3.0):
            height, width = image.shape[:2]
            if height <= 0 or width <= 0:
                return image
            scale = min(
                float(max_width) / float(width),
                float(max_height) / float(height),
            )
            scale = max(scale, 1.0)
            scale = min(scale, upscale_limit)
            if abs(scale - 1.0) < 1e-3:
                return image
            interpolation = cv2.INTER_CUBIC if scale > 1.0 else cv2.INTER_AREA
            return cv2.resize(
                image,
                (
                    max(1, int(round(width * scale))),
                    max(1, int(round(height * scale))),
                ),
                interpolation=interpolation,
            )

        roi = _ensure_bgr_uint8(primary_image)
        context = _ensure_bgr_uint8(context_image)
        if roi is None or context is None:
            return primary_image

        roi = _resize(roi, 700, 560, upscale_limit=3.0)
        context = _resize(context, 700, 560, upscale_limit=1.0)

        pad = 16
        label_height = 34
        divider_width = 2
        canvas_bg = (22, 24, 29)
        text_color = (235, 237, 240)
        border_color = (90, 96, 108)

        content_height = max(roi.shape[0], context.shape[0])
        left_width = roi.shape[1]
        right_width = context.shape[1]
        canvas_height = content_height + label_height + pad * 2
        canvas_width = left_width + right_width + pad * 3 + divider_width

        canvas = np.full((canvas_height, canvas_width, 3), canvas_bg, dtype=np.uint8)

        def _draw_card(image, x: int, label: str) -> int:
            height, width = image.shape[:2]
            y = pad + label_height + max(0, (content_height - height) // 2)
            x2 = x + width
            y2 = y + height
            cv2.rectangle(
                canvas,
                (x - 1, y - 1),
                (x2, y2),
                border_color,
                1,
            )
            canvas[y:y2, x:x2] = image
            cv2.putText(
                canvas,
                label,
                (x, pad + 22),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.62,
                text_color,
                1,
                cv2.LINE_AA,
            )
            return x2

        left_x = pad
        right_x = left_x + left_width + pad + divider_width
        _draw_card(roi, left_x, "Selected ROI")
        canvas[:, left_x + left_width + (pad // 2) : left_x + left_width + (pad // 2) + divider_width] = border_color
        _draw_card(context, right_x, "Full image context")
        cv2.putText(
            canvas,
            "Use ROI as primary target; full image is scene context.",
            (pad, canvas_height - 8),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (180, 186, 196),
            1,
            cv2.LINE_AA,
        )
        return canvas
    except Exception as exc:
        logger.debug("Failed to compose full-image context for VLM request: %s", exc)
        return primary_image


def prepare_tuning_images(panel: CVPanelLike):
    from ..utils.roi import get_selected_roi

    analysis_image = None
    request_image = None
    context_image_preview = None

    try:
        apply_to_full = panel.apply_to_full_image_chk.isChecked()
        roi_selected, _roi_rect = get_selected_roi(panel)
        roi_error = getattr(panel, "last_roi_error", {}) or {}
        roi_error_code = str(roi_error.get("code") or "")
        full_image = _get_full_canvas_image(panel)

        if roi_selected is not None:
            analysis_image = roi_selected
        elif apply_to_full and full_image is not None:
            analysis_image = full_image

        if (
            analysis_image is None
            and not roi_error_code
            and hasattr(panel, "last_roi")
            and panel.last_roi is not None
        ):
            analysis_image = panel.last_roi

        if (
            _full_image_context_enabled(panel)
            and full_image is not None
            and analysis_image is not None
            and getattr(analysis_image, "size", 0) > 0
        ):
            same_dimensions = tuple(getattr(analysis_image, "shape", ())[:2]) == tuple(
                getattr(full_image, "shape", ())[:2]
            )
            if not same_dimensions:
                context_image_preview = full_image

        request_image = (
            _compose_context_request_image(analysis_image, context_image_preview)
            if context_image_preview is not None
            else analysis_image
        )
    except Exception as exc:
        logger.warning("Failed to prepare images for auto-tune: %s", exc)
        request_image = analysis_image

    return analysis_image, request_image, context_image_preview


def _update_auto_tune_status_label(panel: CVPanelLike) -> None:
    label = getattr(panel, "auto_tune_status_label", None)
    if label is None:
        return

    try:
        config, _ = _resolve_auto_tune_config(panel)
        _sync_delegate_checkbox_from_config(panel, config)
        _, mode_summary, _ = _mode_ui_metadata(panel, config)
        model_summary, model_warning = _cv_model_summary(panel, config)
        delegate_state = (
            QCoreApplication.translate("AutoTuneUI", "AI включён")
            if _delegate_algorithm_enabled(panel)
            else QCoreApplication.translate("AutoTuneUI", "текущая операция")
        )
        auto_apply_checkbox = getattr(panel, "auto_apply_future_chk", None)
        auto_apply_enabled = bool(
            auto_apply_checkbox.isChecked() if auto_apply_checkbox is not None else False
        )
        future_state = (
            QCoreApplication.translate("AutoTuneUI", "авто")
            if auto_apply_enabled
            else QCoreApplication.translate("AutoTuneUI", "вручную")
        )
        prompt_state_suffix = ""
        if _active_auto_tune_prompt(panel):
            prompt_state_suffix = QCoreApplication.translate(
                "AutoTuneUI",
                " | Prompt: {mode}",
            ).format(mode=_auto_tune_prompt_mode_summary(panel))
        line1 = QCoreApplication.translate("AutoTuneUI",
            "Параметры: {mode} | Выбор операции: {method}"
        ).format(mode=mode_summary, method=delegate_state)
        line2 = QCoreApplication.translate("AutoTuneUI", "{model} | Новые ROI: {future}").format(
            model=model_summary,
            future=future_state,
        ) + prompt_state_suffix
        label.setText(f"{line1}\n{line2}")
        if model_warning:
            label.setStyleSheet(
                "color: #d19a66; font-size: 11px; padding: 2px 0 4px 0; font-weight: 600;"
            )
        else:
            label.setStyleSheet(
                "color: #9aa4b2; font-size: 11px; padding: 2px 0 4px 0;"
            )
    except Exception:
        label.setText("")
        label.setStyleSheet(
            "color: #9aa4b2; font-size: 11px; padding: 2px 0 4px 0;"
        )


def refresh_panel_auto_tune_ui(panel: CVPanelLike) -> None:
    config = None
    try:
        config, _ = _resolve_auto_tune_config(panel)
    except Exception:
        pass

    try:
        _sync_llm_debug_toggle_from_settings(panel)
    except Exception:
        pass

    try:
        if config is not None:
            _sync_auto_tune_mode_combo_from_config(panel, config)
    except Exception:
        pass

    try:
        _sync_panel_auto_tune_model_combo(panel)
    except Exception:
        logger.debug("Failed to sync panel auto-tune model combo", exc_info=True)

    try:
        update_auto_tune_button_label(panel)
    except Exception:
        pass

    try:
        _update_auto_tune_button_visibility(panel)
    except Exception:
        pass

    try:
        visible = should_show_llm_debug_panel(panel)
        if hasattr(panel, "llm_decision_debug_view"):
            panel.llm_decision_debug_view.setVisible(visible)
        if hasattr(panel, "llm_debug_text"):
            panel.llm_debug_text.setVisible(visible)
    except Exception:
        pass

    try:
        _update_auto_tune_prompt_controls(panel)
    except Exception:
        pass

    try:
        editor_controls = getattr(
            getattr(panel, "method_params_editor", None),
            "_auto_tune_controls",
            None,
        )
        if editor_controls is not None:
            editor_controls.refresh_controls()
    except Exception:
        pass

    try:
        _update_auto_tune_status_label(panel)
    except Exception:
        pass

    controls = getattr(panel, "processing_agent_controls", None)
    if controls is not None:
        controls.refresh()


def get_auto_tuner(panel: CVPanelLike):
    """Returns the AutoTuner (lazy initialization)."""
    try:
        from vision.auto_tune import AutoTuner

        config, _ = _resolve_auto_tune_config(panel)
        signature = _auto_tune_config_signature(config, panel)
        cached_signature = getattr(panel, "_auto_tune_config_signature", None)
        cached_tuner = getattr(panel, "_auto_tuner", None)

        if cached_tuner is None or cached_signature != signature:
            panel._auto_tuner = AutoTuner(config, settings_manager=_settings_manager_for_panel(panel))
            panel._auto_tune_config_signature = signature
            profile, effective_model = _cv_role_profile_and_model(panel)
            logger.info(
                "AutoTune runtime refreshed: mode=%s cv_profile=%s model=%s delegate=%s",
                _config_mode_value(config),
                str(getattr(profile, "id", "") or ""),
                str(effective_model or ""),
                bool(
                    getattr(
                        getattr(config, "llm", None),
                        "delegate_algorithm_selection",
                        False,
                    )
                ),
            )
    except Exception as e:
        logger.error(f"Failed to load AutoTuner: {e}")
        return None
    return panel._auto_tuner


def _build_debug_analysis_info(panel: CVPanelLike, image) -> str:
    from vision.auto_tune.base import ImageAnalyzer

    analyzer = ImageAnalyzer(settings_manager=_settings_manager_for_panel(panel))
    analysis = analyzer.analyze(image)
    return (
        QCoreApplication.translate(
            "CVMessages",
            "Размер: {width}x{height}\n"
            "Яркость (среднее): {brightness_mean:.1f}\n"
            "Насыщенность (среднее): {saturation_mean:.1f}\n"
            "Плотность краёв: {edge_density:.4f}\n"
            "Контраст высокий: {is_high_contrast}\n"
            "Цветное: {is_colorful}\n"
            "Шумное: {is_noisy}",
        ).format(
            width=analysis.width,
            height=analysis.height,
            brightness_mean=analysis.brightness_mean,
            saturation_mean=analysis.saturation_mean,
            edge_density=analysis.edge_density,
            is_high_contrast=analysis.is_high_contrast,
            is_colorful=analysis.is_colorful,
            is_noisy=analysis.is_noisy,
        )
    )


def _build_debug_image_format(document, image) -> Optional[QTextImageFormat]:
    if image is None:
        return None

    try:
        import cv2
        import numpy as np

        preview = image
        if not isinstance(preview, np.ndarray) or preview.size == 0:
            return None
        if preview.dtype != np.uint8:
            preview = np.clip(preview, 0, 255).astype(np.uint8)
        if preview.ndim not in (2, 3):
            return None

        height, width = preview.shape[:2]
        if height <= 0 or width <= 0:
            return None

        max_dim = 360
        scale = min(1.0, float(max_dim) / float(max(height, width)))
        if scale < 1.0:
            preview = cv2.resize(
                preview,
                (
                    max(1, int(round(width * scale))),
                    max(1, int(round(height * scale))),
                ),
                interpolation=cv2.INTER_AREA,
            )

        success, encoded = cv2.imencode(".png", preview)
        if not success:
            return None

        qimage = QImage.fromData(encoded.tobytes(), "PNG")
        if qimage.isNull():
            return None

        resource_name = f"llm-debug://preview-{uuid4().hex}.png"
        document.addResource(
            QTextDocument.ResourceType.ImageResource,
            QUrl(resource_name),
            qimage,
        )
        image_format = QTextImageFormat()
        image_format.setName(resource_name)
        image_format.setWidth(float(qimage.width()))
        image_format.setHeight(float(qimage.height()))
        return image_format
    except Exception as exc:
        logger.debug(f"Failed to encode auto-tune diagnostics image preview: {exc}")
        return None


def _insert_debug_section(
    cursor: QTextCursor,
    document,
    title: str,
    text: str,
    image_preview=None,
    context_image_preview=None,
) -> None:
    cursor.insertHtml(
        "<div style='margin: 0 0 14px 0;'>"
        "<div style='font-weight: 700; margin-bottom: 8px;'>"
        f"{escape(title)}"
        "</div>"
    )
    previews = []
    if image_preview is not None:
        previews.append((QCoreApplication.translate("CVMessages", "Выделенная область (ROI)"), image_preview))
    if context_image_preview is not None:
        previews.append((QCoreApplication.translate("CVMessages", "Основное изображение"), context_image_preview))
    for label, preview_image in previews:
        cursor.insertHtml(
            "<div style='font-size: 11px; color: gray; margin: 0 0 6px 0;'>"
            f"{escape(label)}"
            "</div>"
        )
        image_format = _build_debug_image_format(document, preview_image)
        if image_format is not None:
            cursor.insertImage(image_format)
            cursor.insertHtml("<div style='margin-bottom: 12px;'></div>")
    cursor.insertHtml(
        "<pre style='white-space: pre-wrap; font-family: Consolas, \"Courier New\", monospace;"
        " font-size: 12px; line-height: 1.35; background: rgba(128,128,128,0.12);"
        " border: 1px solid gray; border-radius: 4px; padding: 8px; margin: 0;'>"
        f"{escape(text)}"
        "</pre>"
        "</div>"
    )


def _selected_element_id(panel: CVPanelLike) -> Optional[str]:
    try:
        canvas = getattr(getattr(panel, "mw", None), "canvas_controller", None)
        subject = getattr(canvas, "selection_subject", None)
        if canvas is None:
            return None
        return getattr(subject, "id", None)
    except Exception:
        return None


def _selection_context_key(panel: CVPanelLike) -> str:
    getter = getattr(panel, "current_selection_context_token", None)
    if not callable(getter):
        return str(_selected_element_id(panel) or "")
    try:
        return str(getter().stable_key)
    except Exception:
        logger.exception("Failed to snapshot selection context for auto-tune")
        return ""


def _selection_guard_allows_apply(
    panel: CVPanelLike,
    selection_guard_id: Optional[str],
    selection_guard_context: str = "",
) -> bool:
    if not selection_guard_id:
        return not selection_guard_context or _selection_context_key(panel) == selection_guard_context
    if _selected_element_id(panel) != selection_guard_id:
        return False
    return not selection_guard_context or _selection_context_key(panel) == selection_guard_context


def _auto_tune_request_key(
    panel: CVPanelLike,
    selection_guard_id: Optional[str],
    request_prompt: Optional[str] = None,
) -> str:
    selected_id = selection_guard_id or _selected_element_id(panel)
    context_key = _selection_context_key(panel)
    base_key = str(selected_id or f"panel:{id(panel)}:no-selection")
    if context_key:
        base_key = f"{base_key}:context:{context_key}"
    prompt_hash = _auto_tune_prompt_hash(request_prompt)
    if not prompt_hash:
        return base_key
    return f"{base_key}:prompt:{prompt_hash}"


def _auto_tune_max_parallel_requests(panel: CVPanelLike) -> int:
    try:
        profile = _cv_role_profile(panel)
        model = str(getattr(profile, "model", "") or "").strip().lower()
        if str(getattr(profile, "kind", "") or "").strip().lower() == "direct" and model.startswith(
            ("ollama/", "lm_studio/", "local/")
        ):
            return 1
    except Exception:
        pass
    return 4


def _get_auto_tune_dispatcher(panel: CVPanelLike) -> AutoTuneRequestDispatcher:
    dispatcher = getattr(panel, "_auto_tune_request_dispatcher", None)
    if dispatcher is None:
        dispatcher = AutoTuneRequestDispatcher(
            lambda: _auto_tune_max_parallel_requests(panel)
        )
        setattr(panel, "_auto_tune_request_dispatcher", dispatcher)
    return dispatcher


def start_auto_tune_async(
    panel: CVPanelLike,
    selection_guard_id: Optional[str] = None,
    show_dialog: bool = False,
):
    """Non-blocking launch of auto-tune for auto-applying to the ROI."""
    return on_auto_tune(
        panel,
        async_mode=True,
        selection_guard_id=selection_guard_id,
        show_dialog=show_dialog,
    )


def on_auto_tune(
    panel: CVPanelLike,
    async_mode: bool = False,
    selection_guard_id: Optional[str] = None,
    show_dialog: bool = True,
):
    """Handler for a press of the Auto button."""
    from screen_selector.program_mode_runtime import program_mode_projection_error
    projection_error = program_mode_projection_error(panel)
    if projection_error:
        panel.metrics_label.setText(QCoreApplication.translate(
            "AutoTuneUI", "Подбор CV заблокирован: режим программы не восстановлен. {reason}"
        ).format(reason=projection_error))
        return
    tasks = getattr(panel, "auto_tune_tasks", None)
    if tasks is not None and tasks.busy:
        panel.metrics_label.setText(QCoreApplication.translate(
            "AutoTuneUI", "Выполняется задание ROI. Дождитесь завершения или остановите его в агенте."
        ))
        return
    background = getattr(panel, "background_auto_tune", None)
    if (background is not None and _selected_element_id(panel)
            and not panel.apply_to_full_image_chk.isChecked()
            and get_current_algo_ui_mode(panel) == UI_MODE_SINGLE_METHOD):
        request_id = None
        try:
            user_goal, prompt_mode, prompt_revision = _snapshot_auto_tune_prompt(panel)
            request_id = background.capture_target()
            if not background.submit(request_id, user_goal=user_goal or "",
                                     delegate_algorithm=_delegate_algorithm_enabled(panel)):
                raise ValueError("Background CV request was not submitted")
            _consume_auto_tune_prompt_if_needed(
                panel, request_prompt=user_goal, request_mode=prompt_mode,
                request_revision=prompt_revision,
            )
            return request_id
        except (ValueError, RuntimeError) as exc:
            if request_id is not None:
                background.cancel(request_id, "submission_failed")
            background.report_admission_error(_selected_element_id(panel), exc)
            return
    tuner = get_auto_tuner(panel)
    if tuner is None:
        return

    if selection_guard_id is None:
        selection_guard_id = _selected_element_id(panel)
    selection_guard_context = _selection_context_key(panel)
    request_user_goal, request_prompt_mode, request_prompt_revision = (
        _snapshot_auto_tune_prompt(panel)
    )
    request_key = _auto_tune_request_key(
        panel,
        selection_guard_id,
        request_user_goal,
    )

    # Get the image for analysis
    image = None
    request_image = None
    context_image_preview = None
    try:
        image, request_image, context_image_preview = prepare_tuning_images(panel)
    except Exception as e:
        logger.warning(f"Failed to get the image: {e}")
        request_image = image

    if image is None or image.size == 0:
        roi_error = getattr(panel, "last_roi_error", {}) or {}
        roi_error_code = str(roi_error.get("code") or "")
        if roi_error_code in {"selection_area_geometry_only", "source_image_missing"}:
            message = str(
                roi_error.get("message")
                or QCoreApplication.translate(
                    "AutoTuneUI",
                    "Нужен реальный источник изображения для auto-tune.",
                )
            )
            panel.metrics_label.setText(message)
            if show_dialog:
                notifications.warning(
                    panel,
                    QCoreApplication.translate(
                        "AutoTuneUI",
                        "Auto-tune недоступен для geometry-only области",
                    ),
                    message,
                )
            logger.warning(
                "AutoTuneUI: auto-tune blocked by ROI diagnostic code=%s message=%s",
                roi_error_code,
                message,
            )
        else:
            panel.metrics_label.setText(
                QCoreApplication.translate(
                    "AutoTuneUI",
                    "Выделите область или включите 'Всё изображение'",
                )
            )
        return

    current_output_modes = _current_output_modes_to_preserve(panel)

    # Check the mode that delegates method selection.
    delegate_algo = (
        hasattr(panel, "delegate_algo_chk") and panel.delegate_algo_chk.isChecked()
    )

    if delegate_algo:
        # Combined mode: the VLM chooses the method and parameters in one request.
        from vision.auto_tune.config import get_config, TuningMode

        config = get_config(_settings_manager_for_panel(panel))

        uses_vlm = config.mode is TuningMode.LLM_ONLY

        # Image analysis to display in debug
        analysis_info = ""
        try:
            analysis_info = _build_debug_analysis_info(panel, image)
            if context_image_preview is not None:
                analysis_info += QCoreApplication.translate(
                    "CVMessages",
                    "\n"
                    "Контекст: добавлено основное изображение",
                )

            if hasattr(panel, "update_llm_debug"):
                prompt_block = (
                    QCoreApplication.translate(
                        "CVMessages",
                        "\n\n"
                        "Prompt пользователя:\n"
                        "{request_user_goal}",
                    ).format(request_user_goal=request_user_goal)
                    if request_user_goal
                    else ""
                )
                panel.update_llm_debug(
                    request_info=(
                        QCoreApplication.translate(
                            "CVMessages",
                            "Анализ изображения:\n"
                            "{analysis_info}\n\n"
                            "Запрос: выбор алгоритма + параметры "
                            "(объединённый){prompt_block}",
                        ).format(analysis_info=analysis_info, prompt_block=prompt_block)
                    ),
                    response_info=None,
                    append=False,
                    image_preview=image,
                    context_image_preview=context_image_preview,
                )
        except Exception as e:
            logger.warning(f"Failed to get analysis for debug: {e}")

        algo_result = None
        params_result = None

        if uses_vlm:
            # Use the progress dialog for the combined VLM request.
            from .llm_dialog import (
                LLMProgressDialog,
                show_llm_error_dialog,
                show_llm_warning_dialog,
            )

            def combined_task(progress=None, cancel_requested=None):
                return invoke_auto_tuner(
                    tuner, delegate_algorithm=True, image=image,
                    user_goal=request_user_goal,
                    request_image=request_image,
                    progress_callback=progress,
                    cancel_requested=cancel_requested,
                )

            if async_mode:
                panel.metrics_label.setText(
                    QCoreApplication.translate("AutoTuneUI", "Подбираем метод и параметры...")
                )

                def _start_combined_async_request(on_done):
                    dialog = LLMProgressDialog(
                        panel,
                        title=QCoreApplication.translate("AutoTuneUI", "VLM подбор параметров"),
                        message=QCoreApplication.translate("AutoTuneUI",
                            "Модель выбирает алгоритм и подбирает параметры..."
                        ),
                    )
                    if hasattr(dialog, "set_timeout_seconds"):
                        dialog.set_timeout_seconds(
                            float(getattr(config.llm, "timeout", 0.0) or 0.0) * 60.0
                        )

                    def _complete_combined_async(success: bool, result_payload):
                        try:
                            if not _selection_guard_allows_apply(
                                panel,
                                selection_guard_id,
                                selection_guard_context,
                            ):
                                logger.debug(
                                    "Skipping async auto-tune result: selected element changed"
                                )
                                panel.metrics_label.setText(
                                    QCoreApplication.translate(
                                        "AutoTuneUI",
                                        "Результат auto-tune отклонён: рамка, геометрия или кадр изменились во время обработки.",
                                    )
                                )
                                return

                            if not success:
                                if result_payload == "Отменено пользователем":
                                    panel.metrics_label.setText(
                                        QCoreApplication.translate("AutoTuneUI", "Запрос отменён пользователем")
                                    )
                                else:
                                    if show_dialog:
                                        show_llm_error_dialog(
                                            panel,
                                            str(result_payload),
                                            QCoreApplication.translate("AutoTuneUI", "Ошибка VLM"),
                                        )
                                    panel.metrics_label.setText(
                                        QCoreApplication.translate(
                                            "AutoTuneUI",
                                            "Ошибка VLM: {}",
                                        ).format(result_payload)
                                    )
                                    if hasattr(panel, "update_llm_debug"):
                                        panel.update_llm_debug(
                                            request_info=None,
                                            response_info=QCoreApplication.translate(
                                                "CVMessages",
                                                "ОШИБКА: {result_payload}",
                                            ).format(result_payload=result_payload),
                                            append=True,
                                        )
                                return

                            algo_result_async, params_result_async = result_payload

                            warnings = getattr(algo_result_async, "warnings", None)
                            if warnings:
                                detailed = "\n".join(warnings)
                                if show_dialog:
                                    show_llm_warning_dialog(
                                        panel,
                                        detailed,
                                        QCoreApplication.translate("AutoTuneUI", "Предупреждение VLM"),
                                    )

                            if hasattr(panel, "update_llm_debug") and algo_result_async:
                                response_info = (
                                    QCoreApplication.translate(
                                        "CVMessages",
                                        "Выбранный алгоритм: {algorithm}\n"
                                        "Уверенность: {confidence:.2f}\n"
                                        "Обоснование: {reasoning}\n"
                                        "Параметры: {params}",
                                    ).format(
                                        algorithm=algo_result_async.algorithm,
                                        confidence=algo_result_async.confidence,
                                        reasoning=algo_result_async.reasoning,
                                        params=params_result_async.params,
                                    )
                                )
                                if algo_result_async.alternatives:
                                    response_info += QCoreApplication.translate(
                                        "CVMessages",
                                        "\n\n"
                                        "Альтернативы:",
                                    )
                                    for alt in algo_result_async.alternatives:
                                        response_info += (
                                            f"\n  - {alt.get('algorithm', 'N/A')} "
                                            f"({alt.get('confidence', 0):.2f})"
                                        )
                                panel.update_llm_debug(
                                    request_info=None,
                                    response_info=response_info,
                                    append=True,
                                )

                            threshold = config.llm.algorithm_selection_confidence_threshold
                            if algo_result_async.confidence >= threshold:
                                if set_current_algo_mode(
                                    panel,
                                    algo_result_async.algorithm,
                                    emit_signal=False,
                                ):
                                    update_visible_groups_for_mode(panel)
                                    apply_auto_tuned_params(
                                        panel,
                                        algo_result_async.algorithm,
                                        params_result_async.params,
                                        preserved_output_modes=current_output_modes,
                                    )
                                    conf_pct = int(algo_result_async.confidence * 100)
                                    panel.metrics_label.setText(
                                        QCoreApplication.translate(
                                            "AutoTuneUI",
                                            "Выбран метод: {} ({})\n{}",
                                        ).format(
                                            algo_result_async.algorithm,
                                            f"{conf_pct}%",
                                            algo_result_async.reasoning,
                                        )
                                    )
                                    _consume_auto_tune_prompt_if_needed(
                                        panel,
                                        request_prompt=request_user_goal,
                                        request_mode=request_prompt_mode,
                                        request_revision=request_prompt_revision,
                                    )
                                    panel.apply(
                                        force_save=True,
                                        show_warning_dialogs=show_dialog,
                                    )
                                else:
                                    panel.metrics_label.setText(
                                        QCoreApplication.translate(
                                            "AutoTuneUI",
                                            "Алгоритм '{}' не найден",
                                        ).format(algo_result_async.algorithm)
                                    )
                            else:
                                conf_pct = int(algo_result_async.confidence * 100)
                                panel.metrics_label.setText(
                                    QCoreApplication.translate(
                                        "AutoTuneUI",
                                        "Низкая уверенность: {} ({})\nПорог: {}. {}",
                                    ).format(
                                        algo_result_async.algorithm,
                                        f"{conf_pct}%",
                                        f"{int(threshold * 100)}%",
                                        algo_result_async.reasoning,
                                    )
                                )
                        finally:
                            on_done()

                    dialog.run_task_async(
                        combined_task,
                        _complete_combined_async,
                        show_dialog=show_dialog,
                    )
                    return dialog if show_dialog else None

                dispatcher = _get_auto_tune_dispatcher(panel)
                dispatcher.submit(
                    AutoTuneDispatchRequest(
                        selection_key=request_key,
                        show_dialog=show_dialog,
                        start=_start_combined_async_request,
                        on_duplicate=lambda is_running: panel.metrics_label.setText(
                            QCoreApplication.translate(
                                "AutoTuneUI",
                                "⏳ Автоподбор уже запущен для текущего выделения",
                            )
                            if is_running
                            else QCoreApplication.translate(
                                "AutoTuneUI",
                                "⏳ Автоподбор для текущего выделения уже стоит в очереди",
                            )
                        ),
                        on_queued=lambda queue_size: panel.metrics_label.setText(
                            QCoreApplication.translate(
                                "AutoTuneUI",
                                "🕓 Запрос поставлен в очередь AI ({})",
                            ).format(queue_size)
                        ),
                    )
                )
                return

            dialog = LLMProgressDialog(
                panel,
                title=QCoreApplication.translate("AutoTuneUI", "VLM подбор параметров"),
                message=QCoreApplication.translate("AutoTuneUI",
                    "Модель выбирает алгоритм и подбирает параметры..."
                ),
            )
            if hasattr(dialog, "set_timeout_seconds"):
                dialog.set_timeout_seconds(
                    float(getattr(config.llm, "timeout", 0.0) or 0.0) * 60.0
                )

            success, result = dialog.run_task(combined_task)

            if not success:
                if dialog.was_cancelled:
                    panel.metrics_label.setText(
                        QCoreApplication.translate("AutoTuneUI", "Запрос отменён пользователем")
                    )
                else:
                    show_llm_error_dialog(panel, str(result), QCoreApplication.translate("AutoTuneUI", "Ошибка VLM"))
                    panel.metrics_label.setText(
                        QCoreApplication.translate(
                            "AutoTuneUI",
                            "Ошибка VLM: {}",
                        ).format(result)
                    )

                    if hasattr(panel, "update_llm_debug"):
                        panel.update_llm_debug(
                            request_info=None,
                            response_info=QCoreApplication.translate(
                                "CVMessages",
                                "ОШИБКА: {result}",
                            ).format(result=result),
                            append=True,
                        )
                return

            algo_result, params_result = result

            warnings = getattr(algo_result, "warnings", None)
            if warnings:
                detailed = "\n".join(warnings)
                show_llm_warning_dialog(
                    panel,
                    detailed,
                    QCoreApplication.translate("AutoTuneUI", "Предупреждение VLM"),
                )
        else:
            panel.metrics_label.setText(
                QCoreApplication.translate("AutoTuneUI", "Анализ и подбор параметров...")
            )
            panel.metrics_label.repaint()

            try:
                algo_result, params_result = invoke_auto_tuner(
                    tuner, delegate_algorithm=True, image=image,
                    user_goal=request_user_goal,
                    request_image=request_image,
                )
            except Exception as e:
                logger.exception("Heuristic auto-tune failed")
                panel.metrics_label.setText(
                    QCoreApplication.translate(
                        "AutoTuneUI",
                        "Ошибка: {}",
                    ).format(e)
                )
                if hasattr(panel, "update_llm_debug"):
                    panel.update_llm_debug(
                        request_info=None, response_info=QCoreApplication.translate(
                            "CVMessages",
                            "ОШИБКА: {e}",
                        ).format(e=e), append=True
                    )
                return

        # Update the debug text with the response
        if hasattr(panel, "update_llm_debug") and algo_result:
            response_info = (
                QCoreApplication.translate(
                    "CVMessages",
                    "Выбранный алгоритм: {algorithm}\n"
                    "Уверенность: {confidence:.2f}\n"
                    "Обоснование: {reasoning}\n"
                    "Параметры: {params}",
                ).format(
                    algorithm=algo_result.algorithm,
                    confidence=algo_result.confidence,
                    reasoning=algo_result.reasoning,
                    params=params_result.params,
                )
            )
            if algo_result.alternatives:
                response_info += QCoreApplication.translate("CVMessages", "\n\nАльтернативы:")
                for alt in algo_result.alternatives:
                    response_info += f"\n  - {alt.get('algorithm', 'N/A')} ({alt.get('confidence', 0):.2f})"

            panel.update_llm_debug(
                request_info=None, response_info=response_info, append=True
            )

        # Get the confidence threshold
        threshold = config.llm.algorithm_selection_confidence_threshold

        if algo_result.confidence >= threshold:
            # Set the selected algorithm
            if set_current_algo_mode(
                panel,
                algo_result.algorithm,
                emit_signal=False,
            ):
                update_visible_groups_for_mode(panel)

                # Apply the parameters
                apply_auto_tuned_params(
                    panel,
                    algo_result.algorithm,
                    params_result.params,
                    preserved_output_modes=current_output_modes,
                )

                conf_pct = int(algo_result.confidence * 100)
                panel.metrics_label.setText(
                    QCoreApplication.translate(
                        "AutoTuneUI",
                        "Выбран метод: {} ({})\n{}",
                    ).format(
                        algo_result.algorithm,
                        f"{conf_pct}%",
                        algo_result.reasoning,
                    )
                )
                _consume_auto_tune_prompt_if_needed(
                    panel,
                    request_prompt=request_user_goal,
                    request_mode=request_prompt_mode,
                    request_revision=request_prompt_revision,
                )

                # Apply the algorithm
                panel.apply(
                    force_save=True,
                    show_warning_dialogs=show_dialog,
                )
            else:
                logger.warning(
                    f"Algorithm '{algo_result.algorithm}' not found in selectors"
                )
                panel.metrics_label.setText(
                    QCoreApplication.translate(
                        "AutoTuneUI",
                        "Алгоритм '{}' не найден",
                    ).format(algo_result.algorithm)
                )
        else:
            conf_pct = int(algo_result.confidence * 100)
            panel.metrics_label.setText(
                QCoreApplication.translate(
                    "AutoTuneUI",
                    "Низкая уверенность: {} ({})\nПорог: {}. {}",
                ).format(
                    algo_result.algorithm,
                    f"{conf_pct}%",
                    f"{int(threshold * 100)}%",
                    algo_result.reasoning,
                )
            )
        return

    # Standard mode: only parameter tuning for the current algorithm
    mode = get_current_algo_mode_key(panel)

    from vision.auto_tune.config import get_config, TuningMode

    config = get_config(_settings_manager_for_panel(panel))
    uses_vlm_for_params = config.mode is TuningMode.LLM_ONLY

    result = None

    if uses_vlm_for_params:
        from .llm_dialog import (
            LLMProgressDialog,
            show_llm_error_dialog,
            show_llm_warning_dialog,
        )

        try:
            analysis_info = _build_debug_analysis_info(panel, image)
            if context_image_preview is not None:
                analysis_info += QCoreApplication.translate(
                    "CVMessages",
                    "\n"
                    "Контекст: добавлено основное изображение",
                )
            if hasattr(panel, "update_llm_debug"):
                panel.update_llm_debug(
                    request_info=(
                        QCoreApplication.translate(
                            "CVMessages",
                            "Анализ изображения:\n"
                            "{analysis_info}\n\n"
                            "Запрос: подбор параметров операции {mode}",
                        ).format(analysis_info=analysis_info, mode=mode)
                        + (
                            QCoreApplication.translate(
                                "CVMessages",
                                "\n\n"
                                "Prompt пользователя:\n"
                                "{request_user_goal}",
                            ).format(request_user_goal=request_user_goal)
                            if request_user_goal
                            else ""
                        )
                    ),
                    response_info=None,
                    append=False,
                    image_preview=image,
                    context_image_preview=context_image_preview,
                )
        except Exception as e:
            logger.warning(f"Failed to get params analysis for debug: {e}")

        dialog = LLMProgressDialog(
            panel,
            title=QCoreApplication.translate("AutoTuneUI", "Подбор параметров"),
            message=QCoreApplication.translate(
                "AutoTuneUI",
                "Модель подбирает параметры для {}...",
            ).format(mode),
        )

        def suggest_params_task(progress=None, cancel_requested=None):
            return invoke_auto_tuner(
                tuner, image=image, mode=mode,
                user_goal=request_user_goal,
                request_image=request_image,
                progress_callback=progress,
                cancel_requested=cancel_requested,
            )

        if async_mode:
            panel.metrics_label.setText(
                QCoreApplication.translate(
                    "AutoTuneUI",
                    "Подбираем параметры для {}...",
                ).format(mode)
            )

            def _start_params_async_request(on_done):
                dialog = LLMProgressDialog(
                    panel,
                    title=QCoreApplication.translate("AutoTuneUI", "Подбор параметров"),
                    message=QCoreApplication.translate(
                        "AutoTuneUI",
                        "Модель подбирает параметры для {}...",
                    ).format(mode),
                )
                if hasattr(dialog, "set_timeout_seconds"):
                    dialog.set_timeout_seconds(
                        float(getattr(config.llm, "timeout", 0.0) or 0.0) * 60.0
                    )

                def _complete_params_async(success: bool, params_payload):
                    try:
                        if not _selection_guard_allows_apply(
                            panel,
                            selection_guard_id,
                            selection_guard_context,
                        ):
                            logger.debug(
                                "Skipping async param auto-tune result: selected element changed"
                            )
                            panel.metrics_label.setText(
                                QCoreApplication.translate(
                                    "AutoTuneUI",
                                    "Результат подбора параметров отклонён: рамка, геометрия или кадр изменились.",
                                )
                            )
                            return

                        if not success:
                            if params_payload == "Отменено пользователем":
                                panel.metrics_label.setText(
                                    QCoreApplication.translate("AutoTuneUI", "Подбор параметров отменён")
                                )
                            else:
                                if show_dialog:
                                    show_llm_error_dialog(
                                        panel,
                                        str(params_payload),
                                        QCoreApplication.translate("AutoTuneUI", "Ошибка VLM при подборе параметров"),
                                    )
                                panel.metrics_label.setText(
                                    QCoreApplication.translate(
                                        "AutoTuneUI",
                                        "Ошибка подбора параметров: {}",
                                    ).format(params_payload)
                                )
                                if hasattr(panel, "update_llm_debug"):
                                    panel.update_llm_debug(
                                        request_info=None,
                                        response_info=QCoreApplication.translate(
                                            "CVMessages",
                                            "ОШИБКА: {params_payload}",
                                        ).format(params_payload=params_payload),
                                        append=True,
                                    )
                            return

                        result_async = params_payload
                        if getattr(result_async, "warnings", None):
                            detailed = "\n".join(result_async.warnings)
                            if show_dialog:
                                show_llm_warning_dialog(
                                    panel,
                                    detailed,
                                    QCoreApplication.translate("AutoTuneUI", "Предупреждение VLM"),
                                )

                        if result_async is None or result_async.confidence < 0.1:
                            explanation_text = (
                                result_async.explanation
                                if result_async
                                else QCoreApplication.translate(
                                    "CVMessages",
                                    "Не удалось подобрать параметры",
                                )
                            )
                            panel.metrics_label.setText(
                                QCoreApplication.translate(
                                    "AutoTuneUI",
                                    "{}",
                                ).format(explanation_text)
                            )
                            return

                        if hasattr(panel, "update_llm_debug"):
                            panel.update_llm_debug(
                                request_info=None,
                                response_info=(
                                    QCoreApplication.translate(
                                        "CVMessages",
                                        "Метод: {mode}\n"
                                        "Уверенность: {confidence:.2f}\n"
                                        "Объяснение: {explanation}\n"
                                        "Параметры: {params}",
                                    ).format(
                                        mode=mode,
                                        confidence=result_async.confidence,
                                        explanation=result_async.explanation,
                                        params=result_async.params,
                                    )
                                ),
                                append=True,
                            )

                        apply_auto_tuned_params(
                            panel,
                            mode,
                            result_async.params,
                            preserved_output_modes=current_output_modes,
                        )

                        conf_pct = int(result_async.confidence * 100)
                        panel.metrics_label.setText(
                            QCoreApplication.translate(
                                "AutoTuneUI",
                                "Подбор для {} ({})\n{}",
                            ).format(
                                mode,
                                f"{conf_pct}%",
                                result_async.explanation,
                            )
                        )
                        _consume_auto_tune_prompt_if_needed(
                            panel,
                            request_prompt=request_user_goal,
                            request_mode=request_prompt_mode,
                            request_revision=request_prompt_revision,
                        )
                        panel.apply(
                            force_save=True,
                            show_warning_dialogs=show_dialog,
                        )
                    finally:
                        on_done()

                dialog.run_task_async(
                    suggest_params_task,
                    _complete_params_async,
                    show_dialog=show_dialog,
                )
                return dialog if show_dialog else None

            dispatcher = _get_auto_tune_dispatcher(panel)
            dispatcher.submit(
                AutoTuneDispatchRequest(
                    selection_key=request_key,
                    show_dialog=show_dialog,
                    start=_start_params_async_request,
                    on_duplicate=lambda is_running: panel.metrics_label.setText(
                        QCoreApplication.translate(
                            "AutoTuneUI",
                            "⏳ Автоподбор уже запущен для текущего выделения",
                        )
                        if is_running
                        else QCoreApplication.translate(
                            "AutoTuneUI",
                            "⏳ Автоподбор для текущего выделения уже стоит в очереди",
                        )
                    ),
                    on_queued=lambda queue_size: panel.metrics_label.setText(
                        QCoreApplication.translate(
                            "AutoTuneUI",
                            "🕓 Запрос поставлен в очередь AI ({})",
                        ).format(queue_size)
                    ),
                )
            )
            return

        if hasattr(dialog, "set_timeout_seconds"):
            dialog.set_timeout_seconds(
                float(getattr(config.llm, "timeout", 0.0) or 0.0) * 60.0
            )

        success, params_result = dialog.run_task(suggest_params_task)

        if not success:
            if dialog.was_cancelled:
                panel.metrics_label.setText(QCoreApplication.translate("AutoTuneUI", "Подбор параметров отменён"))
            else:
                show_llm_error_dialog(
                    panel,
                    str(params_result),
                    QCoreApplication.translate("AutoTuneUI", "Ошибка VLM при подборе параметров"),
                )
                panel.metrics_label.setText(
                    QCoreApplication.translate(
                        "AutoTuneUI",
                        "Ошибка подбора параметров: {}",
                    ).format(params_result)
                )
                if hasattr(panel, "update_llm_debug"):
                    panel.update_llm_debug(
                        request_info=None,
                        response_info=QCoreApplication.translate(
                            "CVMessages",
                            "ОШИБКА: {params_result}",
                        ).format(params_result=params_result),
                        append=True,
                    )
            return

        result = params_result

        if getattr(result, "warnings", None):
            detailed = "\n".join(result.warnings)
            show_llm_warning_dialog(panel, detailed, QCoreApplication.translate("AutoTuneUI", "Предупреждение VLM"))
    else:
        try:
            result = invoke_auto_tuner(
                tuner, image=image, mode=mode,
                user_goal=request_user_goal,
                request_image=request_image,
            )
        except Exception as e:
            logger.exception("Heuristic auto-tune failed")
            panel.metrics_label.setText(
                QCoreApplication.translate(
                    "AutoTuneUI",
                    "Ошибка: {}",
                ).format(e)
            )
            return

    if result is None or result.confidence < 0.1:
        explanation_text = (
            result.explanation if result else QCoreApplication.translate(
                "CVMessages",
                "Не удалось подобрать параметры",
            )
        )
        panel.metrics_label.setText(
            QCoreApplication.translate(
                "AutoTuneUI",
                "{}",
            ).format(explanation_text)
        )
        return

    if uses_vlm_for_params and hasattr(panel, "update_llm_debug"):
        panel.update_llm_debug(
            request_info=None,
            response_info=(
                QCoreApplication.translate(
                    "CVMessages",
                    "Метод: {mode}\n"
                    "Уверенность: {confidence:.2f}\n"
                    "Объяснение: {explanation}\n"
                    "Параметры: {params}",
                ).format(
                    mode=mode,
                    confidence=result.confidence,
                    explanation=result.explanation,
                    params=result.params,
                )
            ),
            append=True,
        )

    # Apply the tuned parameters
    apply_auto_tuned_params(
        panel,
        mode,
        result.params,
        preserved_output_modes=current_output_modes,
    )

    # Show the result
    conf_pct = int(result.confidence * 100)
    panel.metrics_label.setText(
        QCoreApplication.translate(
            "AutoTuneUI",
            "Авто ({}): {}",
        ).format(f"{conf_pct}%", result.explanation)
    )
    if uses_vlm_for_params:
        _consume_auto_tune_prompt_if_needed(
            panel,
            request_prompt=request_user_goal,
            request_mode=request_prompt_mode,
            request_revision=request_prompt_revision,
        )

    # Apply the algorithm
    panel.apply(
        force_save=True,
        show_warning_dialogs=show_dialog,
    )


def on_delegate_algo_toggled(panel: CVPanelLike, checked: bool):
    try:
        try:
            from vision.auto_tune.config import get_config, set_config

            settings_manager = _settings_manager_for_panel(panel)
            config = get_config(settings_manager)
            config.llm.delegate_algorithm_selection = bool(checked)
            set_config(config, settings_manager=settings_manager)
        except Exception:
            pass
        sync_open_auto_tune_settings_views(panel)
        refresh_panel_auto_tune_ui(panel)
    except Exception as e:
        logger = logging.getLogger(__name__)
        logger.warning(f"Error in on_delegate_algo_toggled: {e}")


def on_auto_tune_mode_changed(
    panel: CVPanelLike,
    mode_value: str | None = None,
):
    try:
        from vision.auto_tune.config import TuningMode, get_config, set_config

        raw_mode = str(
            mode_value
            or getattr(
                getattr(panel, "auto_tune_mode_combo", None),
                "currentData",
                lambda: "llm_only",
            )()
            or "llm_only"
        ).strip()
        mode = TuningMode.HEURISTIC if raw_mode == "heuristic" else TuningMode.LLM_ONLY
        settings_manager = _settings_manager_for_panel(panel)
        config = get_config(settings_manager)
        config.mode = mode
        config.llm.enabled = mode is TuningMode.LLM_ONLY
        set_config(config, settings_manager=settings_manager)
        if mode is TuningMode.HEURISTIC:
            logger.warning(
                "CV auto-tune switched to partial heuristic mode from panel"
            )
            notifications.warning(
                panel,
                QCoreApplication.translate(
                    "AutoTuneUI", "Эвристики реализованы частично"
                ),
                QCoreApplication.translate(
                    "AutoTuneUI",
                    "Эвристический auto-tune реализован частично и может давать неполные параметры. "
                    "Для основного сценария используйте VLM.",
                ),
            )
        _invalidate_auto_tune_runtime_cache(panel)
        sync_open_auto_tune_settings_views(panel)
        refresh_panel_auto_tune_ui(panel)
    except Exception as exc:
        logger.warning("Error in on_auto_tune_mode_changed: %s", exc)


def update_llm_debug(
    panel: CVPanelLike,
    request_info: str = None,
    response_info: str = None,
    append: bool = False,
    image_preview=None,
    context_image_preview=None,
):
    if not request_info and not response_info:
        return

    debug_view = getattr(panel, "llm_decision_debug_view", None)
    if debug_view is not None:
        try:
            debug_view.set_payload(
                build_auto_tune_llm_debug_payload(
                    request_info=request_info,
                    response_info=response_info,
                    image_preview=image_preview,
                    context_image_preview=context_image_preview,
                ),
                append=append,
            )
        except Exception:
            logger.debug("Failed to update shared auto-tune VLM debug view", exc_info=True)

    if not hasattr(panel, "llm_debug_text"):
        return

    editor = panel.llm_debug_text
    if not append:
        editor.clear()

    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    if append and editor.toPlainText().strip():
        cursor.insertHtml(
            "<div style='margin: 12px 0; border-top: 1px solid #3a3a3a;'></div>"
        )
    if request_info:
        _insert_debug_section(
            cursor,
            editor.document(),
            QCoreApplication.translate("CVMessages", "=== ДИАГНОСТИКА AUTO-TUNE ==="),
            request_info,
            image_preview=image_preview,
            context_image_preview=context_image_preview,
        )
    if response_info:
        _insert_debug_section(
            cursor,
            editor.document(),
            QCoreApplication.translate("CVMessages", "=== РЕЗУЛЬТАТ AUTO-TUNE ==="),
            response_info,
        )
    editor.setTextCursor(cursor)
    scrollbar = editor.verticalScrollBar()
    scrollbar.setValue(scrollbar.maximum())


def update_auto_tune_button_label(panel: CVPanelLike):
    """Updates the text of the Auto button with an indicator of the current mode."""
    try:
        config, _ = _resolve_auto_tune_config(panel)
        _sync_delegate_checkbox_from_config(panel, config)
        _, mode_summary, mode_desc = _mode_ui_metadata(panel, config)
        model_summary, model_warning = _cv_model_summary(panel, config)
        delegate_enabled = _delegate_algorithm_enabled(panel)
        label = (
            QCoreApplication.translate("AutoTuneUI", "Метод + параметры")
            if delegate_enabled
            else QCoreApplication.translate("AutoTuneUI", "Автоподбор")
        )
        base_tooltip = (
            QCoreApplication.translate("AutoTuneUI",
                "Сценарий 1 + 2: сначала автоматически выбрать операцию,\n"
                "а затем подобрать её параметры."
            )
            if delegate_enabled
            else QCoreApplication.translate("AutoTuneUI",
                "Сценарий 2: подобрать параметры для текущей операции\n"
                "на основе выбранного режима auto-tune."
            )
        )

        # Make sure the button exists
        if hasattr(panel, "auto_tune_btn"):
            panel.auto_tune_btn.setText(label)
            panel.auto_tune_btn.setMaximumWidth(180)
            tooltip_parts = [
                base_tooltip,
                QCoreApplication.translate("AutoTuneUI", "Текущий режим: {mode}").format(mode=mode_summary),
                mode_desc,
                model_summary,
            ]
            if model_warning:
                tooltip_parts.append(
                    QCoreApplication.translate("AutoTuneUI",
                        "Для text-only моделей анализ изображения не выполняется."
                    )
                )
            panel.auto_tune_btn.setToolTip(
                "\n\n".join(part for part in tooltip_parts if part)
            )

    except Exception as e:
        logger.warning(f"Error updating auto tune button: {e}")
        if hasattr(panel, "auto_tune_btn"):
            panel.auto_tune_btn.setText(QCoreApplication.translate("AutoTuneUI", "Автоподбор"))


def open_llm_settings(panel: CVPanelLike):
    """Opens the LLMSettingsTab page with connections for VLM auto-tune."""
    _open_auto_tune_settings_page(panel, "llm")


def open_auto_tune_settings(panel: CVPanelLike):
    """Opens the context page of auto-tuning settings for the computer vision panel."""
    _open_auto_tune_settings_page(panel, "cv")


def _resolve_main_window_for_settings(panel: CVPanelLike):
    try:
        from gui.main_window import MainWindow
        import PySide6.QtWidgets as QtWidgets

        owner = getattr(panel, "mw", None)
        if isinstance(owner, MainWindow):
            return owner

        for widget in QtWidgets.QApplication.topLevelWidgets():
            if isinstance(widget, MainWindow):
                return widget
    except Exception:
        pass
    return None


def _navigate_settings_window_to_page(main_window, target_widget) -> bool:
    if main_window is None or target_widget is None:
        return False

    try:
        page_widgets = list(getattr(main_window, "_page_widgets", []) or [])
        if target_widget in page_widgets:
            page_index = page_widgets.index(target_widget)
            select_page = getattr(main_window, "_select_page_index", None)
            if callable(select_page):
                select_page(page_index)
            elif hasattr(main_window, "pages") and main_window.pages is not None:
                main_window.pages.setCurrentIndex(page_index)
            return True
    except Exception:
        pass

    try:
        if hasattr(main_window, "pages") and main_window.pages is not None:
            page_index = main_window.pages.indexOf(target_widget)
            if page_index >= 0:
                main_window.pages.setCurrentIndex(page_index)
                return True
    except Exception:
        pass
    return False


def _open_auto_tune_settings_page(panel: CVPanelLike, target: str) -> None:
    """Opens the required settings page after the move to stacked navigation."""
    if not require_qt_gui_thread("open auto-tune settings page", logger):
        return

    try:
        main_window = _resolve_main_window_for_settings(panel)
        if main_window is None:
            logger.warning(
                "open_auto_tune_settings: Main window for opening settings not found"
            )
            return

        target_widget = getattr(
            main_window,
            "cv_settings_tab" if target == "cv" else "llm_settings_tab",
            None,
        )

        if not _navigate_settings_window_to_page(main_window, target_widget):
            logger.warning(
                "open_auto_tune_settings: Failed to navigate to page %s",
                target,
            )

        main_window.show()
        main_window.raise_()
        main_window.activateWindow()
        connect_settings_changed(panel)
        refresh_panel_auto_tune_ui(panel)
    except Exception as e:
        logger.error(f"open_auto_tune_settings: Error: {e}")


def setup_auto_tune_toolbar(panel: CVPanelLike):
    """Creates and configures the compact auto-tune toolbar controls."""
    from PySide6.QtWidgets import QComboBox, QPushButton

    panel._auto_tune_prompt_text = ""
    panel._auto_tune_prompt_mode = _PROMPT_MODE_ONCE
    panel._auto_tune_prompt_revision = 0
    panel._auto_tune_prompt_voice_widget = None
    panel._auto_tune_prompt_voice_session_handle = None
    panel._auto_tune_prompt_voice_session_id = None
    panel._auto_tune_prompt_changed_callback = None
    panel._auto_tune_prompt_dialog = None

    panel.auto_tune_prompt_mode_btn = QPushButton(panel)
    panel.auto_tune_prompt_mode_btn.setFixedHeight(28)
    panel.auto_tune_prompt_mode_btn.setMinimumWidth(58)
    panel.auto_tune_prompt_mode_btn.setMaximumWidth(58)
    panel.auto_tune_prompt_mode_btn.clicked.connect(
        lambda: cycle_auto_tune_prompt_mode(panel)
    )
    panel.auto_tune_prompt_mode_btn.setVisible(False)

    panel.auto_tune_prompt_edit_btn = QPushButton(panel)
    panel.auto_tune_prompt_edit_btn.setObjectName("CVAutoTunePromptEdit")
    panel.auto_tune_prompt_edit_btn.setFixedSize(28, 28)
    panel.auto_tune_prompt_edit_btn.setIcon(load_icon("edit_annotation.svg"))
    panel.auto_tune_prompt_edit_btn.setIconSize(QSize(18, 18))
    panel.auto_tune_prompt_edit_btn.clicked.connect(lambda: edit_auto_tune_prompt(panel))
    panel.auto_tune_prompt_edit_btn.setVisible(False)

    panel.auto_tune_prompt_mic_btn = QPushButton(panel)
    panel.auto_tune_prompt_mic_btn.setFixedSize(28, 28)
    panel.auto_tune_prompt_mic_btn.clicked.connect(
        lambda: start_auto_tune_prompt_dictation(panel)
    )
    panel.auto_tune_prompt_mic_btn.setVisible(False)

    panel.auto_tune_model_combo = QComboBox(panel)
    panel.auto_tune_model_combo.setFixedHeight(28)
    panel.auto_tune_model_combo.setMinimumWidth(220)
    panel.auto_tune_model_combo.setMaximumWidth(360)
    panel.auto_tune_model_combo.setVisible(False)
    panel.auto_tune_model_combo.currentIndexChanged.connect(
        lambda index: _on_panel_auto_tune_model_changed(panel, index)
    )

    try:
        voice_icon = load_icon("voice_annotation_action.svg")
        if not voice_icon.isNull():
            panel.auto_tune_prompt_mic_btn.setIcon(voice_icon)
            panel.auto_tune_prompt_mic_btn.setIconSize(QSize(18, 18))
        else:
            panel.auto_tune_prompt_mic_btn.setText(
                QCoreApplication.translate("AutoTuneUI", "Микрофон")
            )
    except Exception as exc:
        logger.warning("Error loading auto-tune prompt mic icon: %s", exc)
        panel.auto_tune_prompt_mic_btn.setText(
            QCoreApplication.translate("AutoTuneUI", "Микрофон")
        )

    panel.llm_settings_btn = QPushButton(panel)
    panel.llm_settings_btn.setToolTip(
        QCoreApplication.translate("AutoTuneUI", "Настройки auto-tune")
    )
    panel.llm_settings_btn.setFixedSize(28, 28)

    try:
        icon = load_icon("settings_llm.svg")
        if not icon.isNull():
            panel.llm_settings_btn.setIcon(icon)
            panel.llm_settings_btn.setIconSize(QSize(20, 20))
        else:
            panel.llm_settings_btn.setText("⚙")
    except Exception as e:
        logger.warning(f"Error loading VLM settings icon: {e}")
        panel.llm_settings_btn.setText("⚙")

    panel.llm_settings_btn.clicked.connect(lambda: open_auto_tune_settings(panel))
    panel.llm_settings_btn.setVisible(False)
    _sync_panel_auto_tune_model_combo(panel)
    _update_auto_tune_prompt_controls(panel)


def sync_open_auto_tune_settings_views(
    panel: CVPanelLike,
    *,
    refresh_cv: bool = True,
    refresh_llm: bool = True,
) -> None:
    try:
        main_window = _resolve_main_window_for_settings(panel)
        if main_window is None:
            return

        if refresh_cv:
            cv_tab = getattr(main_window, "cv_settings_tab", None)
            if cv_tab is not None and hasattr(cv_tab, "refresh_from_external_settings"):
                cv_tab.refresh_from_external_settings()

        if refresh_llm:
            llm_tab = getattr(main_window, "llm_settings_tab", None)
            if llm_tab is not None and hasattr(
                llm_tab,
                "refresh_from_external_config",
            ):
                llm_tab.refresh_from_external_config()
    except Exception:
        logger.debug("Failed to sync open auto-tune settings views", exc_info=True)


def connect_settings_changed(panel: CVPanelLike) -> bool:
    """
    Connects settings_changed from the CV/LLM settings to updating the auto-tune panel.
    Called when CVPanel is initialized.
    """
    try:
        from gui.main_window import MainWindow
        import PySide6.QtWidgets as QtWidgets

        # Try to find the main window
        main_window = None
        if hasattr(panel, "mw") and isinstance(panel.mw, MainWindow):
            main_window = panel.mw

        if not main_window:
            for widget in QtWidgets.QApplication.topLevelWidgets():
                if isinstance(widget, MainWindow):
                    main_window = widget
                    break

        if not main_window:
            return False

        if getattr(panel, "_auto_tune_settings_connected", False):
            refresh_panel_auto_tune_ui(panel)
            return True

        connected = False
        for attr_name in ("llm_settings_tab", "cv_settings_tab"):
            settings_tab = getattr(main_window, attr_name, None)
            if settings_tab is None or not hasattr(settings_tab, "settings_changed"):
                continue
            settings_tab.settings_changed.connect(
                lambda *_args, p=panel: (
                    _invalidate_panel_cv_model_catalog_cache(p),
                    refresh_panel_auto_tune_ui(p),
                )
            )
            connected = True

        if connected:
            panel._auto_tune_settings_connected = True
            logger.debug("connect_settings_changed: signals connected")

        refresh_panel_auto_tune_ui(panel)
        return connected
    except Exception as e:
        logger.warning(f"connect_settings_changed: Connection error: {e}")
        return False

