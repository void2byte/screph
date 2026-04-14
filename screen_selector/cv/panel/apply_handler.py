"""
Обработчик применения алгоритмов CV.

Содержит логику метода apply() вынесенную из cv_panel.py
для лучшей читаемости и поддержки кода.
"""

import logging
import time
from typing import Optional, Any
import numpy as np
from PySide6.QtGui import QPixmap, QImage
from PySide6.QtCore import Qt, QRectF
from PySide6.QtWidgets import QMessageBox

from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.utils import qimage_to_numpy_bgr, get_selected_roi
from screen_selector.cv.processing import run_mode_frame
from screen_selector.cv.panel.constants import (
    ALGO_MODE_INVALID,
    get_current_algo_mode_key,
    get_current_algo_ui_mode,
    UI_MODE_INVALID,
)
from screen_selector.cv.widgets import clear_overlay
from screen_selector.cv.segmentation import SEGMENTATION_CLICK_MODES
from screen_selector.cv.utils import get_logger, set_context, metrics, log_timing

logger = get_logger(__name__)

# Константы
NO_PROCESSING_MODE = "без обработки"
PREVIEW_DEFAULT_WIDTH = 400
PREVIEW_DEFAULT_HEIGHT = 300


def _format_exception_summary(exc: Exception) -> str:
    message = str(exc or "").strip()
    if message:
        return f"{type(exc).__name__}: {message}"
    return type(exc).__name__


def _append_metric_message(metrics_map: dict[str, Any], key: str, message: str) -> None:
    text = str(message or "").strip()
    if not text:
        return
    existing = list(metrics_map.get(key, []) or [])
    if text not in existing:
        existing.append(text)
    metrics_map[key] = existing


def _build_apply_exception_frame(
    panel,
    *,
    mode: str,
    ui_mode: str,
    pipeline_runtime: str,
    force_save: bool,
    stage: str,
    exc: Exception,
) -> CVFrame:
    summary = _format_exception_summary(exc)
    error_text = panel.tr("Ошибка применения CV на этапе %1: %2")
    error_text = error_text.replace("%1", str(stage or "processing"))
    error_text = error_text.replace("%2", summary)
    metrics_map: dict[str, Any] = {
        "error": error_text,
        "exception_type": type(exc).__name__,
        "exception_message": str(exc or ""),
        "failed_stage": str(stage or ""),
        "ui_mode": str(ui_mode or ""),
        "pipeline_runtime": str(pipeline_runtime or ""),
        "force_save": bool(force_save),
    }
    _append_metric_message(metrics_map, "issues", f"{stage}: {summary}")
    return CVFrame(metrics=metrics_map)


def _build_apply_exception_details(
    *,
    mode: str,
    ui_mode: str,
    pipeline_runtime: str,
    force_save: bool,
    stage: str,
    exc: Exception,
) -> str:
    lines = [
        f"mode={mode}",
        f"ui_mode={ui_mode}",
        f"pipeline_runtime={pipeline_runtime}",
        f"force_save={bool(force_save)}",
        f"failed_stage={stage}",
        f"exception_type={type(exc).__name__}",
        f"exception_message={str(exc or '')}",
    ]
    return "\n".join(lines)


def _surface_apply_exception_fallback(
    panel,
    *,
    mode: str,
    ui_mode: str,
    pipeline_runtime: str,
    force_save: bool,
    stage: str,
    exc: Exception,
    show_warning_dialogs: bool,
) -> None:
    frame = _build_apply_exception_frame(
        panel,
        mode=mode,
        ui_mode=ui_mode,
        pipeline_runtime=pipeline_runtime,
        force_save=force_save,
        stage=stage,
        exc=exc,
    )
    _set_last_frame_outputs(panel, frame)
    _clear_preview_safely(panel, reason="apply_exception")
    _refresh_outputs_bar_safely(panel, reason="apply_exception")
    try:
        clear_overlay(panel)
    except Exception as overlay_exc:
        logger.warning(
            "ApplyHandler: failed to clear overlay while surfacing apply exception",
            exc_info=overlay_exc,
        )
    _set_metrics_label_safely(
        panel,
        str(frame.metrics.get("error") or panel.tr("Ошибка применения CV.")),
        reason="apply_exception",
    )
    _show_apply_warning_dialog(
        panel,
        title=panel.tr("Ошибка применения CV"),
        text=str(frame.metrics.get("error") or panel.tr("Ошибка применения CV.")),
        details=_build_apply_exception_details(
            mode=mode,
            ui_mode=ui_mode,
            pipeline_runtime=pipeline_runtime,
            force_save=force_save,
            stage=stage,
            exc=exc,
        ),
        show_dialog=show_warning_dialogs,
    )
    _emit_result_ready(panel, frame)
    panel._params_dirty = False


