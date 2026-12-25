"""Atomic template publication through the real recognizer; no screen capture."""

from pathlib import Path

import cv2
import numpy as np
from PIL import Image
import pytest

import vision.recognition as recognition


class ExternalCapture:
    def capture_screen_numpy(self, *_args, **_kwargs):
        pytest.fail("Template persistence must not capture the screen")

    def close(self):
        pytest.fail("The recognizer must not close its external capture")


@pytest.fixture
def recognizer(tmp_path, monkeypatch):
    def forbidden_capture(*_args, **_kwargs):
        pytest.fail("An external capture was provided; do not create another")

    monkeypatch.setattr(recognition, "ScreenCapture", forbidden_capture)
    instance = recognition.TemplateRecognizer(
        {"templates_dir": str(tmp_path / "templates"), "autoload_templates": False},
        screen_capture=ExternalCapture(),
    )
    yield instance
    instance.close()


def _pixels(seed):
    return np.random.default_rng(seed).integers(0, 256, (9, 13, 3), dtype=np.uint8)


def _input(kind, pixels, tmp_path):
    if kind == "array":
        return pixels, ".png"
    if kind == "pil":
        return Image.fromarray(cv2.cvtColor(pixels, cv2.COLOR_BGR2RGB)), ".png"
    source = tmp_path / "input.bmp"
    assert cv2.imwrite(str(source), pixels)
    return str(source), ".bmp"


def _file_snapshot(root):
    return {path.name: path.read_bytes() for path in root.iterdir()}


def _memory_snapshot(instance):
    records = dict(instance.templates)
    values = {
        name: {key: value.copy() if isinstance(value, np.ndarray) else value
               for key, value in record.items()}
        for name, record in records.items()
    }
    return records, values


def _assert_memory_unchanged(instance, snapshot):
    records, values = snapshot
    assert instance.templates.keys() == records.keys()
    for name, previous in records.items():
        assert instance.templates[name] is previous
        assert previous.keys() == values[name].keys()
        for key, expected in values[name].items():
            if isinstance(expected, np.ndarray):
                np.testing.assert_array_equal(previous[key], expected)
            else:
                assert previous[key] == expected


@pytest.mark.parametrize("kind", ["array", "pil", "path"])
def test_add_and_replace_publish_memory_only_after_file_commit(
    recognizer, tmp_path, monkeypatch, kind
):
    root = Path(recognizer.templates_dir)
    for seed in (1, 2):
        pixels = _pixels(seed)
        image, extension = _input(kind, pixels, tmp_path)
        target = root / ("target" + extension)
        previous = recognizer.templates.get("target")
        previous_bytes = target.read_bytes() if target.exists() else None
        writes, replacements = [], []
        real_write, real_replace = cv2.imwrite, recognition.os.replace

        def write(path, data):
            candidate = Path(path)
            before = target.read_bytes() if target.exists() else None
            record = recognizer.templates.get("target")
            result = real_write(path, data)
            after = target.read_bytes() if target.exists() else None
            writes.append((candidate, before, after, record))
            return result

        def replace(source, destination):
            before = recognizer.templates.get("target")
            real_replace(source, destination)
            replacements.append((Path(source), Path(destination), before,
                                 recognizer.templates.get("target"),
                                 Path(destination).read_bytes()))

        with monkeypatch.context() as patch:
            patch.setattr(recognition.cv2, "imwrite", write)
            patch.setattr(recognition.os, "replace", replace)
            assert recognizer.add_template("target", image) is True

        assert len(writes) == len(replacements) == 1
        candidate, before, after, record = writes[0]
        assert candidate.parent == target.parent
        assert candidate != target and candidate.suffix == target.suffix
        assert not candidate.exists()
        assert before == after == previous_bytes
        assert record is previous
        source, destination, before_record, after_record, published = replacements[0]
        assert source == candidate and destination == target
        assert before_record is after_record is previous
        assert published == target.read_bytes() and published
        assert recognizer.templates["target"] is not previous
        assert set(root.iterdir()) == {target}
        np.testing.assert_array_equal(cv2.imread(str(target)), pixels)
        np.testing.assert_array_equal(recognizer.templates["target"]["image"], pixels)
        np.testing.assert_array_equal(recognizer.templates["target"]["gray"],
                                      cv2.cvtColor(pixels, cv2.COLOR_BGR2GRAY))
        assert recognizer.templates["target"]["path"] == str(target)
        assert recognizer.templates["target"]["width"] == 13
        assert recognizer.templates["target"]["height"] == 9
        if previous_bytes is not None:
            assert target.read_bytes() != previous_bytes

        # The committed image must also survive a fresh instance loading disk.
        with recognition.TemplateRecognizer(
            {"templates_dir": str(root)}, screen_capture=ExternalCapture()
        ) as reloaded:
            np.testing.assert_array_equal(reloaded.templates["target"]["image"], pixels)


