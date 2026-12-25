from pathlib import Path

from vision.model_artifacts import get_huggingface_artifact
from vision.model_asset_status import omniparser_model_status
from vision.omniparser.model_manager import OmniParserModelManager
from vision.omniparser.models_registry import get_all_models, get_model_info


def test_caption_readiness_requires_nonempty_local_code_processor_and_tokenizer(tmp_path):
    manager = OmniParserModelManager(str(tmp_path))
    info = get_model_info("icon_caption_v2")
    folder = Path(manager.get_model_folder("icon_caption_v2"))
    folder.mkdir()
    for name in ("config.json", "generation_config.json", "model.safetensors"):
        (folder / name).write_bytes(b"model data")
    assert not manager.check_model_exists("icon_caption_v2")
    status = omniparser_model_status("icon_caption_v2", models_dir=tmp_path)
    assert {"tokenizer.json", "processing_florence2.py", "modeling_florence2.py"} <= set(status.missing_files)
    for name in info.required_local_files:
        (folder / name).write_bytes(b"model data")
    assert manager.check_model_exists("icon_caption_v2")
    (folder / "tokenizer.json").write_bytes(b"")
    assert not manager.check_model_exists("icon_caption_v2")
    assert not omniparser_model_status("icon_caption_v2", models_dir=tmp_path).is_ready


def test_all_supported_model_files_have_trusted_sources_and_unique_destinations():
    for info in get_all_models().values():
        assert len(info.required_local_files) == len(set(info.required_local_files))
        for artifact in info.artifacts:
            trusted = get_huggingface_artifact(artifact.repo_id, artifact.remote_path)
            assert len(trusted.revision) == 40 and len(trusted.sha256) == 64
