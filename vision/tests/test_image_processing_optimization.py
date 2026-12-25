import cv2
import numpy as np
import pytest
from PIL import Image

from vision.image_processing import ImageProcessor


@pytest.mark.parametrize("value", [0, 128, 255])
def test_constant_color_similarity_after_resize(value):
    black = Image.new("RGB", (37, 29))
    other = np.full((14, 11, 3), value, dtype=np.uint8)
    assert ImageProcessor().compare_images(black, other) == pytest.approx(1 - value**2 / 255**2)


@pytest.mark.parametrize("dtype", [np.uint8, np.float32, np.int32])
def test_similarity_matches_double_precision_reference(dtype):
    rng = np.random.default_rng(42)
    image = rng.integers(0, 256, (290, 880), dtype=np.uint8)[:, ::2]
    other = (255 - image).astype(dtype)
    expected = 1 - np.mean((image.astype(float) - other.astype(float)) ** 2) / 255**2
    assert ImageProcessor().compare_images(image, other) == pytest.approx(expected, abs=1e-12)


def test_one_color_pixel_changes_score():
    image = np.zeros((100, 100, 3), dtype=np.uint8)
    other = image.copy()
    other[50, 50] = [19, 53, 201]
    gray = cv2.cvtColor(other, cv2.COLOR_BGR2GRAY)
    expected = 1 - float(gray[50, 50])**2 / gray.size / 255**2
    assert ImageProcessor().compare_images(image, other) == pytest.approx(expected, abs=1e-12)