@pytest.mark.parametrize("existing", [False, True], ids=["new", "replacement"])
def test_reader_sees_only_published_templates_during_write(recognizer, monkeypatch, existing):
    root = Path(recognizer.templates_dir)
    previous_pixels, next_pixels = _pixels(50), _pixels(51)
    if existing:
        assert recognizer.add_template("target", previous_pixels)
    real_replace = recognition.os.replace
    inspected = []

    with recognition.TemplateRecognizer(
        {"templates_dir": str(root), "autoload_templates": False},
        screen_capture=ExternalCapture(),
    ) as reader:
        def inspect_then_commit(source, destination):
            # The candidate is fully encoded but has not been published yet.
            np.testing.assert_array_equal(cv2.imread(str(source)), next_pixels)
            reader.load_templates()
            assert set(reader.templates) == ({"target"} if existing else set())
            if existing:
                np.testing.assert_array_equal(reader.templates["target"]["image"], previous_pixels)
            inspected.append(Path(source))
            real_replace(source, destination)

        monkeypatch.setattr(recognition.os, "replace", inspect_then_commit)
        assert recognizer.add_template("target", next_pixels)
        assert len(inspected) == 1 and not inspected[0].exists()
        reader.load_templates()
        assert set(reader.templates) == {"target"}
        np.testing.assert_array_equal(reader.templates["target"]["image"], next_pixels)


@pytest.mark.parametrize("extension", [".png", ".jpg", ".jpeg", ".bmp"])
def test_loader_ignores_abandoned_candidates_without_deleting_them(recognizer, monkeypatch, extension):
    assert recognizer.add_template("target", _pixels(52))
    root = Path(recognizer.templates_dir)
    # Other dot-prefixed names remain ordinary templates.
    assert recognizer.add_template(".user-template", _pixels(53))
    complete = root / (".screph-template-abandoned" + extension)
    partial = root / (".screph-template-partial" + extension)
    assert cv2.imwrite(str(complete), _pixels(54))
    partial.write_bytes(b"incomplete image")
    files_before = _file_snapshot(root)
    real_read = cv2.imread

    def read_published_only(path, *args, **kwargs):
        if Path(path) in (complete, partial):
            pytest.fail("A reader must not decode an unpublished candidate")
        return real_read(path, *args, **kwargs)

    monkeypatch.setattr(recognition.cv2, "imread", read_published_only)
    with recognition.TemplateRecognizer(
        {"templates_dir": str(root)}, screen_capture=ExternalCapture()
    ) as reader:
        assert set(reader.templates) == {"target", ".user-template"}
        np.testing.assert_array_equal(reader.templates["target"]["image"], _pixels(52))
        np.testing.assert_array_equal(reader.templates[".user-template"]["image"], _pixels(53))
    assert _file_snapshot(root) == files_before


def test_reserved_temporary_name_is_rejected_before_writing(recognizer):
    assert recognizer.add_template(".screph-template-user", _pixels(55)) is False
    assert not recognizer.templates
    assert not Path(recognizer.templates_dir).exists()


