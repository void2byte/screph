import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Optional, Tuple, Dict, Any, List, Mapping

import numpy as np
import cv2
from PIL import Image

from screph_input.actuation import (
    ActuationMode,
    GuiActuationRecord,
    GuiActuator,
    RecordingGuiActuator,
    create_gui_actuator,
    common_input_actuation_config,
)
from .events import GuiRuntimeEventEnvelope, GuiRuntimeEventError
from screph_input.control_state import GuiControlStateReader
from .recorded_capture import (
    RecordedCaptureError,
    RecordedCaptureStatus,
    RecordedSourceState,
    create_screen_capture,
)
from screph_input.session import (
    GuiAutomationSession,
    GuiAutomationCleanupError,
    GuiFramePacket,
)
from vision.recognition import TemplateMatch, TemplateRecognizer
from vision.text_recognition import OCRError, TextRecognizer
from screph_process.messages import translate

logger = logging.getLogger("BotAutomation")

BBox = Tuple[int, int, int, int]
DEFAULT_MULTI_CLICK_INTERVAL = 0.18
_GUI_EVENT_LOCK = threading.Lock()
_GUI_EVENT_IDENTITY: tuple[str, str] | None = None
_GUI_EVENT_SEQUENCE = 0


class GuiBotController:
    def __init__(
        self,
        template_config: Optional[Dict[str, Any]] = None,
        ocr_lang: Optional[str] = None,
        tesseract_cmd: Optional[str] = None,
        *,
        screen_capture: Optional[Any] = None,
        actuator: Optional[GuiActuator] = None,
    ):
        self._template_config = template_config or {}
        raw_project_diagnostics = self._template_config.get("project_diagnostics")
        self._project_diagnostics = (
            dict(raw_project_diagnostics)
            if isinstance(raw_project_diagnostics, Mapping)
            else {}
        )
        self._close_lock = threading.Lock()
        self._closed = False
        self._cleanup_pending = None
        self._cleanup_in_progress = False
        self._source_terminal_event_emitted = False
        self._screen_capture = (
            create_screen_capture(self._template_config)
            if screen_capture is None
            else screen_capture
        )
        try:
            self._control_reader = GuiControlStateReader.from_environment()
            self._actuator = actuator or create_gui_actuator(self._template_config)
            self._session = GuiAutomationSession(
                self._screen_capture,
                session_id=os.getenv("AM_GUI_SESSION_ID") or None,
                owns_source=True,
                cancellation_probe=(
                    None
                    if self._control_reader is None
                    else self._control_reader.stop_requested
                ),
                on_cancel=self.close,
            )
            self._template_recognizer = TemplateRecognizer(
                self._template_config,
                screen_capture=self._screen_capture,
            )
            resolved_tesseract_cmd = self._resolve_tesseract_cmd(tesseract_cmd)
            self._text_recognizer = TextRecognizer(resolved_tesseract_cmd)
            # Automation Manager passes the language chosen in its window.
            self._ocr_lang = ocr_lang or os.getenv("AM_OCR_LANG", "").strip() or "eng"
            self._session.start_cancellation_monitor()
        except Exception as exc:
            self._close_after_failure(exc)
            raise

    def _close_after_failure(self, primary_error):
        try:
            self.close()
        except Exception as cleanup_error:
            primary_error.add_note("GUI automation cleanup remains incomplete; retry cleanup_owner.close().")
            primary_error.cleanup_owner = self
            primary_error.cleanup_error = cleanup_error

    def close(self) -> None:
        """Idempotently release the recognizer and the single capture source."""
        with self._close_lock:
            self._closed = True
            if self._cleanup_in_progress:
                raise GuiAutomationCleanupError(self, ())
            self._cleanup_in_progress = True
            if self._cleanup_pending is None:
                resources = (getattr(self, "_actuator", None),
                    getattr(self, "_template_recognizer", None), getattr(self, "_session", None),
                    getattr(self, "_screen_capture", None) if getattr(self, "_session", None) is None else None)
                self._cleanup_pending = {id(resource): resource for resource in resources if resource is not None}
        errors = []
        try:
            for identity, resource in tuple(self._cleanup_pending.items()):
                close = getattr(resource, "close", None)
                try:
                    if callable(close):
                        close()
                except Exception as exc:
                    errors.append(exc)
                else:
                    self._cleanup_pending.pop(identity)
            if errors:
                raise GuiAutomationCleanupError(self, errors) from errors[0]
        finally:
            with self._close_lock:
                self._cleanup_in_progress = False

    def __enter__(self):
        if self._closed:
            raise RuntimeError("GuiBotController is already closed")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_val is None:
            self.close()
        else:
            self._close_after_failure(exc_val)
        return False

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("GuiBotController is already closed")
        self._session.raise_if_cancelled()

    @property
    def session(self) -> GuiAutomationSession:
        return self._session

    @property
    def is_cancelled(self) -> bool:
        return self._session.is_cancelled

    @property
    def actuation_mode(self) -> ActuationMode:
        return self._actuator.mode

    @property
    def actuation_records(self) -> tuple[GuiActuationRecord, ...]:
        if isinstance(self._actuator, RecordingGuiActuator):
            return self._actuator.records
        return ()

    @property
    def project_diagnostics(self) -> Dict[str, Any]:
        """Return the validated GUI-project/asset projection, if attached."""

        return dict(self._project_diagnostics)

    def cancel(self) -> None:
        """Interrupt polling and forbid new GUI actions of this session."""
        self._session.cancel()

    def wait(self, seconds: float) -> None:
        """Cancellation-aware waiting for GUI polling."""
        self._ensure_open()
        self._session.wait(seconds)

    def capture_frame(
        self,
        region: Optional[BBox] = None,
    ) -> Optional[GuiFramePacket]:
        """Advance the session-owned source by exactly one frame."""
        self._ensure_open()
        try:
            packet = self._session.capture_frame(region)
        except RecordedCaptureError:
            self._emit_source_terminal_status()
            raise
        if packet is None:
            self._emit_source_terminal_status()
        return packet

    def _emit_source_terminal_status(self) -> None:
        if self._source_terminal_event_emitted:
            return
        status = getattr(self._screen_capture, "status", None)
        if not isinstance(status, RecordedCaptureStatus) or status.state not in {
            RecordedSourceState.EOF,
            RecordedSourceState.FAILED,
        }:
            return
        self._source_terminal_event_emitted = True
        payload = status.as_dict()
        payload["detail"] = str(payload.get("detail") or "")[:2000]
        _emit_evt({"type": "source_status", **payload})

    def add_template(self, name: str, image: Any) -> bool:
        """Register a GUI template through the public controller boundary."""
        self._ensure_open()
        return bool(self._template_recognizer.add_template(name, image))

    def get_template_metadata(self, name: str) -> Optional[Dict[str, Any]]:
        """Return a read-only projection of the template metadata."""
        template = self._template_recognizer.templates.get(name)
        return None if template is None else dict(template)

    def is_ocr_available(self) -> bool:
        return bool(self._text_recognizer.is_available())

    def _resolve_frame_region(
        self,
        frame: GuiFramePacket,
        requested_region: Optional[BBox],
    ) -> Optional[BBox]:
        if frame.session_id != self._session.session_id:
            raise ValueError("provided GuiFramePacket belongs to another session")
        if requested_region is None:
            return frame.region
        normalized = tuple(int(value) for value in requested_region)
        if frame.region != normalized:
            raise ValueError("provided GuiFramePacket was captured for another region")
        return frame.region

    @staticmethod
    def _ocr_image(image: np.ndarray) -> np.ndarray:
        """Translate the capture RGB/RGBA contract to the vision BGR/BGRA API."""
        if image.ndim == 3 and image.shape[2] == 3:
            return cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
        if image.ndim == 3 and image.shape[2] == 4:
            return cv2.cvtColor(image, cv2.COLOR_RGBA2BGRA)
        return image

    @staticmethod
    def _bbox_to_area(bbox: BBox) -> Tuple[int, int, int, int]:
        left, top, right, bottom = bbox
        width = max(1, right - left)
        height = max(1, bottom - top)
        return left, top, width, height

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
        *,
        frame: Optional[GuiFramePacket] = None,
    ) -> Optional[BBox]:
        match = self.find_image_match(
            template_name,
            region=region,
            threshold=threshold,
            frame=frame,
        )
        return None if match is None else match.bbox

    def find_image_match(
        self,
        template_name: str,
        region: Optional[BBox] = None,
        threshold: Optional[float] = None,
        *,
        frame: Optional[GuiFramePacket] = None,
    ) -> Optional[TemplateMatch]:
        """Return bbox and measured confidence from exactly one frame."""

        self._ensure_open()
        packet = frame or self.capture_frame(region)
        if packet is None:
            return None
        packet_region = self._resolve_frame_region(packet, region)
        return self._template_recognizer.find_template_match_in_image(
            template_name,
            packet.image,
            region=packet_region,
            threshold=threshold,
        )

    def find_all_images(
        self,
        template_name: str,
        region: Optional[BBox] = None,
        threshold: Optional[float] = None,
        max_results: int = 10,
        *,
        frame: Optional[GuiFramePacket] = None,
    ) -> List[BBox]:
        self._ensure_open()
        packet = frame or self.capture_frame(region)
        if packet is None:
            return []
        packet_region = self._resolve_frame_region(packet, region)
        return self._template_recognizer.find_all_templates_in_image(
            template_name,
            packet.image,
            region=packet_region,
            threshold=threshold,
            max_results=max_results,
        )

    def wait_for_image(
        self,
        template_name: str,
        timeout: float = 10.0,
        interval: float = 0.5,
        region: Optional[BBox] = None,
        threshold: Optional[float] = None,
    ) -> Optional[BBox]:
        self._ensure_open()
        end_time = time.monotonic() + timeout
        while time.monotonic() < end_time:
            bbox = self.find_image(template_name, region=region, threshold=threshold)
            if bbox:
                return bbox
            self.wait(interval)
        return None

    def click_image(
        self,
        template_name: str,
        button: str = "left",
        clicks: int = 1,
        interval: float = 0.0,
        pause_before: float = 0.1,
        pause_after: float = 0.1,
        region: Optional[BBox] = None,
        threshold: Optional[float] = None,
        *,
        frame: Optional[GuiFramePacket] = None,
    ) -> Optional[Tuple[int, int]]:
        self._ensure_open()
        bbox = self.find_image(
            template_name,
            region=region,
            threshold=threshold,
            frame=frame,
        )
        if not bbox:
            return None
        return self.click_bbox(
            bbox,
            button=button,
            clicks=clicks,
            interval=interval,
            pause_before=pause_before,
            pause_after=pause_after,
        )

    def click_bbox(
        self,
        bbox: BBox,
        *,
        button: str = "left",
        clicks: int = 1,
        interval: float = 0.0,
        pause_before: float = 0.1,
        pause_after: float = 0.1,
    ) -> Tuple[int, int]:
        """Perform the action on an already confirmed match without re-capture."""
        self._ensure_open()
        area = self._bbox_to_area(bbox)
        return self._actuator.click_area(
            area,
            button=button,
            clicks=clicks,
            interval=interval,
            pause_before=pause_before,
            pause_after=pause_after,
        )

    def move_to_image(
        self,
        template_name: str,
        region: Optional[BBox] = None,
        threshold: Optional[float] = None,
        pause_after: float = 0.0,
        *,
        frame: Optional[GuiFramePacket] = None,
    ) -> Optional[Tuple[int, int]]:
        self._ensure_open()
        bbox = self.find_image(
            template_name,
            region=region,
            threshold=threshold,
            frame=frame,
        )
        if not bbox:
            return None
        self._ensure_open()
        area = self._bbox_to_area(bbox)
        return self._actuator.move_to_area(area, pause_after=pause_after)

    def _find_text_candidates(
        self,
        text: str,
        region: Optional[BBox],
        lang: Optional[str],
        case_sensitive: bool,
        exact_match: bool,
        frame: Optional[GuiFramePacket] = None,
    ) -> List[BBox]:
        self._ensure_open()
        effective_lang = lang or self._ocr_lang
        query = " ".join(str(text).split())
        if not query:
            return []
        packet = frame or self.capture_frame(region)
        if packet is None:
            return []
        packet_region = self._resolve_frame_region(packet, region)
        data = self._text_recognizer.get_data(
            self._ocr_image(packet.image), lang=effective_lang,
        )
        if not isinstance(data, dict):
            raise OCRError("OCR returned an invalid data payload")
        if "error" in data:
            raise OCRError(str(data["error"]))
        required_keys = {"text", "left", "top", "width", "height"}
        if not required_keys.issubset(data):
            raise OCRError("OCR data is missing word or bounding box columns")
        normalized_query = query if case_sensitive else query.casefold()
        values = [data[key] for key in required_keys]
        if any(not hasattr(value, "__len__") for value in values):
            raise OCRError("OCR data columns must be sequences")
        token_count = len(data["text"])
        if any(len(value) != token_count for value in values):
            raise OCRError("OCR data columns have different lengths")
        line_keys = ("block_num", "par_num", "line_num")
        has_line_identity = all(
            key in data
            and hasattr(data[key], "__len__")
            and len(data[key]) >= token_count
            for key in line_keys
        )

        runs: list[list[tuple[str, BBox]]] = []
        current_run: list[tuple[str, BBox]] = []
        current_line: Optional[tuple[Any, ...]] = None
        for index in range(token_count):
            raw_word = str(data["text"][index] or "").strip()
            if not raw_word:
                continue
            try:
                left = int(data["left"][index])
                top = int(data["top"][index])
                width = int(data["width"][index])
                height = int(data["height"][index])
            except (TypeError, ValueError):
                continue
            if packet_region:
                left += packet_region[0]
                top += packet_region[1]
            bbox = (
                left,
                top,
                left + max(1, width),
                top + max(1, height),
            )
            line_identity = (
                tuple(data[key][index] for key in line_keys)
                if has_line_identity
                else ("ocr-line",)
            )
            if current_run and line_identity != current_line:
                runs.append(current_run)
                current_run = []
            current_line = line_identity
            current_run.append((raw_word, bbox))
        if current_run:
            runs.append(current_run)

        query_words = normalized_query.split()
        results: List[BBox] = []
        for run in runs:
            normalized_words = [
                word if case_sensitive else word.casefold() for word, _ in run
            ]
            if len(query_words) == 1:
                for index, candidate in enumerate(normalized_words):
                    matched = (
                        candidate == normalized_query
                        if exact_match
                        else normalized_query in candidate
                    )
                    if matched:
                        results.append(run[index][1])
                continue

            window_size = len(query_words)
            max_window = window_size if exact_match else window_size + 2
            for start in range(len(run)):
                last = min(len(run), start + max_window)
                for end in range(start + 1, last + 1):
                    candidate = " ".join(normalized_words[start:end])
                    matched = (
                        candidate == normalized_query
                        if exact_match
                        else normalized_query in candidate
                    )
                    if not matched:
                        continue
                    boxes = [item[1] for item in run[start:end]]
                    results.append(
                        (
                            min(box[0] for box in boxes),
                            min(box[1] for box in boxes),
                            max(box[2] for box in boxes),
                            max(box[3] for box in boxes),
                        )
                    )
                    break
        return results

    def find_text(
        self,
        text: str,
        region: Optional[BBox] = None,
        lang: Optional[str] = None,
        case_sensitive: bool = False,
        exact_match: bool = False,
        *,
        frame: Optional[GuiFramePacket] = None,
    ) -> Optional[BBox]:
        self._ensure_open()
        candidates = self._find_text_candidates(
            text=text,
            region=region,
            lang=lang,
            case_sensitive=case_sensitive,
            exact_match=exact_match,
            frame=frame,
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
        self._ensure_open()
        end_time = time.monotonic() + timeout
        while time.monotonic() < end_time:
            bbox = self.find_text(
                text=text,
                region=region,
                lang=lang,
                case_sensitive=case_sensitive,
                exact_match=exact_match,
            )
            if bbox:
                return bbox
            self.wait(interval)
        return None

    def click_text(
        self,
        text: str,
        button: str = "left",
        clicks: int = 1,
        interval: float = 0.0,
        pause_before: float = 0.1,
        pause_after: float = 0.1,
        region: Optional[BBox] = None,
        lang: Optional[str] = None,
        case_sensitive: bool = False,
        exact_match: bool = False,
        *,
        frame: Optional[GuiFramePacket] = None,
    ) -> Optional[Tuple[int, int]]:
        self._ensure_open()
        bbox = self.find_text(
            text=text,
            region=region,
            lang=lang,
            case_sensitive=case_sensitive,
            exact_match=exact_match,
            frame=frame,
        )
        if not bbox:
            return None
        return self.click_bbox(
            bbox,
            button=button,
            clicks=clicks,
            interval=interval,
            pause_before=pause_before,
            pause_after=pause_after,
        )

    def move_to_text(
        self,
        text: str,
        region: Optional[BBox] = None,
        lang: Optional[str] = None,
        case_sensitive: bool = False,
        exact_match: bool = False,
        pause_after: float = 0.0,
        *,
        frame: Optional[GuiFramePacket] = None,
    ) -> Optional[Tuple[int, int]]:
        self._ensure_open()
        bbox = self.find_text(
            text=text,
            region=region,
            lang=lang,
            case_sensitive=case_sensitive,
            exact_match=exact_match,
            frame=frame,
        )
        if not bbox:
            return None
        self._ensure_open()
        area = self._bbox_to_area(bbox)
        return self._actuator.move_to_area(area, pause_after=pause_after)

    def read_text_region(
        self,
        region: Optional[BBox] = None,
        lang: Optional[str] = None,
        *,
        frame: Optional[GuiFramePacket] = None,
    ) -> str:
        self._ensure_open()
        effective_lang = lang or self._ocr_lang
        packet = frame or self.capture_frame(region)
        if packet is None:
            return ""
        self._resolve_frame_region(packet, region)
        text, metadata = self._text_recognizer.recognize_text(
            self._ocr_image(packet.image),
            lang=effective_lang,
        )
        if "error" in metadata:
            raise OCRError(str(metadata["error"]))
        return text

    def type_text(
        self,
        text: str,
        typing_speed: str = "medium",
        error_correction: bool | None = None,
        random_pauses: bool | None = None,
        profile: str | None = None,
    ) -> None:
        self._ensure_open()
        self._actuator.type_text(
            text=text,
            typing_speed=typing_speed,
            error_correction=error_correction,
            random_pauses=random_pauses,
            profile=profile,
        )

    def scroll(self, amount: int, **kwargs) -> None:
        self._ensure_open()
        self._actuator.scroll(amount, **kwargs)

    def drag_from_to(self, from_area, to_area, **kwargs):
        self._ensure_open()
        return self._actuator.drag_from_to(from_area, to_area, **kwargs)

    def move_relative(self, dx: int, dy: int) -> None:
        self._ensure_open()
        self._actuator.move_relative(dx, dy)

    def press_hotkey(self, modifier, key: str) -> bool:
        self._ensure_open()
        return self._actuator.press_hotkey(modifier, key)

    def press_key(self, key: str, delay: int = 100) -> None:
        self._ensure_open()
        self._actuator.press_key(key, delay)

    def set_typing_speed_factor(self, factor: float) -> None:
        self._ensure_open()
        self._actuator.set_typing_speed_factor(factor)


def _am_active() -> bool:
    return any(
        key in os.environ
        for key in (
            "AM_THRESHOLD",
            "AM_TIMEOUT",
            "AM_INTERVAL",
            "AM_GUI_RUN_ID",
        )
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
        session_id = os.getenv("AM_GUI_SESSION_ID", "").strip()
        run_id = os.getenv("AM_GUI_RUN_ID", "").strip()
        event_data: Dict[str, Any]
        if session_id and run_id:
            global _GUI_EVENT_IDENTITY, _GUI_EVENT_SEQUENCE
            identity = (session_id, run_id)
            with _GUI_EVENT_LOCK:
                if _GUI_EVENT_IDENTITY != identity:
                    _GUI_EVENT_IDENTITY = identity
                    _GUI_EVENT_SEQUENCE = 0
                _GUI_EVENT_SEQUENCE += 1
                sequence = _GUI_EVENT_SEQUENCE
            envelope = GuiRuntimeEventEnvelope.from_legacy(
                data,
                session_id=session_id,
                run_id=run_id,
                seq=sequence,
            )
            event_data = envelope.to_dict()
        else:
            event_data = data
        text = "EVT " + json.dumps(
            event_data,
            ensure_ascii=False,
            allow_nan=False,
        )
        print(text, flush=True)
    except (GuiRuntimeEventError, TypeError, ValueError):
        pass


def emit_screen(
    path: str,
    desc: str = "Экран",
    *,
    frame_ref: Optional[Mapping[str, Any]] = None,
    origin: Optional[Tuple[int, int]] = None,
) -> None:
    """Shows a frame in the manager; ``origin`` is the screen point of its first pixel."""
    payload: Dict[str, Any] = {
        "type": "screen",
        "path": path,
        "description": desc,
    }
    if frame_ref:
        payload["frame_ref"] = dict(frame_ref)
    if origin is not None:
        payload["origin"] = [int(origin[0]), int(origin[1])]
    _emit_evt(payload)


def emit_template(path: str, desc: str = "Шаблон") -> None:
    _emit_evt({"type": "template", "path": path, "description": desc})


def emit_text_search(text: str, desc: str = "Поиск текста") -> None:
    """Sends the searched text for display in the manager."""
    _emit_evt({"type": "text_search", "text": text, "description": desc})


def emit_match(
    confidence: Optional[float],
    x: int,
    y: int,
    w: int,
    h: int,
) -> None:
    payload: Dict[str, Any] = {
        "type": "match",
        "x": int(x),
        "y": int(y),
        "w": int(w),
        "h": int(h),
    }
    if confidence is not None:
        payload["confidence"] = float(confidence)
    _emit_evt(payload)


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
        _am_log_error(translate(
            "AutomationMessages",
            "Пустое изображение для сохранения ({prefix})",
        ).format(prefix=prefix))
        return None
    if out_dir is None:
        configured_output = os.getenv("AM_GUI_OUTPUT_DIR", "").strip()
        out_dir = Path(configured_output) if configured_output else Path("am_outputs")
    out_dir.mkdir(parents=True, exist_ok=True)
    fmt = _env_str("AM_IMAGE_FORMAT", "PNG").upper()
    timestamp = time.monotonic_ns()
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
        _am_log_error(translate(
            "AutomationMessages",
            "Не удалось сохранить изображение ({prefix}) в {full_path}",
        ).format(prefix=prefix, full_path=full_path))
        return None


def _emit_template_for(bot: GuiBotController, template_name: str) -> None:
    if not _am_active():
        return
    template = bot.get_template_metadata(template_name)
    if not template:
        _am_log_error(translate(
            "AutomationMessages",
            "Шаблон не найден: {template_name}",
        ).format(template_name=template_name))
        return
    path = template.get("path")
    if not path:
        _am_log_error(translate(
            "AutomationMessages",
            "Шаблон без пути к файлу: {template_name}",
        ).format(template_name=template_name))
        return
    emit_template(str(path), desc=translate(
        "AutomationMessages",
        "Шаблон: {template_name}",
    ).format(template_name=template_name))


def _lookup_image_match(
    bot: GuiBotController,
    template_name: str,
    *,
    region: Optional[BBox],
    threshold: Optional[float],
    frame: GuiFramePacket,
) -> tuple[Optional[BBox], Optional[float]]:
    """Return the measured match for exactly the supplied observation."""
    match = bot.find_image_match(
        template_name,
        region=region,
        threshold=threshold,
        frame=frame,
    )
    if match is None:
        return None, None
    return match.bbox, float(match.confidence)


def _emit_screen_snapshot(
    bot: GuiBotController,
    desc: str,
    *,
    frame: Optional[GuiFramePacket] = None,
    region: Optional[BBox] = None,
) -> Optional[GuiFramePacket]:
    if not _am_active():
        return frame
    packet = frame or bot.capture_frame(region)
    if packet is None:
        _am_log_error(translate(
            "AutomationMessages",
            "Не удалось захватить скриншот для EVT screen: {desc}",
        ).format(desc=desc))
        return None
    screenshot = packet.image
    if getattr(screenshot, "size", 0) == 0:
        _am_log_error(translate(
            "AutomationMessages",
            "Пустой скриншот для EVT screen: {desc}",
        ).format(desc=desc))
        return packet
    saved = _save_debug_image(screenshot, "screen")
    if saved:
        emit_screen(
            str(saved),
            desc=desc,
            frame_ref={
                "frame_id": packet.frame_id,
                "sequence": packet.sequence,
            },
            origin=packet.region[:2] if packet.region else None,
        )
    else:
        _am_log_error(translate(
            "AutomationMessages",
            "Не удалось подготовить файл скриншота для EVT screen: {desc}",
        ).format(desc=desc))
    return packet


def wait_and_click_image(
    bot: GuiBotController,
    template_name: str,
    timeout: float = 10.0,
    interval: float = 0.5,
    button: str = "left",
    clicks: int = 1,
    threshold: Optional[float] = None,
    desc: str = "",
    region: Optional[BBox] = None,
) -> bool:
    # Display the template BEFORE the search starts
    _emit_template_for(bot, template_name)

    end_time = time.monotonic() + timeout
    step_label = desc or translate(
        "AutomationMessages",
        "Ожидание шаблона '{template_name}'",
    ).format(template_name=template_name)
    emit_step(step_label)
    emit_progress(0, 1, step_label)
    pending_frame = _emit_screen_snapshot(
        bot,
        desc=step_label,
        region=region,
    )
    last_bbox: Optional[Tuple[int, int, int, int]] = None
    match_confidence: Optional[float] = None
    matched_frame: Optional[GuiFramePacket] = None
    while time.monotonic() < end_time:
        packet = pending_frame or bot.capture_frame(region)
        pending_frame = None
        if packet is None:
            bot.wait(interval)
            continue
        bbox, confidence = _lookup_image_match(
            bot,
            template_name,
            region=region,
            threshold=threshold,
            frame=packet,
        )
        if bbox:
            last_bbox = bbox
            match_confidence = confidence
            matched_frame = packet
            break
        bot.wait(interval)
    if not last_bbox:
        emit_progress(1, 1, translate(
            "AutomationMessages",
            "{step_label} (не найден)",
        ).format(step_label=step_label))
        return False
    x1, y1, x2, y2 = last_bbox
    _emit_screen_snapshot(bot, desc=step_label, frame=matched_frame)
    emit_match(match_confidence, x1, y1, x2 - x1, y2 - y1)
    if clicks > 0:
        click_interval = DEFAULT_MULTI_CLICK_INTERVAL if clicks > 1 else 0.0
        bot.click_bbox(
            last_bbox,
            button=button,
            clicks=clicks,
            interval=click_interval,
        )
        emit_progress(1, 1, translate(
            "AutomationMessages",
            "{step_label} (клик выполнен)",
        ).format(step_label=step_label))
    else:
        emit_progress(1, 1, translate(
            "AutomationMessages",
            "{step_label} (найден)",
        ).format(step_label=step_label))
    return True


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
    step_label = translate("AutomationMessages", "Ожидание изменения текста")
    emit_step(step_label)
    emit_progress(0, 1, step_label)
    if not bot.is_ocr_available():
        emit_progress(1, 1, translate(
            "AutomationMessages",
            "{step_label} (OCR недоступен)",
        ).format(step_label=step_label))
        return None
    end_time = time.monotonic() + timeout
    last_text = initial_text
    candidate_text = ""
    candidate_count = 0
    while time.monotonic() < end_time:
        packet = bot.capture_frame(bbox)
        if packet is None:
            bot.wait(interval)
            continue
        cleaned = bot.read_text_region(
            bbox,
            lang=lang,
            frame=packet,
        ).strip()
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
        bot.wait(interval)
    emit_progress(1, 1, translate(
        "AutomationMessages",
        "{step_label} (таймаут)",
    ).format(step_label=step_label))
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
    end_time = time.monotonic() + timeout
    step_label = desc or translate(
        "AutomationMessages",
        "Ожидание исчезновения '{template_name}'",
    ).format(template_name=template_name)
    emit_step(step_label)
    emit_progress(0, 1, step_label)
    while time.monotonic() < end_time:
        packet = bot.capture_frame()
        if packet is not None:
            bbox, _confidence = _lookup_image_match(
                bot, template_name, region=None, threshold=threshold, frame=packet,
            )
            if bbox is None:
                emit_progress(1, 1, translate(
                    "AutomationMessages",
                    "{step_label} (исчез)",
                ).format(step_label=step_label))
                return True
        bot.wait(interval)
    emit_progress(1, 1, translate(
        "AutomationMessages",
        "{step_label} (таймаут)",
    ).format(step_label=step_label))
    return False


def ensure_text_contains(
    bot: GuiBotController,
    region: Tuple[int, int, int, int],
    expected_substring: str,
    timeout: float = 30.0,
    interval: float = 1.0,
    lang: Optional[str] = None,
    desc: str = "",
    *,
    case_sensitive: bool = True,
) -> Optional[str]:
    x, y, w, h = region
    bbox = (x, y, x + w, y + h)
    step_label = desc or translate(
        "AutomationMessages",
        "Ожидание текста, содержащего '{expected_substring}'",
    ).format(expected_substring=expected_substring)
    emit_step(step_label)
    emit_progress(0, 1, step_label)
    if not bot.is_ocr_available():
        emit_progress(1, 1, translate(
            "AutomationMessages",
            "{step_label} (OCR недоступен)",
        ).format(step_label=step_label))
        return None
    expected = expected_substring if case_sensitive else expected_substring.casefold()
    end_time = time.monotonic() + timeout
    while time.monotonic() < end_time:
        packet = bot.capture_frame(bbox)
        if packet is None:
            bot.wait(interval)
            continue
        cleaned = bot.read_text_region(
            bbox,
            lang=lang,
            frame=packet,
        ).strip()
        candidate = cleaned if case_sensitive else cleaned.casefold()
        if cleaned and expected in candidate:
            emit_progress(1, 1, f"{step_label}: '{cleaned}'")
            return cleaned
        bot.wait(interval)
    emit_progress(1, 1, translate(
        "AutomationMessages",
        "{step_label} (таймаут)",
    ).format(step_label=step_label))
    return None


def wait_and_click_text(
    bot: GuiBotController,
    text: str,
    timeout: float = 10.0,
    interval: float = 0.5,
    button: str = "left",
    clicks: int = 1,
    region: Optional[BBox] = None,
    lang: Optional[str] = None,
    case_sensitive: bool = False,
    exact_match: bool = False,
    desc: str = "",
) -> bool:
    """
    Waits for the text to appear on the screen and clicks it.

    Args:
        bot: GuiBotController controller
        text: Text to search for
        timeout: Maximum waiting time (seconds)
        interval: Pause between attempts (seconds)
        button: Mouse button ('left' or 'right')
        clicks: Number of clicks (0 = wait only)
        region: Search area (left, top, right, bottom)
        lang: OCR language
        case_sensitive: Case sensitive
        exact_match: Exact match
        desc: Step description

    Returns:
        True if the text was found (and clicked), otherwise False
    """
    end_time = time.monotonic() + timeout
    step_label = desc or translate(
        "AutomationMessages",
        "Ожидание текста '{text}'",
    ).format(text=text)
    emit_step(step_label)
    emit_text_search(text, step_label)
    emit_progress(0, 1, step_label)

    last_bbox: Optional[BBox] = None
    matched_frame: Optional[GuiFramePacket] = None
    while time.monotonic() < end_time:
        packet = bot.capture_frame(region)
        if packet is None:
            bot.wait(interval)
            continue
        bbox = bot.find_text(
            text,
            region=region,
            lang=lang,
            case_sensitive=case_sensitive,
            exact_match=exact_match,
            frame=packet,
        )
        if bbox:
            last_bbox = bbox
            matched_frame = packet
            break
        bot.wait(interval)

    if not last_bbox:
        emit_progress(1, 1, translate(
            "AutomationMessages",
            "{step_label} (не найден)",
        ).format(step_label=step_label))
        return False

    x1, y1, x2, y2 = last_bbox
    _emit_screen_snapshot(bot, desc=step_label, frame=matched_frame)
    emit_match(None, x1, y1, x2 - x1, y2 - y1)

    if clicks > 0:
        bot.click_bbox(
            last_bbox,
            button=button,
            clicks=clicks,
        )
        emit_progress(1, 1, translate(
            "AutomationMessages",
            "{step_label} (клик выполнен)",
        ).format(step_label=step_label))
    else:
        emit_progress(1, 1, translate(
            "AutomationMessages",
            "{step_label} (найден)",
        ).format(step_label=step_label))

    return True


def find_all_images(
    bot: GuiBotController,
    template_name: str,
    region: Optional[BBox] = None,
    threshold: Optional[float] = None,
    max_count: int = 100,
) -> List[BBox]:
    """
    Finds ALL matches of the template on the screen.

    Args:
        bot: GuiBotController controller
        template_name: Template name
        region: Search area
        threshold: Match threshold
        max_count: Maximum number of results

    Returns:
        List of bounding boxes of the found elements
    """
    _emit_template_for(bot, template_name)
    return bot.find_all_images(
        template_name,
        region=region,
        threshold=threshold,
        max_results=max_count,
    )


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
    Waits for ANY of the given templates to appear.

    Args:
        bot: GuiBotController controller
        templates: List of template names
        timeout: Maximum waiting time
        interval: Pause between attempts
        region: Search area
        threshold: Match threshold
        desc: Step description

    Returns:
        Name of the found template, or None if none is found
    """
    # Display the first template BEFORE the search starts
    if templates:
        _emit_template_for(bot, templates[0])

    end_time = time.monotonic() + timeout
    step_label = desc or translate(
        "AutomationMessages",
        "Ожидание одного из: {items}",
    ).format(items=', '.join(templates))
    emit_step(step_label)
    emit_progress(0, 1, step_label)

    while time.monotonic() < end_time:
        packet = bot.capture_frame(region)
        if packet is None:
            bot.wait(interval)
            continue
        for template_name in templates:
            bbox, confidence = _lookup_image_match(
                bot,
                template_name,
                region=region,
                threshold=threshold,
                frame=packet,
            )
            if bbox:
                x1, y1, x2, y2 = bbox
                _emit_template_for(bot, template_name)
                _emit_screen_snapshot(
                    bot,
                    desc=translate(
                        "AutomationMessages",
                        "Найден: {template_name}",
                    ).format(template_name=template_name),
                    frame=packet,
                )
                emit_match(confidence, x1, y1, x2 - x1, y2 - y1)
                emit_progress(1, 1, translate(
                    "AutomationMessages",
                    "{step_label}: найден '{template_name}'",
                ).format(step_label=step_label, template_name=template_name))
                return template_name
        bot.wait(interval)

    emit_progress(1, 1, translate(
        "AutomationMessages",
        "{step_label} (таймаут)",
    ).format(step_label=step_label))
    return None


def wait_until_each_seen(
    bot: GuiBotController,
    templates: List[str],
    timeout: float = 10.0,
    interval: float = 0.5,
    region: Optional[BBox] = None,
    threshold: Optional[float] = None,
    desc: str = "",
) -> bool:
    """Wait until every template has appeared at least once in the session."""

    template_names = list(dict.fromkeys(templates))
    if template_names:
        _emit_template_for(bot, template_names[0])

    end_time = time.monotonic() + timeout
    step_label = desc or translate(
        "AutomationMessages",
        "Ожидание каждого: {items}",
    ).format(items=', '.join(template_names))
    emit_step(step_label)
    emit_progress(0, len(template_names), step_label)
    if not template_names:
        return True

    found_templates: set[str] = set()

    while time.monotonic() < end_time:
        packet = bot.capture_frame(region)
        if packet is None:
            bot.wait(interval)
            continue
        for template_name in template_names:
            if template_name in found_templates:
                continue
            bbox, confidence = _lookup_image_match(
                bot,
                template_name,
                region=region,
                threshold=threshold,
                frame=packet,
            )
            if bbox:
                found_templates.add(template_name)
                x1, y1, x2, y2 = bbox
                emit_match(confidence, x1, y1, x2 - x1, y2 - y1)
                emit_progress(
                    len(found_templates),
                    len(template_names),
                    translate(
                        "AutomationMessages",
                        "{step_label}: найден '{template_name}'",
                    ).format(step_label=step_label, template_name=template_name),
                )

        if len(found_templates) == len(template_names):
            emit_progress(
                len(template_names),
                len(template_names),
                translate(
                    "AutomationMessages",
                    "{step_label}: каждый был найден",
                ).format(step_label=step_label),
            )
            return True

        bot.wait(interval)

    missing = [name for name in template_names if name not in found_templates]
    emit_progress(
        len(found_templates),
        len(template_names),
        translate(
            "AutomationMessages",
            "{step_label} (не найдены: {items})",
        ).format(step_label=step_label, items=', '.join(missing)),
    )
    return False


def wait_for_all_current(
    bot: GuiBotController,
    templates: List[str],
    timeout: float = 10.0,
    interval: float = 0.5,
    region: Optional[BBox] = None,
    threshold: Optional[float] = None,
    desc: str = "",
) -> bool:
    """Wait until all templates are present in the same captured frame."""

    template_names = list(dict.fromkeys(templates))
    if template_names:
        _emit_template_for(bot, template_names[0])
    step_label = desc or translate(
        "AutomationMessages",
        "Все в одном кадре: {items}",
    ).format(items=', '.join(template_names))
    emit_step(step_label)
    emit_progress(0, len(template_names), step_label)
    if not template_names:
        return True

    end_time = time.monotonic() + timeout
    last_current_count = 0
    while time.monotonic() < end_time:
        packet = bot.capture_frame(region)
        if packet is None:
            bot.wait(interval)
            continue
        current_matches: dict[str, tuple[BBox, Optional[float]]] = {}
        for template_name in template_names:
            bbox, confidence = _lookup_image_match(
                bot,
                template_name,
                region=region,
                threshold=threshold,
                frame=packet,
            )
            if bbox is not None:
                current_matches[template_name] = (bbox, confidence)
        last_current_count = len(current_matches)

        if len(current_matches) == len(template_names):
            _emit_screen_snapshot(bot, desc=step_label, frame=packet)
            for bbox, confidence in current_matches.values():
                x1, y1, x2, y2 = bbox
                emit_match(confidence, x1, y1, x2 - x1, y2 - y1)
            emit_progress(
                len(template_names),
                len(template_names),
                translate(
                    "AutomationMessages",
                    "{step_label}: все присутствуют",
                ).format(step_label=step_label),
            )
            return True

        emit_progress(
            len(current_matches),
            len(template_names),
            step_label,
        )
        bot.wait(interval)

    emit_progress(
        last_current_count,
        len(template_names),
        translate("AutomationMessages", "{step_label} (таймаут)").format(step_label=step_label),
    )
    return False


def wait_for_all_images_current(
    bot: GuiBotController,
    templates: List[str],
    timeout: float = 10.0,
    interval: float = 0.5,
    region: Optional[BBox] = None,
    threshold: Optional[float] = None,
    desc: str = "",
) -> bool:
    """Explicit-name alias for all-on-current-frame semantics."""

    return wait_for_all_current(
        bot,
        templates,
        timeout=timeout,
        interval=interval,
        region=region,
        threshold=threshold,
        desc=desc,
    )


def wait_for_all_images(
    bot: GuiBotController,
    templates: List[str],
    timeout: float = 10.0,
    interval: float = 0.5,
    region: Optional[BBox] = None,
    threshold: Optional[float] = None,
    desc: str = "",
) -> bool:
    """Compatibility name for historical each-seen-at-least-once semantics."""

    return wait_until_each_seen(
        bot,
        templates,
        timeout=timeout,
        interval=interval,
        region=region,
        threshold=threshold,
        desc=desc,
    )


def double_click_image(
    bot: GuiBotController,
    template_name: str,
    timeout: float = 10.0,
    interval: float = 0.5,
    region: Optional[BBox] = None,
    threshold: Optional[float] = None,
    desc: str = "",
) -> bool:
    """
    Waits for the template to appear and double-clicks.

    Shortened version of wait_and_click_image with clicks=2.
    """
    return wait_and_click_image(
        bot,
        template_name,
        timeout=timeout,
        interval=interval,
        button="left",
        clicks=2,
        threshold=threshold,
        desc=desc or translate(
            "AutomationMessages",
            "Двойной клик: {template_name}",
        ).format(template_name=template_name),
        region=region,
    )


def right_click_image(
    bot: GuiBotController,
    template_name: str,
    timeout: float = 10.0,
    interval: float = 0.5,
    region: Optional[BBox] = None,
    threshold: Optional[float] = None,
    desc: str = "",
) -> bool:
    """
    Waits for the template to appear and right-clicks.

    Shortened version of wait_and_click_image with button='right'.
    """
    return wait_and_click_image(
        bot,
        template_name,
        timeout=timeout,
        interval=interval,
        button="right",
        clicks=1,
        threshold=threshold,
        desc=desc or translate(
            "AutomationMessages",
            "Правый клик: {template_name}",
        ).format(template_name=template_name),
        region=region,
    )


_default_controller: Optional[GuiBotController] = None
_default_project_path: Optional[str] = None


def _default_project_identity(project_path: str | Path) -> str:
    return str(Path(project_path).expanduser().resolve(strict=False))


def _close_controller(controller: Optional[GuiBotController]) -> None:
    if controller is None:
        return
    close = getattr(controller, "close", None)
    if not callable(close):
        return
    close()


def get_default_controller(
    project_path: Optional[str] = None,
    reset: bool = False,
) -> GuiBotController:
    """
    Returns the global GuiBotController.

    Args:
        project_path: Path to the project for initialization. If given,
                     the controller will be loaded from the project.
        reset: If True, recreates the controller even if it already exists.

    Returns:
        Global GuiBotController instance
    """
    global _default_controller, _default_project_path
    requested_project = (
        None if not project_path else _default_project_identity(project_path)
    )

    # If a reset is requested or the project has changed
    if reset or (
        requested_project is not None and requested_project != _default_project_path
    ):
        previous_controller = _default_controller
        _close_controller(previous_controller)
        _default_controller = None
        _default_project_path = requested_project

    if _default_controller is None:
        if project_path:
            from .projects import load_project

            _default_controller, _ = load_project(project_path)
        else:
            _default_controller = GuiBotController(
                common_input_actuation_config()
            )

    return _default_controller


def set_default_controller(controller: GuiBotController) -> None:
    """
    Sets the global GuiBotController.

    Used by load_project to set a controller with already registered
    templates as the default.

    Args:
        controller: Controller to set as the default
    """
    global _default_controller, _default_project_path
    previous_controller = _default_controller
    if previous_controller is not controller:
        _close_controller(previous_controller)
    _default_controller = controller
    _default_project_path = None


def load_project(
    json_path: str | Path,
    threshold: Optional[float] = None,
    *, window_binding=None, project_files=None,
) -> tuple[GuiBotController, list[Any]]:
    """Load a project through the process-global legacy compatibility façade."""
    global _default_project_path
    from .projects import load_project as materialize_project

    close_default_controller()
    controller, elements = materialize_project(json_path, threshold=threshold,
                                               window_binding=window_binding, project_files=project_files)
    set_default_controller(controller)
    _default_project_path = _default_project_identity(json_path)
    return controller, elements


def close_default_controller() -> None:
    """Close and delete the compatibility default controller."""
    global _default_controller, _default_project_path
    previous_controller = _default_controller
    _close_controller(previous_controller)
    _default_controller = None
    _default_project_path = None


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
    # Send the template for display in the manager
    _emit_template_for(controller, template_name)
    return controller.wait_for_image(
        template_name,
        timeout=timeout,
        interval=interval,
        region=region,
        threshold=threshold,
    )


def click_image_on_screen(
    template_name: str,
    button: str = "left",
    clicks: int = 1,
    interval: float = 0.0,
    pause_before: float = 0.1,
    pause_after: float = 0.1,
    region: Optional[BBox] = None,
    threshold: Optional[float] = None,
) -> Optional[Tuple[int, int]]:
    controller = get_default_controller()
    _emit_template_for(controller, template_name)
    return controller.click_image(
        template_name=template_name,
        button=button,
        clicks=clicks,
        interval=interval,
        pause_before=pause_before,
        pause_after=pause_after,
        region=region,
        threshold=threshold,
    )


def move_to_image_on_screen(
    template_name: str,
    region: Optional[BBox] = None,
    threshold: Optional[float] = None,
    pause_after: float = 0.0,
) -> Optional[Tuple[int, int]]:
    controller = get_default_controller()
    _emit_template_for(controller, template_name)
    return controller.move_to_image(
        template_name=template_name,
        region=region,
        threshold=threshold,
        pause_after=pause_after,
    )


def find_text_on_screen(
    text: str,
    region: Optional[BBox] = None,
    lang: Optional[str] = None,
    case_sensitive: bool = False,
    exact_match: bool = False,
) -> Optional[BBox]:
    controller = get_default_controller()
    emit_text_search(text, translate("AutomationMessages", "Поиск: {text}").format(text=text))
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
    emit_text_search(text, translate("AutomationMessages", "Ожидание: {text}").format(text=text))
    return controller.wait_for_text(
        text=text,
        timeout=timeout,
        interval=interval,
        region=region,
        lang=lang,
        case_sensitive=case_sensitive,
        exact_match=exact_match,
    )


def click_text_on_screen(
    text: str,
    button: str = "left",
    clicks: int = 1,
    interval: float = 0.0,
    pause_before: float = 0.1,
    pause_after: float = 0.1,
    region: Optional[BBox] = None,
    lang: Optional[str] = None,
    case_sensitive: bool = False,
    exact_match: bool = False,
) -> Optional[Tuple[int, int]]:
    controller = get_default_controller()
    emit_text_search(text, translate(
        "AutomationMessages",
        "Клик по тексту: {text}",
    ).format(text=text))
    return controller.click_text(
        text=text,
        button=button,
        clicks=clicks,
        interval=interval,
        pause_before=pause_before,
        pause_after=pause_after,
        region=region,
        lang=lang,
        case_sensitive=case_sensitive,
        exact_match=exact_match,
    )


def move_to_text_on_screen(
    text: str,
    region: Optional[BBox] = None,
    lang: Optional[str] = None,
    case_sensitive: bool = False,
    exact_match: bool = False,
    pause_after: float = 0.0,
) -> Optional[Tuple[int, int]]:
    controller = get_default_controller()
    emit_text_search(text, translate(
        "AutomationMessages",
        "Перемещение к тексту: {text}",
    ).format(text=text))
    return controller.move_to_text(
        text=text,
        region=region,
        lang=lang,
        case_sensitive=case_sensitive,
        exact_match=exact_match,
        pause_after=pause_after,
    )


def type_text_humanlike(
    text: str,
    typing_speed: str = "medium",
    error_correction: bool | None = None,
    random_pauses: bool | None = None,
) -> None:
    controller = get_default_controller()
    controller.type_text(
        text=text,
        typing_speed=typing_speed,
        error_correction=error_correction,
        random_pauses=random_pauses,
        profile="humanlike",
    )


def type_text(text: str, **kwargs) -> None:
    """Type through the implementation and behaviour selected in settings."""
    get_default_controller().type_text(text, **kwargs)


def scroll(amount: int, **kwargs) -> None:
    get_default_controller().scroll(amount, **kwargs)


def drag_from_to(from_area, to_area, **kwargs):
    return get_default_controller().drag_from_to(from_area, to_area, **kwargs)


def move_relative(dx: int, dy: int) -> None:
    get_default_controller().move_relative(dx, dy)


def set_global_typing_speed_factor(factor: float) -> None:
    controller = get_default_controller()
    controller.set_typing_speed_factor(factor)


def press_hotkey(modifier, key: str) -> bool:
    controller = get_default_controller()
    return controller.press_hotkey(modifier, key)


def press_key(key: str, delay: int = 100) -> None:
    controller = get_default_controller()
    controller.press_key(key, delay)
