"""
Configuration of the parameter auto-tuning module.

Contains settings for heuristics and future LLM integration.
"""

from dataclasses import dataclass, field
from typing import Dict, Any, Optional
from enum import Enum
import json
import logging
from pathlib import Path

from settings_core.issues import (
    SettingsIssue,
    SettingsIssueSeverity,
    report_settings_issue,
)
from utils.app_paths import get_runtime_file
from screph_process.messages import translate

logger = logging.getLogger(__name__)


_SETTINGS_MANAGER_PATH = "<SettingsManager:settings_modules/settings.json>"
_missing_backend_issue_reported = False
CV_VLM_MIN_TIMEOUT_MINUTES = 1.0
CV_VLM_MAX_TIMEOUT_MINUTES = 120.0
CV_VLM_DEFAULT_TIMEOUT_MINUTES = 30.0
CV_VLM_TRANSPORT_TIMEOUT_SECONDS = CV_VLM_MAX_TIMEOUT_MINUTES * 60.0


class TuningMode(Enum):
    """Parameter tuning mode."""

    HEURISTIC = "heuristic"  # Heuristics only
    LLM_ASSISTED = "llm_assisted"  # LLM + heuristics
    LLM_ONLY = "llm_only"  # LLM only (requires API)


@dataclass
class HeuristicSettings:
    """Settings for a specific heuristic."""

    enabled: bool = True
    confidence_threshold: float = 0.5  # Minimum confidence level
    weight: float = 1.0  # Heuristic weight when combining
    custom_params: Dict[str, Any] = field(default_factory=dict)


@dataclass
class LLMSettings:
    """Settings for LLM integration."""

    enabled: bool = True
    max_tokens: Optional[int] = None
    temperature: Optional[float] = None
    use_global_generation_params: bool = False
    # Minutes before the progress dialog asks the user whether to keep waiting.
    # The actual provider transport timeout is intentionally much larger.
    timeout: float = CV_VLM_DEFAULT_TIMEOUT_MINUTES
    cache_results: bool = True  # Caching of LLM results
    retry_count: int = 0  # Retries are disabled: VLM errors are shown immediately
    # Delegation of algorithm selection
    delegate_algorithm_selection: bool = False  # The LLM chooses the algorithm automatically
    algorithm_selection_confidence_threshold: float = (
        0.6  # Minimum confidence for automatic selection
    )
    # Custom prompt
    custom_prompt: Optional[str] = None  # Additional instructions for the LLM
    include_full_image_context: bool = False  # Send the full image as context for the ROI


