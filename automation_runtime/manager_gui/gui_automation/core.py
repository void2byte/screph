import json
import logging
import os
import time
from pathlib import Path
from typing import Optional, Tuple, Dict, Any, List

import numpy as np
from PIL import Image

from .recorded_capture import create_screen_capture
from vision.recognition import TemplateRecognizer
from vision.text_recognition import TextRecognizer
logger = logging.getLogger("BotAutomation")

BBox = Tuple[int, int, int, int]


class GuiBotController:
    def __init__(
        self,
        template_config: Optional[Dict[str, Any]] = None,
        ocr_lang: str = "eng",
        tesseract_cmd: Optional[str] = None,
    ):
        self._template_config = template_config or {}
        self._screen_capture = create_screen_capture(self._template_config)
        self._template_recognizer = TemplateRecognizer(self._template_config)
        resolved_tesseract_cmd = self._resolve_tesseract_cmd(tesseract_cmd)
        self._text_recognizer = TextRecognizer(resolved_tesseract_cmd)
        self._ocr_lang = ocr_lang

    @staticmethod
    def _resolve_tesseract_cmd(tesseract_cmd: Optional[str]) -> Optional[str]:
        if tesseract_cmd:
            return tesseract_cmd
        for env_key in ("TESSERACT_CMD", "TESSERACT_PATH", "OCR_TESSERACT_PATH"):
            env_value = os.environ.get(env_key, "").strip()
            if env_value and Path(env_value).exists():
                return env_value
        candidates = [
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        ]
        for candidate in candidates:
            if Path(candidate).exists():
                return candidate
        return None

    def find_image(
        self,
        template_name: str,
        region: Optional[BBox] = None,
        threshold: Optional[float] = None,
    ) -> Optional[BBox]:
        return self._template_recognizer.find_template(
            template_name, region=region, threshold=threshold
        )

    def wait_for_image(
        self,
        template_name: str,
        timeout: float = 10.0,
        interval: float = 0.5,
        region: Optional[BBox] = None,
        threshold: Optional[float] = None,
    ) -> Optional[BBox]:
        end_time = time.time() + timeout
        while time.time() < end_time:
            bbox = self.find_image(template_name, region=region, threshold=threshold)
            if bbox:
                return bbox
            time.sleep(interval)
        return None

    def _find_text_candidates(
        self,
        text: str,
        region: Optional[BBox],
        lang: Optional[str],
        case_sensitive: bool,
        exact_match: bool,
    ) -> List[BBox]:
        effective_lang = lang or self._ocr_lang
        screenshot = self._screen_capture.capture_screen_numpy(region)
        if screenshot is None:
            return []
        data = self._text_recognizer.get_data(screenshot, lang=effective_lang)
        if not isinstance(data, dict):
            return []
        required_keys = {"text", "left", "top", "width", "height"}
        if not required_keys.issubset(set(data.keys())):
            return []
        query = text if case_sensitive else text.lower()
        results: List[BBox] = []
        for i, word in enumerate(data["text"]):
            if not word:
                continue
            candidate = word if case_sensitive else word.lower()
            if exact_match:
                matched = candidate == query
            else:
                matched = query in candidate
            if not matched:
                continue
            left = int(data["left"][i])
            top = int(data["top"][i])
            width = int(data["width"][i])
            height = int(data["height"][i])
            if region:
                left += region[0]
                top += region[1]
            right = left + max(1, width)
            bottom = top + max(1, height)
            results.append((left, top, right, bottom))
        return results

    def find_text(
        self,
        text: str,
        region: Optional[BBox] = None,
        lang: Optional[str] = None,
        case_sensitive: bool = False,
        exact_match: bool = False,
    ) -> Optional[BBox]:
        candidates = self._find_text_candidates(
            text=text,
            region=region,
            lang=lang,
            case_sensitive=case_sensitive,
            exact_match=exact_match,
        )
        if not candidates:
            return None
        return candidates[0]

    def wait_for_text(
        self,
        text: str,
        timeout: float = 10.0,
        interval: float = 0.5,
        region: Optional[BBox] = None,
        lang: Optional[str] = None,
        case_sensitive: bool = False,
        exact_match: bool = False,
    ) -> Optional[BBox]:
        end_time = time.time() + timeout
        while time.time() < end_time:
            bbox = self.find_text(
                text=text,
                region=region,
                lang=lang,
                case_sensitive=case_sensitive,
                exact_match=exact_match,
            )
            if bbox:
                return bbox
            time.sleep(interval)
        return None

    def read_text_region(
        self,
        region: Optional[BBox] = None,
        lang: Optional[str] = None,
    ) -> str:
        effective_lang = lang or self._ocr_lang
        screenshot = self._screen_capture.capture_screen_numpy(region)
        if screenshot is None:
            return ""
        text, _ = self._text_recognizer.recognize_text(screenshot, lang=effective_lang)
        return text