@pytest.mark.parametrize("kind", ["array", "pil", "path"])
@pytest.mark.parametrize("existing", [False, True], ids=["new", "replacement"])
@pytest.mark.parametrize("failure", ["false", "write-exception", "replace-exception"])
def test_failed_write_preserves_files_and_memory(
    recognizer, tmp_path, monkeypatch, kind, existing, failure
):
    root = Path(recognizer.templates_dir)
    root.mkdir()
    if existing:
        image, _ = _input(kind, _pixels(10), tmp_path)
        assert recognizer.add_template("target", image)
    # Cleanup must not sweep other operations' files or other templates.
    (root / ".screph-template-other.tmp").write_bytes(b"another operation")
    assert recognizer.add_template("unrelated", _pixels(11))
    image, extension = _input(kind, _pixels(12), tmp_path)
    target = root / ("target" + extension)
    files_before = _file_snapshot(root)
    memory_before = _memory_snapshot(recognizer)
    writes, replacements = [], []
    real_write = cv2.imwrite

    def write(path, data):
        candidate = Path(path)
        writes.append(candidate)
        if failure == "replace-exception":
            return real_write(path, data)
        # Model an encoder that has already written part of the file.
        candidate.write_bytes(b"partially written image")
        if failure == "write-exception":
            raise cv2.error("injected encoder exception")
        return False

    def replace(source, destination):
        replacements.append((Path(source), Path(destination)))
        raise PermissionError("injected publication failure")

    with monkeypatch.context() as patch:
        patch.setattr(recognition.cv2, "imwrite", write)
        patch.setattr(recognition.os, "replace", replace)
        result = recognizer.add_template("target", image)

    assert result is False
    assert len(writes) == 1
    assert writes[0].parent == target.parent and writes[0] != target
    assert writes[0].suffix == target.suffix
    assert not writes[0].exists()
    assert replacements == ([(writes[0], target)] if failure == "replace-exception" else [])
    assert _file_snapshot(root) == files_before
    _assert_memory_unchanged(recognizer, memory_before)


@pytest.mark.parametrize("existing", [False, True], ids=["new", "replacement"])
def test_empty_output_cannot_be_published(recognizer, tmp_path, monkeypatch, existing):
    root = Path(recognizer.templates_dir)
    root.mkdir()
    if existing:
        assert recognizer.add_template("target", _pixels(20))
    files_before, memory_before = _file_snapshot(root), _memory_snapshot(recognizer)
    monkeypatch.setattr(recognition.cv2, "imwrite", lambda *_args: True)
    assert recognizer.add_template("target", _pixels(21)) is False
    assert _file_snapshot(root) == files_before
    _assert_memory_unchanged(recognizer, memory_before)


@pytest.mark.parametrize("shape", [(0, 13, 3), (9, 13, 2)], ids=["empty", "invalid-channels"])
def test_image_preparation_fails_before_writing(recognizer, monkeypatch, shape):
    assert recognizer.add_template("target", _pixels(30))
    root = Path(recognizer.templates_dir)
    files_before, memory_before = _file_snapshot(root), _memory_snapshot(recognizer)
    writes = []

    def unexpected_write(*args):
        writes.append(args)
        return False

    monkeypatch.setattr(recognition.cv2, "imwrite", unexpected_write)
    assert recognizer.add_template("target", np.zeros(shape, dtype=np.uint8)) is False
    assert writes == []
    assert _file_snapshot(root) == files_before
    _assert_memory_unchanged(recognizer, memory_before)


@pytest.mark.parametrize("kind", ["gray-array", "gray-pil", "bgra-array", "rgba-pil"])
def test_original_channels_survive_publication(recognizer, kind):
    pixels = _pixels(40)
    if kind.startswith("gray"):
        original = cv2.cvtColor(pixels, cv2.COLOR_BGR2GRAY)
        image = original if kind == "gray-array" else Image.fromarray(original)
        expected_image = original
        expected_mask = None
    else:
        alpha = np.full(pixels.shape[:2], 255, dtype=np.uint8)
        alpha[:, :3] = 0
        original = np.dstack((pixels, alpha))
        image = (original if kind == "bgra-array" else
                 Image.fromarray(cv2.cvtColor(original, cv2.COLOR_BGRA2RGBA)))
        expected_image = pixels
        expected_mask = alpha
    assert recognizer.add_template("target", image) is True
    target = Path(recognizer.templates_dir) / "target.png"
    np.testing.assert_array_equal(cv2.imread(str(target), cv2.IMREAD_UNCHANGED), original)
    np.testing.assert_array_equal(recognizer.templates["target"]["image"], expected_image)
    if expected_mask is None:
        assert recognizer.templates["target"]["mask"] is None
    else:
        np.testing.assert_array_equal(recognizer.templates["target"]["mask"], expected_mask)
    assert set(target.parent.iterdir()) == {target}
