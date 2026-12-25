from __future__ import annotations

from PySide6.QtCore import QCoreApplication


_MODE_STATUS_HINTS = {
    "universal": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Универсальный: клик — выбор, перетаскивание — перемещение; "
        "граница — размер; ручка ↗ — связь; C — создать поверх; Esc — отмена.",
    ),
    "select": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Выбор: клик — выбрать, зажатая левая кнопка и движение — переместить; "
        "Ctrl+клик — добавить или убрать из набора.",
    ),
    "create": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Элемент: протяните прямоугольник на изображении.",
    ),
    "create_ellipse": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Элемент: протяните эллипс на изображении.",
    ),
    "create_polygon": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Элемент: кликайте вершины полигона.",
    ),
    "create_lasso": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Элемент: нарисуйте свободный контур.",
    ),
    "create_magnetic_lasso": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Магнитное лассо: кликните край и ведите курсор вдоль контура; "
        "двойной клик или Enter завершает.",
    ),
    "create_selection_area": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Selection area: протяните geometry-only область-контейнер.",
    ),
    "create_selection_area_ellipse": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Selection area: протяните эллиптическую область-контейнер.",
    ),
    "create_selection_area_polygon": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Selection area: кликайте вершины области-контейнера.",
    ),
    "create_selection_area_lasso": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Selection area: нарисуйте свободный контур области-контейнера.",
    ),
    "create_selection_area_magnetic_lasso": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Магнитная область: ведите курсор вдоль края; двойной клик или Enter "
        "завершает контур.",
    ),
    "move": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Перемещение: перетащите выбранный объект.",
    ),
    "resize": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Размер: перетащите рамку или вершину.",
    ),
    "relation": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Связи: протяните линию от источника к цели.",
    ),
    "pick_pixel": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Пиксель: кликните по изображению.",
    ),
    "create_feature_region": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Признак-область: протяните область на изображении.",
    ),
    "create_feature_ellipse": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Признак-эллипс: протяните эллиптическую область на изображении.",
    ),
    "capture_pattern": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Шаблон: выделите фрагмент изображения.",
    ),
    "set_feature_target": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Цель: кликните целевую точку признака.",
    ),
    "create_region_grid": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Сетка: протяните область для цветовой сетки.",
    ),
    "create_feature_polygon": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Признак-полигон: кликайте вершины области.",
    ),
    "create_feature_lasso": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Признак-лассо: нарисуйте свободный контур.",
    ),
    "create_feature_magnetic_lasso": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Магнитное лассо признака: ведите курсор вдоль края; двойной клик "
        "или Enter завершает.",
    ),
    "navigate": lambda: QCoreApplication.translate(
        "SelectorModeStatus",
        "Рука: перетаскивайте изображение, в том числе поверх объектов.",
    ),
}

_DATASET_AREA_MODES = frozenset(
    {
        "create_dataset_area",
        "create_dataset_area_ellipse",
        "create_dataset_area_polygon",
        "create_dataset_area_lasso",
        "create_dataset_area_magnetic_lasso",
    }
)
_ROI_DATASET_AREA_MODES = frozenset(
    {
        "create_roi_dataset_area",
        "create_roi_dataset_area_ellipse",
        "create_roi_dataset_area_polygon",
        "create_roi_dataset_area_lasso",
        "create_roi_dataset_area_magnetic_lasso",
    }
)


def mode_status_message(mode: str, *, click_create: bool = False) -> str:
    mode_key = str(mode or "").strip()
    if click_create and mode_key == "universal":
        return QCoreApplication.translate(
            "SelectorModeStatus",
            "Клик — начать фигуру; перетаскивание — правка; "
            "Alt+клик — выбрать; C — создать протягиванием; Esc — отмена.",
        )
    if mode_key in _DATASET_AREA_MODES:
        return QCoreApplication.translate(
            "SelectorModeStatus",
            "Область → датасет: нарисуйте границу, затем выберите целевой датасет.",
        )
    if mode_key in _ROI_DATASET_AREA_MODES:
        return QCoreApplication.translate(
            "SelectorModeStatus",
            "ROI → датасет: нарисуйте область, обработайте её и сохраните результат.",
        )
    if mode_key in _MODE_STATUS_HINTS:
        return _MODE_STATUS_HINTS[mode_key]()
    return QCoreApplication.translate("SelectorModeStatus", "Режим: {mode}").format(
        mode=mode_key or "unknown"
    )