def _am_active() -> bool:
    return any(
        key in os.environ for key in ("AM_THRESHOLD", "AM_TIMEOUT", "AM_INTERVAL")
    )
def _am_log_error(message: str) -> None:
    if not _am_active():
        try:
            logger.error(message)
        except Exception:
            pass
        return
    try:
        print(f"ERROR: {message}", flush=True)
    except Exception:
        pass


def _emit_evt(data: Dict[str, Any]) -> None:
    if not _am_active():
        return
    try:
        text = "EVT " + json.dumps(data, ensure_ascii=False)
        print(text, flush=True)
    except (TypeError, ValueError):
        pass


def emit_screen(path: str, desc: str = "Экран") -> None:
    _emit_evt({"type": "screen", "path": path, "description": desc})


def emit_template(path: str, desc: str = "Шаблон") -> None:
    _emit_evt({"type": "template", "path": path, "description": desc})


def emit_text_search(text: str, desc: str = "Поиск текста") -> None:
    """Отправляет искомый текст для отображения в менеджере."""
    _emit_evt({"type": "text_search", "text": text, "description": desc})


def emit_match(confidence: float, x: int, y: int, w: int, h: int) -> None:
    _emit_evt(
        {
            "type": "match",
            "confidence": float(confidence),
            "x": int(x),
            "y": int(y),
            "w": int(w),
            "h": int(h),
        }
    )


def emit_progress(current: int, total: int, label: str = "") -> None:
    _emit_evt(
        {
            "type": "progress",
            "current": int(current),
            "total": int(total),
            "label": str(label),
        }
    )


def emit_step(message: str) -> None:
    _emit_evt({"type": "step", "message": str(message)})


def _env_bool(name: str, default: bool) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    val = os.getenv(name)
    if val is None:
        return default
    try:
        return int(val)
    except Exception:
        return default


def _env_str(name: str, default: str) -> str:
    val = os.getenv(name)
    if val is None:
        return default
    val = val.strip()
    return val if val else default


