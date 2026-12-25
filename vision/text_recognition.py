"""
Module for text recognition (OCR) using Tesseract.
"""

import logging
import csv
import io
import math
import re
import subprocess
import threading
from contextlib import contextmanager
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

DEFAULT_OCR_TIMEOUT_SEC = 30.0
TESSERACT_PROBE_TIMEOUT_SEC = 5.0
_tesseract_lock = threading.RLock()


@contextmanager
def _tesseract_command(command: str):
    """Bind the SDK's process-global executable for exactly one serialized call."""
    with _tesseract_lock:
        previous = pytesseract.pytesseract.tesseract_cmd
        pytesseract.pytesseract.tesseract_cmd = command
        try:
            yield
        finally:
            pytesseract.pytesseract.tesseract_cmd = previous


def _probe_tesseract(command: str, argument: str) -> str:
    result = subprocess.run(
        [command, argument], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
        timeout=TESSERACT_PROBE_TIMEOUT_SEC,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=True,
    )
    return result.stdout


def _parse_tesseract_tsv(payload: str) -> Dict[str, Any]:
    reader = csv.DictReader(io.StringIO(payload), delimiter="\t", quoting=csv.QUOTE_NONE)
    integer_columns = (
        "level", "page_num", "block_num", "par_num", "line_num", "word_num",
        "left", "top", "width", "height",
    )
    columns = (*integer_columns, "conf", "text")
    if tuple(reader.fieldnames or ()) != columns:
        raise OCRError("Tesseract returned an invalid TSV header")
    data = {column: [] for column in columns}
    for row in reader:
        if None in row or any(row[column] is None for column in columns):
            raise OCRError("Tesseract returned an invalid TSV row")
        for column in integer_columns:
            data[column].append(int(row[column]))
        data["conf"].append(float(row["conf"]))
        data["text"].append(row["text"])
    return data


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
    """Base exception for OCR errors."""

    pass


class TesseractNotAvailableError(OCRError):
    """Tesseract is not installed or not available."""

    pass


class InvalidImageError(OCRError):
    """Invalid image for OCR."""

    pass


