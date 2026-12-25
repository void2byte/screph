"""Public controls on the catalog's canonical recipes, with explicit fan-out."""

from PySide6.QtCore import QT_TRANSLATE_NOOP

from .parameters import RecipeParameter, RecipeParameterBinding as Binding

COLOR_PARAMETERS = (
    RecipeParameter(
        "h_min",
        QT_TRANSLATE_NOOP("RecipeParametersWidget", "Тон: от (0–180)"),
        "int",
        0,
        (Binding("hsv_mask", "h_min"),),
        0,
        180,
        less_equal="h_max",
    ),
    RecipeParameter(
        "h_max",
        QT_TRANSLATE_NOOP("RecipeParametersWidget", "Тон: до (0–180)"),
        "int",
        180,
        (Binding("hsv_mask", "h_max"),),
        0,
        180,
    ),
    RecipeParameter(
        "s_min",
        QT_TRANSLATE_NOOP("RecipeParametersWidget", "Минимальная насыщенность"),
        "int",
        0,
        (Binding("hsv_mask", "s_min"),),
        0,
        255,
    ),
    RecipeParameter(
        "v_min",
        QT_TRANSLATE_NOOP("RecipeParametersWidget", "Минимальная яркость"),
        "int",
        200,
        (Binding("hsv_mask", "v_min"),),
        0,
        255,
    ),
    RecipeParameter(
        "cleanup_kernel",
        QT_TRANSLATE_NOOP("RecipeParametersWidget", "Размер очистки, пикс."),
        "choice",
        0,
        (Binding("hsv_mask", "open_k"), Binding("morph", "close_k")),
        choices=(0, 3, 5, 7),
        description=QT_TRANSLATE_NOOP(
            "RecipeParametersWidget",
            "0 — без очистки. Меняет раскрытие цветовой маски и закрытие на следующем шаге; может удалить мелкие детали или соединить соседние области.",
        ),
    ),
    RecipeParameter(
        "area_min",
        QT_TRANSLATE_NOOP(
            "RecipeParametersWidget", "Минимальная площадь контура, пикс.²"
        ),
        "int",
        10,
        (Binding("contours", "area_min"),),
        0,
        999999,
    ),
)

COMPONENT_PARAMETERS = (
    RecipeParameter(
        "block_size",
        QT_TRANSLATE_NOOP("RecipeParametersWidget", "Окно локального порога, пикс."),
        "choice",
        11,
        (Binding("threshold", "block_size"),),
        choices=(3, 5, 11, 21, 31, 51, 99),
    ),
    RecipeParameter(
        "c_value",
        QT_TRANSLATE_NOOP("RecipeParametersWidget", "Поправка локального порога"),
        "int",
        2,
        (Binding("threshold", "c_value"),),
        -50,
        50,
    ),
    RecipeParameter(
        "invert",
        QT_TRANSLATE_NOOP("RecipeParametersWidget", "Светлые объекты на тёмном фоне"),
        "bool",
        False,
        (Binding("threshold", "invert"),),
    ),
    RecipeParameter(
        "cleanup_kernel",
        QT_TRANSLATE_NOOP("RecipeParametersWidget", "Размер очистки, пикс."),
        "choice",
        0,
        (Binding("threshold", "open_k"), Binding("morph", "close_k")),
        choices=(0, 3, 5, 7),
        description=QT_TRANSLATE_NOOP(
            "RecipeParametersWidget",
            "Общий размер раскрытия и закрытия маски. Соприкасающиеся объекты могут остаться одной областью.",
        ),
    ),
    RecipeParameter(
        "area_min",
        QT_TRANSLATE_NOOP(
            "RecipeParametersWidget", "Минимальная площадь области, пикс.²"
        ),
        "int",
        10,
        (Binding("components", "area_min"),),
        0,
        1000000,
        less_equal="area_max",
    ),
    RecipeParameter(
        "area_max",
        QT_TRANSLATE_NOOP(
            "RecipeParametersWidget", "Максимальная площадь области, пикс.²"
        ),
        "int",
        1000000,
        (Binding("components", "area_max"),),
        1,
        1000000,
    ),
)

OCR_PARAMETERS = (
    RecipeParameter(
        "contrast",
        QT_TRANSLATE_NOOP("RecipeParametersWidget", "Усиление локального контраста"),
        "float",
        2.0,
        (Binding("catalog-preprocess-clahe-01", "clip_limit"),),
        0.5,
        6.0,
        description=QT_TRANSLATE_NOOP(
            "RecipeParametersWidget",
            "Сильное усиление может подчёркивать шум. Сравните распознанный текст с исходным изображением.",
        ),
    ),
    RecipeParameter(
        "gamma",
        QT_TRANSLATE_NOOP("RecipeParametersWidget", "Гамма"),
        "float",
        1.0,
        (Binding("catalog-preprocess-gamma-01", "gamma"),),
        0.2,
        3.0,
        description=QT_TRANSLATE_NOOP(
            "RecipeParametersWidget",
            "1 — без изменения; меньше 1 осветляет, больше 1 затемняет.",
        ),
    ),
)