@dataclass
class AutoTuneConfig:
    """Main auto-tuning configuration."""

    # Operating mode
    mode: TuningMode = TuningMode.LLM_ONLY

    # Heuristic settings for each algorithm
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
            "_PreprocessGrayscale": HeuristicSettings(enabled=True, weight=0.7),
            "_PreprocessBrightnessContrast": HeuristicSettings(enabled=True, weight=0.7),
            "_PreprocessGamma": HeuristicSettings(enabled=True, weight=0.7),
            "_PreprocessGaussianBlur": HeuristicSettings(enabled=True, weight=0.7),
            "_PreprocessMedianBlur": HeuristicSettings(enabled=True, weight=0.7),
            "_PreprocessClahe": HeuristicSettings(enabled=True, weight=0.7),
            "_PreprocessResize": HeuristicSettings(enabled=True, weight=0.7),
            "_PreprocessCropPad": HeuristicSettings(enabled=True, weight=0.5),
            "_PreprocessRotate": HeuristicSettings(enabled=True, weight=0.5),
            "_PreprocessDeskew": HeuristicSettings(enabled=True, weight=0.7),
        }
    )

    # Model connections
    llm: LLMSettings = field(default_factory=LLMSettings)

    # General image analysis settings
    analyze_histogram: bool = True
    analyze_colors: bool = True
    analyze_edges: bool = True
    analyze_texture: bool = False  # Heavier analysis

    # Image size for analysis (for speed)
    max_analysis_size: int = 512

    def get_heuristic_settings(self, algorithm: str) -> HeuristicSettings:
        """Returns the heuristic settings for an algorithm."""
        return self.heuristics.get(algorithm, HeuristicSettings(enabled=False))

    def is_heuristic_enabled(self, algorithm: str) -> bool:
        """Checks whether the heuristic is enabled for the algorithm."""
        settings = self.get_heuristic_settings(algorithm)
        return settings.enabled

    def to_dict(self) -> Dict[str, Any]:
        """Serialization to a dictionary."""
        normalize_auto_tune_mode_config(self)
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
                "max_tokens": self.llm.max_tokens,
                "temperature": self.llm.temperature,
                "use_global_generation_params": self.llm.use_global_generation_params,
                "timeout": self.llm.timeout,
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
        """Deserialization from a dictionary."""
        config = cls()

        raw_mode = str(data.get("mode", "") or "").strip()
        if raw_mode == TuningMode.HEURISTIC.value:
            config.mode = TuningMode.HEURISTIC
        elif raw_mode == TuningMode.LLM_ONLY.value:
            config.mode = TuningMode.LLM_ONLY
        elif raw_mode:
            logger.warning(
                "Unsupported CV auto-tune mode '%s'; defaulting to VLM",
                raw_mode,
            )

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
                enabled=llm_data.get("enabled", True),
                max_tokens=llm_data.get("max_tokens"),
                temperature=llm_data.get("temperature"),
                use_global_generation_params=llm_data.get(
                    "use_global_generation_params",
                    False,
                ),
                timeout=llm_data.get("timeout", CV_VLM_DEFAULT_TIMEOUT_MINUTES),
                cache_results=llm_data.get("cache_results", True),
                retry_count=llm_data.get("retry_count", 0),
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

        return normalize_auto_tune_mode_config(config)

    def save(self, path: Path = None, *, settings_manager=None):
        """Save the configuration to the settings service or a file."""
        if path is None:
            self._save_to_settings_manager(settings_manager=settings_manager)
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.to_dict(), f, indent=2, ensure_ascii=False)
            logger.info(f"AutoTune config saved to {path}")
        except Exception as exc:
            logger.exception("Failed to save the auto_tune config")
            _report_auto_tune_settings_issue(
                key="cv.autotune.save",
                path=path,
                message=translate("VisionMessages", "Не удалось сохранить настройки auto-tune."),
                reason="save_failed",
                details=translate(
                    "VisionMessages",
                    "Файл: {path}\n"
                    "Ошибка: {exc}",
                ).format(path=path, exc=exc),
            )
            raise

    @classmethod
    def load(cls, path: Path = None, *, settings_manager=None) -> "AutoTuneConfig":
        """Load the configuration from the settings service or a file."""
        if path is None:
            return cls._load_from_settings_manager(settings_manager=settings_manager)
        try:
            if path.exists():
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    _report_auto_tune_settings_issue(
                        key="cv.autotune.load",
                        path=path,
                        message=(
                            translate(
                                "VisionMessages",
                                "Файл настроек auto-tune имеет некорректный формат. "
                                "Используются значения по умолчанию.",
                            )
                        ),
                        reason="default_fallback",
                        details=(
                            translate(
                                "VisionMessages",
                                "Файл: {path}\n"
                                "Тип корня JSON: {name}",
                            ).format(path=path, name=type(data).__name__)
                        ),
                        fallback_value="auto-tune defaults",
                    )
                    return cls()
                logger.info(f"AutoTune config loaded from {path}")
                return cls.from_dict(data)
        except Exception as e:
            logger.exception("Failed to load the auto_tune config")
            _report_auto_tune_settings_issue(
                key="cv.autotune.load",
                path=path,
                message=(
                    translate(
                        "VisionMessages",
                        "Не удалось загрузить настройки auto-tune. Используются значения "
                        "по умолчанию.",
                    )
                ),
                reason="default_fallback",
                details=translate(
                    "VisionMessages",
                    "Файл: {path}\n"
                    "Ошибка: {e}",
                ).format(path=path, e=e),
                fallback_value="auto-tune defaults",
            )
        return cls()

    @classmethod
    def _load_from_settings_manager(cls, *, settings_manager=None) -> "AutoTuneConfig":
        try:
            manager = settings_manager
            if manager is None:
                _report_missing_settings_backend_once()
                return cls()
            default = cls()
            payload = {
                "mode": manager.get_setting(
                    "cv.autotune.mode",
                    default.mode.value,
                    expected_type=str,
                ),
                "heuristics": manager.get_setting(
                    "cv.autotune.heuristics",
                    _heuristics_to_dict(default.heuristics),
                    expected_type=dict,
                ),
                "llm": {
                    "enabled": manager.get_setting(
                        "cv.autotune.llm.enabled",
                        default.llm.enabled,
                        expected_type=bool,
                    ),
                    "max_tokens": manager.get_setting(
                        "cv.autotune.llm.max_tokens",
                        default.llm.max_tokens,
                    ),
                    "temperature": manager.get_setting(
                        "cv.autotune.llm.temperature",
                        default.llm.temperature,
                    ),
                    "use_global_generation_params": manager.get_setting(
                        "cv.autotune.llm.use_global_generation_params",
                        default.llm.use_global_generation_params,
                        expected_type=bool,
                    ),
                    "timeout": manager.get_setting(
                        "cv.autotune.llm.timeout",
                        default.llm.timeout,
                        expected_type=float,
                    ),
                    "cache_results": manager.get_setting(
                        "cv.autotune.llm.cache_results",
                        default.llm.cache_results,
                        expected_type=bool,
                    ),
                    "retry_count": manager.get_setting(
                        "cv.autotune.llm.retry_count",
                        default.llm.retry_count,
                        expected_type=int,
                    ),
                    "delegate_algorithm_selection": manager.get_setting(
                        "cv.autotune.llm.delegate_algorithm_selection",
                        default.llm.delegate_algorithm_selection,
                        expected_type=bool,
                    ),
                    "algorithm_selection_confidence_threshold": manager.get_setting(
                        "cv.autotune.llm.algorithm_selection_confidence_threshold",
                        default.llm.algorithm_selection_confidence_threshold,
                        expected_type=float,
                    ),
                    "custom_prompt": manager.get_setting(
                        "cv.autotune.llm.custom_prompt",
                        default.llm.custom_prompt,
                    ),
                    "include_full_image_context": manager.get_setting(
                        "cv.autotune.llm.include_full_image_context",
                        default.llm.include_full_image_context,
                        expected_type=bool,
                    ),
                },
                "analyze_histogram": manager.get_setting(
                    "cv.autotune.analyze_histogram",
                    default.analyze_histogram,
                    expected_type=bool,
                ),
                "analyze_colors": manager.get_setting(
                    "cv.autotune.analyze_colors",
                    default.analyze_colors,
                    expected_type=bool,
                ),
                "analyze_edges": manager.get_setting(
                    "cv.autotune.analyze_edges",
                    default.analyze_edges,
                    expected_type=bool,
                ),
                "analyze_texture": manager.get_setting(
                    "cv.autotune.analyze_texture",
                    default.analyze_texture,
                    expected_type=bool,
                ),
                "max_analysis_size": manager.get_setting(
                    "cv.autotune.max_analysis_size",
                    default.max_analysis_size,
                    expected_type=int,
                ),
            }
            return cls.from_dict(payload)
        except Exception as exc:
            logger.exception("Failed to load auto_tune from SettingsManager")
            _report_auto_tune_settings_issue(
                key="cv.autotune.load",
                path=_SETTINGS_MANAGER_PATH,
                message=(
                    translate(
                        "VisionMessages",
                        "Не удалось загрузить настройки auto-tune из общей системы "
                        "настроек. Используются значения по умолчанию.",
                    )
                ),
                reason="default_fallback",
                details=translate(
                    "VisionMessages",
                    "Store: {settings_manager_path}\n"
                    "Ошибка: {exc}",
                ).format(settings_manager_path=_SETTINGS_MANAGER_PATH, exc=exc),
                fallback_value="auto-tune defaults",
            )
            return cls()

    def _save_to_settings_manager(self, *, settings_manager=None) -> None:
        manager = settings_manager
        if manager is None:
            _report_missing_settings_backend_once(reason="save_failed")
            raise RuntimeError("AutoTune settings backend is not configured")
        for key, value in _settings_values(self):
            if manager.set_setting(key, value) is False:
                _report_auto_tune_settings_issue(
                    key="cv.autotune.save",
                    path=_SETTINGS_MANAGER_PATH,
                    message=translate(
                        "VisionMessages",
                        "Не удалось сохранить часть настроек auto-tune.",
                    ),
                    reason="save_failed",
                    details=translate(
                        "VisionMessages",
                        "Store: {settings_manager_path}\n"
                        "Ключ: {key}",
                    ).format(settings_manager_path=_SETTINGS_MANAGER_PATH, key=key),
                )
                raise RuntimeError(f"Failed to save AutoTune setting: {key}")
        logger.info("AutoTune config saved to SettingsManager")


