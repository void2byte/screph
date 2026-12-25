from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from PySide6.QtGui import QColor, QImage

from learning_data import (
    BinaryInstanceMask, ClassificationDraftStore, ClassificationVersionRequest, DetectionReviewState,
    DetectionVersionRequest, ImageClassDefinition, SegmentationVersionRequest,
    freeze_classification_version, freeze_detection_version, freeze_segmentation_version,
)
from learning_data.dataset_version import read_verified_jsonl
from learning_workspace.canvas_dataset_receipts import freeze_dataset_intent, receipt_from_materialized, validate_receipt
from learning_workspace.canvas_training_lineage import CanvasImportReference, CanvasTrainingScope, read_canvas_training_lineage
from learning_workspace.selector_import import (
    CvResultDatasetRepresentation, materialize_selector_import, prepare_cv_result_import, prepare_selector_import,
)
from project_core import ArtifactStore, canonical_json_bytes, sha256_bytes
from screen_selector.selector.domain.geometry import GeometryV1
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from training_experiments import (
    ModelPromotionRequest, VisionExperimentRequest, promote_candidate, publish_vision_experiment, set_active_promoted_model,
)
from training_experiments.execution import TrainingExecutionEvidence
from training_experiments.model_checkpoint_contract import checkpoint_format_for
from training_experiments.result_publication import TrainingResultPublicationRequest, publish_training_result
from training_experiments.run_control import ProcessIdentity, RunControlStore, WindowsProcessBirth
from training_experiments.training_output_verification import TRAINING_OUTPUT_VERIFICATION_FORMAT
from training_execution_fixtures import admit_execution, completion_permit
from visual_authoring import GeometryBounds


def _scope(tmp_path):
    project_id = str(uuid4())
    root = tmp_path / f"project-{project_id}" / "learning"
    return CanvasTrainingScope(project_id, root / "artifacts", root / "run_work")


def _source(index):
    image = QImage(64, 48, QImage.Format.Format_RGBA8888)
    image.fill(QColor(index + 1, index + 2, index + 3))
    context = CanvasImageContext.from_image_size(width=64, height=48, capture_context={
        "source_image_ref": f"capture:{index}",
        "source_image_sha256": sha256_bytes(f"source-{index}".encode()),
    })
    return CanvasImageSource.from_qimage(image, context=context)


def _import(store, artifacts, source, element_id, class_id, geometry=None):
    intent = freeze_dataset_intent(store=store, class_id=class_id, source_ref=source.source_ref,
                                   source_digest=source.context.source_image_sha256,
                                   geometry=geometry.to_payload() if geometry else None)
    plan = prepare_selector_import(source, dataset_id=store.draft_id, geometry=geometry,
                                   initial_class_id=class_id, task_ref=store.summary().task_ref)
    materialized = materialize_selector_import(plan, artifacts=artifacts, store=store)
    receipt = validate_receipt(receipt_from_materialized(intent, materialized))
    return CanvasImportReference.from_receipt(receipt, element_id=element_id)


def _freeze_classification(store, artifacts):
    return freeze_classification_version(ClassificationVersionRequest(
        database_path=str(store.database_path), artifact_root=str(artifacts.root_dir),
        dataset_token="cats", expected_revision=store.revision, validation_fraction=.2,
        test_fraction=.1, seed=7,
    ))


