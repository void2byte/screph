import json
import re
from pathlib import Path

from vision.model_artifacts import (
    MANIFEST_PATH,
    assert_operator_managed_model_path,
    compute_file_sha256,
    get_huggingface_artifact,
    get_huggingface_repo_revision,
    get_local_files_only_revision,
    get_manual_artifact,
    get_model_artifact_manifest_version,
    get_model_capability_binding,
    get_operator_managed_model_path_policy,
    get_yolo_release_asset,
    verify_known_sha256,
)


def test_model_artifact_manifest_covers_trusted_downloads():
    assert MANIFEST_PATH.exists()
    assert get_huggingface_repo_revision("dhkim2810/MobileSAM")
    assert get_huggingface_repo_revision("yunyangx/EfficientSAM")
    assert get_huggingface_repo_revision("microsoft/OmniParser-v2.0")
    assert get_huggingface_repo_revision("microsoft/Florence-2-base-ft")
    assert get_huggingface_artifact(
        "dhkim2810/MobileSAM",
        "mobile_sam.pt",
    ).filename == "mobile_sam.pt"
    assert get_huggingface_artifact(
        "microsoft/OmniParser-v2.0",
        "icon_caption/model.safetensors",
    ).loader == "transformers-safetensors"


def test_yolo_release_asset_manifest_is_available_for_public_runtime():
    asset = get_yolo_release_asset("yolov5s")

    assert asset.model_name == "yolov5s"
    assert asset.url.endswith("/yolov5s.pt")


def test_manual_artifact_manifest_is_available_for_fastsam():
    artifact = get_manual_artifact("sam.fast_sam_s")

    assert artifact.filename == "FastSAM-s.pt"
    assert "CASIA-LMC-Lab/FastSAM" in artifact.source_url


def test_mobile_sam_capability_binding_reuses_pinned_manifest_artifact():
    assert get_model_artifact_manifest_version() == 2

    binding = get_model_capability_binding("mobile_sam")
    resource = binding.resources[0]
    artifact = get_huggingface_artifact(
        "dhkim2810/MobileSAM",
        "mobile_sam.pt",
    )

    assert binding.catalog_state == "declared"
    assert binding.runtime_component_id == "ml.runtime"
    assert binding.device_policy == "runtime_auto"
    assert binding.resolution_setting_keys == (
        "sam.models_dir",
        "sam.mobile.checkpoint",
    )
    assert resource.resource_id == "sam.mobile.checkpoint"
    assert resource.kind == "model_checkpoint"
    assert resource.source_kind == "huggingface_artifact"
    assert resource.artifact == artifact
    assert resource.verification_policy == "manifest_sha256_required"


def test_sha256_verification_accepts_known_good_file(tmp_path):
    artifact_path = tmp_path / "artifact.bin"
    artifact_path.write_bytes(b"screph-model-artifact")
    digest = compute_file_sha256(artifact_path)

    verified = verify_known_sha256(
        artifact_path,
        expected_sha256=digest,
        source_name="test-artifact",
    )

    assert verified == artifact_path.resolve()


def test_local_files_only_revision_is_explicit():
    assert get_local_files_only_revision() == "local-files-only"


def test_operator_managed_model_path_policy_is_explicit_warning_only():
    assert get_operator_managed_model_path_policy() == "warning-only"


def test_operator_managed_model_paths_are_allowed_with_warning(caplog, tmp_path):
    external_root = tmp_path / "external-models"
    external_root.mkdir()
    external_model = external_root / "custom.pt"
    external_model.write_bytes(b"custom-model")

    managed_root = tmp_path / "managed-models"
    managed_root.mkdir()

    with caplog.at_level("WARNING"):
        resolved = assert_operator_managed_model_path(
            external_model,
            allowed_roots=[managed_root],
        )

    assert resolved == external_model.resolve()
    assert "warning-only policy" in caplog.text
    assert "explicit operator-managed override" in caplog.text


def test_model_artifact_manifest_uses_pinned_revisions_and_populated_digests():
    payload = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    hex40 = re.compile(r"^[0-9a-f]{40}$")
    hex64 = re.compile(r"^[0-9a-f]{64}$")

    for repo_id, repo_payload in payload["huggingface_repositories"].items():
        assert hex40.fullmatch(repo_payload["revision"]), repo_id

    for repo_id in payload["huggingface_repositories"]:
        artifacts = payload["huggingface_repositories"][repo_id]["artifacts"]
        for filename, artifact_payload in artifacts.items():
            assert hex64.fullmatch(artifact_payload["sha256"]), f"{repo_id}:{filename}"

    for model_name, asset_payload in payload["yolo_release_assets"].items():
        assert hex64.fullmatch(asset_payload["sha256"]), model_name

    manual_artifact = payload["manual_artifacts"]["sam.fast_sam_s"]
    assert manual_artifact["filename"] == "FastSAM-s.pt"
    assert "CASIA-LMC-Lab/FastSAM" in manual_artifact["source_url"]
