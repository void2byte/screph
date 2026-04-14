"""
Модуль GUI для автоподбора параметров CV.

Содержит функции, связанные с кнопкой "Авто" и настройками LLM,
вынесенные из cv_panel.py для лучшей читаемости.
"""

from html import escape
import logging
from typing import Optional
from uuid import uuid4

from PySide6.QtCore import QUrl
from PySide6.QtGui import QImage, QTextCursor, QTextDocument, QTextImageFormat

from gui.assets import load_icon
from screen_selector.cv.contracts import CVPanelLike
from screen_selector.cv.methods.core.output_modes import normalize_output_modes
from screen_selector.cv.panel.constants import (
    get_current_algo_mode_key,
    set_current_algo_mode,
)
from screen_selector.cv.panel.mode import update_visible_groups_for_mode

logger = logging.getLogger(__name__)

from .apply_params import apply_auto_tuned_params
from .request_dispatcher import AutoTuneDispatchRequest, AutoTuneRequestDispatcher

_PROVIDER_LABELS = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "gemini": "Google Gemini",
    "local": "Ollama",
}


def _delegate_algorithm_enabled(panel: CVPanelLike) -> bool:
    try:
        if hasattr(panel, "delegate_algo_chk"):
            return bool(panel.delegate_algo_chk.isChecked())
    except Exception:
        pass
    return False


def should_show_llm_debug_panel(panel: CVPanelLike) -> bool:
    try:
        if _delegate_algorithm_enabled(panel):
            return True
        sm = getattr(getattr(panel, "mw", None), "settings_manager", None)
        if sm:
            return bool(sm.get_setting("cv_show_llm_debug_panel", False))
    except Exception:
        pass
    return False


def _load_auto_tune_config():
    from vision.auto_tune.config import get_config, TuningMode

    return get_config(), TuningMode


def _mode_ui_metadata(panel: CVPanelLike, config):
    TuningMode = type(config.mode)
    icon_map = {
        TuningMode.HEURISTIC: "📊",
        TuningMode.LLM_ASSISTED: "🔮",
        TuningMode.LLM_ONLY: "🤖",
    }
    summary_map = {
        TuningMode.HEURISTIC: panel.tr("только эвристики"),
        TuningMode.LLM_ASSISTED: panel.tr("LLM + эвристики"),
        TuningMode.LLM_ONLY: panel.tr("только LLM"),
    }
    desc_map = {
        TuningMode.HEURISTIC: panel.tr(
            "Режим подбора параметров: только эвристики."
        ),
        TuningMode.LLM_ASSISTED: panel.tr(
            "Режим подбора параметров: LLM использует эвристики как базу."
        ),
        TuningMode.LLM_ONLY: panel.tr(
            "Режим подбора параметров: только LLM."
        ),
    }
    return (
        icon_map.get(config.mode, "🔮"),
        summary_map.get(config.mode, panel.tr("авто")),
        desc_map.get(config.mode, ""),
    )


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
    provider = str(getattr(config.llm, "provider", "") or "").strip().lower()
    model = str(getattr(config.llm, "model", "") or "").strip()
    if not provider or not model:
        return panel.tr("CV-модель: не выбрана"), True

    provider_label = _PROVIDER_LABELS.get(provider, provider or panel.tr("не выбрана"))
    summary = panel.tr("CV-модель: {provider} / {model}").format(
        provider=provider_label,
        model=model,
    )
    return summary, False


def _current_output_mode_fallback(panel: CVPanelLike) -> tuple[str, ...]:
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
        config, _ = _load_auto_tune_config()
        return bool(getattr(config.llm, "include_full_image_context", False))
    except Exception:
        return False


def _get_full_canvas_image(panel: CVPanelLike):
    try:
        from ..utils.roi import qimage_to_numpy_bgr

        if hasattr(panel.mw, "canvas_view") and panel.mw.canvas_view:
            base = panel.mw.canvas_view.base_pixmap
            if base and not base.isNull():
                return qimage_to_numpy_bgr(base.toImage())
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
        card_bg = (36, 39, 46)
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
        logger.debug("Failed to compose full-image context for LLM request: %s", exc)
        return primary_image


