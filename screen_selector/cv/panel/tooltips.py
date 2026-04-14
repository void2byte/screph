"""
Тултипы для списка режимов CV и режимов сохранения сегментов.
"""

import logging

from PySide6.QtCore import QEvent, QObject, Qt

from screen_selector.cv.panel.constants import (
    MODE_KEY_ROLE,
    get_current_algo_description_key,
    get_current_algo_ui_mode,
)
from screen_selector.cv.panel.help import (
    get_algo_mode_tooltips,
    get_segment_mode_tooltips,
)


logger = logging.getLogger(__name__)


def _set_combo_item_tooltips(combo_box, tooltips_map) -> None:
    for i in range(combo_box.count()):
        mode_key = combo_box.itemData(i, MODE_KEY_ROLE)
        if not mode_key:
            mode_key = combo_box.itemText(i)
        tip = tooltips_map.get(mode_key)
        if tip:
            combo_box.setItemData(i, tip, Qt.ItemDataRole.ToolTipRole)


def _update_description_label(panel, tip: str) -> None:
    try:
        if (
            hasattr(panel, "mode_description_label")
            and panel.mode_description_label is not None
        ):
            panel.mode_description_label.setText(tip)
    except Exception as exc:
        logger.debug("CVPanel tooltips: failed to update description label: %s", exc)


def init_algo_mode_tooltips(panel):
    """
    Инициализирует тултипы для верхнего режима и списка одиночных методов.
    """
    try:
        panel._algo_mode_tooltips = get_algo_mode_tooltips(panel)
    except Exception as exc:
        logger.debug("CVPanel tooltips: failed to build algo tooltips map: %s", exc)
        panel._algo_mode_tooltips = {}

    try:
        _set_combo_item_tooltips(panel.mode_box, panel._algo_mode_tooltips)
    except Exception as exc:
        logger.debug("CVPanel tooltips: failed to apply tooltips to mode_box: %s", exc)

    try:
        if hasattr(panel, "single_method_box") and panel.single_method_box is not None:
            _set_combo_item_tooltips(
                panel.single_method_box,
                panel._algo_mode_tooltips,
            )
    except Exception as exc:
        logger.debug(
            "CVPanel tooltips: failed to apply tooltips to single_method_box: %s",
            exc,
        )

    try:
        panel.mode_box.currentIndexChanged.connect(
            lambda idx: update_algo_mode_tooltip(panel, idx)
        )
    except Exception as exc:
        logger.debug(
            "CVPanel tooltips: failed to connect mode_box currentIndexChanged: %s",
            exc,
        )
    try:
        panel.mode_box.highlighted[int].connect(
            lambda idx: update_algo_mode_tooltip(panel, idx)
        )
    except Exception as exc:
        logger.debug(
            "CVPanel tooltips: failed to connect mode_box highlighted: %s", exc
        )
    try:
        panel.mode_box.view().installEventFilter(panel)
    except Exception as exc:
        logger.debug(
            "CVPanel tooltips: failed to install event filter on mode_box view: %s",
            exc,
        )

    try:
        if hasattr(panel, "single_method_box") and panel.single_method_box is not None:
            panel.single_method_box.currentIndexChanged.connect(
                lambda idx: update_single_method_tooltip(panel, idx)
            )
            panel.single_method_box.highlighted[int].connect(
                lambda idx: update_single_method_tooltip(panel, idx)
            )
            panel.single_method_box.view().installEventFilter(panel)
    except Exception as exc:
        logger.debug(
            "CVPanel tooltips: failed to initialize single_method_box tooltip hooks: %s",
            exc,
        )

    update_algo_mode_tooltip(panel, panel.mode_box.currentIndex())


