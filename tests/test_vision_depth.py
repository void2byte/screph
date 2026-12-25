from __future__ import annotations

import io
import json
import sys
import types
import zipfile

import numpy as np
import pytest
from PIL import Image

from vision.depth import DepthMap, colourize_depth, estimate_depth, export_depth, load_depth


def test_depth_payload_round_trip_and_tamper_detection():
    depth = DepthMap(
        np.array([[1.25, np.nan], [2.5, 0]], dtype=np.float32),
        np.array([[True, False], [True, False]]),
        "metric_depth", "m", {"source": "test"},
    )
    payload = depth.to_payload()
    restored = DepthMap.from_payload(json.loads(json.dumps(payload)))
    np.testing.assert_array_equal(restored.values, [[1.25, 0], [2.5, 0]])
    np.testing.assert_array_equal(restored.valid_mask, depth.valid_mask)
    assert restored.provenance == depth.provenance
    assert restored.values.flags.writeable is False
    payload["values_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="digest|mismatch"):
        DepthMap.from_payload(payload)


def test_depth_payload_rejects_invalid_dimensions_and_semantics():
    with pytest.raises(ValueError, match="positive"):
        DepthMap(np.array([[0]], dtype=np.float32), np.array([[True]]), "metric_depth", "m", {})
    with pytest.raises(ValueError, match="units"):
        DepthMap(np.array([[1]], dtype=np.float32), np.array([[True]]), "metric_depth", "relative", {})
    depth = DepthMap(np.array([[0]], dtype=np.float32), np.array([[True]]), "relative_inverse_depth", "relative", {})
    payload = depth.to_payload()
    payload["shape"] = [4097, 1]
    with pytest.raises(ValueError, match="bounds"):
        DepthMap.from_payload(payload)


def test_preview_is_bgr_masked_and_does_not_change_raw_values():
    depth = DepthMap(np.array([[0, 10], [20, 0]], dtype=np.float32),
                     np.array([[True, True], [True, False]]),
                     "relative_inverse_depth", "relative", {})
    before = depth.values.copy()
    preview = colourize_depth(depth, "gray", minimum=0, maximum=20)
    assert preview.dtype == np.uint8 and preview.shape == (2, 2, 3)
    np.testing.assert_array_equal(preview[0, 1], [128, 128, 128])
    np.testing.assert_array_equal(preview[1, 1], [0, 0, 0])
    np.testing.assert_array_equal(depth.values, before)


def test_numeric_import_and_atomic_npz_round_trip(tmp_path):
    image_path = tmp_path / "sensor.png"
    Image.fromarray(np.array([[1000, 0], [2000, 500]], dtype=np.uint16)).save(image_path)
    depth = load_depth(image_path, units="mm", expected_shape=(2, 2))
    assert depth.semantics == "metric_depth" and depth.units == "m"
    assert depth.provenance["sensor_verified"] is False
    np.testing.assert_array_equal(depth.values, [[1, 0], [2, .5]])
    np.testing.assert_array_equal(depth.valid_mask, [[True, False], [True, True]])
    target = tmp_path / "depth.npz"
    export_depth(target, depth)
    restored = load_depth(target, expected_shape=(2, 2))
    np.testing.assert_array_equal(restored.values, depth.values)
    np.testing.assert_array_equal(restored.valid_mask, depth.valid_mask)
    assert restored.provenance["source_sha256"]


def test_numeric_import_rejects_shape_and_pickle(tmp_path):
    source = tmp_path / "depth.npy"
    np.save(source, np.array([[1, 2]], dtype=np.float32))
    with pytest.raises(ValueError, match="shape"):
        load_depth(source, expected_shape=(2, 2))
    np.save(source, np.array([[object()]], dtype=object))
    with pytest.raises(ValueError):
        load_depth(source)


def test_npz_rejects_claimed_oversized_array_before_loading(tmp_path):
    header = io.BytesIO()
    np.lib.format.write_array_header_1_0(header, {
        "descr": "<f4", "fortran_order": False, "shape": (5000, 5000),
    })
    source = tmp_path / "claimed-large.npz"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("values.npy", header.getvalue())
        archive.writestr("valid_mask.npy", b"placeholder")
        archive.writestr("metadata.npy", b"placeholder")
    with pytest.raises(ValueError, match="header and byte count"):
        load_depth(source)


def test_npy_rejects_claimed_oversized_array_before_mapping(tmp_path):
    source = tmp_path / "claimed-large.npy"
    with source.open("wb") as handle:
        np.lib.format.write_array_header_1_0(handle, {
            "descr": "<f4", "fortran_order": False, "shape": (5000, 5000),
        })
    with pytest.raises(ValueError, match="bounds"):
        load_depth(source)


def _model_dir(path, *, profile="relative_small"):
    path.mkdir()
    metric = profile != "relative_small"
    config = {
        "model_type": "depth_anything",
        "backbone_config": {"model_type": "dinov2", "hidden_size": 384,
                            "num_attention_heads": 6, "patch_size": 14,
                            "out_indices": [3, 6, 9, 12],
                            "out_features": ["stage3", "stage6", "stage9", "stage12"],
                            "reshape_hidden_states": False},
        "neck_hidden_sizes": [48, 96, 192, 384],
        "reassemble_hidden_size": 384,
        "fusion_hidden_size": 64,
        "head_hidden_size": 32,
    }
    if metric:
        config["depth_estimation_type"] = "metric"
        config["max_depth"] = 20 if profile == "metric_indoor_small" else 80
    (path / "config.json").write_text(json.dumps(config), encoding="utf-8")
    (path / "preprocessor_config.json").write_text(json.dumps({
        "image_processor_type": "DPTImageProcessor",
        "do_resize": True,
        "keep_aspect_ratio": True,
        "ensure_multiple_of": 14,
        "size": {"height": 518, "width": 518},
        "do_pad": False,
        "size_divisor": None,
    }), encoding="utf-8")
    (path / "model.safetensors").write_bytes(b"mock weights")
    return path


def test_mocked_local_inference_semantics_offline_and_cleanup(tmp_path, monkeypatch):
    torch = pytest.importorskip("torch")
    root = _model_dir(tmp_path / "model", profile="metric_indoor_small")
    calls = []

    class Processor:
        @classmethod
        def from_pretrained(cls, path, **kwargs):
            calls.append(("processor", path, kwargs))
            return cls()

        def __call__(self, *, images, return_tensors):
            assert images.shape == (2, 3, 3) and return_tensors == "pt"
            return {"pixel_values": torch.zeros((1, 3, 2, 3))}

    class Model:
        @classmethod
        def from_pretrained(cls, path, **kwargs):
            calls.append(("model", path, kwargs))
            return cls()

        def to(self, device):
            assert device == "cpu"
            return self

        def eval(self):
            calls.append(("eval",))

        def __call__(self, **kwargs):
            calls.append(("infer",))
            return types.SimpleNamespace(predicted_depth=torch.full((1, 2, 3), 2.0))

    monkeypatch.setitem(sys.modules, "transformers", types.SimpleNamespace(
        AutoImageProcessor=Processor, AutoModelForDepthEstimation=Model,
        __version__="4.45.0"))
    depth = estimate_depth(np.zeros((2, 3, 3), dtype=np.uint8), model_path=root,
                           profile="metric_indoor_small", checkpoint=lambda: None)
    assert depth.semantics == "metric_depth" and depth.units == "m"
    np.testing.assert_allclose(depth.values, 2.0)
    assert len(depth.provenance["model_files_sha256"]) == 3
    assert depth.provenance["transformers_version"] == "4.45.0"
    for kind, _, kwargs in (calls[0], calls[1]):
        assert kwargs["local_files_only"] is True
        assert kwargs["trust_remote_code"] is False
    assert calls[1][2]["use_safetensors"] is True
    assert calls[-1] == ("infer",)
    assert estimate_depth(np.zeros((2, 3, 3), dtype=np.uint8), model_path=root,
                          profile="metric_indoor_small").values.shape == (2, 3)


def test_inference_rejects_profile_mismatch_remote_code_and_cancellation(tmp_path):
    root = _model_dir(tmp_path / "model")
    image = np.zeros((2, 2, 3), dtype=np.uint8)
    with pytest.raises(ValueError, match="semantics"):
        estimate_depth(image, model_path=root, profile="metric_outdoor_small")
    config_path = root / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["auto_map"] = {"AutoModel": "custom.py"}
    config_path.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match="remote code"):
        estimate_depth(image, model_path=root)
    with pytest.raises(InterruptedError):
        estimate_depth(image, model_path=root, checkpoint=lambda: False)