def prepare_tuning_images(panel: CVPanelLike):
    from ..utils.roi import get_selected_roi

    analysis_image = None
    request_image = None
    context_image_preview = None

    try:
        apply_to_full = panel.apply_to_full_image_chk.isChecked()
        roi_selected, _roi_rect = get_selected_roi(panel)
        full_image = _get_full_canvas_image(panel)

        if roi_selected is not None:
            analysis_image = roi_selected
        elif apply_to_full and full_image is not None:
            analysis_image = full_image

        if analysis_image is None and hasattr(panel, "last_roi") and panel.last_roi is not None:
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
        logger.warning("Не удалось подготовить изображения для auto-tune: %s", exc)
        request_image = analysis_image

    return analysis_image, request_image, context_image_preview


def _update_auto_tune_status_label(panel: CVPanelLike) -> None:
    label = getattr(panel, "auto_tune_status_label", None)
    if label is None:
        return

    try:
        config, _ = _load_auto_tune_config()
        _sync_delegate_checkbox_from_config(panel, config)
        _, mode_summary, _ = _mode_ui_metadata(panel, config)
        model_summary, model_warning = _cv_model_summary(panel, config)
        delegate_state = (
            panel.tr("AI включён")
            if _delegate_algorithm_enabled(panel)
            else panel.tr("текущий метод")
        )
        auto_apply_checkbox = getattr(panel, "auto_apply_future_chk", None)
        auto_apply_enabled = bool(
            auto_apply_checkbox.isChecked() if auto_apply_checkbox is not None else False
        )
        future_state = (
            panel.tr("авто")
            if auto_apply_enabled
            else panel.tr("вручную")
        )
        line1 = panel.tr(
            "Параметры: {mode} | Выбор метода: {method}"
        ).format(mode=mode_summary, method=delegate_state)
        line2 = panel.tr("{model} | Новые ROI: {future}").format(
            model=model_summary,
            future=future_state,
        )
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
    try:
        update_auto_tune_button_label(panel)
    except Exception:
        pass

    try:
        if hasattr(panel, "llm_debug_text"):
            panel.llm_debug_text.setVisible(should_show_llm_debug_panel(panel))
    except Exception:
        pass

    try:
        _update_auto_tune_status_label(panel)
    except Exception:
        pass


def get_auto_tuner(panel: CVPanelLike):
    """Возвращает AutoTuner (lazy initialization)."""
    if panel._auto_tuner is None:
        try:
            from vision.auto_tune import AutoTuner

            panel._auto_tuner = AutoTuner()
        except Exception as e:
            logger.error(f"Не удалось загрузить AutoTuner: {e}")
            return None
    return panel._auto_tuner


def _build_debug_analysis_info(image) -> str:
    from vision.auto_tune.base import ImageAnalyzer

    analyzer = ImageAnalyzer()
    analysis = analyzer.analyze(image)
    return (
        f"Размер: {analysis.width}x{analysis.height}\n"
        f"Яркость (среднее): {analysis.brightness_mean:.1f}\n"
        f"Насыщенность (среднее): {analysis.saturation_mean:.1f}\n"
        f"Плотность краёв: {analysis.edge_density:.4f}\n"
        f"Контраст высокий: {analysis.is_high_contrast}\n"
        f"Цветное: {analysis.is_colorful}\n"
        f"Шумное: {analysis.is_noisy}"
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
        logger.debug(f"Failed to encode LLM debug image preview: {exc}")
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
        "<div style='font-weight: 700; color: #d7dae0; margin-bottom: 8px;'>"
        f"{escape(title)}"
        "</div>"
    )
    previews = []
    if image_preview is not None:
        previews.append(("Выделенная область (ROI)", image_preview))
    if context_image_preview is not None:
        previews.append(("Основное изображение", context_image_preview))
    for label, preview_image in previews:
        cursor.insertHtml(
            "<div style='font-size: 11px; color: #9aa4b2; margin: 0 0 6px 0;'>"
            f"{escape(label)}"
            "</div>"
        )
        image_format = _build_debug_image_format(document, preview_image)
        if image_format is not None:
            cursor.insertImage(image_format)
            cursor.insertHtml("<div style='margin-bottom: 12px;'></div>")
    cursor.insertHtml(
        "<pre style='white-space: pre-wrap; font-family: Consolas, \"Courier New\", monospace;"
        " font-size: 12px; line-height: 1.35; color: #e6e6e6; background: #1f1f1f;"
        " border: 1px solid #333; border-radius: 4px; padding: 8px; margin: 0;'>"
        f"{escape(text)}"
        "</pre>"
        "</div>"
    )


