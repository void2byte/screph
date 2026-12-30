from pathlib import Path

from utils.ml_cache_environment import configure_managed_ml_cache_environment


def test_managed_ml_cache_environment_routes_common_ml_caches_to_screph_data(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "ScrephData"))
    monkeypatch.setenv("HF_HOME", str(tmp_path / "external-hf"))
    monkeypatch.setenv("TORCH_HOME", str(tmp_path / "external-torch"))

    values = configure_managed_ml_cache_environment()

    expected_root = tmp_path / "ScrephData" / "runtime" / "ml_cache"
    assert Path(values["HF_HOME"]) == expected_root / "huggingface"
    assert Path(values["HF_HUB_CACHE"]) == expected_root / "huggingface" / "hub"
    assert Path(values["HUGGINGFACE_HUB_CACHE"]) == (
        expected_root / "huggingface" / "hub"
    )
    assert Path(values["TRANSFORMERS_CACHE"]) == (
        expected_root / "huggingface" / "transformers"
    )
    assert Path(values["TORCH_HOME"]) == expected_root / "torch"
    assert Path(values["YOLO_CONFIG_DIR"]) == expected_root / "ultralytics"
    assert Path(values["ULTRALYTICS_CONFIG_DIR"]) == (
        expected_root / "ultralytics"
    )
    for path in values.values():
        assert Path(path).is_dir()


def test_main_configures_managed_ml_cache_before_runtime_dependency_bridge():
    modes = Path("runtime/startup/modes.py").read_text(encoding="utf-8")

    cache_index = modes.index("configure_managed_ml_cache_environment()")
    bridge_index = modes.index('_requested(args, "runtime_dependencies")')

    assert cache_index < bridge_index
