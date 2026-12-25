import hashlib

import pytest
from PySide6.QtGui import QColor, QImage

from screen_selector.selector.persistence.project_cv_store import qimage_to_png_bytes
from screen_selector.selector.persistence.source_material_identity import (
    SourceMaterialIdentityError, decode_source_material, image_identity,
    normalize_source_preview_image, read_verified_source_material,
)


def _pattern(width=7, height=5, fmt=QImage.Format.Format_RGBA8888, alpha=True):
    image = QImage(width, height, fmt)
    for y in range(height):
        for x in range(width):
            image.setPixelColor(x, y, QColor(
                (x * 37) % 256, (y * 53) % 256, (x * y * 11) % 256, (60 + x * 20) % 256 if alpha else 255,
            ))
    return image


def test_file_and_image_identity_are_verified_separately(tmp_path):
    image = QImage(24, 24, QImage.Format.Format_RGBA8888)
    image.fill(0xff112233)
    encoded = qimage_to_png_bytes(image, png_quality=100)
    file_sha = hashlib.sha256(encoded).hexdigest()
    identity = image_identity(image)
    assert file_sha != identity
    path = tmp_path / "image.png"
    path.write_bytes(encoded)
    material = read_verified_source_material(path, file_sha256=file_sha)
    assert decode_source_material(material, image_identity_sha256=identity) == image
    assert decode_source_material(material, image_identity_sha256="sha256:" + identity) == image
    with pytest.raises(SourceMaterialIdentityError):
        read_verified_source_material(path, file_sha256=identity)
    with pytest.raises(SourceMaterialIdentityError):
        decode_source_material(material, image_identity_sha256=file_sha)


def test_wrong_declared_identity_is_refused():
    image = _pattern()
    encoded = qimage_to_png_bytes(image)
    assert decode_source_material(encoded, image_identity_sha256=image_identity(image)) == image
    with pytest.raises(SourceMaterialIdentityError, match="identity changed"):
        decode_source_material(encoded, image_identity_sha256="0" * 64)
    with pytest.raises(SourceMaterialIdentityError):
        image_identity(QImage())


def test_same_pixels_in_differently_encoded_png_files_have_one_identity(tmp_path):
    image = _pattern()
    variants = {}
    for quality in (0, 50, 100):
        variants[f"quality-{quality}"] = qimage_to_png_bytes(image, png_quality=quality)
    annotated = image.copy()
    annotated.setDotsPerMeterX(7000)
    annotated.setDotsPerMeterY(1234)
    annotated.setText("capture", "frame A")
    variants["metadata"] = qimage_to_png_bytes(annotated)
    other_metadata = image.copy()
    other_metadata.setDotsPerMeterX(3780)
    other_metadata.setDotsPerMeterY(3780)
    other_metadata.setText("capture", "frame B")
    variants["other-metadata"] = qimage_to_png_bytes(other_metadata, png_quality=100)
    file_shas, identities = set(), set()
    for name, encoded in variants.items():
        path = tmp_path / f"{name}.png"
        path.write_bytes(encoded)
        file_shas.add(hashlib.sha256(path.read_bytes()).hexdigest())
        decoded = decode_source_material(path.read_bytes())
        identities.add(image_identity(decoded))
    assert len(file_shas) == len(variants)  # the files really differ
    assert identities == {image_identity(image)}


def test_identity_ignores_qimage_metadata_and_device_pixel_ratio():
    image = _pattern()
    expected = image_identity(image)
    changed = image.copy()
    changed.setDotsPerMeterX(9000)
    changed.setText("probe", "value")
    changed.setDevicePixelRatio(2.0)
    assert image_identity(changed) == expected
    assert image_identity(normalize_source_preview_image(changed)) == expected


def test_one_changed_pixel_changes_the_identity():
    image = _pattern()
    changed = image.copy()
    changed.setPixelColor(3, 2, QColor(1, 2, 3, 4))
    assert image_identity(changed) != image_identity(image)
    hidden = image.copy()  # RGB under zero alpha is still source data
    hidden.setPixelColor(0, 0, QColor(10, 20, 30, 0))
    again = image.copy()
    again.setPixelColor(0, 0, QColor(11, 20, 30, 0))
    assert image_identity(hidden) != image_identity(again)


def test_same_bytes_with_a_different_size_have_different_identities():
    wide = _pattern(4, 2)
    raw = bytes(wide.constBits())
    tall = QImage(raw, 2, 4, 2 * 4, QImage.Format.Format_RGBA8888).copy()
    assert bytes(tall.constBits()) == raw
    assert (wide.width(), wide.height()) != (tall.width(), tall.height())
    assert image_identity(wide) != image_identity(tall)


def test_rgb32_and_rgba8888_with_the_same_opaque_pixels_have_one_identity():
    rgb32 = _pattern(fmt=QImage.Format.Format_RGB32, alpha=False)
    rgba = _pattern(fmt=QImage.Format.Format_RGBA8888, alpha=False)
    premultiplied = _pattern(fmt=QImage.Format.Format_ARGB32_Premultiplied, alpha=False)
    assert rgb32.format() != rgba.format()
    assert image_identity(rgb32) == image_identity(rgba) == image_identity(premultiplied)


def test_identity_of_a_png_without_density_is_independent_of_qapplication_lifecycle(tmp_path):
    """Qt gives a PNG without pHYs another density after QApplication starts."""
    import os
    import subprocess
    import sys

    image = QImage(24, 24, QImage.Format.Format_RGBA8888)
    image.fill(0xff112233)
    encoded = qimage_to_png_bytes(image)
    chunks, offset = [encoded[:8]], 8
    while offset < len(encoded):
        length = int.from_bytes(encoded[offset:offset+4], 'big') + 12
        if encoded[offset+4:offset+8] != b'pHYs':
            chunks.append(encoded[offset:offset+length])
        offset += length
    path = tmp_path / 'no-density.png'
    path.write_bytes(b''.join(chunks))
    code = '''
import sys
from pathlib import Path
from PySide6.QtWidgets import QApplication
from screen_selector.selector.persistence.source_material_identity import decode_source_material, image_identity
encoded = Path(sys.argv[1]).read_bytes()
headless = decode_source_material(encoded)
expected = image_identity(headless)
assert QApplication.instance() is None
app = QApplication([])
preview = decode_source_material(encoded, image_identity_sha256=expected)
assert headless == preview
assert image_identity(preview) == expected
print(expected)
'''
    result = subprocess.run([sys.executable, '-c', code, str(path)],
        env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'}, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == image_identity(image)
