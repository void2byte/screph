"""
Модуль автоматического подбора параметров CV алгоритмов.

Архитектура:
- base.py: Базовый класс и интерфейсы для эвристик
- heuristics/: Эвристики для каждого алгоритма
- analyzers/: Анализаторы изображений (гистограмма, цвет, текстура)
- llm_bridge/: Интеграция с LLM (для будущего расширения)
- config.py: Конфигурация и настройки эвристик

Использование:
    from vision.auto_tune import AutoTuner

    tuner = AutoTuner()
    params = tuner.suggest_params(image, algorithm="Edges")
"""

from .base import AutoTuner, HeuristicResult, ImageAnalysis
from .config import AutoTuneConfig

__all__ = ["AutoTuner", "HeuristicResult", "ImageAnalysis", "AutoTuneConfig"]