def update_algo_mode_tooltip(panel, idx: int):
    """
    Обновляет тултип и описание для текущего верхнего режима.
    """
    default_tip = panel.tr(
        "Выбор режима обработки изображения и алгоритма CV."
    )
    try:
        idx = int(idx)
        ui_mode_key = panel.mode_box.itemData(idx, MODE_KEY_ROLE)
        if not ui_mode_key:
            ui_mode_key = panel.mode_box.itemText(idx)
        mode_tip = panel._algo_mode_tooltips.get(ui_mode_key, default_tip)
        panel.mode_box.setToolTip(mode_tip)

        description_key = get_current_algo_description_key(panel)
        description_tip = panel._algo_mode_tooltips.get(description_key, mode_tip)
        _update_description_label(panel, description_tip or default_tip)
    except Exception as exc:
        logger.debug(
            "CVPanel tooltips: failed to update algo mode tooltip for idx=%s: %s",
            idx,
            exc,
        )
        try:
            panel.mode_box.setToolTip(default_tip)
        except Exception as fallback_exc:
            logger.debug(
                "CVPanel tooltips: failed to set fallback algo-mode tooltip: %s",
                fallback_exc,
            )
        _update_description_label(panel, default_tip)


def update_single_method_tooltip(panel, idx: int):
    """
    Обновляет тултип списка методов и текст описания справа.
    """
    if not hasattr(panel, "single_method_box") or panel.single_method_box is None:
        return

    default_tip = panel.tr("Выбор конкретного метода обработки.")
    try:
        idx = int(idx)
        mode_key = panel.single_method_box.itemData(idx, MODE_KEY_ROLE)
        if not mode_key:
            mode_key = panel.single_method_box.itemText(idx)
        tip = panel._algo_mode_tooltips.get(mode_key, default_tip)
        panel.single_method_box.setToolTip(tip)
        if get_current_algo_ui_mode(panel) == "single_method":
            _update_description_label(panel, tip)
    except Exception as exc:
        logger.debug(
            "CVPanel tooltips: failed to update single-method tooltip for idx=%s: %s",
            idx,
            exc,
        )
        try:
            panel.single_method_box.setToolTip(default_tip)
        except Exception as fallback_exc:
            logger.debug(
                "CVPanel tooltips: failed to set fallback single-method tooltip: %s",
                fallback_exc,
            )
        if get_current_algo_ui_mode(panel) == "single_method":
            _update_description_label(panel, default_tip)


def event_filter(panel, obj, event):
    """
    Обработчик eventFilter для сброса тултипов при закрытии popup.
    """
    if not isinstance(obj, QObject) or not isinstance(event, QEvent):
        return False

    try:
        if event.type() == QEvent.Type.Hide:
            if hasattr(panel, "mode_box") and obj == panel.mode_box.view():
                update_algo_mode_tooltip(panel, panel.mode_box.currentIndex())
            elif (
                hasattr(panel, "single_method_box")
                and panel.single_method_box is not None
                and obj == panel.single_method_box.view()
            ):
                update_single_method_tooltip(
                    panel,
                    panel.single_method_box.currentIndex(),
                )
    except Exception as exc:
        logger.debug("CVPanel tooltips: event_filter failed: %s", exc)
    return False


def on_algo_mode_view_entered(panel, index):
    """
    Обновляет тултип списка режимов при наведении на пункт.
    """
    fallback_tip = panel.tr("Режим обработки изображения.")
    try:
        row = int(index.row())
        mode_key = panel.mode_box.itemData(row, MODE_KEY_ROLE)
        if not mode_key:
            mode_key = panel.mode_box.itemText(row)
        tip = panel._algo_mode_tooltips.get(mode_key, fallback_tip)
        panel.mode_box.view().setToolTip(tip)
    except Exception as exc:
        logger.debug("CVPanel tooltips: failed to update mode-box hover tooltip: %s", exc)
        try:
            panel.mode_box.view().setToolTip(fallback_tip)
        except Exception as fallback_exc:
            logger.debug(
                "CVPanel tooltips: failed to set fallback mode-box hover tooltip: %s",
                fallback_exc,
            )


