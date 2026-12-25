"""
Prompts for the LLM agent that chooses a CV algorithm.

This module contains system prompts and helper functions
for automatically choosing the optimal CV algorithm based on
image analysis.
"""

import json
from typing import Dict, List, Optional, Any

# Algorithm descriptions for the LLM
ALGORITHM_DESCRIPTIONS = {
    "Edges": {
        "name": "Canny Edge Detection",
        "description": "Детекция границ методом Канни",
        "best_for": [
            "Выделение контуров и границ объектов",
            "Структурный анализ изображения",
            "Поиск линий и форм",
        ],
        "avoid_when": [
            "Изображение сильно зашумлено",
            "Нужно выделить области по цвету",
            "Границы объектов размыты",
        ],
    },
    "Color": {
        "name": "HSV Color Range Filtering",
        "description": "Фильтрация по цветовому диапазону в пространстве HSV",
        "best_for": [
            "Выделение объектов определённого цвета",
            "Сегментация по цветовым признакам",
            "Поиск цветных элементов UI (кнопки, иконки)",
        ],
        "avoid_when": [
            "Цвет объекта совпадает с фоном",
            "Изображение в оттенках серого",
            "Освещение неравномерное",
        ],
    },
    "Color-KMeans": {
        "name": "K-Means Color Clustering",
        "description": "Кластеризация цветов методом K-Means",
        "best_for": [
            "Сегментация изображения на цветовые регионы",
            "Упрощение цветовой палитры",
            "Выделение доминирующих цветовых областей",
        ],
        "avoid_when": [
            "Нужна точная граница объектов",
            "Изображение монохромное",
            "Важна скорость обработки",
        ],
    },
    "Seg-GrabCut": {
        "name": "GrabCut Segmentation",
        "description": "Интерактивная сегментация методом GrabCut",
        "best_for": [
            "Отделение объекта от фона",
            "Точная сегментация с известным ROI",
            "Извлечение переднего плана",
        ],
        "avoid_when": [
            "Границы объекта и фона размыты",
            "Много объектов на изображении",
            "ROI не определён",
        ],
    },
    "Seg-Watershed": {
        "name": "Watershed Segmentation",
        "description": "Сегментация методом водораздела",
        "best_for": [
            "Разделение соприкасающихся объектов",
            "Сегментация клеток/частиц",
            "Выделение множества регионов",
        ],
        "avoid_when": [
            "Объекты сильно перекрываются",
            "Низкий контраст между объектами",
            "Нужна сегментация по цвету",
        ],
    },
    "Seg-Superpixels": {
        "name": "SLIC Superpixels",
        "description": "Сегментация на суперпиксели",
        "best_for": [
            "Предварительная сегментация для дальнейшей обработки",
            "Уменьшение сложности изображения",
            "Выделение однородных регионов",
        ],
        "avoid_when": [
            "Нужны точные границы объектов",
            "Изображение с мелкими деталями",
            "Важна скорость обработки",
        ],
    },
    "Hough-Lines": {
        "name": "Hough Line Detection",
        "description": "Детекция линий преобразованием Хаффа",
        "best_for": [
            "Поиск прямых линий",
            "Анализ геометрии изображения",
            "Детекция границ документов, таблиц",
        ],
        "avoid_when": [
            "Линии искривлены",
            "Нужны замкнутые контуры",
            "Изображение без чётких линий",
        ],
    },
    "Hough-Circles": {
        "name": "Hough Circle Detection",
        "description": "Детекция окружностей преобразованием Хаффа",
        "best_for": [
            "Поиск круглых объектов",
            "Детекция кнопок, иконок, монет",
            "Анализ круговых паттернов",
        ],
        "avoid_when": [
            "Объекты не круглые",
            "Окружности частично скрыты",
            "Много шума на изображении",
        ],
    },
    "MSER": {
        "name": "Maximally Stable Extremal Regions",
        "description": "Детекция максимально стабильных экстремальных регионов",
        "best_for": [
            "Детекция текста",
            "Поиск стабильных регионов",
            "Выделение символов и знаков",
        ],
        "avoid_when": [
            "Нужны точные границы",
            "Изображение низкого контраста",
            "Много мелких деталей",
        ],
    },
    "Connected-Components": {
        "name": "Connected Components Analysis",
        "description": "Анализ связных компонентов",
        "best_for": [
            "Подсчёт отдельных объектов",
            "Анализ бинарных масок",
            "Выделение изолированных регионов",
        ],
        "avoid_when": [
            "Объекты соприкасаются",
            "Нужна цветовая информация",
            "Изображение не бинаризовано",
        ],
    },
    "Contours": {
        "name": "Contour Detection",
        "description": "Детекция и анализ контуров",
        "best_for": [
            "Выделение замкнутых областей",
            "Анализ формы объектов",
            "Фильтрация по площади и форме",
        ],
        "avoid_when": [
            "Контуры не замкнуты",
            "Нужна детекция линий",
            "Объекты частично скрыты",
        ],
    },
    "Text / OCR": {
        "name": "Optical Character Recognition (Tesseract)",
        "description": "Распознавание текста на изображении",
        "best_for": [
            "Скриншоты UI с текстом (кнопки, лейблы, поля)",
            "Формы и документы",
            "Выделение текста для автоматизации",
        ],
        "avoid_when": [
            "Текста нет или он очень мелкий",
            "Сильный blur/шум/перспектива",
            "Декоративные шрифты и рукописный текст",
        ],
    },
}