def test_inference_loader_failure_releases_session_lock(tmp_path, monkeypatch):
    pytest.importorskip("torch")
    root = _model_dir(tmp_path / "model")

    class BrokenProcessor:
        @classmethod
        def from_pretrained(cls, *args, **kwargs):
            raise RuntimeError("broken local processor")

    monkeypatch.setitem(sys.modules, "transformers", types.SimpleNamespace(
        AutoImageProcessor=BrokenProcessor, AutoModelForDepthEstimation=object,
        __version__="4.45.0"))
    image = np.zeros((2, 2, 3), dtype=np.uint8)
    for _ in range(2):
        with pytest.raises(RuntimeError, match="broken local processor"):
            estimate_depth(image, model_path=root)


def test_inference_rejects_old_transformers_before_model_allocation(tmp_path, monkeypatch):
    pytest.importorskip("torch")
    root = _model_dir(tmp_path / "model")
    monkeypatch.setitem(sys.modules, "transformers", types.SimpleNamespace(
        AutoImageProcessor=object, AutoModelForDepthEstimation=object,
        __version__="4.41.2"))
    with pytest.raises(ValueError, match="4.45"):
        estimate_depth(np.zeros((2, 2, 3), dtype=np.uint8), model_path=root)
    with pytest.raises(ValueError, match="model_path"):
        estimate_depth(np.zeros((2, 2, 3), dtype=np.uint8), model_path="")