def _complete_and_promote(scope, frozen, summary, token):
    task = summary.task_ref
    architecture = "mobilenet_v3_small"
    backend = "backend:torchvision"
    work = scope.run_root / token
    work.mkdir(parents=True)
    prepared = work / "prepared-base.pt"
    prepared.write_bytes(b"synthetic base")
    experiment = publish_vision_experiment(VisionExperimentRequest(
        task_ref=task, artifact_root=str(scope.artifact_root), run_token=token, run_id=f"run:{token}",
        dataset_version_ref=frozen.version_ref, dataset_version_digest=frozen.version_digest,
        training_view_ref=frozen.training_view_ref, training_view_digest=frozen.training_view_digest,
        split_ref=frozen.split_ref, split_digest=frozen.split_digest, architecture=architecture,
        pretrained=False, base_checkpoint_path=str(prepared), torch_version="2.7.0+cpu", backend_ref=backend,
        backend_version="0.22.0+cpu", python_version="3.12.10", resolved_device="cpu",
        upstream_weights_digest=None, upstream_weights_filename=None, epochs=2, batch_size=2,
        learning_rate=.001, image_size=64, seed=7, augmentation=False,
    ))
    request = TrainingResultPublicationRequest(
        artifact_root=str(scope.artifact_root), work_dir=str(work), run_token=token, run_id=f"run:{token}",
        task_ref=task, draft_id=summary.draft_id, draft_revision=summary.revision,
        experiment_spec_ref=experiment.experiment_ref, experiment_spec_digest=experiment.experiment_digest,
        base_model_ref=experiment.base_model_ref, base_model_digest=experiment.base_model_digest,
        architecture=architecture, backend_ref=backend, pretrained=False, epochs=2, batch_size=2,
        learning_rate=.001, image_size=64, validation_fraction=.2, test_fraction=.1, seed=7,
        augmentation=False, requested_device="cpu", dataset_version_ref=frozen.version_ref,
        dataset_version_digest=frozen.version_digest, parent_dataset_version_ref=None,
        dataset_version_diff_ref=None, dataset_version_diff_digest=None, version_diff_summary=(),
        class_ids=("class:cat", "class:dog"), class_names=("Cat", "Dog"),
        execution=TrainingExecutionEvidence("local", 1, "per_worker", 2, 2),
    )
    # This fixture exercises the metadata/verification/publication boundary;
    # no managed worker or model inference is necessary for the map read.
    checkpoint = work / "best-model.pt"
    checkpoint.write_bytes(b"synthetic verified checkpoint")
    metrics = work / "metrics.json"
    metrics.write_bytes(canonical_json_bytes({
        "task_ref": task, "backend_ref": backend, "backend_version": "0.22.0+cpu", "epoch": 2,
        "training_sample_count": frozen.train_sample_count, "validation_sample_count": frozen.validation_sample_count,
        "train_loss": .4, "validation_loss": .5, "accuracy": .75, "macro_f1": .7,
        "class_names": list(request.class_names), "errors": [],
    }))
    (work / "output-verification.json").write_bytes(canonical_json_bytes({
        "format": TRAINING_OUTPUT_VERIFICATION_FORMAT, "task_ref": task, "backend_ref": backend,
        "backend_version": "0.22.0+cpu", "architecture": architecture, "class_ids": list(request.class_ids),
        "class_names": list(request.class_names), "image_size": request.image_size,
        "experiment_spec_ref": experiment.experiment_ref, "experiment_spec_digest": experiment.experiment_digest,
        "checkpoint_file": checkpoint.name, "checkpoint_sha256": sha256_bytes(checkpoint.read_bytes()),
        "checkpoint_format": checkpoint_format_for(task, backend), "metrics_file": metrics.name,
        "metrics_sha256": sha256_bytes(metrics.read_bytes()), "training_sample_count": frozen.train_sample_count,
        "validation_sample_count": frozen.validation_sample_count, "state_dict_key_count": 1,
        "state_dict_signature_sha256": sha256_bytes(b"synthetic state signature"),
        "verification": {"kind": "managed-worker-post-write-reload", "weights_only": True, "state_dict_structure": "exact"},
    }))
    control = RunControlStore.create(work / "control.sqlite3", run_id=request.run_id,
        experiment_id=experiment.experiment_id, spec_ref=experiment.experiment_ref,
        spec_digest=experiment.experiment_digest, attempt_id=f"attempt:{token}")
    lease = f"lease:{token}"
    control.activate_supervisor(ProcessIdentity(WindowsProcessBirth(4321, 1787479200.125),
        f"launch:{token}", f"attempt:{token}"), lease_nonce=lease, owner_id=f"supervisor:{token}")
    admit_execution(control, lease)
    control.mark_training_started(lease_nonce=lease)
    publication = publish_training_result(request)
    control.complete(completion_permit(control, lease), output_manifest_ref=publication.output_manifest_ref,
                     output_manifest_digest=publication.output_manifest_digest)
    return promote_candidate(ModelPromotionRequest(
        artifact_root=str(scope.artifact_root), candidate_manifest_ref=publication.result.candidate_manifest_ref,
        candidate_manifest_digest=publication.result.candidate_manifest_digest, name="Identical display name",
        model_description="", intended_use="", confidence_threshold=.5, note="",
    ))


def test_opening_the_map_does_not_create_artifacts_or_writer_locks(tmp_path):
    scope = _scope(tmp_path)
    assert not read_canvas_training_lineage(scope, ()).issues
    assert not scope.artifact_root.exists()
    scope.artifact_root.mkdir(parents=True)
    assert not read_canvas_training_lineage(scope, ()).issues
    assert list(scope.artifact_root.parent.iterdir()) == [scope.artifact_root]
    assert not list(scope.artifact_root.iterdir())