# System prompt for choosing an algorithm
ALGORITHM_SELECTOR_SYSTEM_PROMPT = """You are a computer vision expert. Your task is to analyze an image and recommend the most suitable CV algorithm for processing it.

You will receive:
1. An image to analyze
2. Image analysis metrics (histogram, colors, edges, etc.)
3. List of available algorithms with their descriptions

Your goal is to select the algorithm that will produce the best results for the given image.

IMPORTANT: Always respond with a valid JSON object containing:
- "recommended_algorithm": string - the algorithm ID (e.g., "Edges", "Color", "Contours")
- "confidence": float 0.0-1.0 - your confidence in this recommendation
- "reasoning": string - brief explanation in Russian
- "alternatives": array - list of alternative algorithms with their confidence and reasoning

Consider:
- Image characteristics (contrast, colors, edges, noise)
- What the user might want to extract from the image
- Algorithm strengths and limitations

Be conservative with confidence scores. Use 0.9+ only when very certain."""


def get_algorithm_selector_prompt(*, settings_manager=None) -> str:
    """Returns the system prompt for choosing an algorithm."""
    try:
        from .cv_prompts_config import load_custom_prompt

        prompt = load_custom_prompt(
            "algorithm_selector",
            settings_manager=settings_manager,
        )
        if prompt:
            return prompt
    except Exception:
        pass
    return ALGORITHM_SELECTOR_SYSTEM_PROMPT


def get_algorithm_descriptions() -> Dict[str, Dict[str, Any]]:
    """Returns the descriptions of all algorithms."""
    return ALGORITHM_DESCRIPTIONS


def get_available_algorithms_for_prompt() -> List[Dict[str, Any]]:
    """
    Returns the list of algorithms formatted for inclusion in a prompt.
    """
    result = []
    for algo_id, info in ALGORITHM_DESCRIPTIONS.items():
        result.append(
            {
                "id": algo_id,
                "name": info["name"],
                "description": info["description"],
                "best_for": ", ".join(
                    info["best_for"][:2]
                ),  # Limit to save tokens
                "avoid_when": ", ".join(info["avoid_when"][:2]),
            }
        )
    return result


def build_algorithm_selection_prompt(
    analysis_dict: Dict[str, Any], user_goal: Optional[str] = None
) -> str:
    """
    Builds the user prompt for choosing an algorithm.

    Args:
        analysis_dict: Image analysis result (ImageAnalysis.to_dict())
        user_goal: Optional text description of the user's goal

    Returns:
        The resulting prompt for the LLM
    """
    prompt_parts = ["=== Available Algorithms ===", ""]

    for algo in get_available_algorithms_for_prompt():
        prompt_parts.append(f"**{algo['id']}** ({algo['name']})")
        prompt_parts.append(f"  Description: {algo['description']}")
        prompt_parts.append(f"  Best for: {algo['best_for']}")
        prompt_parts.append(f"  Avoid when: {algo['avoid_when']}")
        prompt_parts.append("")

    prompt_parts.extend(
        [
            "=== Image Analysis ===",
            json.dumps(analysis_dict, indent=2, ensure_ascii=False),
            "",
        ]
    )

    if user_goal:
        prompt_parts.extend(["=== User Goal ===", user_goal, ""])

    prompt_parts.extend(
        [
            "Based on the image and analysis, recommend the best algorithm.",
            "Respond with JSON only.",
        ]
    )

    return "\n".join(prompt_parts)
