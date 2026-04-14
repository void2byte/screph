"""
Модуль для распознавания текста (OCR) с использованием Tesseract.
"""

import logging
import os
import shutil
from pathlib import Path
from typing import Tuple, Dict, Any, List, Optional
import numpy as np
import cv2

try:
    import pytesseract
    from pytesseract import TesseractError, TesseractNotFoundError
except ImportError:
    pytesseract = None
    TesseractError = Exception
    TesseractNotFoundError = Exception

logger = logging.getLogger(__name__)


_OSD_SCRIPT_LANGUAGE_MAP = {
    "latin": ("eng",),
    "cyrillic": ("rus",),
    "han": ("chi_sim", "chi_tra"),
    "japanese": ("jpn",),
    "hangul": ("kor",),
    "arabic": ("ara",),
    "hebrew": ("heb",),
    "greek": ("ell",),
    "devanagari": ("hin",),
    "tamil": ("tam",),
    "thai": ("tha",),
}


def _parse_osd_output(raw: str) -> Dict[str, Any]:
    parsed: Dict[str, Any] = {}
    for line in str(raw or "").splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        parsed[key.strip().lower()] = value.strip()

    output: Dict[str, Any] = {}
    if "script" in parsed:
        output["script"] = parsed["script"]
    if "orientation in degrees" in parsed:
        try:
            output["orientation_degrees"] = int(float(parsed["orientation in degrees"]))
        except Exception:
            output["orientation_degrees"] = parsed["orientation in degrees"]
    if "rotate" in parsed:
        try:
            output["rotate"] = int(float(parsed["rotate"]))
        except Exception:
            output["rotate"] = parsed["rotate"]
    if "orientation confidence" in parsed:
        try:
            output["orientation_confidence"] = float(parsed["orientation confidence"])
        except Exception:
            output["orientation_confidence"] = parsed["orientation confidence"]
    if "script confidence" in parsed:
        try:
            output["script_confidence"] = float(parsed["script confidence"])
        except Exception:
            output["script_confidence"] = parsed["script confidence"]
    return output


def _map_osd_script_to_language(
    script: str,
    available_languages: Optional[List[str]] = None,
    *,
    fallback: str = "eng",
) -> str:
    script_key = str(script or "").strip().lower()
    candidates = tuple(_OSD_SCRIPT_LANGUAGE_MAP.get(script_key, ()))
    available = {
        str(language or "").strip()
        for language in (available_languages or [])
        if str(language or "").strip()
    }
    usable_available = sorted(
        language for language in available if str(language).strip().lower() != "osd"
    )

    for candidate in candidates:
        if not usable_available or candidate in usable_available:
            return candidate
    if fallback and (not usable_available or fallback in usable_available):
        return fallback
    if "eng" in usable_available:
        return "eng"
    if usable_available:
        return usable_available[0]
    return fallback or "eng"


class OCRError(Exception):
    """Базовое исключение для ошибок OCR."""

    pass


class TesseractNotAvailableError(OCRError):
    """Tesseract не установлен или недоступен."""

    pass


class InvalidImageError(OCRError):
    """Некорректное изображение для OCR."""

    pass