def _frame_has_meaningful_result(frame: CVFrame) -> bool:
    if frame is None:
        return False
    metrics_map = dict(getattr(frame, "metrics", {}) or {})
    error_text = str(metrics_map.get("error") or "").strip()
    has_mask = frame.mask is not None and bool(np.any(frame.mask))
    has_contours = bool(frame.contours)
    has_detections = frame.detections is not None
    has_elements = frame.elements is not None
    has_text = frame.text not in (None, "")
    has_preview = frame.preview_qimg is not None
    if error_text and not any(
        (
            has_mask,
            has_contours,
            has_detections,
            has_elements,
            has_text,
        )
    ):
        return False
    return any(
        (
            has_mask,
            has_contours,
            has_detections,
            has_elements,
            has_text,
            has_preview,
        )
    )


def _build_result_ready_payload(panel, frame: Optional[CVFrame] = None) -> dict[str, Any]:
    metrics = getattr(panel, "last_metrics", None)
    payload = {
        "mask": getattr(panel, "last_mask", None),
        "contours": getattr(panel, "last_contours", None),
        "detections": getattr(panel, "last_detections", None),
        "elements": getattr(panel, "last_elements", None),
        "text": getattr(panel, "last_text", None),
        "metrics": dict(metrics or {}),
    }
    if frame is not None:
        payload["frame"] = frame
        payload["preview_qimg"] = getattr(frame, "preview_qimg", None)
    return payload


def _emit_result_ready(panel, frame: Optional[CVFrame] = None) -> None:
    try:
        panel.result_ready.emit(_build_result_ready_payload(panel, frame))
    except Exception as exc:
        logger.debug(f"ApplyHandler: Ошибка result_ready.emit: {exc}")


def _set_last_frame_outputs(panel, frame: CVFrame) -> None:
    panel.last_mask = frame.mask
    panel.last_contours = frame.contours
    panel.last_detections = getattr(frame, "detections", None)
    panel.last_elements = getattr(frame, "elements", None)
    panel.last_text = getattr(frame, "text", None)
    panel.last_metrics = dict(frame.metrics or {})


def _build_structured_result_label(panel, mode: str, frame: CVFrame) -> str:
    if getattr(frame, "detections", None) is not None:
        detections = frame.detections
        if isinstance(detections, dict):
            objects = detections.get("objects")
            classes = detections.get("classes")
            if objects is not None:
                base = panel.tr("Найдено объектов: %1").replace("%1", str(objects))
                if classes is not None:
                    return base + panel.tr("; классов: %1").replace("%1", str(classes))
                return base
        try:
            return panel.tr("Найдено объектов: %1").replace("%1", str(len(detections)))
        except Exception as exc:
            logger.debug("ApplyHandler: failed to summarize detections payload", exc_info=exc)
            return panel.tr("Получены детекции")
    if getattr(frame, "elements", None) is not None:
        elements = frame.elements
        if isinstance(elements, dict) and isinstance(elements.get("elements"), list):
            return panel.tr("Найдено элементов: %1").replace(
                "%1", str(len(elements.get("elements") or []))
            )
        try:
            return panel.tr("Найдено элементов: %1").replace("%1", str(len(elements)))
        except Exception as exc:
            logger.debug("ApplyHandler: failed to summarize elements payload", exc_info=exc)
            return panel.tr("Получены элементы")
    text_value = getattr(frame, "text", None)
    if text_value not in (None, ""):
        text = str(text_value or "").strip()
        if text:
            preview = text[:80]
            if len(text) > 80:
                preview = preview.rstrip() + "..."
            return panel.tr("Распознан текст: %1").replace("%1", preview)
        return panel.tr("Распознан текст")
    return panel.tr("Результат получен")


