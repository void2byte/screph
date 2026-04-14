import logging

from screen_selector.cv.widgets import overlay as overlay_widget
from screen_selector.cv.processing import (
    image_processor as ip_image_processor,
)

logger = logging.getLogger(__name__)


def init_full_image_processor(panel):
    # Внешняя зависимость: ImageProcessor хранит "полную" маску (для режима "Всё изображение")
    # и умеет вырезать ROI из полной маски. Он записывает данные напрямую в panel._full_image_*.
    panel._full_image_processor = ip_image_processor.ImageProcessor(panel)
    # last_* — "текущий результат" обработки (для выбранного ROI или извлечённого сегмента).
    panel.last_mask = None
    panel.last_contours = None
    panel.last_detections = None
    panel.last_elements = None
    panel.last_text = None
    panel.last_roi = None
    panel.last_roi_rect = None
    panel.pipette_active = False
    # _full_image_metrics — метрики, полученные при обработке полного изображения (нужны, например, OCR).
    panel._full_image_metrics = None


def update_overlay_for_roi(panel):
    # Внешняя зависимость: panel.mw.canvas_view — виджет холста.
    # Он хранит base_pixmap и умеет рисовать CV overlay через set_cv_overlay/clear_cv_overlay.
    base = panel.mw.canvas_view.base_pixmap
    if base and not base.isNull():
        panel.mw.canvas_view.cv_overlay_alpha = panel.alpha_slider.value()
        if not panel.show_overlay_chk.isChecked():
            logger.debug("CVPanel.apply: overlay cleared")
            overlay_widget.clear_overlay(panel)
            return
        # mode читается для единообразия с остальными обработчиками (здесь не используется напрямую),
        # но остаётся как "якорь" того, что overlay относится к текущему алгоритму.
        panel.mw.canvas_view.cv_overlay_stroke_width = panel.stroke_width.value()
        panel.mw.canvas_view.cv_overlay_fill = bool(panel.fill_overlay_chk.isChecked())
        try:
            # update_overlay — низкоуровневая отрисовка: использует panel.last_mask/last_contours/last_roi_rect.
            overlay_widget.update_overlay(panel)
        except Exception as e:
            logger.warning(
                f"CVPanel._update_overlay_for_roi: overlay update failed: {e}"
            )


def clear_full_image_data(panel):
    # Сбрасывает данные режима "Всё изображение" и связанные подсказки для сегментации/hover.
    panel._full_image_processor.clear_data()
    panel._full_image_metrics = None
    panel._suggested_roi_bboxes = []
    panel._hover_suggested_idx = None
    overlay_widget.clear_overlay(panel)


def format_metrics_label(panel, mode: str) -> str:
    """
    Форматирует строку метрик для текущего режима алгоритма.
    """
    return ip_image_processor.format_metrics_label(panel, mode)


def clear_overlay(panel):
    # Прокси для очистки overlay на canvas (не трогает last_* / full_image_*).
    overlay_widget.clear_overlay(panel)


def toggle_overlay(panel, checked: bool):
    # checked=True: показываем overlay только если уже есть mask (panel.last_mask).
    # checked=False: всегда очищаем overlay.
    base = panel.mw.canvas_view.base_pixmap
    if not base or base.isNull():
        return
    if checked and panel.last_mask is not None:
        overlay_widget.update_overlay(panel)
    else:
        overlay_widget.clear_overlay(panel)


def update_overlay_if_any(panel):
    # Мягкое обновление: ничего не делает если overlay выключен, нет изображения или нет mask.
    if not panel.show_overlay_chk.isChecked():
        return
    base = panel.mw.canvas_view.base_pixmap
    if not base or base.isNull():
        return
    if panel.last_mask is None:
        return
    overlay_widget.update_overlay(panel)


def pick_overlay_color(panel):
    # Внешняя зависимость: QColorDialog. После выбора цвета обновляем overlay (если он включён).
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QColorDialog

    col = QColorDialog.getColor(
        QColor(
            panel.color_r.value(),
            panel.color_g.value(),
            panel.color_b.value(),
            panel.alpha_slider.value(),
        ),
        panel,
        panel.tr("Выбор цвета overlay"),
    )
    if not col.isValid():
        return
    panel.color_r.setValue(col.red())
    panel.color_g.setValue(col.green())
    panel.color_b.setValue(col.blue())
    update_overlay_if_any(panel)


def edit_segment_colors(panel):
    # Используется для режима "цвет на сегмент" при сохранении/добавлении сегментов.
    # Сохраняет выбор в panel._segment_colors (индекс контура -> QColor).
    if not panel.last_contours:
        return
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QColorDialog

    base_color = QColor(
        panel.color_r.value(),
        panel.color_g.value(),
        panel.color_b.value(),
        panel.alpha_slider.value(),
    )
    for i, _ in enumerate(panel.last_contours):
        try:
            title_template = panel.tr("Цвет сегмента {i}")
            col = QColorDialog.getColor(base_color, panel, title_template.format(i=i))
        except Exception as exc:
            logger.debug(
                "CVPanel overlay: failed to open segment color dialog for idx=%s: %s",
                i,
                exc,
            )
            col = base_color
        try:
            if col and hasattr(col, "isValid") and col.isValid():
                panel._segment_colors[i] = col
        except Exception as exc:
            logger.debug(
                "CVPanel overlay: failed to store segment color for idx=%s: %s",
                i,
                exc,
            )