def _selected_element_id(panel: CVPanelLike) -> Optional[str]:
    try:
        selection_manager = getattr(getattr(panel, "mw", None), "selection_manager", None)
        if selection_manager is None:
            return None
        if hasattr(selection_manager, "get_selected_element_id"):
            return selection_manager.get_selected_element_id()
        return getattr(selection_manager, "selected_element_id", None)
    except Exception:
        return None


def _selection_guard_allows_apply(
    panel: CVPanelLike, selection_guard_id: Optional[str]
) -> bool:
    if not selection_guard_id:
        return True
    return _selected_element_id(panel) == selection_guard_id


def _auto_tune_request_key(panel: CVPanelLike, selection_guard_id: Optional[str]) -> str:
    selected_id = selection_guard_id or _selected_element_id(panel)
    return str(selected_id or f"panel:{id(panel)}:no-selection")


def _auto_tune_max_parallel_requests() -> int:
    try:
        config, _ = _load_auto_tune_config()
        provider = str(getattr(config.llm, "provider", "") or "").strip().lower()
        if provider == "local":
            return 1
    except Exception:
        pass
    return 4


def _get_auto_tune_dispatcher(panel: CVPanelLike) -> AutoTuneRequestDispatcher:
    dispatcher = getattr(panel, "_auto_tune_request_dispatcher", None)
    if dispatcher is None:
        dispatcher = AutoTuneRequestDispatcher(_auto_tune_max_parallel_requests)
        setattr(panel, "_auto_tune_request_dispatcher", dispatcher)
    return dispatcher


