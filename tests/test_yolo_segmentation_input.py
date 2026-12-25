import sys
from types import SimpleNamespace

import numpy as np
import pytest

from vision.cv_algorithms import segmentation


@pytest.mark.parametrize("model_path", ["local-seg.pt", "FastSAM-local.pt"])
def test_segmentation_preserves_bgr_numpy_input(monkeypatch, tmp_path, model_path):
    calls = []
    checkpoint = tmp_path / model_path
    checkpoint.write_bytes(b"test checkpoint")

    def capture_input(image, **kwargs):
        calls.append(image.copy())
        return []

    class CachedModel:
        def __init__(self, path):
            assert path == str(checkpoint)

        def to(self, device):
            return self

        __call__ = staticmethod(capture_input)
        predict = staticmethod(capture_input)

    monkeypatch.setitem(sys.modules, "ultralytics", SimpleNamespace(YOLO=CachedModel))
    monkeypatch.setattr(segmentation, "_yolo_model_cache", {})
    image = np.zeros((2, 2, 3), dtype=np.uint8)
    image[0, 0] = [12, 45, 230]
    mask, metrics = segmentation.run_yolo_segmentation(image, model_path=str(checkpoint), device="cpu")
    assert len(calls) == 1
    np.testing.assert_array_equal(calls[0], image)
    assert mask.shape == (2, 2)
    assert metrics["objects"] == 0
    assert "error" not in metrics


def test_yolo_custom_vocabulary_does_not_leak_into_next_request(monkeypatch, tmp_path):
    checkpoint = tmp_path / "model.pt"
    checkpoint.write_bytes(b"test checkpoint")
    loaded = []
    predicted = []

    class Model:
        def __init__(self, path):
            self.classes = ("default",)
            loaded.append(self)

        def to(self, device):
            return self

        def set_classes(self, classes):
            self.classes = tuple(classes)

        def predict(self, image, **kwargs):
            predicted.append(self.classes)
            return []

    monkeypatch.setitem(sys.modules, "ultralytics", SimpleNamespace(YOLO=Model))
    monkeypatch.setattr(segmentation, "_yolo_model_cache", {})
    for vocabulary in ([" cat "], ["cat"], None, ["dog"]):
        _, metrics = segmentation.run_yolo_segmentation(
            np.zeros((4, 4, 3), dtype=np.uint8), model_path=str(checkpoint),
            custom_classes=vocabulary, device="cpu",
        )
        assert "error" not in metrics
    assert predicted == [("cat",), ("cat",), ("default",), ("dog",)]
    assert len(loaded) == 3
    assert len(segmentation._yolo_model_cache) == 1


@pytest.mark.parametrize("filename,classes,error", [
    ("missing.pt", None, "Model file not found"),
    ("FastSAM-local.pt", ["cat"], "managed CLIP model"),
])
def test_yolo_rejects_unavailable_assets_before_sdk_load(monkeypatch, tmp_path, filename, classes, error):
    monkeypatch.chdir(tmp_path)
    if filename.startswith("FastSAM"):
        (tmp_path / filename).write_bytes(b"test checkpoint")

    def forbidden_load(*args, **kwargs):
        pytest.fail("SDK constructor must not run for unavailable assets")

    monkeypatch.setitem(sys.modules, "ultralytics", SimpleNamespace(YOLO=forbidden_load))
    _, metrics = segmentation.run_yolo_segmentation(
        np.zeros((4, 4, 3), dtype=np.uint8), model_path=filename,
        custom_classes=classes, device="cpu",
    )
    assert error in metrics["error"]


def test_yolo_class_setup_failure_is_not_unfiltered_success(monkeypatch, tmp_path):
    checkpoint = tmp_path / "world.pt"
    checkpoint.write_bytes(b"test checkpoint")

    class Model:
        def __init__(self, path):
            pass

        def to(self, device):
            return self

        def set_classes(self, classes):
            raise RuntimeError("text encoder unavailable")

        def predict(self, *args, **kwargs):
            pytest.fail("Prediction must not ignore the failed class request")

    monkeypatch.setitem(sys.modules, "ultralytics", SimpleNamespace(YOLO=Model))
    monkeypatch.setattr(segmentation, "_yolo_model_cache", {})
    _, metrics = segmentation.run_yolo_segmentation(
        np.zeros((4, 4, 3), dtype=np.uint8), model_path=str(checkpoint),
        custom_classes=["cat"], device="cpu",
    )
    assert metrics["error"] == "text encoder unavailable"


def test_yolo_method_resolves_selected_model_and_preserves_zero_confidence(monkeypatch, tmp_path):
    from screen_selector.cv.methods.seg_yolo.method import YoloSegCVMethod

    captured = {}

    def predict(image, **kwargs):
        captured.update(kwargs)
        return np.zeros(image.shape[:2], dtype=np.uint8), {"objects": 0, "detections": []}

    monkeypatch.setattr("screen_selector.cv.methods.seg_yolo.method.run_yolo_segmentation", predict)
    values = {"yolo.models_dir": str(tmp_path), "yolo.active_segment_model": "chosen-seg.pt"}
    settings = SimpleNamespace(get_setting=lambda key, default=None, **kwargs: values.get(key, default))
    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=settings))
    result = YoloSegCVMethod().run_as_step(
        np.zeros((8, 8, 3), dtype=np.uint8), {"confidence": 0.0}, {}, panel=panel,
    )
    assert "error" not in result.metrics
    assert captured["model_path"] == str(tmp_path / "chosen-seg.pt")
    assert captured["confidence"] == 0.0
