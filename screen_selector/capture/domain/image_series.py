"""Bounded image-series names and exclusive session directories."""

from datetime import datetime
from pathlib import Path, PureWindowsPath
import re
from string import Formatter
import tempfile


DEFAULT_IMAGE_FILENAME_TEMPLATE = "capture_{timestamp}_{index:06d}"
_FORMATTER = Formatter()


def _validate_stem(stem: str) -> None:
    if (
        not stem or len(stem) > 220 or stem[-1] in ". "
        or any(ord(char) < 32 or char in '<>:"/\\|?*' for char in stem)
        or PureWindowsPath(stem).is_reserved()
    ):
        raise ValueError("Capture template must produce a single valid filename")


def validate_image_series_filename_template(template: str) -> None:
    if not isinstance(template, str) or not template or len(template) > 220:
        raise ValueError("Capture filename template must contain 1–220 characters")
    for _literal, field, spec, conversion in _FORMATTER.parse(template):
        if field is None:
            continue
        if field not in {"timestamp", "index"} or conversion is not None:
            raise ValueError("Capture filename fields are timestamp and index")
        if field == "timestamp":
            if spec:
                raise ValueError("Capture timestamp does not accept a format specifier")
        elif spec:
            match = re.fullmatch(r"(0?[1-9][0-9]?)?d?", spec)
            if match is None or (match[1] and int(match[1]) > 20):
                raise ValueError("Capture index accepts a decimal width of at most 20")
    _validate_stem(template.format(timestamp="20260101_000000_000000", index=1))


def image_series_filename(template: str, *, index: int, image_format: str) -> str:
    validate_image_series_filename_template(template)
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        raise ValueError("Capture frame index must be a non-negative integer")
    extension = image_format.lower()
    if extension not in {"png", "jpeg", "jpg"}:
        raise ValueError(f"Unsupported capture image format: {image_format}")
    stem = template.format(
        timestamp=datetime.now().strftime("%Y%m%d_%H%M%S_%f"), index=index,
    )
    _validate_stem(stem)
    return f"{stem}.{extension}"


def create_image_series_directory(output_dir: str | Path) -> Path:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    prefix = datetime.now().strftime("series_%Y%m%d_%H%M%S_")
    return Path(tempfile.mkdtemp(prefix=prefix, dir=root))
