"""Module for downloading and managing Vosk models."""

import logging
import os
import tempfile
import time
from PySide6.QtCore import QCoreApplication, Signal
from voice_control.utils.cooperative_loader_worker import (
    CooperativeLoaderWorker,
)
from voice_control.utils.vosk_paths import (
    find_vosk_model_layout_issues,
    get_vosk_models_dir,
)
from voice_control.utils.vosk_model_install import (
    MAX_VOSK_ARCHIVE_BYTES,
    VoskModelInstallError,
    install_vosk_model_archive,
    resolve_managed_vosk_model_path,
    validate_model_identity,
)

logger = logging.getLogger(__name__)


class VoskModelDownloader(CooperativeLoaderWorker):
    """Daemon-backed model download with cooperative cancellation."""

    progress = Signal(int)
    finished_signal = Signal(str)  # Path to the unpacked model
    error_signal = Signal(str)

    def __init__(
        self, model_url, download_dir, model_display_name, model_internal_name
    ):
        super().__init__(worker_name=f"VoskModelDownload-{id(self):x}")
        self.model_url = model_url
        self.download_dir = download_dir
        self.model_display_name = model_display_name  # Display name
        self.model_internal_name = model_internal_name  # Model folder name
        self.zip_path = ""
        self.extract_path = ""

    def run(self):
        if self.isInterruptionRequested():
            return
        try:
            import requests
        except ImportError:
            if not self.isInterruptionRequested():
                self.error_signal.emit(
                    QCoreApplication.translate(
                        "VoiceMessages",
                        "Для скачивания моделей нужен пакет requests.",
                    )
                )
            return

        try:
            model_url, model_name = validate_model_identity(
                self.model_url,
                self.model_internal_name,
            )
            target = resolve_managed_vosk_model_path(
                self.download_dir,
                model_name,
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                prefix=".vosk-download-",
                suffix=".zip",
                dir=target.parent,
                delete=False,
            ) as temporary_archive:
                self.zip_path = temporary_archive.name
            self.extract_path = os.fspath(target)
            logger.info(
                "Starting download of model '%s'",
                self.model_display_name,
            )
            with requests.get(
                model_url,
                stream=True,
                timeout=(15, 300),
                allow_redirects=False,
            ) as response:
                response.raise_for_status()
                total_size = int(response.headers.get("content-length", 0))
                if total_size < 0 or total_size > MAX_VOSK_ARCHIVE_BYTES:
                    raise VoskModelInstallError(
                        "Vosk model download size is outside limits"
                    )
                downloaded_size = 0
                with open(self.zip_path, "wb") as archive_file:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if self.isInterruptionRequested():
                            logger.info(
                                "Download of model '%s' cancelled",
                                self.model_display_name,
                            )
                            return
                        if not chunk:
                            continue
                        downloaded_size += len(chunk)
                        if downloaded_size > MAX_VOSK_ARCHIVE_BYTES:
                            raise VoskModelInstallError(
                                "Vosk model download exceeded its size limit"
                            )
                        archive_file.write(chunk)
                        if total_size > 0:
                            self.progress.emit(
                                min(
                                    99,
                                    int(downloaded_size / total_size * 100),
                                )
                            )

            if self.isInterruptionRequested():
                return
            installed_path = install_vosk_model_archive(
                self.zip_path,
                target.parent,
                model_name,
                cancel_requested=self.isInterruptionRequested,
            )
            if self.isInterruptionRequested():
                return
            self.progress.emit(100)
            logger.info(
                "Model '%s' installed into the managed Vosk root",
                self.model_display_name,
            )
            self.finished_signal.emit(os.fspath(installed_path))

        except requests.exceptions.RequestException as e:
            if self.isInterruptionRequested():
                logger.info(
                    "Download of model '%s' cancelled",
                    self.model_display_name,
                )
                return
            logger.error(
                "Error downloading model '%s': error_type=%s",
                self.model_display_name,
                type(e).__name__,
            )
            self.error_signal.emit(QCoreApplication.translate(
                "VoiceMessages",
                "Не удалось скачать модель по HTTPS.",
            ))
        except VoskModelInstallError as e:
            if self.isInterruptionRequested():
                logger.info(
                    "Installation of model '%s' cancelled",
                    self.model_display_name,
                )
                return
            logger.error(
                "Model '%s' rejected by the installer protection: %s",
                self.model_display_name,
                e,
            )
            self.error_signal.emit(str(e))
        except Exception as e:
            if self.isInterruptionRequested():
                logger.info(
                    "Installation of model '%s' cancelled",
                    self.model_display_name,
                )
                return
            logger.error(
                "Unexpected error installing model '%s': error_type=%s",
                self.model_display_name,
                type(e).__name__,
            )
            self.error_signal.emit(QCoreApplication.translate(
                "VoiceMessages",
                "Не удалось безопасно установить модель.",
            ))
        finally:
            if self.zip_path and os.path.exists(self.zip_path):
                try:
                    os.remove(self.zip_path)
                except OSError as e:
                    logger.error(
                        "Failed to delete the temporary ZIP file: error_type=%s",
                        type(e).__name__,
                    )


