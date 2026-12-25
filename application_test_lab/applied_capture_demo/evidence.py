"""Independent photograph pixels plus native source and timeline evidence."""
from datetime import datetime

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from ..guided_tour.screen_capture import MAX_FRAMES, require_source


def rgb_pixels(image):
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    return np.frombuffer(image.constBits(),np.uint8).reshape(image.height(),image.bytesPerLine())[:, :image.width()*3].reshape(image.height(),image.width(),3).copy()


def verify_photo_frame(image,photo,metadata,target):
    require_source(metadata,target,(image.width(),image.height()))
    expected = photo.scaled(image.size(),Qt.AspectRatioMode.IgnoreAspectRatio,Qt.TransformationMode.SmoothTransformation)
    delta = np.abs(rgb_pixels(image).astype(np.int16)-rgb_pixels(expected).astype(np.int16))
    mean = float(delta.mean())
    close = float(np.mean(delta.max(axis=2) <= 4))
    if mean > 1.5 or close < .97:
        raise AssertionError("Пиксели кадра не совпадают с фотографией учебного окна")
    return dict(mean_absolute_pixel_error=mean,matching_pixels_fraction=close)


def verify_series(rows):
    if not 8 <= len(rows) <= MAX_FRAMES:
        raise AssertionError("Ожидалось от восьми до сорока восьми кадров")
    if ([row["index"] for row in rows] != list(range(len(rows)))
            or len({row["timeline_id"] for row in rows}) != 1
            or any(b["timeline_revision"] <= a["timeline_revision"] for a,b in zip(rows,rows[1:]))
            or any(b["native_sequence"] <= a["native_sequence"] for a,b in zip(rows,rows[1:]))
            or any(b["observed_monotonic"] <= a["observed_monotonic"] for a,b in zip(rows,rows[1:]))
            or any(datetime.fromisoformat(b["stored_at"]) <= datetime.fromisoformat(a["stored_at"]) for a,b in zip(rows,rows[1:]))):
        raise AssertionError("Нарушена идентичность или порядок кадров серии")
    return dict(frames=len(rows),timeline_id=rows[0]["timeline_id"],
                different_pixel_frames=len({row["sha256"] for row in rows}),
                source_content="static_photograph",timestamps="FrameManager insertion datetime")
