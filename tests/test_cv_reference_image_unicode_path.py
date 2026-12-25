"""Reference images must load from paths outside the ANSI code page."""

import cv2
import numpy as np
import pytest

from vision.cv_algorithms.gui_features import load_image


def test_load_image_accepts_a_non_ascii_path(tmp_path):
    image = np.arange(6 * 7 * 3, dtype=np.uint8).reshape(6, 7, 3)
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    path = tmp_path / "Шаблон 模板.png"
    path.write_bytes(encoded.tobytes())

    assert np.array_equal(load_image(path), image)


def test_load_image_reports_missing_empty_and_corrupt_files(tmp_path):
    empty = tmp_path / "empty.png"
    empty.write_bytes(b"")
    corrupt = tmp_path / "corrupt.png"
    corrupt.write_bytes(b"not an image")

    for path in (tmp_path / "missing.png", empty, corrupt):
        with pytest.raises(ValueError, match="Failed to load image"):
            load_image(path)
