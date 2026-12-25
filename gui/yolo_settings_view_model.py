"""Typed view-model for the YOLO models settings tab."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from settings_core.access_boundary import one_commit
from vision.yolo import YOLO_MODELS_DIR


def _normalize_models_dir(value: Any) -> str:
    text = str(value or "").strip()
    return text or YOLO_MODELS_DIR


def _normalize_model_name(value: Any) -> str:
    return str(value or "").strip()


@dataclass(frozen=True)
class YoloSettingsViewModel:
    use_gpu: bool = False
    models_dir: str = YOLO_MODELS_DIR
    autoload: bool = False
    active_segment_model: str = ""
    active_detect_model: str = ""
    active_pose_model: str = ""

    @classmethod
    def load(cls, settings_manager) -> "YoloSettingsViewModel":
        return cls(
            use_gpu=bool(
                settings_manager.get_setting(
                    "yolo.use_gpu",
                    False,
                    expected_type=bool,
                )
            ),
            models_dir=_normalize_models_dir(
                settings_manager.get_setting(
                    "yolo.models_dir",
                    YOLO_MODELS_DIR,
                    expected_type=str,
                )
            ),
            autoload=bool(
                settings_manager.get_setting(
                    "yolo.autoload",
                    False,
                    expected_type=bool,
                )
            ),
            active_segment_model=_normalize_model_name(
                settings_manager.get_setting(
                    "yolo.active_segment_model",
                    "",
                    expected_type=str,
                )
            ),
            active_detect_model=_normalize_model_name(
                settings_manager.get_setting(
                    "yolo.active_detect_model",
                    "",
                    expected_type=str,
                )
            ),
            active_pose_model=_normalize_model_name(
                settings_manager.get_setting(
                    "yolo.active_pose_model",
                    "",
                    expected_type=str,
                )
            ),
        )

    def from_widget_values(
        self,
        *,
        use_gpu: bool,
        models_dir: str,
        autoload: bool,
        active_segment_model: str,
        active_detect_model: str,
        active_pose_model: str,
    ) -> "YoloSettingsViewModel":
        return replace(
            self,
            use_gpu=bool(use_gpu),
            models_dir=_normalize_models_dir(models_dir),
            autoload=bool(autoload),
            active_segment_model=_normalize_model_name(active_segment_model),
            active_detect_model=_normalize_model_name(active_detect_model),
            active_pose_model=_normalize_model_name(active_pose_model),
        )

    def to_settings_dict(self) -> dict[str, dict[str, Any]]:
        return {
            "yolo": {
                "use_gpu": self.use_gpu,
                "models_dir": self.models_dir,
                "autoload": self.autoload,
                "active_segment_model": self.active_segment_model,
                "active_detect_model": self.active_detect_model,
                "active_pose_model": self.active_pose_model,
            }
        }

    def to_legacy_config_dict(self) -> dict[str, dict[str, Any]]:
        return {
            "YOLO": {
                "use_gpu": self.use_gpu,
                "models_dir": self.models_dir,
                "autoload": self.autoload,
                "active_segment_model": self.active_segment_model,
                "active_detect_model": self.active_detect_model,
                "active_pose_model": self.active_pose_model,
            }
        }

    def persist(self, settings_manager) -> None:
        with one_commit(settings_manager):
            settings_manager.set_setting("yolo.use_gpu", self.use_gpu)
            settings_manager.set_setting("yolo.models_dir", self.models_dir)
            settings_manager.set_setting("yolo.autoload", self.autoload)
            settings_manager.set_setting(
                "yolo.active_segment_model",
                self.active_segment_model,
            )
            settings_manager.set_setting(
                "yolo.active_detect_model",
                self.active_detect_model,
            )
            settings_manager.set_setting(
                "yolo.active_pose_model",
                self.active_pose_model,
            )
