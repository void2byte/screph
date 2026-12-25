"""Real tiny dataset closures for metadata-only training lifecycle tests."""

def freeze_synthetic_dataset(tmp_path, artifacts, *, token, task_ref, samples_per_class=4):
    from learning_data import (
        ClassificationVersionRequest, DetectionVersionRequest, SegmentationVersionRequest,
        freeze_classification_version, freeze_detection_version, freeze_segmentation_version,
    )
    from tests.test_learning_classification_version import _ready_draft as classification
    from tests.test_learning_detection_version import _ready_draft as detection
    from tests.test_learning_segmentation_version import _ready_draft as segmentation
    builders = {
        "classification.single_label.v1": (classification, ClassificationVersionRequest, freeze_classification_version),
        "detection.axis_aligned_boxes.v1": (detection, DetectionVersionRequest, freeze_detection_version),
        "segmentation.instance_masks.v1": (segmentation, SegmentationVersionRequest, freeze_segmentation_version),
    }
    make_draft, request_type, freeze = builders[task_ref]
    source = tmp_path / ("dataset-" + token)
    source.mkdir()
    store, source_artifacts = make_draft(source, samples_per_class=samples_per_class)
    request = request_type(
        database_path=str(store.database_path), artifact_root=str(source_artifacts.root_dir),
        dataset_token="promotion-" + token, expected_revision=store.revision,
        validation_fraction=.2, test_fraction=.1, seed=7,
    )
    summary = store.summary()
    store.close()
    frozen = freeze(request)
    for path in (source_artifacts.root_dir / "datasets").rglob("*"):
        if path.is_file():
            ref = path.relative_to(source_artifacts.root_dir).as_posix()
            existing = artifacts.current_digest(ref)
            if existing is not None:
                if existing != source_artifacts.current_digest(ref):
                    raise ValueError("Synthetic frozen closures disagree at the same artifact ref")
                continue
            artifacts.write_bytes(ref, source_artifacts.read_bytes(ref), producer="test.model_promotion")
    return frozen, summary


