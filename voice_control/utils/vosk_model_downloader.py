#!/usr/bin/env python3
"""
Script for downloading Vosk models.

Usage:
    python vosk_model_downloader.py --language ru --size small
    python vosk_model_downloader.py --language en --size large
"""

import os
import sys
import argparse
import requests
import tempfile
from pathlib import Path
from typing import Dict, Optional

from voice_control.utils.vosk_paths import get_vosk_models_dir
from voice_control.utils.vosk_model_install import (
    MAX_VOSK_ARCHIVE_BYTES,
    install_vosk_model_archive,
    validate_official_vosk_model_url,
    validate_vosk_archive,
)

# Available Vosk models
VOSK_MODELS = {
    "ru": {
        "small": {
            "url": "https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip",
            "name": "vosk-model-small-ru-0.22",
            "size": "45MB",
        },
        "large": {
            "url": "https://alphacephei.com/vosk/models/vosk-model-ru-0.42.zip",
            "name": "vosk-model-ru-0.42",
            "size": "1.5GB",
        },
    },
    "en": {
        "small": {
            "url": "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip",
            "name": "vosk-model-small-en-us-0.15",
            "size": "40MB",
        },
        "large": {
            "url": "https://alphacephei.com/vosk/models/vosk-model-en-us-0.22.zip",
            "name": "vosk-model-en-us-0.22",
            "size": "1.8GB",
        },
    },
}

# Models for punctuation restoration (recasepunc)
RECASEPUNC_MODELS = {
    "ru": {
        "url": "https://alphacephei.com/vosk/models/vosk-recasepunc-ru-0.22.zip",
        "name": "vosk-recasepunc-ru-0.22",
        "size": "600MB",
        "description": "Русский язык",
    },
    "en": {
        "url": "https://alphacephei.com/vosk/models/vosk-recasepunc-en-0.22.zip",
        "name": "vosk-recasepunc-en-0.22",
        "size": "500MB",
        "description": "Английский язык",
    },
    "de": {
        "url": "https://alphacephei.com/vosk/models/vosk-recasepunc-de-0.21.zip",
        "name": "vosk-recasepunc-de-0.21",
        "size": "500MB",
        "description": "Немецкий язык",
    },
}


def download_file(url: str, filepath: Path, chunk_size: int = 8192) -> bool:
    """Downloads a file, showing progress."""
    validate_official_vosk_model_url(url)
    filepath = Path(filepath)
    filepath.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=f".{filepath.stem}-",
            suffix=".part",
            dir=filepath.parent,
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
        with requests.get(
            validate_official_vosk_model_url(url),
            stream=True,
            timeout=(15, 300),
            allow_redirects=False,
        ) as response:
            response.raise_for_status()
            total_size = int(response.headers.get("content-length", 0))
            if total_size < 0 or total_size > MAX_VOSK_ARCHIVE_BYTES:
                raise ValueError("download size is outside limits")
            downloaded_size = 0
            with temporary_path.open("wb") as archive_file:
                for chunk in response.iter_content(chunk_size=chunk_size):
                    if not chunk:
                        continue
                    downloaded_size += len(chunk)
                    if downloaded_size > MAX_VOSK_ARCHIVE_BYTES:
                        raise ValueError("download exceeded its size limit")
                    archive_file.write(chunk)

                    if total_size > 0:
                        progress = (downloaded_size / total_size) * 100
                        print(
                            f"\rDownloaded: {progress:.1f}% ({downloaded_size // 1024 // 1024}MB)",
                            end="",
                            flush=True,
                        )
        os.replace(temporary_path, filepath)
        temporary_path = None

        print()  # New line after completion
        return True

    except Exception as e:
        print(f"\nDownload error: {e}")
        return False
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink()
            except OSError:
                pass


def extract_archive(archive_path: Path, extract_to: Path) -> Optional[Path]:
    """Extracts the archive and returns the path to the model."""
    try:
        print(f"Extracting archive: {archive_path}")
        archive_path = Path(archive_path)
        validate_vosk_archive(archive_path)
        return install_vosk_model_archive(
            archive_path,
            extract_to,
            archive_path.stem,
        )

    except Exception as e:
        print(f"Extraction error: {e}")
        return None