def test_two_frozen_versions_link_exact_roles_runs_and_active_model(tmp_path):
    scope = _scope(tmp_path)
    artifacts = ArtifactStore(scope.artifact_root)
    store = ClassificationDraftStore.create(scope.artifact_root.parent / "draft.sqlite3",
                                            draft_id="dataset:cats", name="Identical display name")
    store.add_classes((ImageClassDefinition("class:cat", "Cat", "#ef4444"),
                       ImageClassDefinition("class:dog", "Dog", "#3b82f6")), expected_revision=store.revision)
    try:
        receipts = tuple(_import(store, artifacts, _source(index), f"element:{index}",
                                "class:cat" if index < 4 else "class:dog") for index in range(8))
        first = _freeze_classification(store, artifacts)
        first_summary = store.summary()
        store.set_excluded((receipts[0].sample_id,), True, expected_revision=store.revision)
        second = _freeze_classification(store, artifacts)
        second_summary = store.summary()
        model1 = _complete_and_promote(scope, first, first_summary, "v1")
        model2 = _complete_and_promote(scope, second, second_summary, "v2")
        # All reads run in an independent worker while the mutable GUI-style
        # draft connection above remains open in the creating thread.
        with ThreadPoolExecutor(max_workers=1) as executor:
            lineage = executor.submit(read_canvas_training_lineage, scope, receipts).result()
        assert lineage.issues == ()
        assert {item.version_ref for item in lineage.versions} == {first.version_ref, second.version_ref}
        expected = {(frozen.version_ref, row["sample_id"], row["role"])
                    for frozen in (first, second)
                    for row in read_verified_jsonl(artifacts, frozen.split_ref, frozen.split_digest)}
        assert {(row.version_ref, row.sample_id, row.role) for row in lineage.memberships} == expected
        assert {row.role for row in lineage.memberships if row.version_ref == first.version_ref} == {"train", "validation", "test"}
        assert not any(row.version_ref == second.version_ref and row.sample_id == receipts[0].sample_id
                       for row in lineage.memberships)
        assert {(row.run_id, row.version_ref, row.version_digest, row.state) for row in lineage.runs} == {
            ("run:v1", first.version_ref, first.version_digest, "completed"),
            ("run:v2", second.version_ref, second.version_digest, "completed"),
        }
        assert {(row.model_id, row.run_id, row.version_ref, row.is_active) for row in lineage.models} == {
            (model1.model_id, "run:v1", first.version_ref, False),
            (model2.model_id, "run:v2", second.version_ref, True),
        }
        set_active_promoted_model(scope.artifact_root, model_id=model1.model_id, task_ref=first_summary.task_ref)
        switched = read_canvas_training_lineage(scope, receipts)
        assert switched.memberships == lineage.memberships
        assert switched.runs == lineage.runs
        assert {row.model_id for row in switched.models if row.is_active} == {model1.model_id}

        no_imports = read_canvas_training_lineage(scope, ())
        assert no_imports.memberships == ()
        assert no_imports.versions == lineage.versions and no_imports.runs == lineage.runs
        assert no_imports.models == switched.models

        output_path = artifacts.resolve_ref("experiments/runs/v1/run-output.json")
        output = output_path.read_bytes()
        output_path.write_bytes(b"{}")
        unverified_output = read_canvas_training_lineage(scope, receipts)
        assert "invalid_training_output" in unverified_output.issues
        first_run = next(row for row in unverified_output.runs if row.run_id == "run:v1")
        assert first_run.state == "completed" and not first_run.candidate_ref
        assert {row.model_id for row in unverified_output.models} == {model2.model_id}
        output_path.write_bytes(output)

        # Change only a frozen dependency. It can no longer prove membership,
        # and the associated ExperimentSpec and model lose their origin chain.
        artifacts.resolve_ref(first.split_ref).write_bytes(b"{}\n")
        damaged = read_canvas_training_lineage(scope, receipts)
        assert "invalid_dataset_version" in damaged.issues
        assert {row.version_ref for row in damaged.versions} == {second.version_ref}
        assert {row.run_id for row in damaged.runs} == {"run:v2"}
        assert {row.model_id for row in damaged.models} == {model2.model_id}
    finally:
        store.close()