@dataclass(frozen=True)
class AutoTuneConfigService:
    """Explicit service boundary for loading and saving AutoTune settings."""

    settings_manager: Any

    def load(self) -> AutoTuneConfig:
        return AutoTuneConfig.load(settings_manager=self.settings_manager)

    def save(self, config: AutoTuneConfig) -> None:
        normalize_auto_tune_mode_config(config).save(settings_manager=self.settings_manager)


def normalize_auto_tune_mode_config(config: AutoTuneConfig) -> AutoTuneConfig:
    """Normalize active CV auto-tune modes to explicit VLM or heuristic paths."""
    raw_mode = str(getattr(getattr(config, "mode", None), "value", config.mode) or "")
    if raw_mode == TuningMode.HEURISTIC.value:
        config.mode = TuningMode.HEURISTIC
    elif raw_mode == TuningMode.LLM_ONLY.value:
        config.mode = TuningMode.LLM_ONLY
    else:
        logger.warning(
            "Unsupported CV auto-tune mode '%s'; defaulting to VLM",
            raw_mode,
        )
        config.mode = TuningMode.LLM_ONLY
    expected_llm_enabled = config.mode is TuningMode.LLM_ONLY
    if bool(getattr(config.llm, "enabled", False)) != expected_llm_enabled:
        logger.info(
            "Normalizing CV auto-tune LLM enabled flag: mode=%s enabled=%s",
            config.mode.value,
            expected_llm_enabled,
        )
    config.llm.enabled = expected_llm_enabled
    retry_count = int(getattr(config.llm, "retry_count", 0) or 0)
    if retry_count != 0:
        logger.warning(
            "CV VLM auto-tune retry_count=%s is disabled to keep image analysis "
            "bounded and cancellable",
            retry_count,
        )
        config.llm.retry_count = 0
    try:
        timeout_minutes = float(
            getattr(config.llm, "timeout", CV_VLM_DEFAULT_TIMEOUT_MINUTES)
            or CV_VLM_DEFAULT_TIMEOUT_MINUTES
        )
    except Exception:
        timeout_minutes = CV_VLM_DEFAULT_TIMEOUT_MINUTES
    clamped_timeout = max(
        CV_VLM_MIN_TIMEOUT_MINUTES,
        min(CV_VLM_MAX_TIMEOUT_MINUTES, timeout_minutes),
    )
    if clamped_timeout != timeout_minutes:
        logger.warning(
            "CV VLM auto-tune timeout=%s minutes is outside %s..%s; using %s",
            timeout_minutes,
            CV_VLM_MIN_TIMEOUT_MINUTES,
            CV_VLM_MAX_TIMEOUT_MINUTES,
            clamped_timeout,
        )
    config.llm.timeout = clamped_timeout
    return config


