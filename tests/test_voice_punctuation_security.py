import sys
import zipfile

import pytest

from voice_control.utils.vosk_model_install import (
    VoskModelInstallError,
    install_vosk_model_archive,
    validate_vosk_archive,
)
from voice_control.utils.punctuation_restorer import PunctuationRestorer


def test_vosk_archive_rejects_windows_name_sanitization_collision(tmp_path):
    archive_path = tmp_path / "model.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("vosk-model-test/am/final:model", b"first")
        archive.writestr("vosk-model-test/am/final_model", b"second")

    with pytest.raises(VoskModelInstallError, match="unsafe path"):
        validate_vosk_archive(archive_path)


def test_vosk_archive_install_cancellation_removes_partial_staging(tmp_path):
    archive_path = tmp_path / "model.zip"
    models_dir = tmp_path / "models"
    model_name = "vosk-model-test"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr(f"{model_name}/am/model.bin", b"a" * 1024)
        archive.writestr(f"{model_name}/graph/graph.bin", b"g" * 1024)

    checks = 0

    def cancel_during_extraction() -> bool:
        nonlocal checks
        checks += 1
        return checks >= 4

    with pytest.raises(VoskModelInstallError, match="cancelled"):
        install_vosk_model_archive(
            archive_path,
            models_dir,
            model_name,
            cancel_requested=cancel_during_extraction,
        )

    assert not (models_dir / model_name).exists()
    assert not tuple(models_dir.glob(".vosk-install-*"))


def test_vosk_archive_install_extracts_a_valid_model(tmp_path):
    archive_path = tmp_path / "model.zip"
    models_dir = tmp_path / "models"
    model_name = "vosk-model-test"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr(f"{model_name}/am/final.mdl", b"am")
        archive.writestr(f"{model_name}/conf/mfcc.conf", b"mfcc")
        archive.writestr(f"{model_name}/conf/model.conf", b"model")
        archive.writestr(
            f"{model_name}/graph/phones/word_boundary.int",
            b"words",
        )
        archive.writestr(f"{model_name}/graph/HCLG.fst", b"graph")

    installed = install_vosk_model_archive(
        archive_path,
        models_dir,
        model_name,
    )

    assert installed == models_dir.resolve() / model_name
    assert (installed / "am" / "final.mdl").read_bytes() == b"am"
    assert (installed / "graph" / "HCLG.fst").read_bytes() == b"graph"
    assert not tuple(models_dir.glob(".vosk-install-*"))


def test_incomplete_vosk_archive_does_not_replace_installed_model(tmp_path):
    archive_path = tmp_path / "model.zip"
    models_dir = tmp_path / "models"
    model_name = "vosk-model-test"
    installed = models_dir / model_name
    installed.mkdir(parents=True)
    marker = installed / "existing-model.marker"
    marker.write_bytes(b"keep")
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr(f"{model_name}/am/final.mdl", b"")
        archive.writestr(f"{model_name}/conf/mfcc.conf", b"mfcc")
        archive.writestr(f"{model_name}/conf/model.conf", b"model")
        archive.writestr(
            f"{model_name}/graph/phones/word_boundary.int",
            b"words",
        )
        archive.writestr(f"{model_name}/graph/HCLG.fst", b"graph")

    with pytest.raises(VoskModelInstallError, match="incomplete"):
        install_vosk_model_archive(
            archive_path,
            models_dir,
            model_name,
        )

    assert marker.read_bytes() == b"keep"
    assert not tuple(models_dir.glob(".vosk-install-*"))
    assert not tuple(models_dir.glob(f".{model_name}.backup-*"))


def test_recasepunc_bundle_is_not_imported_or_added_to_sys_path(
    monkeypatch, tmp_path
):
    model_dir = tmp_path / "downloaded-recasepunc"
    model_dir.mkdir()
    (model_dir / "recasepunc.py").write_text(
        "raise AssertionError('downloaded code executed')",
        encoding="utf-8",
    )
    (model_dir / "checkpoint").write_bytes(b"untrusted pickle")
    monkeypatch.setattr(
        "voice_control.utils.punctuation_restorer.TRANSFORMERS_AVAILABLE",
        True,
    )
    monkeypatch.setattr(
        "voice_control.utils.punctuation_restorer.TORCH_AVAILABLE",
        True,
    )
    PunctuationRestorer.clear_cache(force=True)
    before_path = tuple(sys.path)

    restorer = PunctuationRestorer(model_path=str(model_dir))

    assert restorer._ensure_loaded() is True
    assert restorer._use_simple_rules is True
    assert restorer._predictor is None
    assert tuple(sys.path) == before_path
    assert "recasepunc" not in sys.modules