class VoskModelRegistry:
    """Registry of available Vosk models."""

    MODELS_URL = "https://alphacephei.com/vosk/models/model-list.json"
    _cached_models = None
    _cache_ts = 0.0
    _cache_ttl_sec = 300.0

    # Built-in model list as a fallback (current ones only)
    AVAILABLE_MODELS_FALLBACK = [
        {
            "name": "vosk-model-small-ru-0.22",
            "url": "https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip",
            "lang": "ru",
            "model_dir_name": "vosk-model-small-ru-0.22",
            "size_mb": 45,
            "obsolete": "false",
        },
        {
            "name": "vosk-model-small-en-us-0.15",
            "url": "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip",
            "lang": "en-us",
            "model_dir_name": "vosk-model-small-en-us-0.15",
            "size_mb": 40,
            "obsolete": "false",
        },
        {
            "name": "vosk-model-small-de-0.15",
            "url": "https://alphacephei.com/vosk/models/vosk-model-small-de-0.15.zip",
            "lang": "de",
            "model_dir_name": "vosk-model-small-de-0.15",
            "size_mb": 45,
            "obsolete": "false",
        },
        {
            "name": "vosk-model-small-fr-0.22",
            "url": "https://alphacephei.com/vosk/models/vosk-model-small-fr-0.22.zip",
            "lang": "fr",
            "model_dir_name": "vosk-model-small-fr-0.22",
            "size_mb": 41,
            "obsolete": "false",
        },
        {
            "name": "vosk-model-small-es-0.42",
            "url": "https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip",
            "lang": "es",
            "model_dir_name": "vosk-model-small-es-0.42",
            "size_mb": 39,
            "obsolete": "false",
        },
        {
            "name": "vosk-model-small-it-0.22",
            "url": "https://alphacephei.com/vosk/models/vosk-model-small-it-0.22.zip",
            "lang": "it",
            "model_dir_name": "vosk-model-small-it-0.22",
            "size_mb": 48,
            "obsolete": "false",
        },
        {
            "name": "vosk-model-ru-0.42",
            "url": "https://alphacephei.com/vosk/models/vosk-model-ru-0.42.zip",
            "lang": "ru",
            "model_dir_name": "vosk-model-ru-0.42",
            "size_mb": 1800,
            "obsolete": "false",
        },
        {
            "name": "vosk-model-en-us-0.22",
            "url": "https://alphacephei.com/vosk/models/vosk-model-en-us-0.22.zip",
            "lang": "en-us",
            "model_dir_name": "vosk-model-en-us-0.22",
            "size_mb": 1800,
            "obsolete": "false",
        },
    ]

    @classmethod
    def get_available_models(cls):
        """Returns the list of available models."""
        if cls._cached_models is not None:
            if time.monotonic() - cls._cache_ts < cls._cache_ttl_sec:
                return cls._cached_models
        try:
            import requests
        except ImportError:
            cls._cached_models = cls.AVAILABLE_MODELS_FALLBACK
            cls._cache_ts = time.monotonic()
            return cls._cached_models
        try:
            # Attempt to load the JSON with the model list
            response = requests.get(cls.MODELS_URL, timeout=10)
            response.raise_for_status()
            models = response.json()

            # Process the data from the server, adding the missing fields
            processed_models = []
            for model in models:
                processed_model = model.copy()

                # If there is no model_dir_name, extract it from the URL or the name
                if "model_dir_name" not in processed_model:
                    if "url" in processed_model:
                        # Extract the file name from the URL and strip the extension
                        url = processed_model["url"]
                        filename = url.split("/")[-1]
                        if filename.endswith(".zip"):
                            processed_model["model_dir_name"] = filename[:-4]
                        else:
                            processed_model["model_dir_name"] = filename
                    elif "name" in processed_model:
                        # Use the model name as the directory
                        processed_model["model_dir_name"] = processed_model["name"]
                    else:
                        # Skip models without sufficient information
                        continue
                if "size" in processed_model and "size_mb" not in processed_model:
                    try:
                        # size is usually in bytes
                        processed_model["size_mb"] = round(
                            int(processed_model["size"]) / (1024 * 1024), 1
                        )
                    except (ValueError, TypeError):
                        pass

                processed_models.append(processed_model)

            cls._cached_models = processed_models
            cls._cache_ts = time.monotonic()
            logger.info(f"A list of {len(processed_models)} Vosk models loaded.")
            return processed_models
        except requests.exceptions.RequestException as e:
            logger.error(f"Error while loading the Vosk model list: {e}")
            cls._cached_models = cls.AVAILABLE_MODELS_FALLBACK
            cls._cache_ts = time.monotonic()
            return cls._cached_models
        except Exception as e:
            logger.error(f"Unexpected error while loading the Vosk model list: {e}")
            cls._cached_models = cls.AVAILABLE_MODELS_FALLBACK
            cls._cache_ts = time.monotonic()
            return cls._cached_models

    @classmethod
    def get_model_by_name(cls, model_name):
        """Returns information about a model by name."""
        models = cls.get_available_models()
        for model in models:
            if model["model_dir_name"] == model_name:
                return model
        return None

    @classmethod
    def get_models_by_language(cls, language):
        """Returns the list of models for the specified language."""
        models = cls.get_available_models()
        return [model for model in models if model.get("lang", "").startswith(language)]

    @classmethod
    def get_project_models_dir(cls):
        """Returns the canonical directory for Vosk and recasepunc models."""
        return os.fspath(get_vosk_models_dir())

    @classmethod
    def get_installed_models(cls):
        """Returns the list of installed models."""
        models_dir = cls.get_project_models_dir()
        if not os.path.exists(models_dir):
            return []

        installed_models = []
        for item in os.listdir(models_dir):
            model_path = os.path.join(models_dir, item)
            if os.path.isdir(model_path):
                # Check that this really is a Vosk model
                if cls._is_valid_vosk_model(model_path):
                    installed_models.append(
                        {
                            "name": item,
                            "path": model_path,
                            "size_mb": cls._get_directory_size_mb(model_path),
                        }
                    )
        return installed_models

    @classmethod
    def _is_valid_vosk_model(cls, model_path):
        """Checks whether a directory is a valid Vosk model."""
        try:
            return not find_vosk_model_layout_issues(model_path)
        except OSError:
            return False

    @classmethod
    def _get_directory_size_mb(cls, directory_path):
        """Returns the directory size in megabytes."""
        total_size = 0
        for dirpath, dirnames, filenames in os.walk(directory_path):
            for filename in filenames:
                filepath = os.path.join(dirpath, filename)
                try:
                    total_size += os.path.getsize(filepath)
                except (OSError, IOError):
                    pass
        return round(total_size / (1024 * 1024), 1)

    @classmethod
    def get_ram_usage_estimate(cls, model_name: str, size_mb: float) -> str:
        """
        Returns an approximate estimate of RAM consumption (size * 1.5).
        """
        if not size_mb or size_mb <= 0:
            return "RAM: N/A"

        # Formula: disk space * 1.5, rounded
        ram_mb = int(round(size_mb * 1.5))
        return f"RAM: ~{ram_mb} MB"