def _report_auto_tune_settings_issue(
    *,
    key: str,
    path: Path | str,
    message: str,
    reason: str,
    details: str = "",
    fallback_value=None,
    severity: SettingsIssueSeverity = SettingsIssueSeverity.ERROR,
) -> None:
    report_settings_issue(
        SettingsIssue(
            key=key,
            owner="cv.autotune",
            store="AutoTuneConfig",
            path=str(path),
            reason=reason,
            message=message,
            details=details,
            fallback_value=fallback_value,
            severity=severity,
            user_action=(
                translate(
                    "VisionMessages",
                    "Проверьте файл настроек auto-tune или сбросьте настройки CV.",
                )
            ),
        )
    )


def _report_missing_settings_backend_once(*, reason: str = "settings_backend_missing") -> None:
    global _missing_backend_issue_reported
    if _missing_backend_issue_reported:
        return
    _missing_backend_issue_reported = True
    _report_auto_tune_settings_issue(
        key="cv.autotune.settings.backend_missing",
        path=_SETTINGS_MANAGER_PATH,
        message=(
            translate(
                "VisionMessages",
                "Настройки auto-tune запрошены без backend настроек. Используются значения "
                "по умолчанию.",
            )
        ),
        reason=reason,
        details=translate("VisionMessages", "AutoTuneConfig вызван без injected settings_manager."),
        fallback_value="auto-tune defaults",
        severity=SettingsIssueSeverity.WARNING,
    )