@pytest.mark.parametrize("task", ("detection", "segmentation"))
def test_reused_sample_does_not_imply_deleted_annotation_was_in_the_version(tmp_path, task):
    if task == "detection":
        from tests.test_learning_detection_version import _ready_draft
        request_type, freeze_version = DetectionVersionRequest, freeze_detection_version
    else:
        from tests.test_learning_segmentation_version import _ready_draft
        request_type, freeze_version = SegmentationVersionRequest, freeze_segmentation_version
    store, artifacts = _ready_draft(tmp_path, samples_per_class=3)
    scope = CanvasTrainingScope(str(uuid4()), artifacts.root_dir, tmp_path / "run_work", workspace_override=True)
    source = _source(9)
    a = _import(store, artifacts, source, "element:a", "class:cat", GeometryV1.rect(GeometryBounds.from_xywh(2, 2, 7, 7)))
    b = _import(store, artifacts, source, "element:b", "class:cat", GeometryV1.rect(GeometryBounds.from_xywh(14, 14, 8, 8)))
    assert a.sample_id == b.sample_id and a.annotation_id != b.annotation_id and b.reused_sample

    def freeze():
        return freeze_version(request_type(
            database_path=str(store.database_path), artifact_root=str(artifacts.root_dir), dataset_token=f"{task}-version-test",
            expected_revision=store.revision, validation_fraction=.2, test_fraction=.1, seed=7,
        ))

    try:
        first = freeze()
        if task == "detection":
            store.update_object(a.annotation_id, bounds=GeometryBounds.from_xywh(3, 3, 7, 7), expected_revision=store.revision)
            revision = store.get_object(a.annotation_id).geometry_revision
            update_revision = store.revision
            store.delete_object(b.annotation_id, expected_revision=store.revision)
        else:
            mask = BinaryInstanceMask.from_foreground_indices(width=64, height=48, indices=(1, 2, 65, 66))
            store.update_instance(a.annotation_id, mask=mask, expected_revision=store.revision)
            revision = store.get_instance(a.annotation_id).mask_revision
            update_revision = store.revision
            store.delete_instance(b.annotation_id, expected_revision=store.revision)
        updated_receipt = replace(a, annotation_revision=revision, materialized_revision=update_revision)
        second = freeze()
        lineage = read_canvas_training_lineage(scope, (updated_receipt, b))
        assert lineage.issues == ()
        assert {(row.element_id, row.version_ref) for row in lineage.memberships if not row.annotation_id} == {
            ("element:a", first.version_ref), ("element:a", second.version_ref),
            ("element:b", first.version_ref), ("element:b", second.version_ref),
        }
        assert {(row.annotation_id, row.version_ref, row.annotation_revision)
                for row in lineage.memberships if row.annotation_id} == {
            (a.annotation_id, first.version_ref, a.annotation_revision),
            (a.annotation_id, second.version_ref, updated_receipt.annotation_revision),
            (b.annotation_id, first.version_ref, b.annotation_revision),
        }
        forged = replace(b, evidence_digest="sha256:" + "a" * 64)
        assert read_canvas_training_lineage(scope, (forged,)).memberships == ()
        assert "invalid_import_evidence" in read_canvas_training_lineage(scope, (forged,)).issues
    finally:
        store.close()


def test_cv_import_uses_original_selection_identity_and_derived_media(tmp_path):
    from tests.test_learning_detection_version import _ready_draft
    from tests.test_learning_selector_import import _strict_cv_bundle

    store, artifacts = _ready_draft(tmp_path, samples_per_class=3)
    scope = CanvasTrainingScope(str(uuid4()), artifacts.root_dir, tmp_path / "run_work", workspace_override=True)
    try:
        plan = prepare_cv_result_import(_strict_cv_bundle(tmp_path), dataset_id=store.draft_id,
            initial_class_id="class:cat", representation=CvResultDatasetRepresentation.DERIVED_OUTPUT_WITH_MASK)
        geometry = plan.provenance["selection_geometry"]
        intent = freeze_dataset_intent(store=store, class_id="class:cat",
            source_ref=plan.provenance["canonical_source_identity_ref"], source_digest=geometry["source"]["revision"],
            geometry=geometry)
        result = materialize_selector_import(plan, artifacts=artifacts, store=store)
        row = validate_receipt(receipt_from_materialized(intent, result))
        receipt = CanvasImportReference.from_receipt(row, element_id=plan.provenance["element_id"])
        store.update_sample_workflow(receipt.sample_id, review_state=DetectionReviewState.APPROVED, expected_revision=store.revision)
        frozen = freeze_detection_version(DetectionVersionRequest(
            database_path=str(store.database_path), artifact_root=str(artifacts.root_dir), dataset_token="detection-version-test",
            expected_revision=store.revision, validation_fraction=.2, test_fraction=.1, seed=7,
        ))
        assert plan.source_image_sha256 != receipt.source_digest
        lineage = read_canvas_training_lineage(scope, (receipt,))
        assert lineage.issues == ()
        assert {(item.annotation_id, item.version_ref) for item in lineage.memberships} == {
            ("", frozen.version_ref), (receipt.annotation_id, frozen.version_ref),
        }
        foreign_element = replace(receipt, element_id="another-element")
        assert read_canvas_training_lineage(scope, (foreign_element,)).memberships == ()
    finally:
        store.close()


