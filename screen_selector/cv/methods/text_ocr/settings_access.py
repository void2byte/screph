"""Typed settings access for Text/OCR runtime."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from runtime.dependencies.service import (
    RuntimeDependencyService,
    RuntimeDependencyServiceError,
)
from screen_selector.cv.settings_boundary import CVSettingsBoundary
from screen_selector.cv.settings_schema import CV_USER_DEFAULTS
from settings_core.stores import get_nested
from screph_process.messages import QT_TRANSLATE_NOOP, translate
from vision.recognition_options import REUSE_DEFAULTS

STORE_NAME = "TextOCRSettings"
IN_MEMORY_PATH = "<in-memory:screen_selector.cv.text_ocr>"
BOUNDARY = CVSettingsBoundary(
    store=STORE_NAME,
    in_memory_path=IN_MEMORY_PATH,
    user_action=(
        QT_TRANSLATE_NOOP(
            "SettingsMessages",
            "Проверьте настройки OCR в настройках CV или выполните явный сброс CV settings.",
        )
    ),
)

OCR_LANGUAGE_KEY = "cv.ocr.language"
OCR_TESSERACT_PATH_KEY = "cv.ocr.tesseract_path"
OCR_NEURAL_THREADS_KEY = "cv.ocr.neural.threads"
OCR_NEURAL_DEVICE_KEY = "cv.ocr.neural.device"
OCR_REMOTE_PREFIX = "cv.ocr.remote."
OCR_SERVER_PREFIX = "cv.ocr.server."


def _default(key: str, fallback: Any = "") -> Any:
    return deepcopy(get_nested(CV_USER_DEFAULTS, key, fallback))


def _read_setting(
    settings_manager: Any,
    *,
    key: str,
    default: Any,
    context: str,
    report_missing_backend: bool,
) -> str:
    if settings_manager is None:
        if report_missing_backend:
            BOUNDARY.report_missing_backend_once(
                key="text_ocr.settings_backend_missing",
                message=(
                    translate(
                        "CVMessages",
                        "Text/OCR запущен без backend настроек. Используются значения OCR "
                        "по умолчанию.",
                    )
                ),
                fallback_value="text OCR defaults",
                context=context,
            )
        return str(default or "")
    value = BOUNDARY.load_value(
        settings_manager,
        key=key,
        default=default,
        expected_type=str,
        context=context,
        failure_message=(
            translate(
                "CVMessages",
                "Не удалось загрузить настройку Text/OCR. Будет использовано значение по "
                "умолчанию.",
            )
        ),
        report_missing_backend=False,
    )
    return str(value or "")


@dataclass(frozen=True)
class TextOCRSettings:
    language: str = str(_default(OCR_LANGUAGE_KEY, "eng"))
    tesseract_path: str = str(_default(OCR_TESSERACT_PATH_KEY, ""))
    tesseract_source: str = ""
    tesseract_dependency_error: str = ""

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        context: str = "TextOCR",
        report_missing_backend: bool = False,
    ) -> "TextOCRSettings":
        legacy_tesseract_path = _read_setting(
            settings_manager,
            key=OCR_TESSERACT_PATH_KEY,
            default=_default(OCR_TESSERACT_PATH_KEY, ""),
            context=context,
            report_missing_backend=report_missing_backend,
        ).strip()
        (
            tesseract_path,
            tesseract_source,
            tesseract_dependency_error,
        ) = _resolve_tesseract_dependency_path(
            settings_manager,
            explicit_path=legacy_tesseract_path,
            context=context,
        )
        return cls(
            language=_read_setting(
                settings_manager,
                key=OCR_LANGUAGE_KEY,
                default=_default(OCR_LANGUAGE_KEY, "eng"),
                context=context,
                report_missing_backend=report_missing_backend,
            ).strip(),
            tesseract_path=tesseract_path,
            tesseract_source=tesseract_source,
            tesseract_dependency_error=tesseract_dependency_error,
        )


def text_ocr_settings_for_panel(panel: Any) -> TextOCRSettings:
    settings_manager = (
        getattr(getattr(panel, "mw", None), "settings_manager", None)
        if panel is not None
        else None
    )
    return TextOCRSettings.load(
        settings_manager,
        context="TextOCRPanel",
        report_missing_backend=panel is not None,
    )


def neural_ocr_command_for_panel(panel: Any) -> list[str]:
    settings_manager = getattr(getattr(panel, "mw", None), "settings_manager", None)
    if panel is None:
        # Saved-project replay has no widget; the same machine policy still owns
        # runtime selection. Do not replace it with manifest installation defaults.
        from settings_modules.process_settings import process_settings_manager
        settings_manager = process_settings_manager()
    return RuntimeDependencyService(settings_manager=settings_manager).python_command_for_component(
        "ocr.neural.runtime")


def neural_ocr_execution_for_panel(panel: Any):
    """Operator-selected RapidOCR threads/device for this machine.

    Read on every recognition, so a change applies to the next run. An invalid
    stored value is reported by the settings registry and replaced by its
    default there. Only the "auto" policy may resolve to the CPU; an explicitly
    selected device that cannot start is the worker's error.
    """
    from vision.ocr_neural import NeuralOCRExecution

    settings_manager = getattr(getattr(panel, "mw", None), "settings_manager", None)
    if panel is None:
        from settings_modules.process_settings import process_settings_manager
        settings_manager = process_settings_manager()
    if settings_manager is None:
        return NeuralOCRExecution(
            threads=int(_default(OCR_NEURAL_THREADS_KEY, 2)),
            device=str(_default(OCR_NEURAL_DEVICE_KEY, "auto")),
        )
    return NeuralOCRExecution(
        threads=int(settings_manager.get_setting(
            OCR_NEURAL_THREADS_KEY, _default(OCR_NEURAL_THREADS_KEY, 2), expected_type=int)),
        device=str(settings_manager.get_setting(
            OCR_NEURAL_DEVICE_KEY, _default(OCR_NEURAL_DEVICE_KEY, "auto"), expected_type=str)),
    )


@dataclass(frozen=True)
class OCRRemoteSettings:
    """Client role: where this computer sends RapidOCR images."""
    enabled: bool = False
    host: str = ""
    port: int = 47631
    fallback: str = "local"


@dataclass(frozen=True)
class OCRServerSettings:
    """Server role of this computer; the shared key is not a setting."""
    bind_address: str = ""
    port: int = 47631
    allowed_clients: str = ""
    projects: str = ""
    autostart: bool = False
    reuse_position: bool = REUSE_DEFAULTS["reuse_position"]
    reuse_misses: bool = REUSE_DEFAULTS["reuse_misses"]
    reuse_text: bool = REUSE_DEFAULTS["reuse_text"]
    send_tracked_crop: bool = REUSE_DEFAULTS["send_tracked_crop"]
    tracked_crop_percent: int = REUSE_DEFAULTS["tracked_crop_percent"]
    reuse_ttl_s: int = REUSE_DEFAULTS["reuse_ttl_s"]
    reuse_entries: int = REUSE_DEFAULTS["reuse_entries"]
    reuse_mib: int = REUSE_DEFAULTS["reuse_mib"]


def _typed(settings_manager, key, expected_type):
    default = _default(key)
    if settings_manager is None:
        return default
    return settings_manager.get_setting(key, default, expected_type=expected_type)


def ocr_remote_settings(settings_manager: Any) -> OCRRemoteSettings:
    return OCRRemoteSettings(
        enabled=bool(_typed(settings_manager, OCR_REMOTE_PREFIX + "enabled", bool)),
        host=str(_typed(settings_manager, OCR_REMOTE_PREFIX + "host", str) or "").strip(),
        port=int(_typed(settings_manager, OCR_REMOTE_PREFIX + "port", int)),
        fallback=str(_typed(settings_manager, OCR_REMOTE_PREFIX + "fallback", str)),
    )


def ocr_server_settings(settings_manager: Any) -> OCRServerSettings:
    return OCRServerSettings(
        bind_address=str(_typed(settings_manager, OCR_SERVER_PREFIX + "bind_address", str) or "").strip(),
        port=int(_typed(settings_manager, OCR_SERVER_PREFIX + "port", int)),
        allowed_clients=str(_typed(settings_manager, OCR_SERVER_PREFIX + "allowed_clients", str) or ""),
        projects=str(_typed(settings_manager, OCR_SERVER_PREFIX + "projects", str) or ""),
        autostart=bool(_typed(settings_manager, OCR_SERVER_PREFIX + "autostart", bool)),
        **{
            name: _typed(settings_manager, OCR_SERVER_PREFIX + name, type(default))
            for name, default in REUSE_DEFAULTS.items()
        },
    )


def neural_ocr_remote_for_panel(panel: Any):
    """The LAN recognizer selected for this computer, or None for local OCR.

    Read on every recognition. A stored but unusable connection (no address,
    no shared key) follows the same operator policy as an unreachable server:
    ``local`` reports once and recognizes here, ``error`` fails the request.
    """
    settings_manager = getattr(getattr(panel, "mw", None), "settings_manager", None)
    if panel is None:
        from settings_modules.process_settings import process_settings_manager
        settings_manager = process_settings_manager()
    settings = ocr_remote_settings(settings_manager)
    if not settings.enabled:
        return None
    from vision.ocr_lan_client import lan_recognizer
    from screph_client.contracts import RecognitionConfigurationError
    from vision.ocr_lan_contracts import read_shared_key
    from vision.ocr_neural import NeuralOCRConfigurationError

    try:
        return lan_recognizer(settings.host, settings.port, read_shared_key(), fallback=settings.fallback)
    except Exception as error:
        if not isinstance(error, RecognitionConfigurationError) and type(error).__name__ != "SecretBackendError":
            raise
        if settings.fallback != "local":
            raise NeuralOCRConfigurationError(
                f"Recognition server connection is not configured: {error}"
            ) from None
        BOUNDARY.report_missing_backend_once(
            key="text_ocr.remote_not_configured",
            message=(
                translate(
                    "CVMessages",
                    "Сервер распознавания включён, но его адрес или ключ обмена не заданы. "
                    "Распознавание выполняется на этом компьютере.",
                )
            ),
            fallback_value="local OCR",
            context="TextOCRRemote",
        )
        return None


def _resolve_tesseract_dependency_path(
    settings_manager: Any,
    *,
    explicit_path: str,
    context: str,
) -> tuple[str, str, str]:
    if explicit_path:
        return explicit_path, OCR_TESSERACT_PATH_KEY, ""

    try:
        service = RuntimeDependencyService(settings_manager=settings_manager)
        return (
            service.executable_path_for_component("ocr.runtime"),
            "runtime_dependencies.components.ocr.runtime",
            "",
        )
    except RuntimeDependencyServiceError as exc:
        message = str(exc)
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"

    BOUNDARY.report_once(
        key="runtime_dependencies.components.ocr.runtime",
        message=(
            translate(
                "CVMessages",
                "OCR runtime не готов: выбранный Tesseract source отсутствует или не "
                "прошел проверку.",
            )
        ),
        reason="runtime_dependency_unavailable",
        details=translate(
            "CVMessages",
            "Context: {context}\n"
            "Ошибка: {message}",
        ).format(context=context, message=message),
        fallback_value="OCR disabled until dependency source is fixed",
        context=context,
    )
    return "", "runtime_dependencies.components.ocr.runtime", message


def ocr_backend_preference_for_panel(panel: Any, *, cv_mode, default: str) -> str:
    """Read the ordinary parameter slot, even when a trial owns the editor."""
    from screen_selector.cv.app_mode import parse_app_mode
    from screen_selector.cv.panel.settings_access import load_cv_panel_method_params_snapshot_for_panel

    key = f"{parse_app_mode(cv_mode).value}:Text / OCR"
    ordinary = load_cv_panel_method_params_snapshot_for_panel(panel)
    return ordinary.get(key, {}).get("backend", default)


def remember_ocr_backend_for_panel(panel: Any, backend: str, *, cv_mode) -> None:
    """A committed ordinary choice updates only backend in the existing slot."""
    from screen_selector.cv.app_mode import parse_app_mode
    from screen_selector.cv.panel.settings_access import load_cv_panel_method_params_snapshot_for_panel
    from screen_selector.cv.methods.core.params_store import save_method_params
    from screen_selector.cv.pipeline.authoring_scope import active_authoring_scope

    if active_authoring_scope(panel) is not None:
        return
    key = f"{parse_app_mode(cv_mode).value}:Text / OCR"
    ordinary = load_cv_panel_method_params_snapshot_for_panel(panel).get(key, {})
    if ordinary.get("backend") == backend:
        return
    save_method_params(panel, "Text / OCR", {**ordinary, "backend": backend}, cv_mode=cv_mode)