def start_auto_tune_async(
    panel: CVPanelLike,
    selection_guard_id: Optional[str] = None,
    show_dialog: bool = False,
):
    """Неблокирующий запуск auto-tune для авто-применения к ROI."""
    on_auto_tune(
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
    """Обработчик нажатия кнопки Авто."""
    tuner = get_auto_tuner(panel)
    if tuner is None:
        return

    if selection_guard_id is None:
        selection_guard_id = _selected_element_id(panel)
    request_key = _auto_tune_request_key(panel, selection_guard_id)

    # Получаем изображение для анализа
    image = None
    request_image = None
    context_image_preview = None
    try:
        image, request_image, context_image_preview = prepare_tuning_images(panel)
    except Exception as e:
        logger.warning(f"Не удалось получить изображение: {e}")
        request_image = image

    if image is None or image.size == 0:
        panel.metrics_label.setText(
            panel.tr("⚠️ Выделите область или включите 'Всё изображение'")
        )
        return

    current_output_modes = _current_output_mode_fallback(panel)

    # Проверяем режим делегирования выбора алгоритма
    delegate_algo = (
        hasattr(panel, "delegate_algo_chk") and panel.delegate_algo_chk.isChecked()
    )

    if delegate_algo:
        # Объединённый режим: LLM выбирает алгоритм И параметры в одном запросе
        from vision.auto_tune.config import get_config, TuningMode

        config = get_config()

        # Определяем, будет ли использоваться LLM
        uses_llm = config.mode in (TuningMode.LLM_ASSISTED, TuningMode.LLM_ONLY)

        # Анализ изображения для отображения в debug
        analysis_info = ""
        try:
            analysis_info = _build_debug_analysis_info(image)
            if context_image_preview is not None:
                analysis_info += "\nКонтекст: добавлено основное изображение"

            if hasattr(panel, "update_llm_debug"):
                panel.update_llm_debug(
                    request_info=f"Анализ изображения:\n{analysis_info}\n\nЗапрос: выбор алгоритма + параметры (объединённый)",
                    response_info=None,
                    append=False,
                    image_preview=image,
                    context_image_preview=context_image_preview,
                )
        except Exception as e:
            logger.warning(f"Failed to get analysis for debug: {e}")

        algo_result = None
        params_result = None

        if uses_llm:
            # Используем диалог прогресса для объединённого LLM запроса
            from .llm_dialog import (
                LLMProgressDialog,
                show_llm_error_dialog,
                show_llm_warning_dialog,
            )

            def combined_task():
                return tuner.suggest_algorithm_with_params(
                    image,
                    request_image=request_image,
                )

            if async_mode:
                panel.metrics_label.setText(
                    panel.tr("🔄 AI подбирает метод и параметры...")
                )

                def _start_combined_async_request(on_done):
                    dialog = LLMProgressDialog(
                        panel,
                        title=panel.tr("AI подбор параметров"),
                        message=panel.tr(
                            "🤖 Модель выбирает алгоритм и подбирает параметры..."
                        ),
                    )

                    def _complete_combined_async(success: bool, result_payload):
                        try:
                            if not _selection_guard_allows_apply(panel, selection_guard_id):
                                logger.debug(
                                    "Skipping async auto-tune result: selected element changed"
                                )
                                return

                            if not success:
                                if result_payload == "Отменено пользователем":
                                    panel.metrics_label.setText(
                                        panel.tr("⚠️ Запрос отменён пользователем")
                                    )
                                else:
                                    if show_dialog:
                                        show_llm_error_dialog(
                                            panel,
                                            str(result_payload),
                                            panel.tr("Ошибка LLM"),
                                        )
                                    panel.metrics_label.setText(
                                        panel.tr(f"❌ Ошибка LLM: {result_payload}")
                                    )
                                    if hasattr(panel, "update_llm_debug"):
                                        panel.update_llm_debug(
                                            request_info=None,
                                            response_info=f"ОШИБКА: {result_payload}",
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
                                        panel.tr("Предупреждение LLM"),
                                    )

                            if hasattr(panel, "update_llm_debug") and algo_result_async:
                                response_info = (
                                    f"Выбранный алгоритм: {algo_result_async.algorithm}\n"
                                    f"Уверенность: {algo_result_async.confidence:.2f}\n"
                                    f"Обоснование: {algo_result_async.reasoning}\n"
                                    f"Параметры: {params_result_async.params}"
                                )
                                if algo_result_async.alternatives:
                                    response_info += "\n\nАльтернативы:"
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
                                        fallback_output_modes=current_output_modes,
                                    )
                                    conf_pct = int(algo_result_async.confidence * 100)
                                    panel.metrics_label.setText(
                                        panel.tr(
                                            f"🤖 {algo_result_async.algorithm} ({conf_pct}%)\n"
                                            f"✅ {algo_result_async.reasoning}"
                                        )
                                    )
                                    panel.apply()
                                else:
                                    panel.metrics_label.setText(
                                        panel.tr(
                                            f"⚠️ Алгоритм '{algo_result_async.algorithm}' не найден"
                                        )
                                    )
                            else:
                                conf_pct = int(algo_result_async.confidence * 100)
                                panel.metrics_label.setText(
                                    panel.tr(
                                        f"⚠️ Низкая уверенность: {algo_result_async.algorithm} "
                                        f"({conf_pct}%)\nПорог: {int(threshold * 100)}%. "
                                        f"{algo_result_async.reasoning}"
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
                            panel.tr(
                                "⏳ Автоподбор уже запущен для текущего выделения"
                                if is_running
                                else "⏳ Автоподбор для текущего выделения уже стоит в очереди"
                            )
                        ),
                        on_queued=lambda queue_size: panel.metrics_label.setText(
                            panel.tr(
                                f"🕓 Запрос поставлен в очередь AI ({queue_size})"
                            )
                        ),
                    )
                )
                return

            dialog = LLMProgressDialog(
                panel,
                title=panel.tr("AI подбор параметров"),
                message=panel.tr(
                    "🤖 Модель выбирает алгоритм и подбирает параметры..."
                ),
            )

            success, result = dialog.run_task(combined_task)

            if not success:
                if dialog.was_cancelled:
                    panel.metrics_label.setText(
                        panel.tr("⚠️ Запрос отменён пользователем")
                    )
                else:
                    show_llm_error_dialog(panel, str(result), panel.tr("Ошибка LLM"))
                    panel.metrics_label.setText(panel.tr(f"❌ Ошибка LLM: {result}"))

                    if hasattr(panel, "update_llm_debug"):
                        panel.update_llm_debug(
                            request_info=None,
                            response_info=f"ОШИБКА: {result}",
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
                    panel.tr("Предупреждение LLM"),
                )
        else:
            # Без LLM - выполняем синхронно (эвристики быстрые)
            panel.metrics_label.setText(panel.tr("🔄 Анализ и подбор параметров..."))
            panel.metrics_label.repaint()

            try:
                algo_result, params_result = tuner.suggest_algorithm_with_params(
                    image,
                    request_image=request_image,
                )
            except Exception as e:
                logger.error(f"Ошибка подбора: {e}")
                panel.metrics_label.setText(panel.tr(f"❌ Ошибка: {e}"))
                if hasattr(panel, "update_llm_debug"):
                    panel.update_llm_debug(
                        request_info=None, response_info=f"ОШИБКА: {e}", append=True
                    )
                return

        # Обновляем debug text с ответом
        if hasattr(panel, "update_llm_debug") and algo_result:
            response_info = (
                f"Выбранный алгоритм: {algo_result.algorithm}\n"
                f"Уверенность: {algo_result.confidence:.2f}\n"
                f"Обоснование: {algo_result.reasoning}\n"
                f"Параметры: {params_result.params}"
            )
            if algo_result.alternatives:
                response_info += "\n\nАльтернативы:"
                for alt in algo_result.alternatives:
                    response_info += f"\n  - {alt.get('algorithm', 'N/A')} ({alt.get('confidence', 0):.2f})"

            panel.update_llm_debug(
                request_info=None, response_info=response_info, append=True
            )

        # Получаем порог уверенности
        threshold = config.llm.algorithm_selection_confidence_threshold

        if algo_result.confidence >= threshold:
            # Устанавливаем выбранный алгоритм
            if set_current_algo_mode(
                panel,
                algo_result.algorithm,
                emit_signal=False,
            ):
                update_visible_groups_for_mode(panel)

                # Применяем параметры
                apply_auto_tuned_params(
                    panel,
                    algo_result.algorithm,
                    params_result.params,
                    fallback_output_modes=current_output_modes,
                )

                conf_pct = int(algo_result.confidence * 100)
                panel.metrics_label.setText(
                    panel.tr(
                        f"🤖 {algo_result.algorithm} ({conf_pct}%)\n✅ {algo_result.reasoning}"
                    )
                )

                # Применяем алгоритм
                panel.apply()
            else:
                logger.warning(
                    f"Algorithm '{algo_result.algorithm}' not found in selectors"
                )
                panel.metrics_label.setText(
                    panel.tr(f"⚠️ Алгоритм '{algo_result.algorithm}' не найден")
                )
        else:
            conf_pct = int(algo_result.confidence * 100)
            panel.metrics_label.setText(
                panel.tr(
                    f"⚠️ Низкая уверенность: {algo_result.algorithm} ({conf_pct}%)\n"
                    f"Порог: {int(threshold * 100)}%. {algo_result.reasoning}"
                )
            )
        return

    # Стандартный режим: только подбор параметров для текущего алгоритма
    mode = get_current_algo_mode_key(panel)

    from vision.auto_tune.config import get_config, TuningMode

    config = get_config()
    uses_llm_for_params = config.mode in (
        TuningMode.LLM_ASSISTED,
        TuningMode.LLM_ONLY,
    )

    result = None

    if uses_llm_for_params:
        from .llm_dialog import (
            LLMProgressDialog,
            show_llm_error_dialog,
            show_llm_warning_dialog,
        )

        try:
            analysis_info = _build_debug_analysis_info(image)
            if context_image_preview is not None:
                analysis_info += "\nКонтекст: добавлено основное изображение"
            if hasattr(panel, "update_llm_debug"):
                panel.update_llm_debug(
                    request_info=(
                        f"Анализ изображения:\n{analysis_info}\n\n"
                        f"Запрос: подбор параметров для метода {mode}"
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
            title=panel.tr("Подбор параметров"),
            message=panel.tr(f"🔧 Модель подбирает параметры для {mode}..."),
        )

        def suggest_params_task():
            return tuner.suggest_params(
                image,
                mode,
                request_image=request_image,
            )

        if async_mode:
            panel.metrics_label.setText(
                panel.tr(f"🔄 AI подбирает параметры для {mode}...")
            )

            def _start_params_async_request(on_done):
                dialog = LLMProgressDialog(
                    panel,
                    title=panel.tr("Подбор параметров"),
                    message=panel.tr(f"🔧 Модель подбирает параметры для {mode}..."),
                )

                def _complete_params_async(success: bool, params_payload):
                    try:
                        if not _selection_guard_allows_apply(panel, selection_guard_id):
                            logger.debug(
                                "Skipping async param auto-tune result: selected element changed"
                            )
                            return

                        if not success:
                            if params_payload == "Отменено пользователем":
                                panel.metrics_label.setText(
                                    panel.tr("⚠️ Подбор параметров отменён")
                                )
                            else:
                                if show_dialog:
                                    show_llm_error_dialog(
                                        panel,
                                        str(params_payload),
                                        panel.tr("Ошибка LLM при подборе параметров"),
                                    )
                                panel.metrics_label.setText(
                                    panel.tr(
                                        f"❌ Ошибка подбора параметров: {params_payload}"
                                    )
                                )
                                if hasattr(panel, "update_llm_debug"):
                                    panel.update_llm_debug(
                                        request_info=None,
                                        response_info=f"ОШИБКА: {params_payload}",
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
                                    panel.tr("Предупреждение LLM"),
                                )

                        if result_async is None or result_async.confidence < 0.1:
                            panel.metrics_label.setText(
                                panel.tr(
                                    f"⚠️ {result_async.explanation if result_async else 'Не удалось подобрать параметры'}"
                                )
                            )
                            return

                        if hasattr(panel, "update_llm_debug"):
                            panel.update_llm_debug(
                                request_info=None,
                                response_info=(
                                    f"Метод: {mode}\n"
                                    f"Уверенность: {result_async.confidence:.2f}\n"
                                    f"Объяснение: {result_async.explanation}\n"
                                    f"Параметры: {result_async.params}"
                                ),
                                append=True,
                            )

                        apply_auto_tuned_params(
                            panel,
                            mode,
                            result_async.params,
                            fallback_output_modes=current_output_modes,
                        )

                        conf_pct = int(result_async.confidence * 100)
                        panel.metrics_label.setText(
                            panel.tr(
                                f"🔧 {mode} ({conf_pct}%)\n✅ {result_async.explanation}"
                            )
                        )
                        panel.apply()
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
                        panel.tr(
                            "⏳ Автоподбор уже запущен для текущего выделения"
                            if is_running
                            else "⏳ Автоподбор для текущего выделения уже стоит в очереди"
                        )
                    ),
                    on_queued=lambda queue_size: panel.metrics_label.setText(
                        panel.tr(
                            f"🕓 Запрос поставлен в очередь AI ({queue_size})"
                        )
                    ),
                )
            )
            return

        success, params_result = dialog.run_task(suggest_params_task)

        if not success:
            if dialog.was_cancelled:
                panel.metrics_label.setText(panel.tr("⚠️ Подбор параметров отменён"))
            else:
                show_llm_error_dialog(
                    panel,
                    str(params_result),
                    panel.tr("Ошибка LLM при подборе параметров"),
                )
                panel.metrics_label.setText(
                    panel.tr(f"❌ Ошибка подбора параметров: {params_result}")
                )
                if hasattr(panel, "update_llm_debug"):
                    panel.update_llm_debug(
                        request_info=None,
                        response_info=f"ОШИБКА: {params_result}",
                        append=True,
                    )
            return

        result = params_result

        if getattr(result, "warnings", None):
            detailed = "\n".join(result.warnings)
            show_llm_warning_dialog(panel, detailed, panel.tr("Предупреждение LLM"))
    else:
        try:
            result = tuner.suggest_params(
                image,
                mode,
                request_image=request_image,
            )
        except Exception as e:
            logger.error(f"Ошибка автоподбора: {e}")
            panel.metrics_label.setText(panel.tr(f"❌ Ошибка: {e}"))
            return

    if result is None or result.confidence < 0.1:
        panel.metrics_label.setText(
            panel.tr(
                f"⚠️ {result.explanation if result else 'Не удалось подобрать параметры'}"
            )
        )
        return

    if uses_llm_for_params and hasattr(panel, "update_llm_debug"):
        panel.update_llm_debug(
            request_info=None,
            response_info=(
                f"Метод: {mode}\n"
                f"Уверенность: {result.confidence:.2f}\n"
                f"Объяснение: {result.explanation}\n"
                f"Параметры: {result.params}"
            ),
            append=True,
        )

    # Применяем подобранные параметры
    apply_auto_tuned_params(
        panel,
        mode,
        result.params,
        fallback_output_modes=current_output_modes,
    )

    # Показываем результат
    conf_pct = int(result.confidence * 100)
    panel.metrics_label.setText(
        panel.tr(f"✅ Авто ({conf_pct}%): {result.explanation}")
    )

    # Применяем алгоритм
    panel.apply()


