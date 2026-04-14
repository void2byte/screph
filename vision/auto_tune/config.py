"""
Конфигурация модуля автоподбора параметров.

Содержит настройки для эвристик и будущей LLM интеграции.
"""

from dataclasses import dataclass, field
from typing import Dict, Any, Optional, List
from enum import Enum
import json
import logging
from pathlib import Path

from utils.app_paths import get_runtime_file

logger = logging.getLogger(__name__)


class TuningMode(Enum):
    """Режим подбора параметров."""

    HEURISTIC = "heuristic"  # Только эвристики
    LLM_ASSISTED = "llm_assisted"  # LLM + эвристики
    LLM_ONLY = "llm_only"  # Только LLM (требует API)


@dataclass
class HeuristicSettings:
    """Настройки для конкретной эвристики."""

    enabled: bool = True
    confidence_threshold: float = 0.5  # Минимальный уровень уверенности
    weight: float = 1.0  # Вес эвристики при комбинировании
    custom_params: Dict[str, Any] = field(default_factory=dict)


@dataclass
class LLMSettings:
    """Настройки для LLM интеграции."""

    enabled: bool = False
    provider: str = "openai"  # openai, anthropic, gemini, local
    model: str = "gpt-4o"  # gpt-4o, claude-3-5-sonnet, gemini-1.5-flash, llava
    api_key: Optional[str] = None
    temperature: float = 0.3
    timeout: float = 30.0
    # Новые поля
    base_url: Optional[str] = None  # Для локальных API (Ollama, LM Studio)
    cache_results: bool = True  # Кэширование результатов LLM
    retry_count: int = 2  # Количество повторных попыток при ошибке
    # Делегирование выбора алгоритма
    delegate_algorithm_selection: bool = False  # LLM выбирает алгоритм автоматически
    algorithm_selection_confidence_threshold: float = (
        0.6  # Минимальная уверенность для автовыбора
    )
    # Кастомный промпт
    custom_prompt: Optional[str] = None  # Дополнительные инструкции для LLM
    include_full_image_context: bool = False  # Отправлять полное изображение как контекст к ROI


