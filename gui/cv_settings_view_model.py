"""Typed view-models for the CV settings tab."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from llm.core.profiles import LLMProfileService
from screen_selector.cv.pipeline.settings_access import (  # noqa: F401
    CVPipelineSettingsViewModel,
)
from screen_selector.cv.settings_schema import CV_USER_DEFAULTS
from settings_core.access_boundary import one_commit
from settings_core.stores import get_nested
from vision.recognition_options import REUSE_DEFAULTS


def _default(key: str) -> Any:
    return get_nested(CV_USER_DEFAULTS, key)


def _normalize_autotune_mode(value: Any) -> str:
    mode = str(value or "").strip()
    return "heuristic" if mode == "heuristic" else "llm_only"


def _normalize_path(value: Any) -> str:
    return str(value or "").strip()


def _normalize_required_path(value: Any, fallback: Any) -> str:
    normalized = _normalize_path(value)
    if normalized:
        return normalized
    return _normalize_path(fallback)


# Recognition server preferences: view-model field, settings key, stored type.
_OCR_LAN_FIELDS = (
    ("ocr_remote_enabled", "cv.ocr.remote.enabled", bool),
    ("ocr_remote_host", "cv.ocr.remote.host", str),
    ("ocr_remote_port", "cv.ocr.remote.port", int),
    ("ocr_remote_fallback", "cv.ocr.remote.fallback", str),
    ("ocr_server_bind_address", "cv.ocr.server.bind_address", str),
    ("ocr_server_port", "cv.ocr.server.port", int),
    ("ocr_server_allowed_clients", "cv.ocr.server.allowed_clients", str),
    ("ocr_server_projects", "cv.ocr.server.projects", str),
    ("ocr_server_autostart", "cv.ocr.server.autostart", bool),
    *((f"ocr_server_{name}", f"cv.ocr.server.{name}", type(default))
      for name, default in REUSE_DEFAULTS.items()),
)


@dataclass(frozen=True)
class CVSettingsViewModel:
    auto_recalculate_result: bool = _default("cv.panel.auto_recalculate_result")
    save_params_history: bool = _default("cv.panel.save_params_history")
    save_results_data: bool = _default("cv.results.save_data")
    confirm_factory_reset: bool = _default("cv.panel.confirm_factory_reset")
    preview_max_size: int = _default("cv.panel.preview_max_size")
    default_overlay_alpha: int = _default("cv.overlay.default_alpha")
    overlay_color_rgb: tuple[int, int, int] = (
        int(_default("cv.overlay.default_color.r")),
        int(_default("cv.overlay.default_color.g")),
        int(_default("cv.overlay.default_color.b")),
    )
    show_metrics: bool = _default("cv.panel.show_metrics")
    show_llm_debug_panel: bool = _default("cv.panel.show_llm_debug_panel")
    ocr_tesseract_path: str = _default("cv.ocr.tesseract_path")
    ocr_language: str = _default("cv.ocr.language")
    save_ocr_images: bool = _default("cv.ocr.save_images")
    ocr_neural_threads: int = _default("cv.ocr.neural.threads")
    ocr_neural_device: str = _default("cv.ocr.neural.device")
    ocr_remote_enabled: bool = _default("cv.ocr.remote.enabled")
    ocr_remote_host: str = _default("cv.ocr.remote.host")
    ocr_remote_port: int = _default("cv.ocr.remote.port")
    ocr_remote_fallback: str = _default("cv.ocr.remote.fallback")
    ocr_server_bind_address: str = _default("cv.ocr.server.bind_address")
    ocr_server_port: int = _default("cv.ocr.server.port")
    ocr_server_allowed_clients: str = _default("cv.ocr.server.allowed_clients")
    ocr_server_projects: str = _default("cv.ocr.server.projects")
    ocr_server_autostart: bool = _default("cv.ocr.server.autostart")
    ocr_server_reuse_position: bool = _default("cv.ocr.server.reuse_position")
    ocr_server_reuse_misses: bool = _default("cv.ocr.server.reuse_misses")
    ocr_server_reuse_text: bool = _default("cv.ocr.server.reuse_text")
    ocr_server_send_tracked_crop: bool = _default("cv.ocr.server.send_tracked_crop")
    ocr_server_tracked_crop_percent: int = _default("cv.ocr.server.tracked_crop_percent")
    ocr_server_reuse_ttl_s: int = _default("cv.ocr.server.reuse_ttl_s")
    ocr_server_reuse_entries: int = _default("cv.ocr.server.reuse_entries")
    ocr_server_reuse_mib: int = _default("cv.ocr.server.reuse_mib")
    geometry_commit_policy: str = _default("cv.panel.geometry_commit_policy")
    stale_result_policy: str = _default("cv.panel.stale_result_policy")

    @classmethod
    def load(cls, settings_manager) -> "CVSettingsViewModel":
        ocr_language = settings_manager.get_setting(
            "cv.ocr.language",
            _default("cv.ocr.language"),
            expected_type=str,
        )
        return cls(
            auto_recalculate_result=settings_manager.get_setting(
                "cv.panel.auto_recalculate_result",
                _default("cv.panel.auto_recalculate_result"),
                expected_type=bool,
            ),
            save_params_history=settings_manager.get_setting(
                "cv.panel.save_params_history",
                _default("cv.panel.save_params_history"),
                expected_type=bool,
            ),
            save_results_data=settings_manager.get_setting(
                "cv.results.save_data",
                _default("cv.results.save_data"),
                expected_type=bool,
            ),
            confirm_factory_reset=settings_manager.get_setting(
                "cv.panel.confirm_factory_reset",
                _default("cv.panel.confirm_factory_reset"),
                expected_type=bool,
            ),
            preview_max_size=settings_manager.get_setting(
                "cv.panel.preview_max_size",
                _default("cv.panel.preview_max_size"),
                expected_type=int,
            ),
            default_overlay_alpha=settings_manager.get_setting(
                "cv.overlay.default_alpha",
                _default("cv.overlay.default_alpha"),
                expected_type=int,
            ),
            overlay_color_rgb=(
                settings_manager.get_setting(
                    "cv.overlay.default_color.r",
                    _default("cv.overlay.default_color.r"),
                    expected_type=int,
                ),
                settings_manager.get_setting(
                    "cv.overlay.default_color.g",
                    _default("cv.overlay.default_color.g"),
                    expected_type=int,
                ),
                settings_manager.get_setting(
                    "cv.overlay.default_color.b",
                    _default("cv.overlay.default_color.b"),
                    expected_type=int,
                ),
            ),
            show_metrics=settings_manager.get_setting(
                "cv.panel.show_metrics",
                _default("cv.panel.show_metrics"),
                expected_type=bool,
            ),
            show_llm_debug_panel=settings_manager.get_setting(
                "cv.panel.show_llm_debug_panel",
                _default("cv.panel.show_llm_debug_panel"),
                expected_type=bool,
            ),
            ocr_tesseract_path=settings_manager.get_setting(
                "cv.ocr.tesseract_path",
                _default("cv.ocr.tesseract_path"),
                expected_type=str,
            ),
            ocr_language=(str(ocr_language or _default("cv.ocr.language")).strip())
            or str(_default("cv.ocr.language")),
            save_ocr_images=settings_manager.get_setting(
                "cv.ocr.save_images",
                _default("cv.ocr.save_images"),
                expected_type=bool,
            ),
            ocr_neural_threads=settings_manager.get_setting(
                "cv.ocr.neural.threads",
                _default("cv.ocr.neural.threads"),
                expected_type=int,
            ),
            ocr_neural_device=settings_manager.get_setting(
                "cv.ocr.neural.device",
                _default("cv.ocr.neural.device"),
                expected_type=str,
            ),
            **{
                field: settings_manager.get_setting(key, _default(key), expected_type=kind)
                for field, key, kind in _OCR_LAN_FIELDS
            },
            geometry_commit_policy=settings_manager.get_setting(
                "cv.panel.geometry_commit_policy",
                _default("cv.panel.geometry_commit_policy"),
                expected_type=str,
            ),
            stale_result_policy=settings_manager.get_setting(
                "cv.panel.stale_result_policy",
                _default("cv.panel.stale_result_policy"),
                expected_type=str,
            ),
        )

    def ocr_server_values(self) -> dict[str, Any]:
        return {
            field.removeprefix("ocr_"): getattr(self, field)
            for field, _, _ in _OCR_LAN_FIELDS
        }

    def to_settings_dict(self) -> dict[str, Any]:
        r, g, b = self.overlay_color_rgb
        return {
            "cv.panel.auto_recalculate_result": self.auto_recalculate_result,
            "cv.panel.save_params_history": self.save_params_history,
            "cv.results.save_data": self.save_results_data,
            "cv.panel.confirm_factory_reset": self.confirm_factory_reset,
            "cv.panel.preview_max_size": self.preview_max_size,
            "cv.overlay.default_alpha": self.default_overlay_alpha,
            "cv.overlay.default_color.r": r,
            "cv.overlay.default_color.g": g,
            "cv.overlay.default_color.b": b,
            "cv.panel.show_metrics": self.show_metrics,
            "cv.panel.show_llm_debug_panel": self.show_llm_debug_panel,
            "cv.ocr.tesseract_path": self.ocr_tesseract_path,
            "cv.ocr.language": self.ocr_language,
            "cv.ocr.save_images": self.save_ocr_images,
            "cv.ocr.neural.threads": self.ocr_neural_threads,
            "cv.ocr.neural.device": self.ocr_neural_device,
            **{key: getattr(self, field) for field, key, _kind in _OCR_LAN_FIELDS},
            "cv.panel.geometry_commit_policy": self.geometry_commit_policy,
            "cv.panel.stale_result_policy": self.stale_result_policy,
        }

    def persist(self, settings_manager) -> None:
        # One edited page is one settings commit, whatever number of its keys changed.
        with one_commit(settings_manager) as commit:
            for key, value in self.to_settings_dict().items():
                if settings_manager.set_setting(key, value) is False:
                    raise RuntimeError(f"Could not save CV setting '{key}'")
        if commit.saved is False:
            raise RuntimeError("Could not save CV settings")


@dataclass(frozen=True)
class CVAutoTuneRuntimeViewModel:
    mode: str = str(_default("cv.autotune.mode"))
    profile_id: str = ""
    model_id: str = ""
    timeout_minutes: int = int(float(_default("cv.autotune.llm.timeout")))
    delegate_algorithm_selection: bool = bool(
        _default("cv.autotune.llm.delegate_algorithm_selection")
    )
    include_full_image_context: bool = bool(
        _default("cv.autotune.llm.include_full_image_context")
    )

    @classmethod
    def from_runtime(
        cls,
        *,
        config=None,
        settings_manager=None,
    ) -> "CVAutoTuneRuntimeViewModel":
        mode = _normalize_autotune_mode(_default("cv.autotune.mode"))
        profile_id = ""
        model_id = ""
        timeout_minutes = int(float(_default("cv.autotune.llm.timeout")))
        delegate_algorithm_selection = bool(
            _default("cv.autotune.llm.delegate_algorithm_selection")
        )
        include_full_image_context = bool(
            _default("cv.autotune.llm.include_full_image_context")
        )

        if config is not None:
            mode_value = getattr(getattr(config, "mode", None), "value", None)
            mode = _normalize_autotune_mode(
                mode_value or getattr(config, "mode", mode) or mode
            )
            llm = getattr(config, "llm", None)
            if llm is not None:
                timeout_value = getattr(llm, "timeout", timeout_minutes)
                timeout_minutes = int(float(timeout_value or timeout_minutes))
                delegate_algorithm_selection = bool(
                    getattr(
                        llm,
                        "delegate_algorithm_selection",
                        delegate_algorithm_selection,
                    )
                )
                include_full_image_context = bool(
                    getattr(
                        llm,
                        "include_full_image_context",
                        include_full_image_context,
                    )
                )

        try:
            profile_service = LLMProfileService(settings_manager=settings_manager)
            profile_id = profile_service.get_role_profile_id("cv")
            model_id = profile_service.get_role_model_id("cv")
        except Exception:
            profile_id = ""
            model_id = ""

        return cls(
            mode=mode,
            profile_id=profile_id,
            model_id=model_id,
            timeout_minutes=timeout_minutes,
            delegate_algorithm_selection=delegate_algorithm_selection,
            include_full_image_context=include_full_image_context,
        )

    def to_settings_dict(self) -> dict[str, dict[str, Any]]:
        return {
            "cv": {
                "autotune": {
                    "mode": _normalize_autotune_mode(self.mode),
                    "llm": {
                        "enabled": _normalize_autotune_mode(self.mode) != "heuristic",
                        "timeout": float(self.timeout_minutes),
                        "delegate_algorithm_selection": (
                            self.delegate_algorithm_selection
                        ),
                        "include_full_image_context": (
                            self.include_full_image_context
                        ),
                    },
                }
            }
        }

    def apply_to_config(self, config, *, mode_map: dict[str, Any]) -> None:
        mode = _normalize_autotune_mode(self.mode)
        config.mode = mode_map[mode]
        config.llm.enabled = mode != "heuristic"
        config.llm.timeout = float(self.timeout_minutes)
        config.llm.delegate_algorithm_selection = (
            self.delegate_algorithm_selection
        )
        config.llm.include_full_image_context = self.include_full_image_context

    def persist_role(self, settings_manager) -> None:
        LLMProfileService(settings_manager=settings_manager).set_role_selection(
            "cv",
            self.profile_id,
            self.model_id,
        )


@dataclass(frozen=True)
class OmniParserSettingsViewModel:
    models_dir: str = str(_default("omniparser.models_dir"))
    gpu_enabled: bool = bool(_default("omniparser.gpu_enabled"))

    @classmethod
    def load(
        cls,
        settings_manager,
        *,
        fallback_models_dir: str,
    ) -> "OmniParserSettingsViewModel":
        return cls(
            models_dir=settings_manager.get_setting(
                "omniparser.models_dir",
                fallback_models_dir,
                expected_type=str,
            ),
            gpu_enabled=settings_manager.get_setting(
                "omniparser.gpu_enabled",
                _default("omniparser.gpu_enabled"),
                expected_type=bool,
            ),
        )

    def persist(self, settings_manager) -> None:
        with one_commit(settings_manager):
            settings_manager.set_setting("omniparser.models_dir", self.models_dir)
            settings_manager.set_setting("omniparser.gpu_enabled", self.gpu_enabled)


def _normalize_sam_default_backend(value: Any) -> str:
    normalized = _normalize_path(value)
    allowed = {"SAM-Mobile", "SAM-Fast", "SAM-Efficient"}
    if normalized in allowed:
        return normalized
    return str(_default("sam.default_backend"))


@dataclass(frozen=True)
class SamModelsSettingsViewModel:
    models_dir: str = str(_default("sam.models_dir"))
    default_backend: str = str(_default("sam.default_backend"))
    autoload: bool = bool(_default("sam.autoload"))
    mobile_checkpoint: str = str(_default("sam.mobile.checkpoint"))
    fast_checkpoint: str = str(_default("sam.fast.checkpoint"))
    efficient_checkpoint: str = str(_default("sam.efficient.checkpoint"))

    @classmethod
    def load(
        cls,
        settings_manager,
        *,
        fallback_models_dir: str | None = None,
    ) -> "SamModelsSettingsViewModel":
        models_dir_fallback = fallback_models_dir or _default("sam.models_dir")
        return cls(
            models_dir=_normalize_required_path(
                settings_manager.get_setting(
                    "sam.models_dir",
                    models_dir_fallback,
                    expected_type=str,
                ),
                models_dir_fallback,
            ),
            default_backend=_normalize_sam_default_backend(
                settings_manager.get_setting(
                    "sam.default_backend",
                    _default("sam.default_backend"),
                    expected_type=str,
                )
            ),
            autoload=settings_manager.get_setting(
                "sam.autoload",
                _default("sam.autoload"),
                expected_type=bool,
            ),
            mobile_checkpoint=_normalize_path(
                settings_manager.get_setting(
                    "sam.mobile.checkpoint",
                    _default("sam.mobile.checkpoint"),
                    expected_type=str,
                )
            ),
            fast_checkpoint=_normalize_path(
                settings_manager.get_setting(
                    "sam.fast.checkpoint",
                    _default("sam.fast.checkpoint"),
                    expected_type=str,
                )
            ),
            efficient_checkpoint=_normalize_path(
                settings_manager.get_setting(
                    "sam.efficient.checkpoint",
                    _default("sam.efficient.checkpoint"),
                    expected_type=str,
                )
            ),
        )

    def from_widget_values(
        self,
        *,
        models_dir: str,
        default_backend: str,
        autoload: bool,
        mobile_checkpoint: str,
        fast_checkpoint: str,
        efficient_checkpoint: str,
        fallback_models_dir: str | None = None,
    ) -> "SamModelsSettingsViewModel":
        models_dir_fallback = fallback_models_dir or _default("sam.models_dir")
        return replace(
            self,
            models_dir=_normalize_required_path(models_dir, models_dir_fallback),
            default_backend=_normalize_sam_default_backend(default_backend),
            autoload=bool(autoload),
            mobile_checkpoint=_normalize_path(mobile_checkpoint),
            fast_checkpoint=_normalize_path(fast_checkpoint),
            efficient_checkpoint=_normalize_path(efficient_checkpoint),
        )

    def checkpoint_path_by_model_name(self) -> dict[str, str]:
        return {
            "SAM-Mobile": self.mobile_checkpoint,
            "SAM-Fast": self.fast_checkpoint,
            "SAM-Efficient": self.efficient_checkpoint,
        }

    def persist(self, settings_manager) -> None:
        with one_commit(settings_manager):
            settings_manager.set_setting("sam.models_dir", self.models_dir)
            settings_manager.set_setting("sam.default_backend", self.default_backend)
            settings_manager.set_setting("sam.autoload", self.autoload)
            settings_manager.set_setting("sam.mobile.checkpoint", self.mobile_checkpoint)
            settings_manager.set_setting("sam.fast.checkpoint", self.fast_checkpoint)
            settings_manager.set_setting(
                "sam.efficient.checkpoint",
                self.efficient_checkpoint,
            )