def on_delegate_algo_toggled(panel: CVPanelLike, checked: bool):
    try:
        try:
            from vision.auto_tune.config import get_config, set_config

            config = get_config()
            config.llm.delegate_algorithm_selection = bool(checked)
            set_config(config)
        except Exception:
            pass
        refresh_panel_auto_tune_ui(panel)
    except Exception as e:
        logger = logging.getLogger(__name__)
        logger.warning(f"Error in on_delegate_algo_toggled: {e}")


def update_llm_debug(
    panel: CVPanelLike,
    request_info: str = None,
    response_info: str = None,
    append: bool = False,
    image_preview=None,
    context_image_preview=None,
):
    if not hasattr(panel, "llm_debug_text"):
        return
    if not request_info and not response_info:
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
            "=== ЗАПРОС К LLM ===",
            request_info,
            image_preview=image_preview,
            context_image_preview=context_image_preview,
        )
    if response_info:
        _insert_debug_section(
            cursor,
            editor.document(),
            "=== ОТВЕТ LLM ===",
            response_info,
        )
    editor.setTextCursor(cursor)
    scrollbar = editor.verticalScrollBar()
    scrollbar.setValue(scrollbar.maximum())


def update_auto_tune_button_label(panel: CVPanelLike):
    """Обновляет текст кнопки Авто с индикатором текущего режима."""
    try:
        config, _ = _load_auto_tune_config()
        _sync_delegate_checkbox_from_config(panel, config)
        icon, mode_summary, mode_desc = _mode_ui_metadata(panel, config)
        model_summary, model_warning = _cv_model_summary(panel, config)
        delegate_enabled = _delegate_algorithm_enabled(panel)
        label = (
            panel.tr("Метод + параметры")
            if delegate_enabled
            else panel.tr("Параметры")
        )
        base_tooltip = (
            panel.tr(
                "Сценарий 1 + 2: сначала автоматически выбрать метод,\n"
                "а затем подобрать параметры для него."
            )
            if delegate_enabled
            else panel.tr(
                "Сценарий 2: подобрать параметры для текущего метода\n"
                "на основе изображения, LLM и/или эвристик."
            )
        )

        # Убедимся, что кнопка существует
        if hasattr(panel, "auto_tune_btn"):
            panel.auto_tune_btn.setText(f"{icon} {label}")
            panel.auto_tune_btn.setMaximumWidth(180)
            tooltip_parts = [
                base_tooltip,
                panel.tr("Текущий режим: {mode}").format(mode=mode_summary),
                mode_desc,
                model_summary,
            ]
            if model_warning:
                tooltip_parts.append(
                    panel.tr(
                        "Для text-only моделей анализ изображения не выполняется."
                    )
                )
            panel.auto_tune_btn.setToolTip(
                "\n\n".join(part for part in tooltip_parts if part)
            )

    except Exception as e:
        logger.warning(f"Error updating auto tune button: {e}")
        if hasattr(panel, "auto_tune_btn"):
            panel.auto_tune_btn.setText(panel.tr("🔮 Параметры"))


