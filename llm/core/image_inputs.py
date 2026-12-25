"""Bounded, ordered image inputs shared by API and account transports."""

from pathlib import Path

from .contracts import LLMInvokeRequest

MAX_INPUT_IMAGES = 12
MAX_INPUT_IMAGE_BYTES = 40 * 1024 * 1024
MAX_INPUT_IMAGE_PIXELS = 24_000_000


def image_input_paths(request: LLMInvokeRequest) -> tuple[Path, ...]:
    if request.image_path and request.image_paths:
        raise ValueError("Supply either image_path or image_paths")
    values = request.image_paths or (
        (request.image_path,) if request.image_path else ()
    )
    if not values:
        return ()
    if len(values) > MAX_INPUT_IMAGES:
        raise ValueError("Too many input images")
    paths = tuple(Path(value).resolve(strict=True) for value in values)
    total = 0
    from PIL import Image

    for path in paths:
        if not path.is_file():
            raise ValueError("Image attachment is not a file")
        total += path.stat().st_size
        if total > MAX_INPUT_IMAGE_BYTES:
            raise ValueError("Input images exceed the byte limit")
        with Image.open(path) as source:
            if source.width * source.height > MAX_INPUT_IMAGE_PIXELS:
                raise ValueError("Input image exceeds the pixel limit")
            if getattr(source, "n_frames", 1) != 1:
                raise ValueError("Input image must contain one frame")
    return paths