def _save_debug_image(
    image: np.ndarray,
    prefix: str,
    out_dir: Optional[Path] = None,
) -> Optional[Path]:
    if image is None or getattr(image, "size", 0) == 0:
        _am_log_error(f"Пустое изображение для сохранения ({prefix})")
        return None
    if out_dir is None:
        out_dir = Path("am_outputs")
    out_dir.mkdir(parents=True, exist_ok=True)
    fmt = _env_str("AM_IMAGE_FORMAT", "PNG").upper()
    timestamp = int(time.time() * 1000)
    extension = "jpg" if fmt == "JPEG" else fmt.lower()
    filename = f"{prefix}_{timestamp}.{extension}"
    full_path = out_dir / filename
    try:
        strip_alpha = _env_bool("AM_IMAGE_STRIP_ALPHA", True)
        if image.ndim == 3 and image.shape[2] == 4:
            if strip_alpha or fmt == "JPEG":
                rgb = image[:, :, :3]
                pil_img = Image.fromarray(rgb, mode="RGB")
            else:
                pil_img = Image.fromarray(image, mode="RGBA")
        elif image.ndim == 3 and image.shape[2] == 3:
            pil_img = Image.fromarray(image, mode="RGB")
        else:
            pil_img = Image.fromarray(image)
        save_kwargs: dict[str, object] = {}
        if fmt == "PNG":
            save_kwargs["optimize"] = _env_bool("AM_IMAGE_OPTIMIZE", True)
            save_kwargs["compress_level"] = _env_int("AM_IMAGE_COMPRESS_LEVEL", 9)
        elif fmt == "JPEG":
            save_kwargs["optimize"] = _env_bool("AM_IMAGE_OPTIMIZE", True)
            save_kwargs["quality"] = _env_int("AM_IMAGE_QUALITY", 90)
            subsampling = os.getenv("AM_IMAGE_SUBSAMPLING")
            if subsampling is not None and subsampling.strip():
                try:
                    save_kwargs["subsampling"] = int(subsampling)
                except Exception:
                    pass
        pil_img.save(full_path, format=fmt, **save_kwargs)
        return full_path
    except (ValueError, OSError):
        _am_log_error(f"Не удалось сохранить изображение ({prefix}) в {full_path}")
        return None


def _emit_template_for(bot: GuiBotController, template_name: str) -> None:
    if not _am_active():
        return
    template = bot._template_recognizer.templates.get(template_name)
    if not template:
        _am_log_error(f"Шаблон не найден: {template_name}")
        return
    path = template.get("path")
    if not path:
        _am_log_error(f"Шаблон без пути к файлу: {template_name}")
        return
    emit_template(str(path), desc=f"Шаблон: {template_name}")


def _emit_screen_snapshot(bot: GuiBotController, desc: str) -> None:
    if not _am_active():
        return
    capture_source = getattr(bot._template_recognizer, "screen_capture", None)
    if capture_source is not None and hasattr(capture_source, "capture_screen_numpy"):
        screenshot = capture_source.capture_screen_numpy(None)
    else:
        screenshot = bot._screen_capture.capture_screen_numpy(None)
    if screenshot is None:
        _am_log_error(f"Не удалось захватить скриншот для EVT screen: {desc}")
        return
    if getattr(screenshot, "size", 0) == 0:
        _am_log_error(f"Пустой скриншот для EVT screen: {desc}")
        return
    saved = _save_debug_image(screenshot, "screen")
    if saved:
        emit_screen(str(saved), desc=desc)
    else:
        _am_log_error(f"Не удалось подготовить файл скриншота для EVT screen: {desc}")


def wait_for_text_change(
    bot: GuiBotController,
    region: Tuple[int, int, int, int],
    initial_text: str,
    timeout: float = 30.0,
    interval: float = 1.0,
    lang: Optional[str] = None,
) -> Optional[str]:
    x, y, w, h = region
    bbox = (x, y, x + w, y + h)
    step_label = "Ожидание изменения текста"
    emit_step(step_label)
    emit_progress(0, 1, step_label)
    text_recognizer = getattr(bot, "_text_recognizer", None)
    if not text_recognizer or not text_recognizer.is_available():
        emit_progress(1, 1, f"{step_label} (OCR недоступен)")
        return None
    end_time = time.time() + timeout
    last_text = initial_text
    candidate_text = ""
    candidate_count = 0
    while time.time() < end_time:
        screenshot = bot._screen_capture.capture_screen_numpy(bbox)  # type: ignore[attr-defined]
        if screenshot is None:
            time.sleep(interval)
            continue
        data = bot._text_recognizer.get_data(screenshot, lang=lang or bot._ocr_lang)  # type: ignore[attr-defined]
        if isinstance(data, dict) and "text" in data:
            all_text = " ".join(t for t in data["text"] if t)
            cleaned = all_text.strip()
            if cleaned and cleaned != last_text:
                if cleaned == candidate_text:
                    candidate_count += 1
                else:
                    candidate_text = cleaned
                    candidate_count = 1
                if candidate_count >= 3:
                    emit_progress(1, 1, f"{step_label}: '{last_text}' → '{cleaned}'")
                    return cleaned
            else:
                candidate_text = ""
                candidate_count = 0
        time.sleep(interval)
    emit_progress(1, 1, f"{step_label} (таймаут)")
    return None


