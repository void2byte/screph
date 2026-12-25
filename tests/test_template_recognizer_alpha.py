"""Check of alpha with the real TemplateRecognizer without screen capture."""

from copy import deepcopy
import logging
from pathlib import Path

import cv2
import numpy as np
from PIL import Image
import pytest

import vision.recognition as recognition


class ExternalCapture:
    def capture_screen_numpy(self, *_args, **_kwargs):
        pytest.fail("Alpha tests must not capture the screen")

    def close(self):
        pytest.fail("The recognizer must not close the external capture")


@pytest.fixture
def make_recognizer(monkeypatch):
    def forbidden_capture(*_args, **_kwargs):
        pytest.fail("Do not create an internal capture when one was provided")

    monkeypatch.setattr(recognition, "ScreenCapture", forbidden_capture)
    instances = []

    def create(root, *, autoload=False):
        instance = recognition.TemplateRecognizer(
            {"templates_dir": str(root), "autoload_templates": autoload},
            screen_capture=ExternalCapture(),
        )
        instances.append(instance)
        return instance

    yield create
    for instance in instances:
        instance.close()


def _pixels(alpha="opaque", *, black=False):
    pixels = np.random.default_rng(20260918).integers(
        0, 256, (9, 13, 4), dtype=np.uint8
    )
    if black:
        pixels[:, :, :3] = 0
    if alpha == "zero":
        pixels[:, :, 3] = 0
    elif alpha == "partial":
        # Preserve the existing binary (> 0) interpretation, including alpha=1.
        pixels[:, :, 3] = np.resize(np.array([0, 1, 64, 255], dtype=np.uint8), (9, 13))
    elif alpha == "low-positive":
        pixels[:, :, 3] = 1
    else:
        pixels[:, :, 3] = 255
    return pixels


def _input(kind, pixels, tmp_path):
    if kind == "array":
        return pixels.copy()
    rgba = Image.fromarray(cv2.cvtColor(pixels, cv2.COLOR_BGRA2RGBA))
    if kind == "pil":
        return rgba
    path = tmp_path / "input.png"
    rgba.save(path)
    return str(path)


def _files(root):
    return {str(p.relative_to(root)): p.read_bytes()
            for p in root.rglob("*") if p.is_file()}


def _assert_state_unchanged(instance, previous, values):
    assert instance.templates.keys() == previous.keys()
    for name, record in previous.items():
        assert instance.templates[name] is record
        assert record.keys() == values[name].keys()
        for key, expected in values[name].items():
            if isinstance(expected, np.ndarray):
                np.testing.assert_array_equal(record[key], expected)
            else:
                assert record[key] == expected


def _assert_not_matchable(instance, name, monkeypatch):
    def forbidden_match(*_args, **_kwargs):
        pytest.fail("A rejected template must not reach cv2.matchTemplate")

    frame = np.random.default_rng(17).integers(0, 256, (35, 47, 3), dtype=np.uint8)
    with monkeypatch.context() as patch:
        patch.setattr(recognition.cv2, "matchTemplate", forbidden_match)
        assert instance.find_template_match_in_image(name, frame) is None
        assert instance.find_template_in_image(name, frame) is None
        assert instance.find_all_templates_in_image(name, frame) == []
        # These methods must stop before asking even the external capture.
        assert instance.find_template(name) is None
        assert instance.find_all_templates(name) == []


def _assert_matches(instance, name, pixels):
    bgr = (cv2.cvtColor(pixels, cv2.COLOR_GRAY2BGR) if pixels.ndim == 2
           else pixels[:, :, :3].copy())
    patch_pixels = bgr.copy()
    if pixels.ndim == 3 and pixels.shape[2] == 4:
        hidden = pixels[:, :, 3] == 0
        # The RGB beneath transparent pixels must not affect the match.
        patch_pixels[hidden] = 255 - patch_pixels[hidden]
    frame = np.random.default_rng(18).integers(0, 256, (35, 47, 3), dtype=np.uint8)
    frame[11:20, 19:32] = patch_pixels
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    expected_box = (19, 11, 32, 20)
    result = instance.find_template_match_in_image(name, rgb, threshold=0.999)
    assert result is not None
    assert result.bbox == expected_box
    assert np.isfinite(result.confidence) and result.confidence >= 0.999
    assert instance.find_template_in_image(name, rgb, threshold=0.999) == expected_box
    assert instance.find_all_templates_in_image(name, rgb, threshold=0.999) == [expected_box]


@pytest.mark.parametrize("kind", ["array", "pil", "path"])
@pytest.mark.parametrize("existing", [False, True], ids=["new", "replacement"])
@pytest.mark.parametrize("black", [False, True], ids=["hidden-texture", "hidden-black"])
def test_add_rejects_all_zero_alpha_before_io(
    make_recognizer, tmp_path, monkeypatch, caplog, kind, existing, black
):
    root = tmp_path / "templates"
    instance = make_recognizer(root)
    if existing:
        assert instance.add_template("target", _pixels("partial"))
        assert instance.add_template("unrelated", _pixels())
        (root / "other-operation.tmp").write_bytes(b"do not touch")
    image = _input(kind, _pixels("zero", black=black), tmp_path)
    previous, values = dict(instance.templates), deepcopy(instance.templates)
    files_before, root_existed = _files(tmp_path), root.exists()

    def forbidden_write(*_args, **_kwargs):
        pytest.fail("All-zero alpha must be rejected before filesystem writes")

    with caplog.at_level(logging.ERROR, logger=recognition.logger.name):
        with monkeypatch.context() as patch:
            patch.setattr(recognition.cv2, "imwrite", forbidden_write)
            patch.setattr(recognition.os, "makedirs", forbidden_write)
            assert instance.add_template("target", image) is False
    assert "Полностью прозрачный шаблон" in caplog.text
    assert "target" in caplog.text
    assert root.exists() == root_existed
    assert _files(tmp_path) == files_before
    _assert_state_unchanged(instance, previous, values)
    if existing:
        _assert_matches(instance, "target", _pixels("partial"))
    else:
        assert "target" not in instance.templates
        _assert_not_matchable(instance, "target", monkeypatch)