def open_llm_settings(panel: CVPanelLike):
    """Открывает страницу настроек LLM в главном окне приложения."""
    _open_auto_tune_settings_page(panel, "llm")


def open_auto_tune_settings(panel: CVPanelLike):
    """Открывает контекстную страницу настроек auto-tune для CV-панели."""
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
    """Открывает нужную страницу настроек после перехода на stacked navigation."""
    try:
        main_window = _resolve_main_window_for_settings(panel)
        if main_window is None:
            logger.warning(
                "open_auto_tune_settings: Не найдено главное окно для открытия настроек"
            )
            return

        target_widget = getattr(
            main_window,
            "cv_settings_tab" if target == "cv" else "llm_settings_tab",
            None,
        )

        if not _navigate_settings_window_to_page(main_window, target_widget):
            logger.warning(
                "open_auto_tune_settings: Не удалось перейти к странице %s",
                target,
            )

        main_window.show()
        main_window.raise_()
        main_window.activateWindow()
        connect_settings_changed(panel)
        refresh_panel_auto_tune_ui(panel)
    except Exception as e:
        logger.error(f"open_auto_tune_settings: Ошибка: {e}")


def setup_llm_button(panel: CVPanelLike):
    """Создаёт и настраивает кнопку настроек LLM."""
    from PySide6.QtWidgets import QPushButton
    from PySide6.QtCore import QSize

    panel.llm_settings_btn = QPushButton(panel)
    panel.llm_settings_btn.setToolTip(panel.tr("Настройки автоподбора (LLM)"))
    panel.llm_settings_btn.setFixedSize(28, 28)

    try:
        icon = load_icon("settings_llm.svg")
        if not icon.isNull():
            panel.llm_settings_btn.setIcon(icon)
            panel.llm_settings_btn.setIconSize(QSize(20, 20))
        else:
            panel.llm_settings_btn.setText("⚙")
    except Exception as e:
        logger.warning(f"Error loading LLM settings icon: {e}")
        panel.llm_settings_btn.setText("⚙")

    panel.llm_settings_btn.clicked.connect(lambda: open_auto_tune_settings(panel))
    panel.llm_settings_btn.setVisible(False)


def connect_settings_changed(panel: CVPanelLike) -> bool:
    """
    Подключает сигнал settings_changed из LLMSettingsTab к обновлению кнопки Авто.
    Вызывается при инициализации CVPanel.
    """
    try:
        from gui.main_window import MainWindow
        import PySide6.QtWidgets as QtWidgets

        # Пытаемся найти главное окно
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
                lambda *_args, p=panel: refresh_panel_auto_tune_ui(p)
            )
            connected = True

        if connected:
            panel._auto_tune_settings_connected = True
            logger.debug("connect_settings_changed: signals connected")

        refresh_panel_auto_tune_ui(panel)
        return connected
    except Exception as e:
        logger.warning(f"connect_settings_changed: Ошибка подключения: {e}")
        return False