class TextRecognizer:
    """
    Class for recognizing text in images.

    Handles errors:
    - Missing Tesseract
    - Invalid images
    - Recognition errors
    """

    def __init__(
        self, tesseract_cmd: Optional[str] = None, *,
        timeout_sec: float = DEFAULT_OCR_TIMEOUT_SEC,
    ):
        """
        Initialization of the recognizer.

        Args:
            tesseract_cmd: Path to the tesseract.exe executable.
                           If None, recognition is unavailable until a source is
                           explicitly chosen in the "Dependencies" section or OCR settings.

        Raises:
            TesseractNotAvailableError: If pytesseract is not installed or Tesseract is unavailable.
        """
        self.timeout_sec = float(timeout_sec)
        if not math.isfinite(self.timeout_sec) or self.timeout_sec <= 0:
            raise ValueError("OCR timeout must be a positive finite number of seconds")
        self._tesseract_version = "unknown"
        if pytesseract is None:
            logger.error(
                "pytesseract module is unavailable in OCR runtime. "
                "Install or repair ocr.runtime in the \"Dependencies\" section."
            )
            self._available = False
            self._tesseract_cmd = None
            return

        tesseract_cmd = (tesseract_cmd or "").strip() or None
        if not tesseract_cmd:
            logger.error(
                "Tesseract executable path is not configured. Select OCR runtime "
                "source in the \"Dependencies\" section or set cv.ocr.tesseract_path."
            )
            self._available = False
            self._tesseract_cmd = None
            return

        self._tesseract_cmd = tesseract_cmd

        # Check whether Tesseract is available
        self._available = self._check_tesseract_availability()

        if self._available:
            logger.debug(
                f"TextRecognizer initialized successfully. Tesseract: {self._tesseract_version}"
            )
        else:
            logger.warning("TextRecognizer initialized but Tesseract is not available")

    @property
    def engine_version(self) -> str:
        return self._tesseract_version

    def _check_tesseract_availability(self) -> bool:
        """Checks whether Tesseract is available."""
        try:
            output = _probe_tesseract(self._tesseract_cmd, "--version")
            match = re.match(r"tesseract\s+(\S+)", output.strip(), flags=re.IGNORECASE)
            if match is None:
                raise OCRError("Configured executable did not report a Tesseract version")
            self._tesseract_version = match.group(1)
            return True
        except TesseractNotFoundError:
            logger.error(
                f"Tesseract executable not found. "
                f"Path: {self._tesseract_cmd}"
            )
            return False
        except Exception as e:
            logger.error(f"Error checking Tesseract availability: {e}")
            return False

    def is_available(self) -> bool:
        """Returns the OCR library availability flag."""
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

            with _tesseract_command(self._tesseract_cmd):
                raw = pytesseract.image_to_osd(
                    rgb, config="--psm 0", timeout=self.timeout_sec,
                )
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
        Validates the input image.

        Args:
            image: Image to check.

        Raises:
            InvalidImageError: If the image is invalid.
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
        Checks that OCR is available before performing operations.

        Raises:
            TesseractNotAvailableError: If Tesseract is unavailable.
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
        Recognizes text in an image.

        Args:
            image: Image (BGR).
            lang: Recognition language (for example, 'eng', 'rus', 'eng+rus').

        Returns:
            Tuple[str, Dict]: Recognized text and additional data.
            On error returns ("", {"error": "..."})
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

            # Line recognition
            with _tesseract_command(self._tesseract_cmd):
                text = pytesseract.image_to_string(
                    rgb, lang=lang, config=(config or ""), timeout=self.timeout_sec,
                )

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
        *,
        timeout_sec: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Gets detailed text data (words, coordinates, confidence).

        Args:
            image: Image (BGR).
            lang: Recognition language.

        Returns:
            Dict: Result of pytesseract.image_to_data (dict) or {"error": "..."} on error.
        """
        timeout = self.timeout_sec if timeout_sec is None else float(timeout_sec)
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("OCR timeout must be a positive finite number of seconds")
        try:
            self._ensure_available()
            self._validate_image(image)

            if image.ndim == 2:
                rgb = cv2.cvtColor(image, cv2.COLOR_GRAY2RGB)
            elif image.shape[2] == 4:
                rgb = cv2.cvtColor(image, cv2.COLOR_BGRA2RGB)
            else:
                rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)

            # The public low-level SDK call avoids image_to_data's unbounded
            # global version probe. Availability was checked with our own limit.
            with _tesseract_command(self._tesseract_cmd):
                payload = pytesseract.run_and_get_output(
                    rgb, extension="tsv", lang=lang,
                    config=f"-c tessedit_create_tsv=1 {config or ''}".strip(),
                    timeout=timeout,
                )
            data = _parse_tesseract_tsv(payload)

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
    Returns the list of available tesseract languages.

    Args:
        tesseract_cmd: Path to tesseract.exe (optional).

    Returns:
        List of language codes (for example, ['eng', 'rus', 'deu']) or an empty list on error.
    """
    if pytesseract is None:
        logger.warning("Cannot get Tesseract languages: pytesseract not installed")
        return []

    if not tesseract_cmd:
        logger.warning("Cannot get Tesseract languages without an explicit executable")
        return []

    try:
        output = _probe_tesseract(tesseract_cmd, "--list-langs")
        languages = [
            line.strip() for line in output.splitlines()
            if re.fullmatch(r"[A-Za-z0-9_./-]+", line.strip())
        ]
        logger.debug(f"Available Tesseract languages: {languages}")
        return languages
    except TesseractNotFoundError:
        logger.error(
            f"Tesseract not found at: {tesseract_cmd}"
        )
        return []
    except Exception as e:
        logger.error(f"Error getting Tesseract languages: {e}")
        return []
