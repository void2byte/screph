"""
Utilities for automation_runtime.

Contains helper functions for:
- Automatic retries (retry)
- Screenshots
- Action logging
"""

import functools
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple, Callable, Any, Type, Union

import numpy as np
from PIL import Image
from screph_process.messages import translate

logger = logging.getLogger("automation_runtime.utils")

BBox = Tuple[int, int, int, int]


def retry(
    attempts: int = 3,
    delay: float = 1.0,
    backoff: float = 1.0,
    exceptions: Tuple[Type[Exception], ...] = (Exception,),
    on_retry: Optional[Callable[[Exception, int], None]] = None,
):
    """
    Decorator for automatic retries on errors.

    Args:
        attempts: Maximum number of attempts
        delay: Initial delay between attempts (seconds)
        backoff: Delay increase multiplier (1.0 = no increase)
        exceptions: Tuple of exceptions on which to retry
        on_retry: Optional callback on retry (exception, attempt_number)

    Example:
        @retry(attempts=3, delay=1.0)
        def unstable_operation():
            ...
    """
    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args, **kwargs) -> Any:
            current_delay = delay
            last_exception = None
            
            for attempt in range(1, attempts + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    last_exception = e
                    if attempt == attempts:
                        break
                    
                    if on_retry:
                        on_retry(e, attempt)
                    else:
                        logger.warning(
                            f"Attempt {attempt}/{attempts} failed: {e}. "
                            f"Retrying in {current_delay:.1f}s"
                        )
                    
                    time.sleep(current_delay)
                    current_delay *= backoff
            
            if last_exception is None:
                raise RuntimeError(translate("AutomationMessages", "Не удалось выполнить попытки"))
            raise last_exception
        
        return wrapper
    return decorator


def take_screenshot(
    screen_capture,
    path: Optional[Union[str, Path]] = None,
    region: Optional[BBox] = None,
    format: Optional[str] = None,
    quality: Optional[int] = None,
    optimize: Optional[bool] = None,
    compress_level: Optional[int] = None,
    strip_alpha: Optional[bool] = None,
    subsampling: Optional[int] = None,
) -> Path:
    """
    Saves a screenshot to a file.

    Args:
        screen_capture: ScreenCapture or RecordedScreenCapture object
        path: Path to save to. If None, a unique name is created.
        region: Capture area (left, top, right, bottom)
        format: Image format ('PNG', 'JPEG', 'BMP')
        quality: JPEG quality (1-100)
        optimize: Enable encoding optimization
        compress_level: PNG compression level (0-9)
        strip_alpha: Remove the alpha channel for RGB/JPEG
        subsampling: JPEG subsampling (0, 1, 2)

    Returns:
        Path to the saved file
    """
    screenshot = screen_capture.capture_screen_numpy(region)
    if screenshot is None:
        raise RuntimeError(translate("AutomationMessages", "Не удалось сделать скриншот"))
    
    # Determine the path
    env_format = os.getenv("AM_IMAGE_FORMAT")
    fmt = (format or env_format or "PNG").strip().upper()
    if path is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        extension = fmt.lower()
        if extension == "jpeg":
            extension = "jpg"
        path = Path(f"screenshot_{timestamp}.{extension}")
    else:
        path = Path(path)
    
    # Create the directory if needed
    path.parent.mkdir(parents=True, exist_ok=True)
    
    # Save
    if screenshot.ndim == 3 and screenshot.shape[2] == 4:
        if strip_alpha is None:
            strip_alpha = os.getenv("AM_IMAGE_STRIP_ALPHA", "1").strip().lower() in {
                "1",
                "true",
                "yes",
                "on",
            }
        if strip_alpha or fmt == "JPEG":
            image = Image.fromarray(screenshot[:, :, :3])
        else:
            image = Image.fromarray(screenshot)
    else:
        image = Image.fromarray(screenshot)

    if optimize is None:
        optimize = os.getenv("AM_IMAGE_OPTIMIZE", "1").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
    if compress_level is None:
        try:
            compress_level = int(os.getenv("AM_IMAGE_COMPRESS_LEVEL", "9"))
        except Exception:
            compress_level = 9
    if quality is None:
        try:
            quality = int(os.getenv("AM_IMAGE_QUALITY", "90"))
        except Exception:
            quality = 90

    save_kwargs: dict[str, object] = {}
    if fmt == "PNG":
        save_kwargs["optimize"] = optimize
        save_kwargs["compress_level"] = compress_level
    elif fmt == "JPEG":
        save_kwargs["optimize"] = optimize
        save_kwargs["quality"] = quality
        if subsampling is None:
            subsampling_env = os.getenv("AM_IMAGE_SUBSAMPLING")
            if subsampling_env:
                try:
                    subsampling = int(subsampling_env)
                except Exception:
                    subsampling = None
        if subsampling is not None:
            save_kwargs["subsampling"] = subsampling
    image.save(path, format=fmt, **save_kwargs)
    logger.info(f"Screenshot saved: {path}")
    
    return path


# Global handler for logging
_action_logger: Optional[logging.Logger] = None
_action_log_file: Optional[Path] = None


def enable_action_logging(
    log_path: Optional[Union[str, Path]] = None,
    level: int = logging.INFO,
) -> Path:
    """
    Enables logging of all actions to a file.

    Args:
        log_path: Path to the log file. If None, a unique name is created.
        level: Logging level

    Returns:
        Path to the log file
    """
    global _action_logger, _action_log_file
    
    if log_path is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = Path(f"automation_log_{timestamp}.log")
    else:
        log_path = Path(log_path)
    
    log_path.parent.mkdir(parents=True, exist_ok=True)
    
    # Open the new file before detaching the current log.
    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setLevel(level)
    try:
        from logging_config import attach_global_module_filter

        attach_global_module_filter(file_handler)
    except Exception:
        pass
    
    formatter = logging.Formatter(
        "%(asctime)s - %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler.setFormatter(formatter)

    _action_logger = logging.getLogger("automation_runtime.actions")
    _action_logger.setLevel(level)
    for handler in _action_logger.handlers[:]:
        _action_logger.removeHandler(handler)
        handler.close()
    
    _action_logger.addHandler(file_handler)
    _action_log_file = log_path
    
    _action_logger.info("=== Automation session start ===")
    
    return log_path


def log_action(message: str, level: int = logging.INFO):
    """Logs an action if logging is enabled."""
    if _action_logger:
        _action_logger.log(level, message)


def disable_action_logging():
    """Disables action logging."""
    global _action_logger, _action_log_file
    
    if _action_logger:
        _action_logger.info("=== Automation session end ===")
        for handler in _action_logger.handlers[:]:
            handler.close()
            _action_logger.removeHandler(handler)
    
    _action_logger = None
    _action_log_file = None