@dataclass
class AutoTuneConfig:
    """Главная конфигурация автоподбора."""

    # Режим работы
    mode: TuningMode = TuningMode.HEURISTIC

    # Настройки эвристик для каждого алгоритма
    heuristics: Dict[str, HeuristicSettings] = field(
        default_factory=lambda: {
            "Edges": HeuristicSettings(enabled=True, weight=1.0),
            "Color": HeuristicSettings(enabled=True, weight=1.0),
            "Color-KMeans": HeuristicSettings(enabled=True, weight=1.0),
            "Seg-GrabCut": HeuristicSettings(enabled=True, weight=0.8),
            "Seg-Watershed": HeuristicSettings(enabled=True, weight=0.7),
            "Hough-Lines": HeuristicSettings(enabled=True, weight=0.9),
            "Hough-Circles": HeuristicSettings(enabled=True, weight=0.9),
            "MSER": HeuristicSettings(enabled=True, weight=0.6),
            "Connected-Components": HeuristicSettings(enabled=True, weight=0.7),
            "Contours": HeuristicSettings(enabled=True, weight=0.8),
            "Text / OCR": HeuristicSettings(enabled=True, weight=0.7),
        }
    )

    # Настройки LLM
    llm: LLMSettings = field(default_factory=LLMSettings)

    # Общие настройки анализа изображения
    analyze_histogram: bool = True
    analyze_colors: bool = True
    analyze_edges: bool = True
    analyze_texture: bool = False  # Более тяжёлый анализ

    # Размер изображения для анализа (для ускорения)
    max_analysis_size: int = 512

    def get_heuristic_settings(self, algorithm: str) -> HeuristicSettings:
        """Возвращает настройки эвристики для алгоритма."""
        return self.heuristics.get(algorithm, HeuristicSettings(enabled=False))

    def is_heuristic_enabled(self, algorithm: str) -> bool:
        """Проверяет, включена ли эвристика для алгоритма."""
        settings = self.get_heuristic_settings(algorithm)
        return settings.enabled

    def to_dict(self) -> Dict[str, Any]:
        """Сериализация в словарь."""
        return {
            "mode": self.mode.value,
            "heuristics": {
                k: {
                    "enabled": v.enabled,
                    "confidence_threshold": v.confidence_threshold,
                    "weight": v.weight,
                    "custom_params": v.custom_params,
                }
                for k, v in self.heuristics.items()
            },
            "llm": {
                "enabled": self.llm.enabled,
                "provider": self.llm.provider,
                "model": self.llm.model,
                "temperature": self.llm.temperature,
                "timeout": self.llm.timeout,
                "base_url": self.llm.base_url,
                "cache_results": self.llm.cache_results,
                "retry_count": self.llm.retry_count,
                "delegate_algorithm_selection": self.llm.delegate_algorithm_selection,
                "algorithm_selection_confidence_threshold": self.llm.algorithm_selection_confidence_threshold,
                "custom_prompt": self.llm.custom_prompt,
                "include_full_image_context": self.llm.include_full_image_context,
            },
            "analyze_histogram": self.analyze_histogram,
            "analyze_colors": self.analyze_colors,
            "analyze_edges": self.analyze_edges,
            "analyze_texture": self.analyze_texture,
            "max_analysis_size": self.max_analysis_size,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AutoTuneConfig":
        """Десериализация из словаря."""
        config = cls()

        if "mode" in data:
            config.mode = TuningMode(data["mode"])

        if "heuristics" in data:
            for algo, settings in data["heuristics"].items():
                config.heuristics[algo] = HeuristicSettings(
                    enabled=settings.get("enabled", True),
                    confidence_threshold=settings.get("confidence_threshold", 0.5),
                    weight=settings.get("weight", 1.0),
                    custom_params=settings.get("custom_params", {}),
                )

        if "llm" in data:
            llm_data = data["llm"]
            config.llm = LLMSettings(
                enabled=llm_data.get("enabled", False),
                provider=llm_data.get("provider", "openai"),
                model=llm_data.get("model", "gpt-4o"),
                temperature=llm_data.get("temperature", 0.3),
                timeout=llm_data.get("timeout", 30.0),
                base_url=llm_data.get("base_url"),
                cache_results=llm_data.get("cache_results", True),
                retry_count=llm_data.get("retry_count", 2),
                delegate_algorithm_selection=llm_data.get(
                    "delegate_algorithm_selection",
                    False,
                ),
                algorithm_selection_confidence_threshold=float(
                    llm_data.get("algorithm_selection_confidence_threshold", 0.6)
                ),
                custom_prompt=llm_data.get("custom_prompt"),
                include_full_image_context=llm_data.get(
                    "include_full_image_context",
                    False,
                ),
            )

        config.analyze_histogram = data.get("analyze_histogram", True)
        config.analyze_colors = data.get("analyze_colors", True)
        config.analyze_edges = data.get("analyze_edges", True)
        config.analyze_texture = data.get("analyze_texture", False)
        config.max_analysis_size = data.get("max_analysis_size", 512)

        return config

    def save(self, path: Path = None):
        """Сохранить конфигурацию в файл."""
        if path is None:
            path = _get_config_path()
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2, ensure_ascii=False)
        logger.info(f"AutoTune config saved to {path}")

    @classmethod
    def load(cls, path: Path = None) -> "AutoTuneConfig":
        """Загрузить конфигурацию из файла."""
        if path is None:
            path = _get_config_path()
        try:
            if path.exists():
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                logger.info(f"AutoTune config loaded from {path}")
                return cls.from_dict(data)
        except Exception as e:
            logger.warning(f"Не удалось загрузить конфиг auto_tune: {e}")
        return cls()


def _get_config_path() -> Path:
    """Возвращает путь к файлу конфигурации."""
    current = get_runtime_file("settings_modules", "auto_tune_config.json")
    current.parent.mkdir(parents=True, exist_ok=True)
    return current


# Глобальная конфигурация (singleton)
_global_config: Optional[AutoTuneConfig] = None


def get_config() -> AutoTuneConfig:
    """Возвращает глобальную конфигурацию (загружает из файла при первом вызове)."""
    global _global_config
    if _global_config is None:
        _global_config = AutoTuneConfig.load()
    return _global_config


def set_config(config: AutoTuneConfig, save_to_file: bool = True):
    """Устанавливает глобальную конфигурацию и сохраняет в файл."""
    global _global_config
    _global_config = config
    if save_to_file:
        try:
            config.save()
        except Exception as e:
            logger.error(f"Ошибка сохранения конфига: {e}")