def _build_no_visible_result_label(panel, mode: str, frame: Optional[CVFrame]) -> str:
    metrics_map = dict(getattr(frame, "metrics", {}) or {})
    error_text = str(metrics_map.get("error") or "").strip()
    if error_text:
        if mode == "Text / OCR" and "tesseract" in error_text.lower():
            return panel.tr(
                "Tesseract OCR не найден. Установите Tesseract или укажите путь к tesseract.exe в настройках OCR."
            )
        return error_text
    warnings = list(metrics_map.get("warnings", []) or [])
    for warning in warnings:
        warning_text = str(warning or "").strip()
        if warning_text:
            return warning_text
    if str(metrics_map.get("runtime") or "") == "advanced_method_flow":
        return panel.tr(
            "Граф не вернул видимых результатов. Проверьте, что хотя бы одна CV-нода отрабатывает и её выход подключён к Result Output."
        )
    return panel.tr("Алгоритм не вернул видимых результатов.")


def _build_apply_warning_details(panel, mode: str, frame: Optional[CVFrame]) -> str | None:
    metrics_map = dict(getattr(frame, "metrics", {}) or {})
    error_text = str(metrics_map.get("error") or "").strip()
    details: list[str] = []
    if mode == "Text / OCR" and "tesseract" in error_text.lower():
        tesseract_path = ""
        try:
            sm = getattr(getattr(panel, "mw", None), "settings_manager", None)
            if sm:
                tesseract_path = str(sm.get_setting("ocr_tesseract_path", "") or "").strip()
        except Exception as exc:
            logger.debug("ApplyHandler: failed to read OCR settings for warning details: %s", exc)
        details.append(panel.tr("Проверьте настройку OCR и доступность tesseract.exe."))
        details.append(
            panel.tr("Текущий путь к Tesseract: %1").replace(
                "%1",
                tesseract_path or panel.tr("не задан"),
            )
        )
        details.append(panel.tr("Раздел настроек: Настройки CV -> OCR."))
    for issue in list(metrics_map.get("issues", []) or []):
        issue_text = str(issue or "").strip()
        if issue_text:
            details.append(issue_text)
    for warning in list(metrics_map.get("warnings", []) or []):
        warning_text = str(warning or "").strip()
        if warning_text:
            details.append(warning_text)
    return "\n".join(details) if details else None