def _heuristics_to_dict(
    heuristics: Dict[str, HeuristicSettings],
) -> Dict[str, Dict[str, Any]]:
    return {
        key: {
            "enabled": value.enabled,
            "confidence_threshold": value.confidence_threshold,
            "weight": value.weight,
            "custom_params": value.custom_params,
        }
        for key, value in heuristics.items()
    }


def _settings_values(config: AutoTuneConfig) -> tuple[tuple[str, Any], ...]:
    payload = config.to_dict()
    llm = payload["llm"]
    return (
        ("cv.autotune.mode", payload["mode"]),
        ("cv.autotune.heuristics", payload["heuristics"]),
        ("cv.autotune.llm.enabled", llm["enabled"]),
        ("cv.autotune.llm.max_tokens", llm["max_tokens"]),
        ("cv.autotune.llm.temperature", llm["temperature"]),
        (
            "cv.autotune.llm.use_global_generation_params",
            llm["use_global_generation_params"],
        ),
        ("cv.autotune.llm.timeout", llm["timeout"]),
        ("cv.autotune.llm.cache_results", llm["cache_results"]),
        ("cv.autotune.llm.retry_count", llm["retry_count"]),
        (
            "cv.autotune.llm.delegate_algorithm_selection",
            llm["delegate_algorithm_selection"],
        ),
        (
            "cv.autotune.llm.algorithm_selection_confidence_threshold",
            llm["algorithm_selection_confidence_threshold"],
        ),
        ("cv.autotune.llm.custom_prompt", llm["custom_prompt"]),
        (
            "cv.autotune.llm.include_full_image_context",
            llm["include_full_image_context"],
        ),
        ("cv.autotune.analyze_histogram", payload["analyze_histogram"]),
        ("cv.autotune.analyze_colors", payload["analyze_colors"]),
        ("cv.autotune.analyze_edges", payload["analyze_edges"]),
        ("cv.autotune.analyze_texture", payload["analyze_texture"]),
        ("cv.autotune.max_analysis_size", payload["max_analysis_size"]),
    )


def reset_legacy_config_file_if_present(path: Path | None = None) -> bool:
    """Explicit migration hook for removing the obsolete JSON config file."""
    path = path or _get_config_path()
    if not path.exists():
        return False
    _report_auto_tune_settings_issue(
        key="cv.autotune.legacy_file",
        path=path,
        message=(
            translate(
                "VisionMessages",
                "Устаревший файл настроек auto-tune больше не используется. Настройки "
                "будут взяты из общей системы настроек.",
            )
        ),
        reason="legacy_reset",
        details=translate("VisionMessages", "Файл: {path}").format(path=path),
        fallback_value="cv.autotune settings",
    )
    try:
        path.unlink()
        return True
    except Exception:
        logger.exception("Failed to delete the legacy auto_tune file: %s", path)
        return False


def _get_config_path() -> Path:
    """Returns the path to the configuration file."""
    current = get_runtime_file("settings_modules", "auto_tune_config.json")
    current.parent.mkdir(parents=True, exist_ok=True)
    return current


def get_config(settings_manager) -> AutoTuneConfig:
    """Load AutoTune config through the explicit settings boundary."""
    return AutoTuneConfigService(settings_manager).load()


def set_config(
    config: AutoTuneConfig,
    persist: bool = True,
    *,
    settings_manager,
):
    """Persist AutoTune config through the explicit settings boundary."""
    if persist:
        AutoTuneConfigService(settings_manager).save(config)
