"""
Модуль для управления настройками приложения (новая версия).
Полная миграция на точечную нотацию ключей, добавлена совместимость с expected_type,
методы is_dirty()/save_settings(), singleton и миграция старых структур.
"""

import os
import json
import logging
import copy
import locale
import threading
import tempfile
from pathlib import Path
from typing import Dict, Any, Optional, Type

from utils.app_paths import get_runtime_file

# Настройка логгера
logger = logging.getLogger(__name__)

# Путь к файлу настроек
DEFAULT_SETTINGS_PATH = os.fspath(get_runtime_file("settings_modules", "settings.json"))
DEFAULT_MODELS_DIR = os.fspath(get_runtime_file("ml_models"))

# Настройки по умолчанию (обновленные)
DEFAULT_SETTINGS: Dict[str, Any] = {
    "hotkeys": {
        "start_selection": "Ctrl+Alt+S",
        "minimize_dialog": "S",
        "voice_annotation": "V",
    },
    "selection": {
        "auto_start_screen_selectors": True,
        "min_width": 1,
        "min_height": 1,
        "link_min_sizes": True,
        "darkening_factor": 0.5,
        "geometry": {
            "vertex_handle_size": 8,
            "path_hit_width": 3.0,
            "path_simplify_tolerance": 2.0,
            "close_snap_radius": 12.0,
            "close_polygon_default": False,
            "always_close_lasso": True,
        },
        "style": {
            "fixed_thickness": True,
            "default_width": 1.0,
            "selected_width": 2.0,
            "highlight_width": 2.0,
            "edge_width": 1.5,
            "dash_len_ratio": 3.0,
            "dash_gap_ratio": 2.0,
            "default_color": "#000000",
            "selected_color": "#FF0000",
            "highlight_color": "#00FF00",
            "edge_color": "#FFD700",
            "edge_routing": "orthogonal",
            "edge_parallel_offset": 8.0,
            "edge_min_length": 14.0,
            "edge_endpoint_offset": 6.0,
            "edge_bend_offset": 10.0,
            "edge_smoothness": 0.65,
            "edge_repulsion_distance": 18.0,
            "edge_repulsion_strength": 10.0,
            "edge_repulsion_smoothing": 0.25,
            "edge_bend_stability": True,
        },
    },
    "magnifier": {
        "enabled": True,
        "zoom_factor": 2.0,
        "size": 200,
        "grid_enabled": True,
    },
    "notifications": {
        "show_on_startup": True,
        "show_on_capture": True,
        "show_on_save": True,
        "sound_enabled": True,
    },
    "files": {
        "add_timestamp": True,
        "timestamp_format": "%Y%m%d_%H%M%S",
        "image_format": "png",
        "jpg_quality": 90,
        "png_compression": 6,
        "create_subdirs_by_date": False,
    },
    "ui": {
        "theme": "dark",
        "highlight_color": "#FF0000",
        "selection_border_width": 2,
        "auto_save_path": os.fspath(get_runtime_file("ui", "autosave")),
        "remember_last_save_location": True,
        "tooltips_enabled": True,
        "tooltip_show_delay_ms": 1000,
        "tooltip_max_width_px": 380,
        "tooltip_spoiler_enabled": True,
    },
    "vision": {
        "images_dir": os.fspath(get_runtime_file("vision", "images")),
        "confidence_threshold": 0.7,
    },
    "tray": {
        "autostart": False,
        "save_dir": os.fspath(get_runtime_file("tray", "autosave")),
        "hotkey": "Ctrl+Alt+S",
        "close_app_on_window_close": True,
    },
    "pearai": {
        "workspace": os.fspath(get_runtime_file("automation_runtime", "project")),
    },
    "codex_vscode": {
        "workspace": os.fspath(get_runtime_file("automation_runtime", "project")),
    },
    "codegen": {
        "project_dir": os.fspath(get_runtime_file("automation_runtime", "project")),
        "output_dir": os.fspath(get_runtime_file("automation_runtime", "project")),
    },
    "updates": {
        "auto_check_on_startup": True,
        "startup_delay_ms": 4000,
        "check_interval_hours": 24,
        "last_auto_check_at": "",
        "last_prompted_version": "",
    },
    "logging": {
        "crash_reports": {
            "enabled": True,
            "native_enabled": True,
            "all_threads": True,
            "session_log_enabled": True,
            "keep_reports": 10,
            "offer_send_on_startup": True,
            "last_prompted_session_id": "",
        }
    },
    # Дублируем корневой язык для совместимости со старым кодом
    "language": "ru_RU",
    "main": {"language": "ru_RU", "recognition_mode": 0},
    # Новый раздел голосового распознавания
    "voice_recognition": {
        "recognizer_type": "vosk",
        "openai": {
            "model": "whisper-1",
            "language": "ru",
            "use_separate_key": False,
            "max_duration": 300,
        },
        "google": {
            "google_credentials_path": "",
            "language": "ru-RU",
            "model": "default",
            "sample_rate": 16000,
            "mode": "streaming",
            "use_backend": False,
            "max_duration": 300,
        },
        "yandex": {
            "api_key": "",
            "iam_token": "",
            "folder_id": "",
            "model": "general",
            "language": "ru-RU",
            "use_backend": False,
            "mode": "sdk",
            "language_code": "ru-RU",
            "audio_format": "lpcm",
            "sample_rate_hertz": 16000,
            "max_duration": 300,
        },
        "vosk": {
            "model_path": os.fspath(
                get_runtime_file("model", "vosk-model-small-ru-0.22")
            ),
            "language": "ru",
            "sample_rate": 16000,
            "max_duration": 300,
        },
        "backend": {
            "api_url": "http://127.0.0.1:8000/api/recognize/",
            "user_token": "",
        },
        "streaming": {
            "target_chunk_ms": 400,
            "limit_enabled": True,
            "max_session_seconds": 300,
            "auto_reload_enabled": True,
            "soft_session_seconds": 290,
        },
    },
    # Раздел голосовой аннотации (как раньше)
    "voice_annotation": {
        "auto_recognition": True,
        "audio_quality": "medium",
    },
    "cv_save_results_data": True,
    "cv_save_ocr_images": False,
    "cv": {
        "cursor_pick": {
            "enabled": False,
            "trigger_on_key": True,
            "trigger_key": "Alt",
            "trigger_on_hover": True,
            "hover_delay_ms": 700,
            "hover_still_px": 4,
            "auto_method": True,
            "method": "Edges",
            "roi_size": 140,
            "roi_max_size": 240,
        }
    },
    "sam": {
        "models_dir": os.path.join(DEFAULT_MODELS_DIR, "sam"),
        "default_backend": "SAM-Efficient",
        "autoload": True,
        "mobile": {"checkpoint": ""},
        "fast": {"checkpoint": ""},
        "efficient": {"checkpoint": ""},
    },
    "yolo": {
        "models_dir": os.path.join(DEFAULT_MODELS_DIR, "yolo"),
    },
    "omniparser": {
        "models_dir": os.path.join(DEFAULT_MODELS_DIR, "omniparser"),
        "gpu_enabled": False,
    },
}