@pytest.mark.parametrize("black", [False, True], ids=["hidden-texture", "hidden-black"])
def test_load_rejects_all_zero_alpha_and_continues(
    make_recognizer, tmp_path, monkeypatch, caplog, black
):
    root = tmp_path / "templates"
    root.mkdir()
    assert cv2.imwrite(str(root / "hidden.png"), _pixels("zero", black=black))
    assert cv2.imwrite(str(root / "valid.png"), _pixels())
    before = _files(root)
    with caplog.at_level(logging.ERROR, logger=recognition.logger.name):
        instance = make_recognizer(root, autoload=True)
    assert "Полностью прозрачный шаблон" in caplog.text
    assert "hidden.png" in caplog.text
    assert set(instance.templates) == {"valid"}
    assert _files(root) == before
    _assert_not_matchable(instance, "hidden", monkeypatch)
    _assert_matches(instance, "valid", _pixels())


@pytest.mark.parametrize("kind", ["array", "pil", "path"])
@pytest.mark.parametrize("alpha", ["opaque", "partial", "low-positive"])
def test_valid_alpha_add_reload_and_matching(
    make_recognizer, tmp_path, kind, alpha
):
    pixels = _pixels(alpha)
    root = tmp_path / "templates"
    instance = make_recognizer(root)
    assert instance.add_template("valid", _input(kind, pixels, tmp_path)) is True
    np.testing.assert_array_equal(cv2.imread(str(root / "valid.png"), cv2.IMREAD_UNCHANGED), pixels)
    for owner in (instance, make_recognizer(root, autoload=True)):
        record = owner.templates["valid"]
        np.testing.assert_array_equal(record["image"], pixels[:, :, :3])
        np.testing.assert_array_equal(record["gray"], cv2.cvtColor(pixels, cv2.COLOR_BGRA2GRAY))
        if alpha == "partial":
            np.testing.assert_array_equal(record["mask"], (pixels[:, :, 3] > 0).astype(np.uint8) * 255)
        else:
            assert record["mask"] is None
        _assert_matches(owner, "valid", pixels)


def test_reloading_invalid_file_does_not_replace_previous_valid_record(
    make_recognizer, tmp_path, caplog
):
    instance = make_recognizer(tmp_path)
    assert instance.add_template("target", _pixels())
    previous, values = dict(instance.templates), deepcopy(instance.templates)
    # External replacement on disk; loader must not overwrite its valid snapshot.
    assert cv2.imwrite(str(tmp_path / "target.png"), _pixels("zero"))
    files_before = _files(tmp_path)
    with caplog.at_level(logging.ERROR, logger=recognition.logger.name):
        assert instance.load_templates() is None
    assert "Полностью прозрачный шаблон" in caplog.text
    _assert_state_unchanged(instance, previous, values)
    assert _files(tmp_path) == files_before
    _assert_matches(instance, "target", _pixels())


@pytest.mark.parametrize("kind", ["gray", "bgr"])
def test_templates_without_alpha_keep_working(make_recognizer, tmp_path, kind):
    pixels = _pixels()[:, :, :3].copy()
    if kind == "gray":
        pixels = cv2.cvtColor(pixels, cv2.COLOR_BGR2GRAY)
    instance = make_recognizer(tmp_path)
    assert instance.add_template("valid", pixels)
    for owner in (instance, make_recognizer(tmp_path, autoload=True)):
        assert owner.templates["valid"]["mask"] is None
        _assert_matches(owner, "valid", pixels)


def test_flat_image_areas_do_not_match_a_masked_template(make_recognizer, tmp_path):
    """Under the mask a flat area has no variance: OpenCV scores it NaN or infinite."""
    pixels = _pixels("partial")
    instance = make_recognizer(tmp_path / "templates")
    assert instance.add_template("masked", pixels) is True
    frame = np.zeros((60, 80, 3), dtype=np.uint8)
    frame[:, 40:] = 37
    assert instance.find_template_match_in_image("masked", frame, threshold=0.9) is None
    assert instance.find_all_templates_in_image("masked", frame, threshold=0.9) == []
    frame[30:39, 20:33] = cv2.cvtColor(pixels[:, :, :3], cv2.COLOR_BGR2RGB)
    result = instance.find_template_match_in_image("masked", frame, threshold=0.999)
    assert result is not None and result.bbox == (20, 30, 33, 39)
    assert np.isfinite(result.confidence)
    assert instance.find_all_templates_in_image("masked", frame, threshold=0.999) == [(20, 30, 33, 39)]