def wait_until_gone_image(
    bot: GuiBotController,
    template_name: str,
    timeout: float = 10.0,
    interval: float = 0.5,
    threshold: Optional[float] = None,
    desc: str = "",
) -> bool:
    _emit_template_for(bot, template_name)
    end_time = time.time() + timeout
    step_label = desc or f"Ожидание исчезновения '{template_name}'"
    emit_step(step_label)
    emit_progress(0, 1, step_label)
    while time.time() < end_time:
        bbox = bot.find_image(template_name, threshold=threshold)
        if not bbox:
            emit_progress(1, 1, f"{step_label} (исчез)")
            return True
        time.sleep(interval)
    emit_progress(1, 1, f"{step_label} (таймаут)")
    return False


def ensure_text_contains(
    bot: GuiBotController,
    region: Tuple[int, int, int, int],
    expected_substring: str,
    timeout: float = 30.0,
    interval: float = 1.0,
    lang: Optional[str] = None,
    desc: str = "",
) -> Optional[str]:
    x, y, w, h = region
    bbox = (x, y, x + w, y + h)
    step_label = desc or f"Ожидание текста, содержащего '{expected_substring}'"
    emit_step(step_label)
    emit_progress(0, 1, step_label)
    text_recognizer = getattr(bot, "_text_recognizer", None)
    if not text_recognizer or not text_recognizer.is_available():
        emit_progress(1, 1, f"{step_label} (OCR недоступен)")
        return None
    end_time = time.time() + timeout
    while time.time() < end_time:
        screenshot = bot._screen_capture.capture_screen_numpy(bbox)  # type: ignore[attr-defined]
        if screenshot is None:
            time.sleep(interval)
            continue
        data = bot._text_recognizer.get_data(screenshot, lang=lang or bot._ocr_lang)  # type: ignore[attr-defined]
        if isinstance(data, dict) and "text" in data:
            all_text = " ".join(t for t in data["text"] if t)
            cleaned = all_text.strip()
            if cleaned and expected_substring in cleaned:
                emit_progress(1, 1, f"{step_label}: '{cleaned}'")
                return cleaned
        time.sleep(interval)
    emit_progress(1, 1, f"{step_label} (таймаут)")
    return None


