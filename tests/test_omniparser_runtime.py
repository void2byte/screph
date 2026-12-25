import sys
from contextlib import nullcontext
from types import SimpleNamespace
from pathlib import Path

import numpy as np
import pytest

from vision.cv_algorithms import omniparser
from vision.omniparser.models_registry import get_model_info


@pytest.mark.parametrize("kind", ["detect", "caption"])
def test_omniparser_cache_tracks_path_and_requested_device(monkeypatch, tmp_path, kind):
    folders = [tmp_path / "one", tmp_path / "two"]
    for folder in folders:
        folder.mkdir()
        (folder / "model.pt").write_bytes(b"checkpoint")
        if kind == "caption":
            for name in get_model_info("icon_caption_v2").required_local_files:
                (folder / name).write_bytes(b"fixture")
    monkeypatch.setattr(omniparser, "_icon_detect_cache", {})
    monkeypatch.setattr(omniparser, "_icon_caption_cache", {})
    monkeypatch.setattr(omniparser, "_caption_code", None)
    loaded = []

    class Model:
        def __init__(self, path):
            self.path = str(path)
            loaded.append(self)

        def to(self, device):
            self.device = device
            return self

        @classmethod
        def from_pretrained(cls, path, **kwargs):
            assert kwargs["local_files_only"] is True
            assert "trust_remote_code" not in kwargs
            return cls(path)

    class ProcessorLoader:
        @classmethod
        def from_pretrained(cls, path, **kwargs):
            assert kwargs["local_files_only"] is True
            assert "trust_remote_code" not in kwargs
            return SimpleNamespace(path=str(path))

    monkeypatch.setitem(sys.modules, "ultralytics", SimpleNamespace(YOLO=Model))
    monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(
        CLIPImageProcessor=ProcessorLoader,
        BartTokenizerFast=lambda *, tokenizer_file: SimpleNamespace(path=str(Path(tokenizer_file).parent)),
    ))
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(float16="float16", float32="float32"))

    monkeypatch.setattr(omniparser, "LocalFlorenceCode", lambda root: SimpleNamespace(
        config_class=ProcessorLoader, model_class=Model,
        processor_class=lambda *, image_processor, tokenizer: SimpleNamespace(path=image_processor.path),
        close=lambda: None,
    ))
    loader = getattr(omniparser, f"_load_icon_{kind}_model")
    results = []
    for folder, device in [
        (folders[0], "cpu"), (folders[0], "cpu"),
        (folders[1], "cpu"), (folders[1], "cuda:1"), (folders[1], "cuda:1"),
    ]:
        result = loader(str(folder), device=device)
        if kind == "caption":
            model, processor = result
            assert model.path == processor.path
        else:
            model = result
        assert model.device == device
        assert model.path.startswith(str(folder))
        results.append(model)
    assert results[0] is results[1]
    assert results[3] is results[4]
    assert len(loaded) == 3
    with pytest.raises(FileNotFoundError):
        loader(str(tmp_path / "missing"), device="cpu")


def test_omniparser_caption_preserves_color_and_reports_generation_failure(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(no_grad=nullcontext))
    captured = {}

    class Inputs(dict):
        def to(self, device, *, dtype):
            captured["placement"] = (device, dtype)
            return self

    class Processor:
        def __call__(self, *, images, text, return_tensors):
            captured["image"] = np.array(images)
            captured["text"] = text
            return Inputs()

        def decode(self, value, **kwargs):
            return "red icon"

    model = SimpleNamespace(
        parameters=lambda: iter([SimpleNamespace(device="cpu", dtype="float32")]),
        generate=lambda **kwargs: [[1]],
    )
    image = np.array([[[0, 0, 255]]], dtype=np.uint8)
    caption = omniparser._generate_caption(image, (0, 0, 1, 1), model, Processor())
    assert caption == "red icon"
    assert captured["image"].tolist() == [[[255, 0, 0]]]
    assert captured["placement"] == ("cpu", "float32")
    assert captured["text"] == "<CAPTION>"

    def fail(**kwargs):
        raise RuntimeError("generation failed")

    model.generate = fail
    with pytest.raises(RuntimeError, match="generation failed"):
        omniparser._generate_caption(image, (0, 0, 1, 1), model, Processor())


def test_omniparser_does_not_silently_disable_requested_captioning(monkeypatch):
    detector = SimpleNamespace(predict=lambda *args, **kwargs: [SimpleNamespace(boxes=[object()])])
    monkeypatch.setattr(omniparser, "_load_icon_detect_model", lambda *args, **kwargs: detector)

    def unavailable(*args, **kwargs):
        raise RuntimeError("caption model missing")

    monkeypatch.setattr(omniparser, "_load_icon_caption_model", unavailable)
    with pytest.raises(RuntimeError, match="caption model missing"):
        omniparser.run_omniparser(
            np.zeros((4, 4, 3), dtype=np.uint8),
            icon_detect_path="detect", icon_caption_path="caption", device="cpu",
        )


def test_omniparser_runner_uses_injected_model_directory_and_cpu_preference(monkeypatch, tmp_path):
    from screen_selector.cv.methods.omniparser.runner import run_omniparser_method

    captured = {}

    class Manager:
        def __init__(self, *, models_dir):
            captured["models_dir"] = models_dir

        def get_model_path(self, key):
            return str(tmp_path / key)

    monkeypatch.setattr("vision.omniparser.model_manager.OmniParserModelManager", Manager)
    monkeypatch.setattr(
        "vision.omniparser.models_registry.get_recommended_models",
        lambda: {"icon_detect": "detect", "icon_caption": "caption"},
    )

    def detector(path, *, device):
        captured["device"] = device
        captured["path"] = path
        return SimpleNamespace(predict=lambda *args, **kwargs: [])

    monkeypatch.setattr(omniparser, "_load_icon_detect_model", detector)
    values = {"omniparser.models_dir": str(tmp_path), "omniparser.gpu_enabled": False}
    settings = SimpleNamespace(get_setting=lambda key, default=None, **kwargs: values.get(key, default))
    panel = SimpleNamespace(mw=SimpleNamespace(settings_manager=settings))
    _, _, metrics = run_omniparser_method(
        np.zeros((4, 4, 3), dtype=np.uint8), {"enable_captioning": False}, panel=panel,
    )
    assert "error" not in metrics
    assert captured == {"models_dir": str(tmp_path), "device": "cpu", "path": str(tmp_path / "detect")}
