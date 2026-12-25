import importlib
from pathlib import Path

import pytest


class _DummySettings:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get_setting(self, key, default=None, expected_type=None):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value


@pytest.fixture()
def sam_inference_module():
    module = importlib.import_module("vision.sam.sam_inference")
    assert module.clear_backend_cache()
    yield module
    assert module.clear_backend_cache()


def _configure_sam_env(module, monkeypatch, models_dir: Path, settings: _DummySettings):
    settings.values["sam.models_dir"] = str(models_dir)


def test_provision_sam_checkpoint_downloads_managed_mobile_checkpoint(
    sam_inference_module,
    monkeypatch,
    tmp_path,
):
    settings = _DummySettings()
    _configure_sam_env(sam_inference_module, monkeypatch, tmp_path, settings)

    calls: list[tuple[str, str, str]] = []

    def fake_download(*, repo_id: str, filename: str, local_dir: str):
        calls.append((repo_id, filename, local_dir))
        downloaded = Path(local_dir) / filename
        downloaded.write_bytes(b"mobile-sam-checkpoint")
        return downloaded

    monkeypatch.setattr(
        sam_inference_module,
        "download_huggingface_artifact",
        fake_download,
    )

    checkpoint = sam_inference_module.provision_sam_checkpoint("mobile_sam", settings_manager=settings)

    assert checkpoint == (tmp_path / "mobile_sam.pt").resolve()
    assert checkpoint.read_bytes() == b"mobile-sam-checkpoint"
    assert calls == [("dhkim2810/MobileSAM", "mobile_sam.pt", str(tmp_path.resolve()))]
    assert settings.values["sam.mobile.checkpoint"] == str(checkpoint)


def test_require_local_sam_checkpoint_never_downloads_missing_managed_model(
    sam_inference_module,
    monkeypatch,
    tmp_path,
):
    settings = _DummySettings()
    _configure_sam_env(sam_inference_module, monkeypatch, tmp_path, settings)

    called = False

    def fake_download(**kwargs):
        nonlocal called
        called = True
        raise AssertionError("require_local_sam_checkpoint must not trigger downloads")

    monkeypatch.setattr(
        sam_inference_module,
        "download_huggingface_artifact",
        fake_download,
    )

    with pytest.raises(FileNotFoundError) as exc_info:
        sam_inference_module.require_local_sam_checkpoint("mobile_sam", settings_manager=settings)

    assert "Provision it explicitly" in str(exc_info.value)
    assert not called


def test_provision_sam_checkpoint_requires_manual_fastsam_provisioning(
    sam_inference_module,
    monkeypatch,
    tmp_path,
):
    settings = _DummySettings()
    _configure_sam_env(sam_inference_module, monkeypatch, tmp_path, settings)

    with pytest.raises(RuntimeError) as exc_info:
        sam_inference_module.provision_sam_checkpoint("fast_sam", settings_manager=settings)

    message = str(exc_info.value)
    assert "Automatic provisioning is disabled" in message
    assert "FastSAM-s.pt" in message
    assert "CASIA-LMC-Lab/FastSAM" in message
    assert str((tmp_path / "FastSAM-s.pt").resolve()) in message


def test_fastsam_is_manual_only_and_exposes_instruction_details(
    sam_inference_module,
    monkeypatch,
    tmp_path,
):
    settings = _DummySettings()
    _configure_sam_env(sam_inference_module, monkeypatch, tmp_path, settings)

    assert sam_inference_module.supports_managed_sam_provisioning("mobile_sam") is True
    assert sam_inference_module.supports_managed_sam_provisioning("efficient_sam") is True
    assert sam_inference_module.supports_managed_sam_provisioning("fast_sam") is False

    message, source_url = sam_inference_module.get_sam_manual_provisioning_details(
        "fast_sam", settings_manager=settings
    )
    assert "FastSAM-s.pt" in message
    assert "Automatic provisioning is disabled" in message
    assert source_url.endswith("#model-checkpoints")