def test_inference_preflights_aspect_and_processor_before_allocation(tmp_path, monkeypatch):
    root = _model_dir(tmp_path / "model")
    # With DPT's 518-square target and multiple-of-14 rounding, the thin side
    # would become zero. Reject before importing or invoking the processor.
    monkeypatch.setitem(sys.modules, "transformers", None)
    with pytest.raises(ValueError, match="aspect ratio"):
        estimate_depth(np.zeros((4096, 1, 3), dtype=np.uint8), model_path=root)
    processor_path = root / "preprocessor_config.json"
    config = json.loads(processor_path.read_text(encoding="utf-8"))
    config["size"] = {"height": 1, "width": 1024}
    processor_path.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match="official small profile"):
        estimate_depth(np.zeros((8, 8, 3), dtype=np.uint8), model_path=root)
    config["size"] = {"height": 518, "width": 518}
    config["crop_size"] = {"height": 100_000, "width": 100_000}
    processor_path.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match="options"):
        estimate_depth(np.zeros((8, 8, 3), dtype=np.uint8), model_path=root)


@pytest.mark.parametrize("option,value", [
    ("use_pretrained_backbone", True),
    ("use_timm_backbone", True),
    ("backbone", "remote/large-backbone"),
    ("backbone_kwargs", {"pretrained_model_name_or_path": "remote/large-backbone"}),
])
def test_inference_rejects_external_backbone_before_loader(tmp_path, monkeypatch, option, value):
    root = _model_dir(tmp_path / "model")
    config_path = root / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config[option] = value
    config_path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setitem(sys.modules, "transformers", None)
    with pytest.raises(ValueError, match="external backbone"):
        estimate_depth(np.zeros((8, 8, 3), dtype=np.uint8), model_path=root)


def test_inference_rejects_oversized_nested_backbone_shape(tmp_path, monkeypatch):
    root = _model_dir(tmp_path / "model")
    config_path = root / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["backbone_config"]["mlp_ratio"] = 100_000
    config_path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setitem(sys.modules, "transformers", None)
    with pytest.raises(ValueError, match="mlp_ratio"):
        estimate_depth(np.zeros((8, 8, 3), dtype=np.uint8), model_path=root)