def on_single_method_view_entered(panel, index):
    """
    Обновляет тултип списка методов при наведении на пункт.
    """
    fallback_tip = panel.tr("Метод обработки изображения.")
    try:
        row = int(index.row())
        mode_key = panel.single_method_box.itemData(row, MODE_KEY_ROLE)
        if not mode_key:
            mode_key = panel.single_method_box.itemText(row)
        tip = panel._algo_mode_tooltips.get(mode_key, fallback_tip)
        panel.single_method_box.view().setToolTip(tip)
    except Exception as exc:
        logger.debug(
            "CVPanel tooltips: failed to update single-method hover tooltip: %s", exc
        )
        try:
            panel.single_method_box.view().setToolTip(fallback_tip)
        except Exception as fallback_exc:
            logger.debug(
                "CVPanel tooltips: failed to set fallback single-method hover tooltip: %s",
                fallback_exc,
            )


def init_segment_mode_tooltips(panel):
    """
    Инициализирует тултипы для режима сохранения сегментов.
    """
    try:
        panel._segment_mode_tooltips = get_segment_mode_tooltips(panel)
    except Exception as exc:
        logger.debug(
            "CVPanel tooltips: failed to build save-segment tooltips map: %s", exc
        )
        panel._segment_mode_tooltips = {}
    panel.save_segments_mode_box.currentIndexChanged.connect(
        lambda idx: update_save_mode_tooltip(panel, idx)
    )
    view = panel.save_segments_mode_box.view()
    try:
        view.setMouseTracking(True)
        view.entered.connect(lambda index: on_save_mode_view_entered(panel, index))
    except Exception as exc:
        logger.debug(
            "CVPanel tooltips: failed to initialize save-mode hover tooltip hooks: %s",
            exc,
        )
    update_save_mode_tooltip(panel, panel.save_segments_mode_box.currentIndex())


def update_save_mode_tooltip(panel, idx: int):
    """
    Обновляет тултип для текущего режима сохранения сегментов и сохраняет его в настройки.
    """
    fallback_tip = panel.tr("Режим сохранения сегментов")
    try:
        text = panel.save_segments_mode_box.itemText(int(idx))
        tip = panel._segment_mode_tooltips.get(text, fallback_tip)
        panel.save_segments_mode_box.setToolTip(tip)
        try:
            sm = getattr(panel.mw, "settings_manager", None)
            if sm:
                data = panel.save_segments_mode_box.itemData(int(idx))
                value = data if data is not None else text
                sm.set_setting("cv_panel.save_segments_mode", value)
        except Exception as exc:
            logger.debug(
                "CVPanel tooltips: failed to persist save-segments mode idx=%s: %s",
                idx,
                exc,
            )
    except Exception as exc:
        logger.debug(
            "CVPanel tooltips: failed to update save-mode tooltip for idx=%s: %s",
            idx,
            exc,
        )
        panel.save_segments_mode_box.setToolTip(fallback_tip)


def on_save_mode_view_entered(panel, index):
    """
    Обновляет тултип списка сохранения сегментов при наведении.
    """
    fallback_tip = panel.tr("Режим сохранения сегментов")
    try:
        row = int(index.row())
        text = panel.save_segments_mode_box.itemText(row)
        tip = panel._segment_mode_tooltips.get(text, fallback_tip)
        panel.save_segments_mode_box.view().setToolTip(tip)
    except Exception as exc:
        logger.debug("CVPanel tooltips: failed to update save-mode hover tooltip: %s", exc)
        try:
            panel.save_segments_mode_box.view().setToolTip(fallback_tip)
        except Exception as fallback_exc:
            logger.debug(
                "CVPanel tooltips: failed to set fallback save-mode hover tooltip: %s",
                fallback_exc,
            )


def on_segment_geometry_changed(panel, idx: int):
    """
    Сохраняет выбранный режим геометрии сегмента.
    """
    try:
        sm = getattr(panel.mw, "settings_manager", None)
        if not sm:
            return
        data = panel.segment_geometry_box.itemData(int(idx))
        value = (
            data if data is not None else panel.segment_geometry_box.itemText(int(idx))
        )
        sm.set_setting("cv_panel.segment_geometry", value)
    except Exception as exc:
        logger.debug(
            "CVPanel tooltips: failed to persist segment geometry idx=%s: %s", idx, exc
        )