def test_project_mismatch_and_cancel_are_explicit(tmp_path):
    a = _scope(tmp_path)
    b = _scope(tmp_path)
    with pytest.raises(ValueError, match="project identity"):
        CanvasTrainingScope(a.project_id, b.artifact_root, b.run_root)
    assert not a.artifact_root.exists()
    assert read_canvas_training_lineage(a, ()).versions == ()
    assert not a.artifact_root.exists()

    def cancel():
        raise InterruptedError("project switched")

    with pytest.raises(InterruptedError, match="project switched"):
        read_canvas_training_lineage(b, (), check_cancelled=cancel)


def test_external_run_uses_project_and_exact_portable_job_identity(tmp_path):
    from tests.test_learning_training_supervisor import _publication_request
    from tests.test_training_ray_executor_contract import _ray_execution
    from training_experiments.external_run_record import new_external_run_record, write_external_run_record
    from training_experiments.portable_training import export_training_job_bundle
    from training_experiments.ray_runner_protocol import ray_submission_id

    request, work = _publication_request(tmp_path)
    request = replace(request, execution=TrainingExecutionEvidence("ray", 2, "per_worker", 2, 4))
    artifacts = ArtifactStore(Path(request.artifact_root))
    scope = CanvasTrainingScope(str(uuid4()), artifacts.root_dir, tmp_path / "run_work", workspace_override=True)
    spec = artifacts.load_json(request.experiment_spec_ref)
    view = spec["training_data_view"]
    attempt_id = "attempt:external"
    worker = work / "worker-spec.json"
    worker.write_bytes(canonical_json_bytes({
        "format": "screph.classification-training-worker.v1", "run_id": request.run_id, "attempt_id": attempt_id,
        "artifact_root": request.artifact_root, "output_dir": request.work_dir,
        "experiment_spec_ref": request.experiment_spec_ref, "experiment_spec_digest": request.experiment_spec_digest,
        "dataset_version_ref": request.dataset_version_ref, "dataset_version_digest": request.dataset_version_digest,
        "training_view_ref": view["materialization_ref"], "training_view_digest": view["materialization_digest"],
        "base_model_ref": request.base_model_ref, "base_model_digest": request.base_model_digest,
        "resume_checkpoint_ref": None,
    }))
    execution = _ray_execution(tmp_path)
    exchange_root = Path(execution.local_exchange_root)
    (exchange_root / "jobs").mkdir()
    (exchange_root / "results").mkdir()
    name = f"{request.run_token}-external"
    job = export_training_job_bundle(worker_spec_path=worker, publication=request, destination=exchange_root / "jobs" / name)
    record = new_external_run_record(run_id=request.run_id, run_token=request.run_token, attempt_id=attempt_id,
        bundle_id=job.bundle_id, task_ref=request.task_ref, architecture=request.architecture, epochs=request.epochs,
        artifact_root=request.artifact_root, local_bundle_path=str(job.root),
        local_result_path=str(exchange_root / "results" / name), submission_id=ray_submission_id(job.bundle_id),
        execution=execution).with_status(state="active", ray_status="RUNNING")
    record_path = work / "external-run.json"
    write_external_run_record(record_path, record)
    lineage = read_canvas_training_lineage(scope, ())
    assert lineage.issues == ()
    assert [(row.run_id, row.version_ref, row.version_digest, row.state) for row in lineage.runs] == [
        (request.run_id, request.dataset_version_ref, request.dataset_version_digest, "active"),
    ]
    write_external_run_record(record_path, replace(record, bundle_id="training-job:" + "a" * 64))
    invalid = read_canvas_training_lineage(scope, ())
    assert invalid.runs == () and "invalid_training_run" in invalid.issues