def _scale_preview_pixmap(panel, qimg: QImage) -> QPixmap:
    """
    Масштабирует QImage для отображения в превью.
    """
    if qimg is None:
        return None
    width = panel.preview.width() or PREVIEW_DEFAULT_WIDTH
    height = panel.preview.height() or PREVIEW_DEFAULT_HEIGHT
    return QPixmap.fromImage(qimg).scaled(
        width,
        height,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def _show_apply_warning_dialog(
    panel,
    *,
    title: str,
    text: str,
    details: str | None = None,
    show_dialog: bool,
    action_label: str | None = None,
    action_callback=None,
) -> None:
    if not show_dialog:
        return
    try:
        box = QMessageBox(panel)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(title)
        box.setText(text)
        if details:
            box.setDetailedText(details)
        action_button = None
        if action_label and callable(action_callback):
            action_button = box.addButton(action_label, QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Ok)
        box.exec()
        if action_button is not None and box.clickedButton() == action_button:
            try:
                action_callback()
            except Exception as exc:
                logger.debug(f"ApplyHandler: failed to run warning dialog action: {exc}")
    except Exception as exc:
        logger.debug(f"ApplyHandler: failed to show warning dialog: {exc}")


def _open_cv_settings_from_warning(panel) -> None:
    try:
        from screen_selector.cv.auto_tune.ui import open_auto_tune_settings

        open_auto_tune_settings(panel)
    except Exception as exc:
        logger.debug(f"ApplyHandler: failed to open CV settings from warning dialog: {exc}")


def _refresh_outputs_bar_safely(panel, *, reason: str) -> None:
    try:
        from screen_selector.cv.panel import segmentation as cvp_segmentation

        cvp_segmentation.refresh_selected_outputs_bar(panel)
    except Exception as exc:
        logger.debug("ApplyHandler: failed to refresh outputs bar (%s): %s", reason, exc)


def _clear_preview_safely(panel, *, reason: str) -> None:
    try:
        panel.preview.clear()
    except Exception as exc:
        logger.debug("ApplyHandler: failed to clear preview (%s): %s", reason, exc)


def _set_metrics_label_safely(panel, text: str, *, reason: str) -> None:
    try:
        panel.metrics_label.setText(text)
    except Exception as exc:
        logger.debug("ApplyHandler: failed to set metrics label (%s): %s", reason, exc)


def handle_no_processing_mode(panel) -> bool:
    """
    Обрабатывает режим "без обработки".

    Returns:
        True если режим был обработан (нужно прервать apply)
    """
    panel.last_mask = None
    panel.last_contours = None
    panel.last_detections = None
    panel.last_elements = None
    panel.last_text = None
    panel._clear_full_image_data()
    try:
        panel.metrics_label.clear()
        panel.preview.clear()
    except Exception as e:
        logger.debug(f"handle_no_processing_mode: Ошибка очистки UI: {e}")
    _refresh_outputs_bar_safely(panel, reason="no_processing_mode")
    try:
        clear_overlay(panel)
    except Exception as e:
        logger.debug(f"handle_no_processing_mode: Ошибка очистки overlay: {e}")
    return True


def handle_extract_from_full_mask(panel, roi_selected, roi_rect, mode: str) -> bool:
    """
    Обрабатывает вырезку ROI из полной маски.

    Returns:
        True если вырезка была выполнена (нужно прервать основной apply)
    """
    # Проверяем условия для вырезки
    if panel._full_image_mask is None or panel._full_image_mode != mode:
        return False

    if roi_selected is None:
        return False

    logger.debug(f"ApplyHandler (EXTRACT FROM FULL): Вырезаю ROI из полной маски")

    mask, contours = panel._extract_roi_from_full_mask(roi_rect)

    if mask is None:
        return False

    panel.last_roi = roi_selected
    panel.last_roi_rect = roi_rect
    panel.last_mask = mask
    panel.last_contours = contours
    panel.last_detections = None
    panel.last_elements = None
    panel.last_text = None
    panel.last_metrics = {
        "contours_count": len(contours) if contours else 0,
        "extracted": True,
    }

    # Создаём превью для вырезанной области
    preview_qimg = panel._create_preview_from_mask(roi_selected, mask)
    pixmap = _scale_preview_pixmap(panel, preview_qimg)
    if pixmap is not None:
        panel.preview.setPixmap(pixmap)
    _refresh_outputs_bar_safely(panel, reason="extract_from_full_mask")

    contours_count = len(contours) if contours else 0
    panel.metrics_label.setText(
        panel.tr("Вырезано из полной маски; Контуров: %1").replace(
            "%1", str(contours_count)
        )
    )
    _emit_result_ready(panel)

    # Обновляем overlay для вырезанной области
    panel._update_overlay_for_roi()

    # Авто-сохранение
    if getattr(panel, "_auto_save_on_apply", True):
        try:
            from screen_selector.cv.results import (
                save_mask_to_results,
            )

            save_mask_to_results(panel, overwrite=True)
        except Exception as e:
            logger.warning(f"ApplyHandler: Ошибка автосохранения маски (extract): {e}")

    panel._params_dirty = False
    return True


def handle_segmentation_click_mode(panel, roi_selected, mode: str) -> bool:
    """
    Обрабатывает сегментационные режимы с выбором кликом.

    Returns:
        True если нужно прервать apply (ожидание клика)
    """
    if mode not in SEGMENTATION_CLICK_MODES:
        return False

    if panel._full_image_mask is None:
        return False

    if roi_selected is not None:
        # Пользователь пытается выделить ROI — предупреждаем что нужно кликать на объект
        logger.info(
            "ApplyHandler: Для сегментационных алгоритмов используйте клик на объект для вырезки"
        )
        if mode == "Text / OCR":
            panel.metrics_label.setText(panel.tr("Кликните на рамку слова для выбора"))
        else:
            panel.metrics_label.setText(panel.tr("Кликните на объект для вырезки"))
        return True

    # Если ROI не выделен и полная маска уже есть — ничего не делаем
    if panel._full_image_mode == mode:
        logger.debug("ApplyHandler: Полная маска уже есть, ожидаем клик на сегмент")
        return True

    return False


def process_full_image(
    panel, mode: str, force_save: bool
) -> CVFrame:
    """
    Обрабатывает полное изображение.

    Returns:
        CVFrame
    """
    base = panel.mw.canvas_view.base_pixmap
    if not base or base.isNull():
        logger.warning("ApplyHandler.process_full_image: Нет изображения для обработки")
        return CVFrame()

    # Конвертируем полное изображение
    qimg = base.toImage()
    roi = qimage_to_numpy_bgr(qimg)
    rect = QRectF(0, 0, base.width(), base.height())

    logger.debug(
        f"ApplyHandler (FULL IMAGE): mode={mode} size={base.width()}x{base.height()}"
    )

    panel.last_roi = roi
    panel.last_roi_rect = rect

    # Запускаем алгоритм на полном изображении
    frame = run_mode_frame(panel, roi, force_save=force_save)
    try:
        panel._full_image_metrics = dict(frame.metrics or {})
    except Exception as exc:
        logger.debug("ApplyHandler: failed to snapshot full-image metrics: %s", exc)
        panel._full_image_metrics = None

    if frame.mask is not None:
        # Сохраняем полную маску через ImageProcessor
        panel._full_image_processor.store_full_mask(frame.mask, frame.contours, mode)

    return frame


def process_roi(
    panel, roi_selected, roi_rect, mode: str, force_save: bool
) -> CVFrame:
    """
    Обрабатывает только выделенный ROI.

    Returns:
        CVFrame
    """
    if roi_selected is None:
        return CVFrame()

    logger.debug(
        f"ApplyHandler (ROI): mode={mode} rect=({roi_rect.x()},{roi_rect.y()},{roi_rect.width()},{roi_rect.height()})"
    )

    panel.last_roi = roi_selected
    panel.last_roi_rect = roi_rect

    # Запускаем алгоритм только на ROI
    return run_mode_frame(panel, roi_selected, force_save=force_save)


def finalize_apply(
    panel,
    frame: CVFrame,
    mode: str,
    force_save: bool = False,
    show_warning_dialogs: bool = False,
):
    """
    Завершает apply: обновляет UI, сохраняет результаты.

    Args:
        force_save: Если True, сохранить маску независимо от режима live preview
    """
    if not _frame_has_meaningful_result(frame):
        logger.warning(
            "ApplyHandler: frame has no visible outputs for mode=%s error=%s warnings=%s",
            mode,
            dict(getattr(frame, "metrics", {}) or {}).get("error"),
            list(dict(getattr(frame, "metrics", {}) or {}).get("warnings", []) or []),
        )
        _set_last_frame_outputs(panel, frame)
        _clear_preview_safely(panel, reason="empty_result")
        _refresh_outputs_bar_safely(panel, reason="empty_result")
        try:
            clear_overlay(panel)
        except Exception as exc:
            logger.debug(f"finalize_apply: failed to clear overlay after empty result: {exc}")
        _set_metrics_label_safely(
            panel,
            _build_no_visible_result_label(panel, mode, frame),
            reason="empty_result",
        )
        if mode == "Pipeline" or dict(getattr(frame, "metrics", {}) or {}).get("error"):
            metrics_map = dict(getattr(frame, "metrics", {}) or {})
            error_text = str(metrics_map.get("error") or "").strip().lower()
            is_ocr_tesseract_missing = (
                mode == "Text / OCR" and "tesseract" in error_text
            )
            _show_apply_warning_dialog(
                panel,
                title=panel.tr("CV результат не получен"),
                text=_build_no_visible_result_label(panel, mode, frame),
                details=_build_apply_warning_details(panel, mode, frame),
                show_dialog=show_warning_dialogs,
                action_label=(
                    panel.tr("Открыть настройки CV")
                    if is_ocr_tesseract_missing
                    else None
                ),
                action_callback=(
                    (lambda panel=panel: _open_cv_settings_from_warning(panel))
                    if is_ocr_tesseract_missing
                    else None
                ),
            )
        _emit_result_ready(panel, frame)
        return

    _set_last_frame_outputs(panel, frame)
    output_flags = {
        "mask": panel.last_mask is not None,
        "contours": bool(panel.last_contours),
        "detections": panel.last_detections is not None,
        "elements": panel.last_elements is not None,
        "text": panel.last_text not in (None, ""),
        "preview": frame.preview_qimg is not None,
    }
    log_message = (
        "ApplyHandler: mode=%s outputs mask=%s contours=%s detections=%s elements=%s text=%s preview=%s"
    )
    log_args = (
        mode,
        output_flags["mask"],
        output_flags["contours"],
        output_flags["detections"],
        output_flags["elements"],
        output_flags["text"],
        output_flags["preview"],
    )
    if (output_flags["detections"] or output_flags["elements"] or output_flags["text"]) and not output_flags["mask"]:
        logger.info(log_message, *log_args)
    else:
        logger.debug(log_message, *log_args)

    try:
        panel._segment_colors = {}
    except Exception as e:
        logger.debug(f"finalize_apply: Ошибка сброса цветов сегментов: {e}")

    # Обновляем превью
    pixmap = _scale_preview_pixmap(panel, frame.preview_qimg)
    if pixmap is not None:
        panel.preview.setPixmap(pixmap)
    elif frame.mask is None:
        _clear_preview_safely(panel, reason="finalize_apply_no_mask")
    _refresh_outputs_bar_safely(panel, reason="finalize_apply")

    # Формируем метку метрик
    label = panel._format_metrics_label(mode)

    # Для сегментационных режимов с кликом — добавляем подсказку
    if (
        mode in SEGMENTATION_CLICK_MODES
        and frame.contours
        and panel.apply_to_full_image_chk.isChecked()
    ):
        count = len(frame.contours)
        if mode == "Text / OCR":
            label = panel.tr("Найдено слов: %1. Кликните на рамку для выбора.").replace(
                "%1", str(count)
            )
        else:
            label = panel.tr(
                "Найдено объектов: %1. Кликните на объект для выбора."
            ).replace("%1", str(count))

    if label:
        panel.metrics_label.setText(label)
    elif _frame_has_meaningful_result(frame):
        panel.metrics_label.setText(_build_structured_result_label(panel, mode, frame))

    _emit_result_ready(panel, frame)

    # Обновляем overlay
    panel._update_overlay_for_roi()

    # Авто-сохранение:
    # - force_save=True — всегда сохраняем (явный вызов apply)
    # - force_save=False и live_preview=False — сохраняем (ручной apply без live preview)
    # - force_save=False и live_preview=True — НЕ сохраняем (автоматический вызов от изменения параметров)
    should_save = force_save
    if not should_save:
        live_preview = getattr(panel, "live_preview_chk", None)
        is_live_preview = live_preview.isChecked() if live_preview else False
        should_save = not is_live_preview

    if getattr(panel, "_auto_save_on_apply", True) and should_save:
        if mode == "Text / OCR" and panel.apply_to_full_image_chk.isChecked():
            panel._params_dirty = False
            return
        try:
            def _roi_to_qimage(roi_img: Any) -> Optional[QImage]:
                if roi_img is None or not isinstance(roi_img, np.ndarray) or roi_img.size == 0:
                    return None
                try:
                    import cv2

                    if roi_img.ndim == 2:
                        rgb = cv2.cvtColor(roi_img, cv2.COLOR_GRAY2RGB)
                        h, w = rgb.shape[:2]
                        return QImage(
                            rgb.data, w, h, w * 3, QImage.Format.Format_RGB888
                        ).copy()
                    if roi_img.ndim == 3 and roi_img.shape[2] == 3:
                        rgb = cv2.cvtColor(roi_img, cv2.COLOR_BGR2RGB)
                        h, w = rgb.shape[:2]
                        return QImage(
                            rgb.data, w, h, w * 3, QImage.Format.Format_RGB888
                        ).copy()
                    if roi_img.ndim == 3 and roi_img.shape[2] == 4:
                        h, w = roi_img.shape[:2]
                        return QImage(
                            roi_img.data, w, h, w * 4, QImage.Format.Format_RGBA8888
                        ).copy()
                except Exception:
                    logger.debug("ApplyHandler: failed to convert ROI to QImage", exc_info=True)
                    return None
                return None

            from screen_selector.cv.results.cv_saver import (
                save_preview_to_results,
                update_element_with_cv_data,
            )

            sm = getattr(panel.mw, "settings_manager", None)
            save_ocr_images = False
            if mode == "Text / OCR":
                try:
                    mpe = getattr(panel, "method_params_editor", None)
                    if mpe is None:
                        save_ocr_images = (
                            sm.get_setting("cv_save_ocr_images", False) if sm else False
                        )
                    else:
                        mpe.set_mode(mode)
                        params = mpe.get_params()
                        if "save_image_to_results" in (params or {}):
                            save_ocr_images = bool(params.get("save_image_to_results", False))
                        else:
                            save_ocr_images = (
                                sm.get_setting("cv_save_ocr_images", False) if sm else False
                            )
                except Exception as exc:
                    logger.warning(
                        "ApplyHandler: failed to resolve OCR save_image_to_results flag",
                        exc_info=exc,
                    )
                    save_ocr_images = (
                        sm.get_setting("cv_save_ocr_images", False) if sm else False
                    )
            if mode != "Text / OCR" or save_ocr_images:
                qimg_to_save = frame.preview_qimg
                if mode == "Text / OCR":
                    qimg_to_save = _roi_to_qimage(getattr(panel, "last_roi", None))
                if qimg_to_save is not None:
                    save_preview_to_results(panel, qimg_to_save, overwrite=True)

            sel_id = None
            try:
                sel_id = getattr(panel.mw.selection_manager, "selected_element_id", None)
                if sel_id:
                    element = panel.mw.selection_manager.get_element_by_id(sel_id)
                    save_data_enabled = (
                        sm.get_setting("cv_save_results_data", True) if sm else True
                    )
                    if element and frame.metrics and save_data_enabled:
                        update_element_with_cv_data(element, mode, frame.metrics)
            except Exception as exc:
                logger.warning(
                    "ApplyHandler: failed to update selected element with CV data",
                    exc_info=exc,
                )
            if sel_id and hasattr(panel.mw, "info_panel_controller"):
                try:
                    panel.mw.info_panel_controller._update_view_for_selected_element(sel_id)
                except Exception as exc:
                    logger.warning(
                        "ApplyHandler: failed to refresh info panel after CV apply sel_id=%s",
                        sel_id,
                        exc_info=exc,
                    )

        except Exception as exc:
            logger.exception("ApplyHandler: auto-save/update flow failed")

    panel._params_dirty = False


def execute_apply(
    panel,
    force_save: bool = True,
    show_warning_dialogs: bool | None = None,
):
    """
    Главная функция apply — вызывается из cv_panel.apply().

    Args:
        force_save: Если True, сохранить маску после обработки.
                    По умолчанию True для явных вызовов apply().
    """
    start_time = time.perf_counter()
    mode = get_current_algo_mode_key(panel)
    ui_mode = ""
    pipeline_runtime = ""
    try:
        ui_mode = str(get_current_algo_ui_mode(panel) or "")
    except Exception as exc:
        logger.debug("ApplyHandler: failed to resolve current ui_mode: %s", exc)
        ui_mode = ""
    try:
        workspace = getattr(panel, "pipeline_editor", None)
        runtime_getter = getattr(workspace, "get_runtime_mode_key", None)
        pipeline_runtime = str(runtime_getter() or "") if callable(runtime_getter) else ""
    except Exception as exc:
        logger.debug("ApplyHandler: failed to resolve pipeline runtime mode: %s", exc)
        pipeline_runtime = ""
    show_warning_dialogs = bool(force_save) if show_warning_dialogs is None else bool(show_warning_dialogs)

    # Установить контекст для логирования
    set_context(mode=mode)
    logger.info(
        "ApplyHandler: execute_apply ui_mode=%s mode=%s pipeline_runtime=%s force_save=%s live_preview=%s apply_to_full=%s",
        ui_mode,
        mode,
        pipeline_runtime,
        force_save,
        bool(getattr(panel, "live_preview_chk", None) and panel.live_preview_chk.isChecked()),
        bool(getattr(panel, "apply_to_full_image_chk", None) and panel.apply_to_full_image_chk.isChecked()),
    )

    # Обработка режима "без обработки"
    if mode == NO_PROCESSING_MODE:
        handle_no_processing_mode(panel)
        return

    if ui_mode == UI_MODE_INVALID or mode == ALGO_MODE_INVALID:
        message = panel.tr("Выбран некорректный режим обработки. Проверьте список режимов.")
        logger.error(
            "ApplyHandler: invalid mode state ui_mode=%s mode=%s pipeline_runtime=%s",
            ui_mode,
            mode,
            pipeline_runtime,
        )
        _set_metrics_label_safely(panel, message, reason="invalid_mode")
        _show_apply_warning_dialog(
            panel,
            title=panel.tr("Некорректный режим CV"),
            text=message,
            details=f"ui_mode={ui_mode}\nmode={mode}\npipeline_runtime={pipeline_runtime}",
            show_dialog=show_warning_dialogs,
        )
        return

    try:
        apply_to_full = panel.apply_to_full_image_chk.isChecked()

        # Получаем выбранный ROI (если есть)
        roi_selected, roi_rect = get_selected_roi(panel)

        if apply_to_full:
            # Проверяем сегментационные режимы с кликом
            if handle_segmentation_click_mode(panel, roi_selected, mode):
                return

            # Пробуем вырезать из полной маски (для не-сегментационных алгоритмов)
            if handle_extract_from_full_mask(panel, roi_selected, roi_rect, mode):
                return

            # Обрабатываем полное изображение
            frame = process_full_image(panel, mode, force_save=force_save)
        else:
            # Обычный режим — только ROI
            frame = process_roi(panel, roi_selected, roi_rect, mode, force_save=force_save)
    except Exception as exc:
        logger.exception(
            "ApplyHandler: execute_apply failed before finalize_apply mode=%s ui_mode=%s pipeline_runtime=%s",
            mode,
            ui_mode,
            pipeline_runtime,
        )
        frame = _build_apply_exception_frame(
            panel,
            mode=mode,
            ui_mode=ui_mode,
            pipeline_runtime=pipeline_runtime,
            force_save=force_save,
            stage="processing",
            exc=exc,
        )
        try:
            finalize_apply(
                panel,
                frame,
                mode,
                force_save=force_save,
                show_warning_dialogs=show_warning_dialogs,
            )
        except Exception:
            logger.exception("ApplyHandler: failed to surface processing exception via finalize_apply")
            _surface_apply_exception_fallback(
                panel,
                mode=mode,
                ui_mode=ui_mode,
                pipeline_runtime=pipeline_runtime,
                force_save=force_save,
                stage="processing",
                exc=exc,
                show_warning_dialogs=show_warning_dialogs,
            )
        return

    # Завершаем apply
    try:
        finalize_apply(
            panel,
            frame,
            mode,
            force_save=force_save,
            show_warning_dialogs=show_warning_dialogs,
        )
    except Exception as exc:
        logger.exception(
            "ApplyHandler: finalize_apply failed mode=%s ui_mode=%s pipeline_runtime=%s",
            mode,
            ui_mode,
            pipeline_runtime,
        )
        _surface_apply_exception_fallback(
            panel,
            mode=mode,
            ui_mode=ui_mode,
            pipeline_runtime=pipeline_runtime,
            force_save=force_save,
            stage="finalize_apply",
            exc=exc,
            show_warning_dialogs=show_warning_dialogs,
        )
        return

    # Записать метрику времени
    duration_ms = (time.perf_counter() - start_time) * 1000
    metrics.record(f"apply_{mode}", duration_ms)
    logger.debug(
        f"Apply completed: mode={mode}",
        extra={
            "extra_data": {
                "duration_ms": round(duration_ms, 2),
                "contours_count": len(frame.contours) if frame.contours else 0,
                "has_mask": frame.mask is not None,
                "has_detections": frame.detections is not None,
                "has_elements": frame.elements is not None,
                "has_text": frame.text not in (None, ""),
            }
        },
    )

