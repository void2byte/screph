from pathlib import Path


def test_vision_downloads_use_manifest_driven_helpers():
    sam_inference = Path("vision/sam/sam_inference.py").read_text(encoding="utf-8")
    omniparser_worker = Path("vision/omniparser/download_worker.py").read_text(
        encoding="utf-8"
    )
    yolo_worker = Path("vision/yolo/download_worker.py").read_text(encoding="utf-8")
    models_tab = Path("gui/cv_settings_tabs/models_tab.py").read_text(encoding="utf-8")

    assert "download_huggingface_artifact(" in sam_inference
    assert "hf_hub_download(" not in sam_inference
    assert "provision_sam_checkpoint(" in sam_inference
    assert "require_local_sam_checkpoint(" in sam_inference
    assert '_FastSAM("FastSAM-s.pt")' not in sam_inference
    assert "download_huggingface_artifact(" in omniparser_worker
    assert "omniparser_model_status(" in omniparser_worker
    assert "validate_hash=True" in omniparser_worker
    assert "yolo_model_status(" in yolo_worker
    assert "validate_hash=True" in yolo_worker
    assert "shutil.copy2(" in omniparser_worker
    assert "hf_hub_download(" not in omniparser_worker
    assert "supports_managed_sam_provisioning(" in models_tab
    assert "QDesktopServices.openUrl" in models_tab
    assert 'self.tr("Инструкция")' in models_tab


def test_model_settings_ui_uses_explicit_hash_verification_state():
    yolo_tab = Path("gui/yolo_models_tab.py").read_text(encoding="utf-8")
    sam_tab = Path("gui/cv_settings_tabs/models_tab.py").read_text(encoding="utf-8")
    omniparser_tab = Path("gui/cv_settings_tabs/omniparser_models_tab.py").read_text(
        encoding="utf-8"
    )

    for source in (yolo_tab, sam_tab, omniparser_tab):
        assert "persist_model_asset_verification_status(" in source
        assert "def _persist_model_asset_status(" not in source
        assert "validate_hash=True" in source
        assert "Не удалось сохранить состояние проверки" in source

    assert "def verify_selected_model_hashes(" in yolo_tab
    assert "def verify_selected_model_hashes(" in omniparser_tab
    assert "def _on_verify_sam_model_hash(" in sam_tab
    assert "YoloModelsTab.download_finished" in yolo_tab
    assert "SamModelsTab.provision_finished" in sam_tab
    assert "OmniParserModelsTab.download_finished" in omniparser_tab
    assert "YoloModelsTab.import_model" in yolo_tab
    assert "YoloModelsTab.delete_model" in yolo_tab
    assert "SamModelsTab.browse_model" in sam_tab
    assert "SamModelsTab.remove_model" in sam_tab
    assert "OmniParserModelsTab.delete_model" in omniparser_tab


def test_local_model_loads_are_explicitly_local_only_and_no_torch_hub():
    omniparser = Path("vision/cv_algorithms/omniparser.py").read_text(
        encoding="utf-8"
    )
    download_models = Path(
        "vision/vision_modules/recognition/download_models.py"
    ).read_text(encoding="utf-8")
    download_yolo = Path(
        "vision/vision_modules/recognition/download_yolo.py"
    ).read_text(encoding="utf-8")
    yolo_detector = Path(
        "vision/vision_modules/recognition/yolo_detector.py"
    ).read_text(encoding="utf-8")
    model_artifacts = Path("vision/model_artifacts.py").read_text(encoding="utf-8")

    assert "load_local_transformers_from_pretrained(" in omniparser
    assert "local_files_only=True" in model_artifacts
    assert "get_local_files_only_revision()" in model_artifacts
    assert "download_trusted_yolo_release(" in download_models
    assert "download_trusted_yolo_release(" in download_yolo
    assert "torch.hub.load(" not in download_models
    assert "torch.hub.load(" not in download_yolo
    assert "torch.hub.load(" not in yolo_detector
    assert "assert_operator_managed_model_path(" in yolo_detector