def find_all_images(
    bot: GuiBotController,
    template_name: str,
    region: Optional[BBox] = None,
    threshold: Optional[float] = None,
    max_count: int = 100,
) -> List[BBox]:
    """
    Находит ВСЕ совпадения шаблона на экране.
    
    Args:
        bot: Контроллер GuiBotController
        template_name: Имя шаблона
        region: Область поиска
        threshold: Порог совпадения
        max_count: Максимальное количество результатов
    
    Returns:
        Список bounding box найденных элементов
    """
    import cv2
    
    _emit_template_for(bot, template_name)
    
    screenshot = bot._screen_capture.capture_screen_numpy(region)
    if screenshot is None:
        _am_log_error(f"Не удалось сделать скриншот для поиска шаблона '{template_name}'")
        return []
    if getattr(screenshot, "size", 0) == 0:
        _am_log_error(f"Пустой скриншот для поиска шаблона '{template_name}'")
        return []
    
    template_data = bot._template_recognizer.templates.get(template_name)
    if not template_data:
        _am_log_error(f"Шаблон не найден в памяти распознавателя: '{template_name}'")
        return []
    
    template_image = template_data.get("image")
    if template_image is None:
        _am_log_error(f"Шаблон '{template_name}' имеет пустое изображение")
        return []
    if getattr(template_image, "size", 0) == 0:
        _am_log_error(f"Шаблон '{template_name}' имеет пустые данные изображения")
        return []
    
    if threshold is None:
        threshold = bot._template_config.get("threshold", 0.6)
    
    # Конвертация в grayscale для matchTemplate
    if len(screenshot.shape) == 3:
        gray_screen = cv2.cvtColor(screenshot, cv2.COLOR_RGB2GRAY)
    else:
        gray_screen = screenshot
    
    if len(template_image.shape) == 3:
        gray_template = cv2.cvtColor(template_image, cv2.COLOR_RGB2GRAY)
    else:
        gray_template = template_image
    
    try:
        th, tw = gray_template.shape[:2]
        result = cv2.matchTemplate(gray_screen, gray_template, cv2.TM_CCOEFF_NORMED)
    except Exception as e:
        _am_log_error(f"Ошибка matchTemplate для '{template_name}': {e}")
        return []
    
    results: List[BBox] = []
    result_copy = result.copy()
    
    for _ in range(max_count):
        min_val, max_val, min_loc, max_loc = cv2.minMaxLoc(result_copy)
        if max_val < threshold:
            break
        
        x, y = max_loc
        # Смещение если был указан region
        offset_x = region[0] if region else 0
        offset_y = region[1] if region else 0
        
        bbox: BBox = (offset_x + x, offset_y + y, offset_x + x + tw, offset_y + y + th)
        results.append(bbox)
        
        # Подавляем область вокруг найденного совпадения
        cv2.rectangle(
            result_copy,
            (max(0, x - tw // 2), max(0, y - th // 2)),
            (min(result_copy.shape[1], x + tw // 2), min(result_copy.shape[0], y + th // 2)),
            0,
            -1,
        )
    
    return results


def wait_for_any_image(
    bot: GuiBotController,
    templates: List[str],
    timeout: float = 10.0,
    interval: float = 0.5,
    region: Optional[BBox] = None,
    threshold: Optional[float] = None,
    desc: str = "",
) -> Optional[str]:
    """
    Ожидает появления ЛЮБОГО из указанных шаблонов.
    
    Args:
        bot: Контроллер GuiBotController
        templates: Список имён шаблонов
        timeout: Максимальное время ожидания
        interval: Пауза между попытками
        region: Область поиска
        threshold: Порог совпадения
        desc: Описание шага
    
    Returns:
        Имя найденного шаблона или None если ни один не найден
    """
    # Отображаем первый шаблон ДО начала поиска
    if templates:
        _emit_template_for(bot, templates[0])
    
    end_time = time.time() + timeout
    step_label = desc or f"Ожидание одного из: {', '.join(templates)}"
    emit_step(step_label)
    emit_progress(0, 1, step_label)
    
    while time.time() < end_time:
        for template_name in templates:
            bbox = bot.find_image(template_name, region=region, threshold=threshold)
            if bbox:
                x1, y1, x2, y2 = bbox
                _emit_template_for(bot, template_name)
                _emit_screen_snapshot(bot, desc=f"Найден: {template_name}")
                emit_match(1.0, x1, y1, x2 - x1, y2 - y1)
                emit_progress(1, 1, f"{step_label}: найден '{template_name}'")
                return template_name
        time.sleep(interval)
    
    emit_progress(1, 1, f"{step_label} (таймаут)")
    return None


def wait_for_all_images(
    bot: GuiBotController,
    templates: List[str],
    timeout: float = 10.0,
    interval: float = 0.5,
    region: Optional[BBox] = None,
    threshold: Optional[float] = None,
    desc: str = "",
) -> bool:
    """
    Ожидает появления ВСЕХ указанных шаблонов.
    
    Args:
        bot: Контроллер GuiBotController
        templates: Список имён шаблонов
        timeout: Максимальное время ожидания
        interval: Пауза между попытками
        region: Область поиска
        threshold: Порог совпадения
        desc: Описание шага
    
    Returns:
        True если все шаблоны найдены, иначе False
    """
    # Отправляем первый шаблон для превью
    if templates:
        _emit_template_for(bot, templates[0])
    
    end_time = time.time() + timeout
    step_label = desc or f"Ожидание всех: {', '.join(templates)}"
    emit_step(step_label)
    emit_progress(0, len(templates), step_label)
    
    found_templates: set = set()
    
    while time.time() < end_time:
        for template_name in templates:
            if template_name in found_templates:
                continue
            bbox = bot.find_image(template_name, region=region, threshold=threshold)
            if bbox:
                found_templates.add(template_name)
                emit_progress(len(found_templates), len(templates), 
                             f"{step_label}: найден '{template_name}'")
        
        if len(found_templates) == len(templates):
            emit_progress(len(templates), len(templates), f"{step_label}: все найдены")
            return True
        
        time.sleep(interval)
    
    missing = set(templates) - found_templates
    emit_progress(len(found_templates), len(templates), 
                 f"{step_label} (не найдены: {', '.join(missing)})")
    return False


_default_controller: Optional[GuiBotController] = None
_default_project_path: Optional[str] = None


def get_default_controller(
    project_path: Optional[str] = None,
    reset: bool = False,
) -> GuiBotController:
    """
    Возвращает глобальный контроллер GuiBotController.
    
    Args:
        project_path: Путь к проекту для инициализации. Если указан,
                     контроллер будет загружен из проекта.
        reset: Если True, пересоздаёт контроллер даже если он уже существует.
    
    Returns:
        Глобальный экземпляр GuiBotController
    """
    global _default_controller, _default_project_path
    
    # Если запрошен reset или сменился проект
    if reset or (project_path and project_path != _default_project_path):
        _default_controller = None
        _default_project_path = project_path
    
    if _default_controller is None:
        if project_path:
            from .projects import load_project
            _default_controller, _ = load_project(project_path)
        else:
            _default_controller = GuiBotController()
    
    return _default_controller


def set_default_controller(controller: GuiBotController) -> None:
    """
    Устанавливает глобальный контроллер GuiBotController.
    
    Используется load_project для установки контроллера с уже
    зарегистрированными шаблонами как default.
    
    Args:
        controller: Контроллер для установки как default
    """
    global _default_controller
    _default_controller = controller



def find_image_on_screen(
    template_name: str,
    region: Optional[BBox] = None,
    threshold: Optional[float] = None,
) -> Optional[BBox]:
    controller = get_default_controller()
    _emit_template_for(controller, template_name)
    return controller.find_image(template_name, region=region, threshold=threshold)


def wait_for_image_on_screen(
    template_name: str,
    timeout: float = 10.0,
    interval: float = 0.5,
    region: Optional[BBox] = None,
    threshold: Optional[float] = None,
) -> Optional[BBox]:
    controller = get_default_controller()
    # Отправляем шаблон для отображения в менеджере
    _emit_template_for(controller, template_name)
    return controller.wait_for_image(
        template_name,
        timeout=timeout,
        interval=interval,
        region=region,
        threshold=threshold,
    )


def find_text_on_screen(
    text: str,
    region: Optional[BBox] = None,
    lang: Optional[str] = None,
    case_sensitive: bool = False,
    exact_match: bool = False,
) -> Optional[BBox]:
    controller = get_default_controller()
    emit_text_search(text, f"Поиск: {text}")
    return controller.find_text(
        text=text,
        region=region,
        lang=lang,
        case_sensitive=case_sensitive,
        exact_match=exact_match,
    )


def wait_for_text_on_screen(
    text: str,
    timeout: float = 10.0,
    interval: float = 0.5,
    region: Optional[BBox] = None,
    lang: Optional[str] = None,
    case_sensitive: bool = False,
    exact_match: bool = False,
) -> Optional[BBox]:
    controller = get_default_controller()
    emit_text_search(text, f"Ожидание: {text}")
    return controller.wait_for_text(
        text=text,
        timeout=timeout,
        interval=interval,
        region=region,
        lang=lang,
        case_sensitive=case_sensitive,
        exact_match=exact_match,
    )
