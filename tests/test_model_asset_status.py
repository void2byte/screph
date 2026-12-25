from pathlib import Path

from vision.model_asset_status import (
    omniparser_model_status,
    sam_checkpoint_status,
    yolo_model_status,
)


def test_yolo_model_status_reports_missing_path(tmp_path):
    status = yolo_model_status("yolov5s", models_dir=tmp_path)

    assert status.status == "missing"
    assert status.family == "yolo"
    assert status.missing_files == ("yolov5s.pt",)
    assert status.path == str((tmp_path / "yolov5s.pt").resolve())


def test_yolo_model_status_blocks_hash_mismatch_when_requested(tmp_path):
    model_path = tmp_path / "yolov5s.pt"
    model_path.write_bytes(b"not-the-real-yolov5s")

    status = yolo_model_status("yolov5s", models_dir=tmp_path, validate_hash=True)

    assert status.status == "broken"
    assert status.broken_files == ("yolov5s.pt",)
    assert "SHA256 mismatch" in status.verification_message


def test_sam_checkpoint_status_reports_present_unhashed_checkpoint(tmp_path):
    checkpoint = tmp_path / "mobile_sam.pt"
    checkpoint.write_bytes(b"fake-mobile-sam")

    status = sam_checkpoint_status(
        "mobile_sam",
        checkpoint_path=checkpoint,
    )

    assert status.status == "valid"
    assert status.family == "sam"
    assert status.actual_size_mb > 0
    assert "full check not requested" in status.verification_message


def test_sam_checkpoint_status_blocks_hash_mismatch_when_requested(tmp_path):
    checkpoint = tmp_path / "mobile_sam.pt"
    checkpoint.write_bytes(b"fake-mobile-sam")

    status = sam_checkpoint_status(
        "mobile_sam",
        checkpoint_path=checkpoint,
        validate_hash=True,
    )

    assert status.status == "broken"
    assert status.broken_files == ("mobile_sam.pt",)
    assert "SHA256 mismatch" in status.verification_message


def test_omniparser_model_status_reports_missing_required_files(tmp_path):
    model_root = tmp_path / "icon_detect"
    model_root.mkdir()
    (model_root / "model.pt").write_bytes(b"fake-model")

    status = omniparser_model_status("icon_detect_v2", models_dir=tmp_path)

    assert status.status == "missing"
    assert status.family == "omniparser"
    assert set(status.missing_files) == {"train_args.yaml", "model.yaml"}


def test_omniparser_model_status_reports_valid_when_required_files_exist(tmp_path):
    model_root = tmp_path / "icon_detect"
    model_root.mkdir()
    for filename in ("train_args.yaml", "model.pt", "model.yaml"):
        (model_root / filename).write_bytes(f"{filename}\n".encode("utf-8"))

    status = omniparser_model_status("icon_detect_v2", models_dir=tmp_path)

    assert status.status == "valid"
    assert status.family == "omniparser"
    assert status.actual_size_mb > 0
    assert status.missing_files == ()