class TextRecognizer:
    """
    Класс для распознавания текста на изображениях.

    Обрабатывает ошибки:
    - Отсутствие Tesseract
    - Некорректные изображения
    - Ошибки распознавания
    """

    def __init__(self, tesseract_cmd: Optional[str] = None):
        """
        Инициализация распознавателя.

        Args:
            tesseract_cmd: Путь к исполняемому файлу tesseract.exe.
                           Если None, используется значение из PATH или настройки pytesseract.

        Raises:
            TesseractNotAvailableError: Если pytesseract не установлен или Tesseract недоступен.
        """
        if pytesseract is None:
            logger.error(
                "pytesseract module is not installed. Run: pip install pytesseract"
            )
            self._available = False
            self._tesseract_cmd = None
            return

        tesseract_cmd = (tesseract_cmd or "").strip() or None
        if not tesseract_cmd:
            tesseract_cmd = self._detect_tesseract_cmd()

        self._tesseract_cmd = tesseract_cmd
        if self._tesseract_cmd:
            pytesseract.pytesseract.tesseract_cmd = self._tesseract_cmd

        # Проверяем доступность Tesseract
        self._available = self._check_tesseract_availability()

        if self._available:
            logger.debug(
                f"TextRecognizer initialized successfully. Tesseract: {self._get_tesseract_version()}"
            )
        else:
            logger.warning("TextRecognizer initialized but Tesseract is not available")

    @staticmethod
    def _detect_tesseract_cmd() -> Optional[str]:
        for env_key in ("TESSERACT_CMD", "TESSERACT_PATH", "OCR_TESSERACT_PATH"):
            env_value = os.environ.get(env_key, "").strip()
            if env_value and Path(env_value).exists():
                return env_value

        which = shutil.which("tesseract")
        if which and Path(which).exists():
            return which

        candidates = [
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        ]
        for candidate in candidates:
            if Path(candidate).exists():
                return candidate

        return None

    def _check_tesseract_availability(self) -> bool:
        """Проверяет доступность Tesseract."""
        try:
            # Пытаемся получить версию Tesseract
            pytesseract.get_tesseract_version()
            return True
        except TesseractNotFoundError:
            logger.error(
                f"Tesseract executable not found. "
                f"Path: {pytesseract.pytesseract.tesseract_cmd or 'default (PATH)'}"
            )
            return False
        except Exception as e:
            logger.error(f"Error checking Tesseract availability: {e}")
            return False

    def _get_tesseract_version(self) -> str:
        """Возвращает версию Tesseract."""
        try:
            return pytesseract.get_tesseract_version().public
        except Exception:
            return "unknown"

    def is_available(self) -> bool:
        """Возвращает флаг доступности библиотеки OCR."""
        return self._available

    def detect_script(self, image: np.ndarray) -> Dict[str, Any]:
        try:
            self._ensure_available()
            self._validate_image(image)

            if image.ndim == 2:
                rgb = cv2.cvtColor(image, cv2.COLOR_GRAY2RGB)
            elif image.shape[2] == 4:
                rgb = cv2.cvtColor(image, cv2.COLOR_BGRA2RGB)
            else:
                rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)

            raw = pytesseract.image_to_osd(rgb, config="--psm 0")
            parsed = _parse_osd_output(raw)
            logger.debug(
                "OCR OSD detected script=%s script_confidence=%s",
                parsed.get("script"),
                parsed.get("script_confidence"),
            )
            return parsed
        except (TesseractNotAvailableError, InvalidImageError) as e:
            logger.error(f"OCR OSD validation error: {e}")
            return {"error": str(e)}
        except TesseractError as e:
            logger.error(f"Tesseract OSD error: {e}")
            return {"error": f"OSD failed: {e}"}
        except Exception as e:
            logger.error(f"Unexpected OCR OSD error: {e}", exc_info=True)
            return {"error": f"Unexpected error: {e}"}

    def detect_language_hint(
        self,
        image: np.ndarray,
        *,
        fallback: str = "eng",
    ) -> Tuple[str, Dict[str, Any]]:
        osd = self.detect_script(image)
        if "error" in osd:
            return fallback, dict(osd)

        available_languages = get_tesseract_languages(self._tesseract_cmd)
        detected_language = _map_osd_script_to_language(
            str(osd.get("script", "") or ""),
            available_languages,
            fallback=fallback,
        )
        payload = dict(osd)
        payload["language"] = detected_language
        return detected_language, payload

    def _validate_image(self, image: np.ndarray) -> None:
        """
        Валидирует входное изображение.

        Args:
            image: Изображение для проверки.

        Raises:
            InvalidImageError: Если изображение некорректно.
        """
        if image is None:
            raise InvalidImageError("Image is None")

        if not isinstance(image, np.ndarray):
            raise InvalidImageError(f"Image must be numpy array, got {type(image)}")

        if image.size == 0:
            raise InvalidImageError("Image is empty (size = 0)")

        if len(image.shape) < 2:
            raise InvalidImageError(f"Image must be 2D or 3D, got shape {image.shape}")

        height, width = image.shape[:2]
        if height < 10 or width < 10:
            raise InvalidImageError(
                f"Image too small for OCR: {width}x{height} (minimum 10x10)"
            )

    def _ensure_available(self) -> None:
        """
        Проверяет доступность OCR перед выполнением операций.

        Raises:
            TesseractNotAvailableError: Если Tesseract недоступен.
        """
        if not self._available:
            raise TesseractNotAvailableError(
                "Tesseract is not available. Please install Tesseract OCR and/or pytesseract module."
            )

    def recognize_text(
        self,
        image: np.ndarray,
        lang: str = "eng",
        config: Optional[str] = None,
    ) -> Tuple[str, Dict[str, Any]]:
        """
        Распознает текст на изображении.

        Args:
            image: Изображение (BGR).
            lang: Язык распознавания (например, 'eng', 'rus', 'eng+rus').

        Returns:
            Tuple[str, Dict]: Распознанный текст и дополнительные данные.
            В случае ошибки возвращает ("", {"error": "..."})
        """
        try:
            self._ensure_available()
            self._validate_image(image)

            if image.ndim == 2:
                rgb = cv2.cvtColor(image, cv2.COLOR_GRAY2RGB)
            elif image.shape[2] == 4:
                rgb = cv2.cvtColor(image, cv2.COLOR_BGRA2RGB)
            else:
                rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)

            # Распознавание строки
            text = pytesseract.image_to_string(rgb, lang=lang, config=(config or ""))

            logger.debug(f"OCR completed: {len(text)} chars, language={lang}")
            return text.strip(), {}

        except (TesseractNotAvailableError, InvalidImageError) as e:
            logger.error(f"OCR validation error: {e}")
            return "", {"error": str(e)}
        except TesseractError as e:
            logger.error(f"Tesseract recognition error (lang={lang}): {e}")
            return "", {"error": f"Recognition failed: {e}"}
        except Exception as e:
            logger.error(f"Unexpected OCR error: {e}", exc_info=True)
            return "", {"error": f"Unexpected error: {e}"}

    def get_data(
        self,
        image: np.ndarray,
        lang: str = "eng",
        config: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Получает детальные данные о тексте (слова, координаты, уверенность).

        Args:
            image: Изображение (BGR).
            lang: Язык распознавания.

        Returns:
            Dict: Результат pytesseract.image_to_data (dict) или {"error": "..."} при ошибке.
        """
        try:
            self._ensure_available()
            self._validate_image(image)

            if image.ndim == 2:
                rgb = cv2.cvtColor(image, cv2.COLOR_GRAY2RGB)
            elif image.shape[2] == 4:
                rgb = cv2.cvtColor(image, cv2.COLOR_BGRA2RGB)
            else:
                rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)

            # Output type dict возвращает словарь со списками значений
            data = pytesseract.image_to_data(
                rgb,
                lang=lang,
                config=(config or ""),
                output_type=pytesseract.Output.DICT,
            )

            logger.debug(
                f"OCR data extracted: {len(data.get('text', []))} entries, language={lang}"
            )
            return data

        except (TesseractNotAvailableError, InvalidImageError) as e:
            logger.error(f"OCR data validation error: {e}")
            return {"error": str(e)}
        except TesseractError as e:
            logger.error(f"Tesseract data extraction error (lang={lang}): {e}")
            return {"error": f"Data extraction failed: {e}"}
        except Exception as e:
            logger.error(f"Unexpected OCR data error: {e}", exc_info=True)
            return {"error": f"Unexpected error: {e}"}


def get_tesseract_languages(tesseract_cmd: Optional[str] = None) -> List[str]:
    """
    Возвращает список доступных языков tesseract.

    Args:
        tesseract_cmd: Путь к tesseract.exe (опционально).

    Returns:
        Список кодов языков (например, ['eng', 'rus', 'deu']) или пустой список при ошибке.
    """
    if pytesseract is None:
        logger.warning("Cannot get Tesseract languages: pytesseract not installed")
        return []

    if tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = tesseract_cmd

    try:
        languages = pytesseract.get_languages()
        logger.debug(f"Available Tesseract languages: {languages}")
        return languages
    except TesseractNotFoundError:
        logger.error(
            f"Tesseract not found at: {pytesseract.pytesseract.tesseract_cmd or 'default (PATH)'}"
        )
        return []
    except Exception as e:
        logger.error(f"Error getting Tesseract languages: {e}")
        return []
