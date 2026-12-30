"""Typed settings access for vision model runtimes (SAM/YOLO/OmniParser)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from settings_core.access_boundary import SettingsAccessBoundary
from settings_core.issues import SettingsIssueSeverity
from vision.model_settings_defaults import model_setting_default
from screph_process.messages import QT_TRANSLATE_NOOP, translate

OWNER = "vision.models"
STORE_NAME = "VisionModelRuntimeSettings"
SETTINGS_MANAGER_PATH = "<SettingsManager:settings_modules/settings.json>"
IN_MEMORY_PATH = "<in-memory:vision.models>"

SAM_MODELS_DIR_KEY = "sam.models_dir"
SAM_DEFAULT_BACKEND_KEY = "sam.default_backend"
SAM_AUTOLOAD_KEY = "sam.autoload"
SAM_MOBILE_CHECKPOINT_KEY = "sam.mobile.checkpoint"
SAM_FAST_CHECKPOINT_KEY = "sam.fast.checkpoint"
SAM_EFFICIENT_CHECKPOINT_KEY = "sam.efficient.checkpoint"

YOLO_USE_GPU_KEY = "yolo.use_gpu"
YOLO_MODELS_DIR_KEY = "yolo.models_dir"
YOLO_AUTOLOAD_KEY = "yolo.autoload"
YOLO_ACTIVE_DETECT_MODEL_KEY = "yolo.active_detect_model"
YOLO_ACTIVE_SEGMENT_MODEL_KEY = "yolo.active_segment_model"
YOLO_ACTIVE_POSE_MODEL_KEY = "yolo.active_pose_model"
YOLO_CONFIDENCE_THRESHOLD_KEY = "yolo.confidence_threshold"
YOLO_NMS_THRESHOLD_KEY = "yolo.nms_threshold"
YOLO_MAX_DETECTIONS_KEY = "yolo.max_detections"
OMNIPARSER_MODELS_DIR_KEY = "omniparser.models_dir"
OMNIPARSER_GPU_ENABLED_KEY = "omniparser.gpu_enabled"
MODEL_ASSET_VERIFICATION_KEY = "model_assets.verification"

SAM_CHECKPOINT_KEYS: dict[str, str] = {
    "mobile_sam": SAM_MOBILE_CHECKPOINT_KEY,
    "fast_sam": SAM_FAST_CHECKPOINT_KEY,
    "efficient_sam": SAM_EFFICIENT_CHECKPOINT_KEY,
}

SAM_DEFAULT_FILENAMES: dict[str, str] = {
    "mobile_sam": "mobile_sam.pt",
    "fast_sam": "FastSAM-s.pt",
    "efficient_sam": "efficient_sam_vits.pt",
}

_YOLO_DEFAULT_MODELS: dict[str, str] = {
    "detect": "yolov8n.pt",
    "segment": "yolov8n-seg.pt",
    "pose": "yolov8n-pose.pt",
}

BOUNDARY = SettingsAccessBoundary(
    store=STORE_NAME,
    owner=OWNER,
    in_memory_path=IN_MEMORY_PATH,
    user_action=(
        QT_TRANSLATE_NOOP(
            "SettingsMessages",
            "Откройте настройки CV моделей, проверьте пути SAM/YOLO/OmniParser и сохраните "
            "конфигурацию.",
        )
    ),
)


def _default(key: str, fallback: Any = None) -> Any:
    return model_setting_default(key, fallback)


def _report_once(
    *,
    key: str,
    message: str,
    reason: str,
    details: str = "",
    fallback_value: Any = None,
    severity: SettingsIssueSeverity = SettingsIssueSeverity.ERROR,
    path: str = SETTINGS_MANAGER_PATH,
    context: str,
) -> None:
    BOUNDARY.report_once(
        key=key,
        message=message,
        reason=reason,
        details=details,
        fallback_value=fallback_value,
        severity=severity,
        path=path,
        context=context,
    )


def settings_manager_for_panel(panel: Any) -> Any:
    return (
        getattr(getattr(panel, "mw", None), "settings_manager", None)
        if panel is not None
        else None
    )


def _report_missing_backend(*, key: str, context: str, fallback_value: Any) -> None:
    _report_once(
        key=key,
        message=(
            translate(
                "VisionMessages",
                "Vision model runtime запущен без backend настроек. Используются значения "
                "по умолчанию.",
            )
        ),
        reason="settings_backend_missing",
        details=translate(
            "VisionMessages",
            "{context} не получил injected settings_manager.",
        ).format(context=context),
        fallback_value=fallback_value,
        severity=SettingsIssueSeverity.WARNING,
        path=IN_MEMORY_PATH,
        context=context,
    )


def _read_raw(
    settings_manager: Any,
    *,
    key: str,
    default: Any,
    context: str,
) -> Any:
    return BOUNDARY.load_value(
        settings_manager,
        key=key,
        default=default,
        context=context,
        failure_message=(
            translate(
                "VisionMessages",
                "Не удалось загрузить настройку vision model runtime. Будет использовано "
                "значение по умолчанию.",
            )
        ),
        report_missing_backend=False,
    )


def _coerce_bool(value: Any, *, key: str, default: bool, context: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
    _report_invalid_value(
        key=key,
        value=value,
        default=default,
        context=context,
    )
    return bool(default)


def _coerce_text(
    value: Any,
    *,
    key: str,
    default: str,
    context: str,
    required: bool = False,
) -> str:
    try:
        normalized = str(value or "").strip()
    except Exception:
        normalized = ""
    if normalized or not required:
        return normalized
    _report_invalid_value(
        key=key,
        value=value,
        default=default,
        context=context,
    )
    return str(default)


def _coerce_float_range(
    value: Any,
    *,
    key: str,
    default: float,
    context: str,
    minimum: float,
    maximum: float,
) -> float:
    try:
        normalized = float(value)
    except (TypeError, ValueError):
        _report_invalid_value(
            key=key,
            value=value,
            default=default,
            context=context,
        )
        return float(default)
    if minimum <= normalized <= maximum:
        return normalized
    _report_invalid_value(
        key=key,
        value=value,
        default=default,
        context=context,
    )
    return float(default)


def _coerce_int_min(
    value: Any,
    *,
    key: str,
    default: int,
    context: str,
    minimum: int,
) -> int:
    try:
        normalized = int(value)
    except (TypeError, ValueError):
        _report_invalid_value(
            key=key,
            value=value,
            default=default,
            context=context,
        )
        return int(default)
    if normalized >= minimum:
        return normalized
    _report_invalid_value(
        key=key,
        value=value,
        default=default,
        context=context,
    )
    return int(default)


def _report_invalid_value(
    *,
    key: str,
    value: Any,
    default: Any,
    context: str,
) -> None:
    _report_once(
        key=key,
        message=(
            translate(
                "VisionMessages",
                "Настройка vision model runtime имеет некорректное значение. Будет "
                "использовано значение по умолчанию.",
            )
        ),
        reason="default_fallback",
        details=translate(
            "VisionMessages",
            "Context: {context}\n"
            "Значение: {value!r}",
        ).format(context=context, value=value),
        fallback_value=default,
        context=context,
    )


def _read_bool(
    settings_manager: Any,
    *,
    key: str,
    context: str,
) -> bool:
    default = bool(_default(key, False))
    return _coerce_bool(
        _read_raw(
            settings_manager,
            key=key,
            default=default,
            context=context,
        ),
        key=key,
        default=default,
        context=context,
    )


def _read_text(
    settings_manager: Any,
    *,
    key: str,
    context: str,
    required: bool = False,
) -> str:
    default = str(_default(key, ""))
    return _coerce_text(
        _read_raw(
            settings_manager,
            key=key,
            default=default,
            context=context,
        ),
        key=key,
        default=default,
        context=context,
        required=required,
    )


def _read_dict(
    settings_manager: Any,
    *,
    key: str,
    context: str,
) -> dict[str, Any]:
    value = BOUNDARY.load_value(
        settings_manager,
        key=key,
        default={},
        context=context,
        expected_type=dict,
        failure_message=(
            translate(
                "VisionMessages",
                "Не удалось загрузить состояние проверки model assets. Будет использовано "
                "пустое состояние.",
            )
        ),
    )
    return dict(value) if isinstance(value, dict) else {}


def _model_asset_record_key(family: str, asset_id: str) -> str:
    normalized_family = str(family or "").strip()
    normalized_asset = str(asset_id or "").strip()
    if not normalized_family or not normalized_asset:
        raise ValueError("Model asset family and asset_id are required")
    return f"{normalized_family}:{normalized_asset}"


def model_asset_verification_record(
    status: Any,
    *,
    checked_at: datetime | None = None,
) -> dict[str, Any]:
    timestamp = checked_at or datetime.now(timezone.utc)
    return {
        "asset_id": str(getattr(status, "asset_id", "") or ""),
        "family": str(getattr(status, "family", "") or ""),
        "display_name": str(getattr(status, "display_name", "") or ""),
        "status": str(getattr(status, "status", "") or ""),
        "path": str(getattr(status, "path", "") or ""),
        "verified": bool(getattr(status, "verified", False)),
        "checked_at": timestamp.isoformat(),
        "actual_size_mb": float(getattr(status, "actual_size_mb", 0.0) or 0.0),
        "expected_size_mb": float(getattr(status, "expected_size_mb", 0.0) or 0.0),
        "missing_files": list(getattr(status, "missing_files", ()) or ()),
        "broken_files": list(getattr(status, "broken_files", ()) or ()),
        "verification_message": str(
            getattr(status, "verification_message", "") or ""
        ),
        "repair_hint": str(getattr(status, "repair_hint", "") or ""),
    }


def load_model_asset_verification_state(
    settings_manager: Any,
    *,
    context: str = "ModelAssetVerificationState.load",
) -> dict[str, Any]:
    return _read_dict(
        settings_manager,
        key=MODEL_ASSET_VERIFICATION_KEY,
        context=context,
    )


def save_model_asset_verification_status(
    settings_manager: Any,
    status: Any,
    *,
    context: str = "ModelAssetVerificationState.save",
    checked_at: datetime | None = None,
) -> bool:
    try:
        current = BOUNDARY.load_value(
            settings_manager,
            key=MODEL_ASSET_VERIFICATION_KEY,
            default={},
            context=f"{context}.load_existing",
            expected_type=dict,
            raise_on_error=True,
        )
    except Exception:
        # The boundary reported the failed read. Preserve other assets' records.
        return False
    state = dict(current)
    record = model_asset_verification_record(status, checked_at=checked_at)
    state[
        _model_asset_record_key(record["family"], record["asset_id"])
    ] = record
    return BOUNDARY.save_value(
        settings_manager,
        key=MODEL_ASSET_VERIFICATION_KEY,
        value=state,
        context=context,
        failure_message=translate(
            "VisionMessages",
            "Не удалось сохранить состояние проверки model asset.",
        ),
        backend_declined_message=(
            translate(
                "VisionMessages",
                "Backend настроек отказался сохранить состояние проверки model asset.",
            )
        ),
        fallback_value=record,
    )


@dataclass(frozen=True)
class SamRuntimeSettings:
    models_dir: Path = Path(str(_default(SAM_MODELS_DIR_KEY)))
    default_backend: str = str(_default(SAM_DEFAULT_BACKEND_KEY))
    autoload: bool = bool(_default(SAM_AUTOLOAD_KEY))
    mobile_checkpoint: str = str(_default(SAM_MOBILE_CHECKPOINT_KEY))
    fast_checkpoint: str = str(_default(SAM_FAST_CHECKPOINT_KEY))
    efficient_checkpoint: str = str(_default(SAM_EFFICIENT_CHECKPOINT_KEY))

    @classmethod
    def defaults(cls) -> "SamRuntimeSettings":
        return cls(
            models_dir=Path(str(_default(SAM_MODELS_DIR_KEY))),
            default_backend=str(_default(SAM_DEFAULT_BACKEND_KEY)),
            autoload=bool(_default(SAM_AUTOLOAD_KEY)),
            mobile_checkpoint=str(_default(SAM_MOBILE_CHECKPOINT_KEY)),
            fast_checkpoint=str(_default(SAM_FAST_CHECKPOINT_KEY)),
            efficient_checkpoint=str(_default(SAM_EFFICIENT_CHECKPOINT_KEY)),
        )

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        context: str = "SamRuntimeSettings",
        report_missing_backend: bool = True,
    ) -> "SamRuntimeSettings":
        defaults = cls.defaults()
        if settings_manager is None:
            if report_missing_backend:
                _report_missing_backend(
                    key="sam.settings.backend_missing",
                    context=context,
                    fallback_value=str(defaults.models_dir),
                )
            return defaults
        return cls(
            models_dir=Path(
                _read_text(
                    settings_manager,
                    key=SAM_MODELS_DIR_KEY,
                    context=context,
                    required=True,
                )
            ),
            default_backend=_normalize_sam_default_backend(
                _read_text(
                    settings_manager,
                    key=SAM_DEFAULT_BACKEND_KEY,
                    context=context,
                    required=True,
                ),
                context=context,
            ),
            autoload=_read_bool(
                settings_manager,
                key=SAM_AUTOLOAD_KEY,
                context=context,
            ),
            mobile_checkpoint=_read_text(
                settings_manager,
                key=SAM_MOBILE_CHECKPOINT_KEY,
                context=context,
            ),
            fast_checkpoint=_read_text(
                settings_manager,
                key=SAM_FAST_CHECKPOINT_KEY,
                context=context,
            ),
            efficient_checkpoint=_read_text(
                settings_manager,
                key=SAM_EFFICIENT_CHECKPOINT_KEY,
                context=context,
            ),
        )

    def checkpoint_override_for_backend(self, backend_name: str) -> Path | None:
        backend_key = str(backend_name or "").strip()
        raw = {
            "mobile_sam": self.mobile_checkpoint,
            "fast_sam": self.fast_checkpoint,
            "efficient_sam": self.efficient_checkpoint,
        }.get(backend_key, "")
        if raw:
            return Path(raw)
        return None

    def checkpoint_path_for_backend(self, backend_name: str) -> Path | None:
        backend_key = str(backend_name or "").strip()
        override = self.checkpoint_override_for_backend(backend_key)
        if override is not None:
            return override
        filename = SAM_DEFAULT_FILENAMES.get(backend_key)
        if filename is None:
            return None
        return self.models_dir / filename


def _normalize_sam_default_backend(value: Any, *, context: str) -> str:
    default = str(_default(SAM_DEFAULT_BACKEND_KEY))
    normalized = str(value or "").strip()
    if normalized in {"SAM-Mobile", "SAM-Fast", "SAM-Efficient"}:
        return normalized
    _report_invalid_value(
        key=SAM_DEFAULT_BACKEND_KEY,
        value=value,
        default=default,
        context=context,
    )
    return default


def load_sam_runtime_settings(
    settings_manager: Any,
    *,
    context: str = "SamRuntimeSettings",
    report_missing_backend: bool = True,
) -> SamRuntimeSettings:
    return SamRuntimeSettings.load(
        settings_manager,
        context=context,
        report_missing_backend=report_missing_backend,
    )


def sam_runtime_settings_for_panel(panel: Any) -> SamRuntimeSettings:
    return load_sam_runtime_settings(
        settings_manager_for_panel(panel),
        context="CVPanel.sam_runtime",
        report_missing_backend=panel is not None,
    )


def sam_autoload_for_panel(panel: Any) -> bool:
    return sam_runtime_settings_for_panel(panel).autoload


def save_sam_checkpoint_override(
    settings_manager: Any,
    backend_name: str,
    checkpoint: Path,
    *,
    context: str = "SamRuntimeSettings.save_checkpoint",
) -> bool:
    backend_key = str(backend_name or "").strip()
    setting_key = SAM_CHECKPOINT_KEYS.get(backend_key)
    if not setting_key:
        return False
    normalized = str(Path(checkpoint).expanduser().resolve())
    if settings_manager is None:
        BOUNDARY.report_missing_backend_once(
            key="sam.settings.backend_missing",
            message=(
                translate(
                    "VisionMessages",
                    "Vision model runtime запущен без backend настроек. Путь к checkpoint "
                    "SAM не будет сохранен.",
                )
            ),
            context=context,
            fallback_value={setting_key: normalized},
        )
        return False
    return BOUNDARY.save_value(
        settings_manager,
        key=setting_key,
        value=normalized,
        context=context,
        failure_message=translate("VisionMessages", "Не удалось сохранить путь к checkpoint SAM."),
        backend_declined_message=(
            translate(
                "VisionMessages",
                "Backend настроек отказался сохранить путь к checkpoint SAM.",
            )
        ),
        fallback_value=normalized,
    )


@dataclass(frozen=True)
class YoloRuntimeSettings:
    use_gpu: bool = bool(_default(YOLO_USE_GPU_KEY))
    models_dir: str = str(_default(YOLO_MODELS_DIR_KEY))
    autoload: bool = bool(_default(YOLO_AUTOLOAD_KEY))
    active_detect_model: str = str(_default(YOLO_ACTIVE_DETECT_MODEL_KEY))
    active_segment_model: str = str(_default(YOLO_ACTIVE_SEGMENT_MODEL_KEY))
    active_pose_model: str = str(_default(YOLO_ACTIVE_POSE_MODEL_KEY))
    confidence_threshold: float = float(_default(YOLO_CONFIDENCE_THRESHOLD_KEY))
    nms_threshold: float = float(_default(YOLO_NMS_THRESHOLD_KEY))
    max_detections: int = int(_default(YOLO_MAX_DETECTIONS_KEY))

    @classmethod
    def defaults(cls) -> "YoloRuntimeSettings":
        return cls(
            use_gpu=bool(_default(YOLO_USE_GPU_KEY)),
            models_dir=str(_default(YOLO_MODELS_DIR_KEY)),
            autoload=bool(_default(YOLO_AUTOLOAD_KEY)),
            active_detect_model=str(_default(YOLO_ACTIVE_DETECT_MODEL_KEY)),
            active_segment_model=str(_default(YOLO_ACTIVE_SEGMENT_MODEL_KEY)),
            active_pose_model=str(_default(YOLO_ACTIVE_POSE_MODEL_KEY)),
            confidence_threshold=float(_default(YOLO_CONFIDENCE_THRESHOLD_KEY)),
            nms_threshold=float(_default(YOLO_NMS_THRESHOLD_KEY)),
            max_detections=int(_default(YOLO_MAX_DETECTIONS_KEY)),
        )

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        context: str = "YoloRuntimeSettings",
        report_missing_backend: bool = True,
    ) -> "YoloRuntimeSettings":
        defaults = cls.defaults()
        if settings_manager is None:
            if report_missing_backend:
                _report_missing_backend(
                    key="yolo.settings.backend_missing",
                    context=context,
                    fallback_value="YOLO defaults",
                )
            return defaults
        return cls(
            use_gpu=_read_bool(
                settings_manager,
                key=YOLO_USE_GPU_KEY,
                context=context,
            ),
            models_dir=_read_text(
                settings_manager,
                key=YOLO_MODELS_DIR_KEY,
                context=context,
                required=True,
            ),
            autoload=_read_bool(
                settings_manager,
                key=YOLO_AUTOLOAD_KEY,
                context=context,
            ),
            active_detect_model=_read_text(
                settings_manager,
                key=YOLO_ACTIVE_DETECT_MODEL_KEY,
                context=context,
            ),
            active_segment_model=_read_text(
                settings_manager,
                key=YOLO_ACTIVE_SEGMENT_MODEL_KEY,
                context=context,
            ),
            active_pose_model=_read_text(
                settings_manager,
                key=YOLO_ACTIVE_POSE_MODEL_KEY,
                context=context,
            ),
            confidence_threshold=_coerce_float_range(
                _read_raw(
                    settings_manager,
                    key=YOLO_CONFIDENCE_THRESHOLD_KEY,
                    default=defaults.confidence_threshold,
                    context=context,
                ),
                key=YOLO_CONFIDENCE_THRESHOLD_KEY,
                default=defaults.confidence_threshold,
                context=context,
                minimum=0.0,
                maximum=1.0,
            ),
            nms_threshold=_coerce_float_range(
                _read_raw(
                    settings_manager,
                    key=YOLO_NMS_THRESHOLD_KEY,
                    default=defaults.nms_threshold,
                    context=context,
                ),
                key=YOLO_NMS_THRESHOLD_KEY,
                default=defaults.nms_threshold,
                context=context,
                minimum=0.0,
                maximum=1.0,
            ),
            max_detections=_coerce_int_min(
                _read_raw(
                    settings_manager,
                    key=YOLO_MAX_DETECTIONS_KEY,
                    default=defaults.max_detections,
                    context=context,
                ),
                key=YOLO_MAX_DETECTIONS_KEY,
                default=defaults.max_detections,
                context=context,
                minimum=1,
            ),
        )

    def get_loaded_model(self, model_type: str = "segment") -> str:
        model_key = str(model_type or "detect").strip()
        name = {
            "detect": self.active_detect_model,
            "segment": self.active_segment_model,
            "pose": self.active_pose_model,
        }.get(model_key, self.active_detect_model)
        if name:
            if name.endswith(".pt"):
                return name
            if model_key == "segment" and "-seg" not in name:
                return f"{name}-seg.pt"
            if model_key == "pose" and "-pose" not in name:
                return f"{name}-pose.pt"
            return f"{name}.pt"
        return _YOLO_DEFAULT_MODELS.get(model_key, _YOLO_DEFAULT_MODELS["detect"])

    def checkpoint_path(self, model_path: str) -> Path:
        """Resolve a model filename in the configured store, or an explicit path."""
        candidate = Path(model_path).expanduser()
        if candidate.name == model_path:
            candidate = Path(self.models_dir).expanduser() / candidate
        return candidate.resolve()


@dataclass(frozen=True)
class OmniParserRuntimeSettings:
    models_dir: str = str(_default(OMNIPARSER_MODELS_DIR_KEY))
    gpu_enabled: bool = bool(_default(OMNIPARSER_GPU_ENABLED_KEY))

    @classmethod
    def load(
        cls, settings_manager: Any, *, context: str = "OmniParserRuntimeSettings",
        report_missing_backend: bool = True,
    ) -> "OmniParserRuntimeSettings":
        if settings_manager is None:
            defaults = cls()
            if report_missing_backend:
                _report_missing_backend(
                    key="omniparser.settings.backend_missing", context=context,
                    fallback_value=defaults.models_dir,
                )
            return defaults
        return cls(
            models_dir=_read_text(
                settings_manager, key=OMNIPARSER_MODELS_DIR_KEY,
                context=context, required=True,
            ),
            gpu_enabled=_read_bool(
                settings_manager, key=OMNIPARSER_GPU_ENABLED_KEY, context=context,
            ),
        )


def load_yolo_runtime_settings(
    settings_manager: Any,
    *,
    context: str = "YoloRuntimeSettings",
    report_missing_backend: bool = True,
) -> YoloRuntimeSettings:
    return YoloRuntimeSettings.load(
        settings_manager,
        context=context,
        report_missing_backend=report_missing_backend,
    )