def download_vosk_model(language: str, size: str, models_dir: Path) -> Optional[Path]:
    """Downloads and installs a Vosk model."""
    if language not in VOSK_MODELS:
        print(
            f"Language '{language}' is not supported. Available: {list(VOSK_MODELS.keys())}"
        )
        return None

    if size not in VOSK_MODELS[language]:
        print(
            f"Size '{size}' is not available for language '{language}'. Available: {list(VOSK_MODELS[language].keys())}"
        )
        return None

    model_info = VOSK_MODELS[language][size]
    model_name = model_info["name"]
    model_url = model_info["url"]
    model_size = model_info["size"]

    # Create the models directory
    models_dir.mkdir(parents=True, exist_ok=True)

    # Check whether the model is already installed
    model_path = models_dir / model_name
    if model_path.exists():
        print(f"The model is already installed: {model_path}")
        return model_path

    print(f"Downloading Vosk model:")
    print(f"  Language: {language}")
    print(f"  Size: {size} ({model_size})")
    print(f"  URL: {model_url}")
    print(f"  Install path: {model_path}")
    print()

    # Download the archive
    archive_name = f"{model_name}.zip"
    archive_path = models_dir / archive_name

    print(f"Downloading {archive_name}...")
    if not download_file(model_url, archive_path):
        return None

    # Extract the archive
    try:
        extracted_path = install_vosk_model_archive(
            archive_path,
            models_dir,
            model_name,
        )
        print(f"\nModel installed successfully: {extracted_path}")
        return extracted_path
    except Exception as exc:
        print(f"Failed to install the model safely: {exc}")
        return None
    finally:
        try:
            archive_path.unlink()
        except OSError:
            pass


def list_available_models():
    """Prints the list of available models."""
    print("Available Vosk models:")
    print()

    for language, models in VOSK_MODELS.items():
        print(f"Language: {language}")
        for size, info in models.items():
            print(f"  {size}: {info['name']} ({info['size']})")
        print()


def download_punctuation_model(language: str, models_dir: Path) -> Optional[Path]:
    """
    Downloads and installs a recasepunc model for punctuation restoration.

    Args:
        language: Language code (ru, en, de)
        models_dir: Directory for models

    Returns:
        Path to the installed model, or None on error
    """
    if language not in RECASEPUNC_MODELS:
        print(
            f"Language '{language}' is not supported for recasepunc. Available: {list(RECASEPUNC_MODELS.keys())}"
        )
        return None

    model_info = RECASEPUNC_MODELS[language]
    model_name = model_info["name"]
    model_url = model_info["url"]
    model_size = model_info["size"]

    # Create the models directory
    models_dir.mkdir(parents=True, exist_ok=True)

    # Check whether the model is already installed
    model_path = models_dir / model_name
    if model_path.exists():
        print(f"The recasepunc model is already installed: {model_path}")
        return model_path

    print(f"Downloading the recasepunc model:")
    print(f"  Language: {language} ({model_info.get('description', '')})")
    print(f"  Size: {model_size}")
    print(f"  URL: {model_url}")
    print(f"  Install path: {model_path}")
    print()

    # Download the archive
    archive_name = f"{model_name}.zip"
    archive_path = models_dir / archive_name

    print(f"Downloading {archive_name}...")
    if not download_file(model_url, archive_path):
        return None

    # Extract the archive
    try:
        extracted_path = install_vosk_model_archive(
            archive_path,
            models_dir,
            model_name,
        )
        print(f"\nrecasepunc model installed successfully: {extracted_path}")
        return extracted_path
    except Exception as exc:
        print(f"Failed to safely install the recasepunc model: {exc}")
        return None
    finally:
        try:
            archive_path.unlink()
        except OSError:
            pass


def list_punctuation_models():
    """Prints the list of available recasepunc models."""
    print("Available recasepunc models (punctuation):")
    print()

    for language, info in RECASEPUNC_MODELS.items():
        print(
            f"  {language}: {info['name']} ({info['size']}) - {info.get('description', '')}"
        )


def main():
    parser = argparse.ArgumentParser(
        description="Скачивание моделей Vosk для распознавания речи",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Примеры использования:
  %(prog)s --language ru --size small
  %(prog)s --language en --size large
  %(prog)s --list
""",
    )

    parser.add_argument(
        "--language", "-l", choices=list(VOSK_MODELS.keys()), help="Язык модели"
    )

    parser.add_argument(
        "--size", "-s", choices=["small", "large"], help="Размер модели"
    )

    parser.add_argument(
        "--models-dir",
        "-d",
        type=Path,
        default=get_vosk_models_dir(),
        help="Директория для установки моделей (по умолчанию: ScrephData/model)",
    )

    parser.add_argument(
        "--list", action="store_true", help="Показать список доступных моделей"
    )

    args = parser.parse_args()

    if args.list:
        list_available_models()
        return

    if not args.language or not args.size:
        parser.print_help()
        print("\nError: --language and --size must be specified")
        sys.exit(1)

    # Download the model
    model_path = download_vosk_model(args.language, args.size, args.models_dir)

    if model_path:
        print(f"\nTo use the model in code:")
        print(f"config.model_path = r'{model_path}'")
        print(f"config.engine = RecognitionEngine.VOSK")
    else:
        print("\nFailed to download the model")
        sys.exit(1)


if __name__ == "__main__":
    main()
