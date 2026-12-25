"""Shared image conversion for Capture's memory and disk encoders."""

import numpy as np
from pathlib import Path
from PySide6.QtCore import QFile, QIODevice
from PySide6.QtGui import QImage, QImageWriter

from .capture_settings import normalize_image_series_channel


def prepare_image_for_output(
    image: QImage,
    *,
    grayscale: bool,
    channel: str,
    strip_alpha: bool,
) -> QImage:
    if image.isNull():
        raise ValueError("Cannot encode an empty capture image")
    if grayscale:
        return image.convertToFormat(QImage.Format_Grayscale8)

    normalized_channel = normalize_image_series_channel(channel)
    if normalized_channel != "none":
        image = image.convertToFormat(QImage.Format_RGB888)
        width, height = image.width(), image.height()
        # PySide6 exposes a memoryview, including Qt's aligned row padding.
        rows = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(
            height, image.bytesPerLine()
        )
        source = rows[:, : width * 3].reshape(height, width, 3)
        rgb = np.zeros((height, width, 3), dtype=np.uint8)
        index = {"r": 0, "g": 1, "b": 2}[normalized_channel]
        rgb[:, :, index] = source[:, :, index]
        # Detach from the local NumPy allocation before returning to an encoder.
        return QImage(
            rgb.data, width, height, width * 3, QImage.Format_RGB888
        ).copy()

    if strip_alpha and image.hasAlphaChannel():
        return image.convertToFormat(QImage.Format_RGB888)
    return image


JPEG_FORMATS = frozenset({"JPEG", "JPG"})


def encode_capture_jpeg(image: QImage, quality: int) -> bytes:
    """JPEG bytes with full-resolution colour (4:4:4 sampling).

    Qt's JPEG writer always halves the colour resolution (4:2:0) and has no
    option to change it. On interface frames that smears coloured text and
    thin strokes: at quality 95 a pixel moved by up to 165 levels against 29
    with 4:4:4. Pillow writes the sampling it is asked for. JPEG has no alpha
    channel; a remaining one is dropped by the conversion to RGB.
    """
    from io import BytesIO

    from PIL import Image

    if image.format() == QImage.Format_Grayscale8:
        source, mode = image, "L"
    else:
        source, mode = image.convertToFormat(QImage.Format_RGB888), "RGB"
    # The stride carries Qt's aligned row padding; Pillow reads the pixels in place.
    pixels = Image.frombuffer(
        mode, (source.width(), source.height()), source.constBits(),
        "raw", mode, source.bytesPerLine(), 1,
    )
    options = {"quality": quality, "subsampling": 0} if mode == "RGB" else {"quality": quality}
    density = (round(source.dotsPerMeterX() * 0.0254), round(source.dotsPerMeterY() * 0.0254))
    if min(density) > 0:
        options["dpi"] = density
    encoded = BytesIO()
    pixels.save(encoded, "JPEG", **options)
    return encoded.getvalue()


def write_capture_image(
    image: QImage, output: QIODevice, *, image_format: str,
    quality: int, compression_level: int,
) -> None:
    """Apply one encoding policy to RAM, series, action frames and exports."""
    format_name = image_format.upper()
    if format_name in JPEG_FORMATS:
        data = encode_capture_jpeg(image, max(1, min(100, int(quality))))
        if output.write(data) != len(data):
            raise OSError(f"Cannot write capture image: {output.errorString()}")
        return
    writer = QImageWriter(output, format_name.encode("ascii"))
    if format_name == "PNG":
        # Qt PNG maps CompressionRatio [0,100] to zlib [0,9]. Quality is
        # inverted and must not be used as a compression-level setting.
        level = max(0, min(9, int(compression_level)))
        writer.setCompression(level * 100 // 9)
    else:
        writer.setQuality(max(0, min(100, int(quality))))
    if not writer.write(image):
        raise OSError(f"Cannot encode capture image: {writer.errorString()}")


def save_new_capture_image(
    image: QImage, path: str | Path, *, image_format: str,
    quality: int, compression_level: int,
) -> None:
    """Encode a new frame without truncating an existing file or symlink target."""
    output = QFile(str(path))
    if not output.open(QIODevice.WriteOnly | QIODevice.NewOnly):
        raise OSError(f"Cannot create capture image {path}: {output.errorString()}")
    try:
        write_capture_image(
            image, output, image_format=image_format,
            quality=quality, compression_level=compression_level,
        )
        if not output.flush():
            raise OSError(f"Cannot flush capture image {path}: {output.errorString()}")
    except BaseException:
        output.close()
        Path(path).unlink(missing_ok=True)
        raise
    finally:
        output.close()