class SettingsManager:
    _instance: Optional["SettingsManager"] = None

    @staticmethod
    def instance() -> "SettingsManager":
        if SettingsManager._instance is None:
            SettingsManager._instance = SettingsManager()
        return SettingsManager._instance

    def __init__(self, settings_file: Optional[str] = None):
        if hasattr(self, "_initialized") and self._initialized:
            return
        self._initialized = True
        self.settings_path = settings_file or DEFAULT_SETTINGS_PATH
        self._is_default_settings_file = self.settings_path == DEFAULT_SETTINGS_PATH
        self.settings: Dict[str, Any] = {}
        self._last_saved_snapshot: Dict[str, Any] = {}
        self._save_timer: Optional[threading.Timer] = None
        self._save_lock = threading.Lock()
        self._pending_settings: Optional[Dict[str, Any]] = None
        self._save_debounce_ms = int(os.getenv("SCREPH_SETTINGS_SAVE_DEBOUNCE_MS", "800"))
        self._settings_mtime: Optional[float] = None
        self.settings = self.load_settings()
        self._last_saved_snapshot = copy.deepcopy(self.settings)

    # ----------------------------
    # Вспомогательные методы
    # ----------------------------
    @staticmethod
    def _normalize_key(key: str) -> str:
        # Поддерживаем как a/b/c, так и a.b.c, нормализуем к точечной нотации
        return key.replace("/", ".")

    @staticmethod
    def _get_nested(target: Dict[str, Any], path: str) -> tuple[bool, Any]:
        current: Any = target
        for part in path.split("."):
            if not isinstance(current, dict) or part not in current:
                return False, None
            current = current[part]
        return True, current

    @staticmethod
    def _set_nested(target: Dict[str, Any], path: str, value: Any) -> None:
        parts = path.split(".")
        current = target
        for part in parts[:-1]:
            if part not in current or not isinstance(current[part], dict):
                current[part] = {}
            current = current[part]
        current[parts[-1]] = value

    @staticmethod
    def _detect_os_language() -> str:
        try:
            lang, _ = locale.getdefaultlocale()
        except Exception:
            lang = None
        if not lang:
            try:
                lang = locale.getlocale()[0]
            except Exception:
                lang = None
        if not lang:
            return "en_US"
        lang_str = str(lang).lower()
        if lang_str.startswith("ru"):
            return "ru_RU"
        return "en_US"

    def _get_settings_mtime(self) -> Optional[float]:
        try:
            if os.path.exists(self.settings_path):
                return os.path.getmtime(self.settings_path)
        except Exception:
            return None
        return None

    def _apply_runtime_defaults(
        self, settings: Dict[str, Any], is_new_file: bool
    ) -> None:
        try:
            lang_code = self._detect_os_language()
        except Exception:
            lang_code = "en_US"

        if is_new_file:
            settings["language"] = lang_code
            main = settings.setdefault("main", {})
            main["language"] = lang_code
        else:
            if "language" not in settings:
                settings["language"] = lang_code
            main = settings.setdefault("main", {})
            if "language" not in main:
                main["language"] = lang_code

    def _migrate_legacy_structures(self, settings: Dict[str, Any]) -> bool:
        """Миграция устаревших структур (например, 'recognizers' -> 'voice_recognition')."""
        modified = False
        legacy = settings.get("recognizers")
        if isinstance(legacy, dict):
            vr = settings.setdefault("voice_recognition", {})
            for key in ("yandex", "vosk", "backend"):
                if key in legacy and key not in vr:
                    vr[key] = legacy[key]
                    modified = True
            # Устанавливаем тип распознавателя по умолчанию
            vr.setdefault("recognizer_type", "yandex")
            # Удаляем устаревший блок
            del settings["recognizers"]
            modified = True
        return modified

    def _update_missing_settings(self, settings: Dict[str, Any]) -> bool:
        modified = False

        def update_dict(target: Dict[str, Any], source: Dict[str, Any]):
            nonlocal modified
            for key, value in source.items():
                if self._is_default_settings_file and key in (
                    "voice_recognition",
                    "voice_annotation",
                ):
                    continue
                if key not in target:
                    target[key] = copy.deepcopy(value)
                    modified = True
                elif isinstance(value, dict) and isinstance(target.get(key), dict):
                    update_dict(target[key], value)

        if self._migrate_legacy_structures(settings):
            modified = True
        if self._migrate_google_web(settings):
            modified = True
        update_dict(settings, DEFAULT_SETTINGS)
        return modified

    def _migrate_google_web(self, settings: Dict[str, Any]) -> bool:
        modified = False
        vr = settings.get("voice_recognition")
        if isinstance(vr, dict):
            recognizer_type = vr.get("recognizer_type")
            if recognizer_type == "google_web":
                vr["recognizer_type"] = "google"
                modified = True
        return modified

    def _is_voice_control_key(self, key: str) -> bool:
        norm = self._normalize_key(key)
        return (
            norm == "voice_recognition"
            or norm.startswith("voice_recognition.")
            or norm == "voice_annotation"
            or norm.startswith("voice_annotation.")
        )

    def _get_voice_control_helper(self):
        if not getattr(self, "_is_default_settings_file", False):
            return None
        try:
            from voice_control.utils import get_voice_control_config
        except Exception:
            return None
        try:
            return get_voice_control_config()
        except Exception:
            return None

    def _migrate_voice_control_to_local(self, settings: Dict[str, Any]) -> None:
        if not getattr(self, "_is_default_settings_file", False):
            return
        helper = self._get_voice_control_helper()
        if helper is None:
            return
        vc_data: Dict[str, Any] = {}
        changed = False
        for key in ("voice_recognition", "voice_annotation"):
            value = settings.get(key)
            if isinstance(value, dict):
                vc_data[key] = copy.deepcopy(value)
                del settings[key]
                changed = True
        if not changed:
            return
        try:
            helper.update(vc_data, source="settings_migration")
            helper.save_config()
        except Exception:
            pass

    # ----------------------------
    # Публичный API
    # ----------------------------
    def load_settings(self) -> Dict[str, Any]:
        try:
            if os.path.exists(self.settings_path):
                with open(self.settings_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                self._update_missing_settings(loaded)
                self._apply_runtime_defaults(loaded, is_new_file=False)
                self._migrate_voice_control_to_local(loaded)
                self._persist(loaded)
                self._settings_mtime = self._get_settings_mtime()
                logger.info(f"Настройки загружены: {self.settings_path}")
                return loaded
            else:
                logger.info(
                    f"Файл настроек не найден, создаю по умолчанию: {self.settings_path}"
                )
                settings = copy.deepcopy(DEFAULT_SETTINGS)
                self._apply_runtime_defaults(settings, is_new_file=True)
                self._migrate_voice_control_to_local(settings)
                self._persist(settings)
                self._settings_mtime = self._get_settings_mtime()
                return settings
        except Exception as e:
            logger.error(f"Ошибка при загрузке настроек: {e}")
            return copy.deepcopy(DEFAULT_SETTINGS)

    def _persist(self, settings: Dict[str, Any]) -> None:
        settings_dir = os.path.dirname(self.settings_path)
        os.makedirs(settings_dir, exist_ok=True)
        temp_path = None
        try:
            fd, temp_path = tempfile.mkstemp(
                prefix="settings_", suffix=".json", dir=settings_dir
            )
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(settings, f, indent=4, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_path, self.settings_path)
            self._settings_mtime = self._get_settings_mtime()
        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except Exception:
                    pass

    def is_dirty(self) -> bool:
        return self.settings != self._last_saved_snapshot

    def update_settings(self, new_settings: Dict[str, Any]) -> bool:
        try:
            vc_part: Dict[str, Any] = {}
            non_vc_part: Dict[str, Any] = {}
            if getattr(self, "_is_default_settings_file", False):
                for key, value in new_settings.items():
                    if key in ("voice_recognition", "voice_annotation"):
                        vc_part[key] = value
                    else:
                        non_vc_part[key] = value
            else:
                non_vc_part = new_settings

            def update_dict(target: Dict[str, Any], source: Dict[str, Any]):
                for key, value in source.items():
                    if isinstance(value, dict) and isinstance(target.get(key), dict):
                        update_dict(target[key], value)
                    else:
                        target[key] = value

            if not self.settings:
                self.settings = self.load_settings()
            if non_vc_part:
                update_dict(self.settings, non_vc_part)
            if vc_part:
                helper = self._get_voice_control_helper()
                if helper is not None:
                    try:
                        helper.update(vc_part, source="settings_update")
                        helper.save_config()
                    except Exception as e:
                        logger.error(
                            f"Ошибка при обновлении локальных настроек voice_control: {e}"
                        )
            logger.info(f"Обновление настроек: {list(new_settings.keys())}")
            return self.save_settings()
        except Exception as e:
            logger.error(f"Ошибка при обновлении настроек: {e}")
            return False

    def reload_if_changed(self) -> bool:
        try:
            current_mtime = self._get_settings_mtime()
            if current_mtime is None:
                return False
            if self._settings_mtime is None or current_mtime > self._settings_mtime:
                self.settings = self.load_settings()
                self._last_saved_snapshot = copy.deepcopy(self.settings)
                return True
            return False
        except Exception as e:
            logger.error(f"Ошибка при проверке изменения настроек: {e}")
            return False

    def save_settings(self, settings: Optional[Dict[str, Any]] = None) -> bool:
        try:
            if settings is not None:
                self.settings = settings
            self._schedule_persist()
            return True
        except Exception as e:
            logger.error(f"Ошибка при сохранении настроек: {e}")
            return False

    def _schedule_persist(self) -> None:
        with self._save_lock:
            self._pending_settings = copy.deepcopy(self.settings)
            if self._save_timer is not None:
                self._save_timer.cancel()
            self._save_timer = threading.Timer(
                self._save_debounce_ms / 1000.0, self._flush_pending_save
            )
            self._save_timer.daemon = True
            self._save_timer.start()

    def _flush_pending_save(self) -> None:
        with self._save_lock:
            pending = self._pending_settings
            self._pending_settings = None
            self._save_timer = None
        if pending is None:
            return
        try:
            persistent_copy = copy.deepcopy(pending)
            try:
                pass
            except Exception:
                pass
            self._persist(persistent_copy)
            self._last_saved_snapshot = copy.deepcopy(pending)
            logger.info(f"Настройки сохранены: {self.settings_path}")
        except Exception as e:
            logger.error(f"Ошибка при сохранении настроек: {e}")

    def flush_pending_save(self) -> None:
        timer = None
        with self._save_lock:
            timer = self._save_timer
        if timer is not None:
            try:
                timer.cancel()
            except Exception:
                pass
        self._flush_pending_save()

    def get_setting(
        self,
        key: str,
        default: Optional[Any] = None,
        expected_type: Optional[Type[Any]] = None,
    ) -> Optional[Any]:
        try:
            norm = self._normalize_key(key)
            if self._is_voice_control_key(norm):
                helper = self._get_voice_control_helper()
                if helper is not None:
                    value = helper.get(norm, default)
                else:
                    found, value = self._get_nested(self.settings, norm)
                    if not found:
                        return default
            else:
                found, value = self._get_nested(self.settings, norm)
                if not found:
                    return default
            if expected_type is not None:
                try:
                    if expected_type is bool:
                        if isinstance(value, bool):
                            return value
                        if isinstance(value, (int, float)):
                            return bool(value)
                        if isinstance(value, str):
                            trimmed = value.strip()
                            low = trimmed.lower()
                            # First, attempt to parse any numeric string (e.g. "42" -> True, "0" -> False)
                            try:
                                numeric_val = int(trimmed)
                                return bool(numeric_val)
                            except Exception:
                                pass
                            if low in ("true", "yes", "on"):
                                return True
                            if low in ("false", "no", "off"):
                                return False
                            return default
                    return expected_type(value)
                except Exception:
                    return default
            return value
        except Exception as e:
            logger.error(f"Ошибка при получении ключа '{key}': {e}")
            return default

    def get_all_settings(self) -> Dict[str, Any]:
        return copy.deepcopy(self.settings)

    def set_setting(self, key: str, value: Any) -> bool:
        try:
            norm = self._normalize_key(key)
            if self._is_voice_control_key(norm):
                helper = self._get_voice_control_helper()
                if helper is not None:
                    try:
                        helper.set(norm, value, source="settings_manager")
                        helper.save_config()
                        return True
                    except Exception as e:
                        logger.error(
                            f"Ошибка при установке локальной настройки '{key}': {e}"
                        )
            self._set_nested(self.settings, norm, value)
            return self.save_settings()
        except Exception as e:
            logger.error(f"Ошибка при установке настройки '{key}': {e}")
            return False

    def reset_to_defaults(self) -> bool:
        self.settings = copy.deepcopy(DEFAULT_SETTINGS)
        return self.save_settings()

    # ----------------------------
    # Специальные методы
    # ----------------------------
    def get_user_token(self) -> Optional[str]:
        # Позволяем переопределять через переменные окружения
        env_token = os.getenv("VOICE_BACKEND_TOKEN")
        if env_token:
            return env_token
        return self.get_setting("voice_recognition.backend.user_token", "")

    def set_user_token(self, token: str) -> None:
        self.set_setting("voice_recognition.backend.user_token", token)
