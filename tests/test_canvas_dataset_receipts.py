from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication

from learning_data import (
    DetectionDraftStore,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
    NewDetectionObject,
)
from learning_workspace.canvas_dataset_receipts import (
    CanvasDatasetReceiptAdapter,
    CanvasDatasetReceiptError,
    RECEIPT_KEY,
    assert_cv_result_matches_intent,
    assert_frozen_intent_matches,
    freeze_dataset_intent,
    receipt_from_materialized,
    validate_receipt,
)
from learning_workspace.canvas_dataset_receipt_menu import _frame_bounds_in_sample
from learning_workspace.selector_import import MaterializedSelectorImport
from project_core import ArtifactRecord
from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.selector.domain.geometry import GeometryV1
from visual_authoring import GeometryBounds


def _store(path: Path, draft_id: str) -> DetectionDraftStore:
    store = DetectionDraftStore.create(path, draft_id=draft_id, name=draft_id)
    store.add_classes(
        (ImageClassDefinition("class:part", "Part", "#224466"),),
        expected_revision=store.revision,
    )
    return store


def _sample(sample_id: str = "sample:one") -> ImageSampleImport:
    token = sample_id.rsplit(":", 1)[-1]
    return ImageSampleImport(
        sample_id=sample_id,
        artifact=ArtifactRecord(
            f"datasets/a/media/{token}.png",
            "sha256:" + ("1" if token == "one" else "8") * 64,
            1,
            "image/png",
            "png",
            "2026-09-11T00:00:00Z",
            "test",
        ),
        width=10,
        height=10,
        original_name=f"{token}.png",
        source_kind=MediaSourceKind.SELECTOR,
        source_ref=f"source:{token}",
    )


def _result(
    sample: ImageSampleImport, annotation_id: str | None = None
) -> MaterializedSelectorImport:
    return MaterializedSelectorImport(
        sample,
        "datasets/a/imports/one.json",
        "sha256:" + "2" * 64,
        False,
        False,
        annotation_id,
    )


def test_frozen_target_does_not_follow_workspace_a_to_b_race(tmp_path: Path):
    with (
        _store(tmp_path / "a.sqlite3", "dataset:a") as a,
        _store(tmp_path / "b.sqlite3", "dataset:b") as b,
    ):
        writes = []
        adapter = CanvasDatasetReceiptAdapter(
            resolve_store={a.draft_id: a, b.draft_id: b}.get,
            write_properties=lambda frame, props: writes.append((frame, props)),
            open_sample=lambda *_: None,
        )
        intent = adapter.freeze(
            "frame:one",
            store=a,
            class_id="class:part",
            source_ref="capture:a",
            source_digest="sha256:" + "3" * 64,
            geometry={"kind": "rect", "x": 1},
        )
        assert intent.dataset_id == "dataset:a" and intent.draft_revision == a.revision
        # The live workspace may now display B; completion receives only A's frozen intent.
        receipt = adapter.materialize(
            "frame:one",
            materialize=lambda frozen: _result(_sample()),
            properties={"name": "ROI"},
        )
        assert writes[0][0] == "frame:one"
        assert writes[0][1][RECEIPT_KEY] == receipt
        assert receipt["dataset_id"] == "dataset:a"
        assert receipt["class_id"] == "class:part"
        assert receipt["geometry_digest"].startswith("sha256:")


def test_receipt_is_exact_and_missing_target_refuses_instead_of_redirecting(
    tmp_path: Path,
):
    with _store(tmp_path / "a.sqlite3", "dataset:a") as a:
        intent = freeze_dataset_intent(
            store=a,
            class_id="class:part",
            source_ref="capture:a",
            source_digest="sha256:" + "4" * 64,
            geometry=None,
        )
        receipt = validate_receipt(
            __import__(
                "learning_workspace.canvas_dataset_receipts",
                fromlist=["receipt_from_materialized"],
            ).receipt_from_materialized(intent, _result(_sample()))
        )
        adapter = CanvasDatasetReceiptAdapter(
            resolve_store=lambda _id: None,
            write_properties=lambda *_: None,
            open_sample=lambda *_: None,
        )
        projection = adapter.projection({RECEIPT_KEY: receipt})
        assert projection.state == "target_missing"
        assert not adapter.delete_sample("frame:one", {RECEIPT_KEY: receipt})


def test_unnamed_image_receipt_is_accepted_by_project_schema(tmp_path: Path):
    from schemas.project_validation import canonical_project_schema_validator

    with _store(tmp_path / "a.sqlite3", "dataset:a") as store:
        intent = freeze_dataset_intent(
            store=store,
            class_id="class:part",
            source_ref="",
            source_digest="sha256:" + "a" * 64,
            geometry=None,
        )
        receipt = receipt_from_materialized(intent, _result(_sample()))
        assert validate_receipt(receipt)["source_ref"] == ""
        validator = canonical_project_schema_validator().evolve(
            schema={
                "$ref": "https://screph.local/schemas/screph-canvas-dataset-receipt-1.0.0.schema.json"
            }
        )
        validator.validate(receipt)
        assert list(validator.iter_errors({**receipt, "source_digest": ""}))


def test_frozen_intent_requires_unchanged_frame_and_digest_but_allows_missing_ref(
    tmp_path: Path,
):
    from types import SimpleNamespace

    with _store(tmp_path / "a.sqlite3", "dataset:a") as store:
        intent = freeze_dataset_intent(
            store=store,
            class_id="class:part",
            source_ref="capture:a",
            source_digest="sha256:" + "a" * 64,
            geometry={"x": 1},
        )
        source = SimpleNamespace(
            source_ref="",
            context=SimpleNamespace(
                source_image_sha256=intent.source_digest, source_image_ref=""
            ),
        )
        assert_frozen_intent_matches(intent, source=source, geometry={"x": 1})
        try:
            assert_frozen_intent_matches(intent, source=source, geometry={"x": 2})
        except CanvasDatasetReceiptError as error:
            assert str(error) == QCoreApplication.translate(
                "CanvasDatasetReceipt",
                "Canvas frame changed before the Learning import completed",
            )
        else:
            raise AssertionError("changed Canvas geometry was accepted")
        bad_frame = {"x": 1, "source": {"revision": "sha256:" + "b" * 64}}
        wrong_lineage = freeze_dataset_intent(
            store=store,
            class_id="class:part",
            source_ref="capture:a",
            source_digest="sha256:" + "a" * 64,
            geometry=bad_frame,
        )
        try:
            assert_frozen_intent_matches(
                wrong_lineage, source=source, geometry=bad_frame
            )
        except CanvasDatasetReceiptError as error:
            assert str(error) == QCoreApplication.translate(
                "CanvasDatasetReceipt",
                "Canvas frame belongs to a different source image",
            )
        else:
            raise AssertionError("frame source lineage was accepted")


def test_cv_result_uses_geometry_origin_not_reencoded_canonical_artifact(
    tmp_path: Path,
):
    with _store(tmp_path / "a.sqlite3", "dataset:a") as store:
        source_digest = "sha256:" + "a" * 64
        geometry = GeometryV1.rect(
            GeometryBounds(0, 0, 2, 2),
            source_size=(10, 10),
            source_revision=source_digest,
        ).to_payload()
        context = {
            "project_ref": "project:a",
            "element_id": "frame",
            "geometry_revision": 1,
            "source_revision": 2,
            "source_ref": "capture:a",
            "frame_ref": "",
            "timeline_id": "",
            "timeline_revision": 0,
            "frame_index": -1,
        }
        intent = freeze_dataset_intent(
            store=store,
            class_id="class:part",
            source_ref="capture:a",
            source_digest=source_digest,
            geometry=geometry,
            selection_context=context,
        )
        metadata = {
            "element_id": "frame",
            "spatial_provenance": {
                "selection_context": context,
                "selection_geometry": geometry,
                # Saving turns the Canvas source into a new PNG, whose bytes
                # need not have the same digest as the origin image.
                "canonical_source_sha256": "sha256:" + "b" * 64,
            },
        }
        assert_cv_result_matches_intent(intent, metadata)
        metadata["spatial_provenance"]["selection_geometry"] = {
            **geometry,
            "source": {"revision": "sha256:" + "c" * 64},
        }
        try:
            assert_cv_result_matches_intent(intent, metadata)
        except CanvasDatasetReceiptError as error:
            assert str(error) == QCoreApplication.translate(
                "CanvasDatasetReceipt",
                "CV result geometry does not match the frozen Canvas frame",
            )
        else:
            raise AssertionError("CV result with another geometry origin was accepted")


def test_coordinator_receipt_handle_survives_real_a_to_b_active_store_switch(
    tmp_path: Path,
):
    """A deferred receipt uses its own SQLite connection, never the UI handle."""

    from types import SimpleNamespace

    from learning_data import DETECTION_TASK_REF
    from learning_workspace.coordinator import LearningWorkspaceCoordinator
    from learning_workspace.dataset_choice import DatasetChoice

    active_a = _store(tmp_path / "a.sqlite3", "dataset:a")
    active_b = _store(tmp_path / "b.sqlite3", "dataset:b")
    owner = SimpleNamespace(
        _dataset_choices=(
            DatasetChoice(
                str(active_a.database_path), active_a.draft_id, "A", DETECTION_TASK_REF
            ),
            DatasetChoice(
                str(active_b.database_path), active_b.draft_id, "B", DETECTION_TASK_REF
            ),
        ),
        _receipt_stores={},
    )
    try:
        frozen_a = LearningWorkspaceCoordinator._resolve_receipt_store(
            owner, "dataset:a"
        )
        assert frozen_a is not None and frozen_a is not active_a
        before_b = active_b.summary().revision

        # This is the real lifecycle of datasets.open_dataset: closing A before
        # B becomes active must not invalidate A's deferred receipt handle.
        active_a.close()
        owner._store = active_b
        frozen_a.import_batch(
            classes=(), samples=(_sample(),), expected_revision=frozen_a.revision
        )

        assert frozen_a.get_sample("sample:one").sample_id == "sample:one"
        assert active_b.summary().revision == before_b
        assert active_b.list_samples(after_ordinal=-1, limit=10) == ()
    finally:
        for store in tuple(owner._receipt_stores.values()):
            store.close()
        active_b.close()


def test_open_receipt_sample_switches_to_its_dataset_and_uses_active_handle(
    tmp_path: Path,
):
    from types import SimpleNamespace

    from learning_data import DETECTION_TASK_REF
    from learning_workspace.coordinator import LearningWorkspaceCoordinator
    from learning_workspace.dataset_choice import DatasetChoice

    source_a = _store(tmp_path / "a.sqlite3", "dataset:a")
    active_b = _store(tmp_path / "b.sqlite3", "dataset:b")
    source_a.import_batch(
        classes=(), samples=(_sample(),), expected_revision=source_a.revision
    )
    receipt_a = DetectionDraftStore.open(source_a.database_path)
    owner = SimpleNamespace(
        _store=active_b,
        _dataset_choices=(
            DatasetChoice(
                str(source_a.database_path), "dataset:a", "A", DETECTION_TASK_REF
            ),
            DatasetChoice(
                str(active_b.database_path), "dataset:b", "B", DETECTION_TASK_REF
            ),
        ),
    )
    opened = []
    selected = []

    def open_dataset(path: str, *, open_canvas_sample: bool) -> None:
        assert path == str(source_a.database_path)
        assert not open_canvas_sample
        owner._store.close()
        owner._store = DetectionDraftStore.open(path)
        opened.append(owner._store)

    def open_sample(sample_id: str) -> None:
        selected.append((owner._store, owner._store.get_sample(sample_id).sample_id))

    owner._open_dataset = open_dataset
    owner._open_sample = open_sample
    try:
        LearningWorkspaceCoordinator._open_receipt_sample(
            owner, receipt_a, "sample:one"
        )
        assert owner._store is opened[0] and owner._store is not receipt_a
        assert selected == [(owner._store, "sample:one")]
    finally:
        receipt_a.close()
        owner._store.close()
        source_a.close()


def test_project_receipt_cleanup_invalidates_intents_and_closes_pool(tmp_path: Path):
    from types import SimpleNamespace

    from learning_workspace.coordinator import LearningWorkspaceCoordinator

    store = _store(tmp_path / "a.sqlite3", "dataset:a")
    adapter = CanvasDatasetReceiptAdapter(
        resolve_store=lambda dataset_id: (
            store if dataset_id == store.draft_id else None
        ),
        write_properties=lambda *_: None,
        open_sample=lambda *_: None,
    )
    adapter.freeze(
        "frame",
        store=store,
        class_id="class:part",
        source_ref="capture:a",
        source_digest="sha256:" + "a" * 64,
        geometry={},
    )
    owner = SimpleNamespace(
        canvas_dataset_receipts=adapter, _receipt_stores={store.draft_id: store}
    )
    LearningWorkspaceCoordinator._clear_canvas_dataset_receipt_state(owner)
    assert adapter.intent_for("frame") is None
    assert owner._receipt_stores == {}
    try:
        store.summary()
    except Exception:
        pass
    else:
        raise AssertionError("project receipt store remained open after cleanup")


def test_sample_deletion_is_learning_owned_and_revision_guarded(tmp_path: Path):
    with _store(tmp_path / "a.sqlite3", "dataset:a") as store:
        store.import_batch(
            classes=(), samples=(_sample(),), expected_revision=store.revision
        )
        before = store.revision
        deleted = store.delete_sample("sample:one", expected_revision=before)
        assert deleted.sample_id == "sample:one"
        assert store.revision == before + 1
        try:
            store.delete_sample("sample:one", expected_revision=before)
        except Exception as error:
            assert type(error).__name__ in {
                "DetectionDraftRevisionConflict",
                "KeyError",
            }
        else:
            raise AssertionError("stale sample deletion unexpectedly succeeded")


def test_annotation_commands_use_receipt_owner_and_respect_training_freeze(
    tmp_path: Path,
):
    with _store(tmp_path / "a.sqlite3", "dataset:a") as store:
        store.import_batch(
            classes=(), samples=(_sample(),), expected_revision=store.revision
        )
        store.add_object(
            NewDetectionObject(
                "object:one", "sample:one", "class:part", GeometryBounds(1, 1, 4, 4)
            ),
            expected_revision=store.revision,
        )
        intent = freeze_dataset_intent(
            store=store,
            class_id="class:part",
            source_ref="capture:a",
            source_digest="sha256:" + "5" * 64,
            geometry={},
        )
        receipt = __import__(
            "learning_workspace.canvas_dataset_receipts",
            fromlist=["receipt_from_materialized"],
        ).receipt_from_materialized(intent, _result(_sample(), "object:one"))
        frozen = CanvasDatasetReceiptAdapter(
            resolve_store={store.draft_id: store}.get,
            write_properties=lambda *_: None,
            open_sample=lambda *_: None,
            can_mutate=lambda: False,
        )
        assert not frozen.update_annotation_from_frame(
            "frame", {RECEIPT_KEY: receipt}, bounds=GeometryBounds(2, 2, 5, 5)
        )
        assert store.get_object("object:one").bounds == GeometryBounds(1, 1, 4, 4)
        editable = CanvasDatasetReceiptAdapter(
            resolve_store={store.draft_id: store}.get,
            write_properties=lambda *_: None,
            open_sample=lambda *_: None,
        )
        assert editable.update_annotation_from_frame(
            "frame", {RECEIPT_KEY: receipt}, bounds=GeometryBounds(2, 2, 5, 5)
        )
        assert store.get_object("object:one").bounds == GeometryBounds(2, 2, 5, 5)
        assert editable.delete_annotation("frame", {RECEIPT_KEY: receipt})
        assert editable.projection({RECEIPT_KEY: receipt}).state == "annotation_missing"


def test_projection_distinguishes_moved_frame_from_unrelated_dataset_change(
    tmp_path: Path,
):
    with _store(tmp_path / "a.sqlite3", "dataset:a") as store:
        store.import_batch(
            classes=(), samples=(_sample(),), expected_revision=store.revision
        )
        intent = freeze_dataset_intent(
            store=store,
            class_id="class:part",
            source_ref="capture:a",
            source_digest="sha256:" + "9" * 64,
            geometry={"x": 1},
        )
        receipt = __import__(
            "learning_workspace.canvas_dataset_receipts",
            fromlist=["receipt_from_materialized"],
        ).receipt_from_materialized(intent, _result(_sample()))
        adapter = CanvasDatasetReceiptAdapter(
            resolve_store={store.draft_id: store}.get,
            write_properties=lambda _id, props: setattr(
                element, "properties", dict(props)
            ),
            open_sample=lambda *_: None,
        )
        assert (
            adapter.projection({RECEIPT_KEY: receipt}, geometry={"x": 2}).state
            == "frame_changed"
        )
        store.import_batch(
            classes=(),
            samples=(_sample("sample:two"),),
            expected_revision=store.revision,
        )
        assert (
            adapter.projection({RECEIPT_KEY: receipt}, geometry={"x": 1}).state
            == "dataset_changed"
        )


def test_open_annotation_signal_selects_the_actual_learning_object(tmp_path: Path):
    from learning_workspace.coordinator import LearningWorkspaceCoordinator
    from types import SimpleNamespace
    from unittest.mock import Mock

    with _store(tmp_path / "a.sqlite3", "dataset:a") as store:
        controller = SimpleNamespace(select_object=Mock())
        owner = SimpleNamespace(_store=store, detection_canvas=controller)
        LearningWorkspaceCoordinator._select_receipt_annotation(
            owner, "dataset:a", "object:chosen"
        )
        controller.select_object.assert_called_once_with("object:chosen")


def test_frame_update_uses_evidence_mapping_after_canvas_move(tmp_path: Path):
    from types import SimpleNamespace

    with _store(tmp_path / "a.sqlite3", "dataset:a") as store:
        store.import_batch(
            classes=(), samples=(_sample(),), expected_revision=store.revision
        )
        store.add_object(
            NewDetectionObject(
                "object:one", "sample:one", "class:part", GeometryBounds(1, 1, 2, 2)
            ),
            expected_revision=store.revision,
        )
        intent = freeze_dataset_intent(
            store=store,
            class_id="class:part",
            source_ref="capture:a",
            source_digest="sha256:" + "6" * 64,
            geometry={},
        )
        receipt = __import__(
            "learning_workspace.canvas_dataset_receipts",
            fromlist=["receipt_from_materialized"],
        ).receipt_from_materialized(intent, _result(_sample(), "object:one"))
        transform = FrameTransform2D(
            matrix=((1.0, 0.0, 5.0), (0.0, 1.0, 5.0), (0.0, 0.0, 1.0)),
            model="translation",
            direction="source_to_target",
            source_space="sample",
            target_space="source",
            source_frame_ref="sample",
            target_frame_ref="source",
            source_size=(10, 10),
            target_size=(30, 30),
            valid=True,
        )
        evidence = {"output_to_source_transform": transform.to_data()}
        artifacts = SimpleNamespace(
            current_digest=lambda ref: receipt["evidence_digest"],
            read_bytes=lambda ref, max_bytes: __import__("json")
            .dumps(evidence)
            .encode(),
        )
        geometry = GeometryV1.rect(
            GeometryBounds(7, 8, 9, 10),
            source_size=(30, 30),
            source_revision=receipt["source_digest"],
        )
        element = SimpleNamespace(
            properties={RECEIPT_KEY: receipt}, geometry_v1=geometry
        )
        adapter = CanvasDatasetReceiptAdapter(
            resolve_store={store.draft_id: store}.get,
            write_properties=lambda _id, props: setattr(
                element, "properties", dict(props)
            ),
            open_sample=lambda *_: None,
        )
        coordinator = SimpleNamespace(
            canvas_dataset_receipts=adapter,
            _artifacts=artifacts,
            _main_window=SimpleNamespace(
                selection_manager=SimpleNamespace(get_element_by_id=lambda _id: element)
            ),
        )
        canvas = SimpleNamespace(
            image_source=SimpleNamespace(
                source_ref=receipt["source_ref"],
                context=SimpleNamespace(source_image_sha256=receipt["source_digest"]),
            )
        )
        _receipt, _transform, _sample_value, bounds = _frame_bounds_in_sample(
            coordinator, canvas, "frame"
        )
        assert bounds == GeometryBounds(2, 3, 4, 5)
        assert adapter.update_annotation_from_frame(
            "frame", element.properties, bounds=bounds
        )
        assert store.get_object("object:one").bounds == bounds
        adapter.refresh_receipt(
            "frame", element.properties, geometry=geometry.to_payload()
        )
        assert (
            adapter.projection(element.properties, geometry=geometry.to_payload()).state
            == "imported"
        )
        canvas.image_source.context.source_image_sha256 = "sha256:" + "0" * 64
        try:
            _frame_bounds_in_sample(coordinator, canvas, "frame")
        except ValueError:
            pass
        else:
            raise AssertionError("changed source lineage was accepted")
        canvas.image_source.context.source_image_sha256 = receipt["source_digest"]
        element.geometry_v1 = GeometryV1.rect(
            GeometryBounds(1, 8, 9, 10),
            source_size=(30, 30),
            source_revision=receipt["source_digest"],
        )
        try:
            _frame_bounds_in_sample(coordinator, canvas, "frame")
        except ValueError as error:
            assert str(error) == QCoreApplication.translate(
                "CanvasDatasetReceipt",
                "Canvas frame extends outside the imported Learning sample",
            )
        else:
            raise AssertionError("out-of-bounds Canvas frame was clipped")


def test_deferred_cv_completion_uses_frozen_a_after_workspace_switches_to_b(
    tmp_path: Path, monkeypatch
):
    from types import SimpleNamespace
    from learning_workspace.workflows.canvas_handoff import run_cv_result_handoff

    with (
        _store(tmp_path / "a.sqlite3", "dataset:a") as a,
        _store(tmp_path / "b.sqlite3", "dataset:b") as b,
    ):
        element = SimpleNamespace(
            properties={
                "learning_handoff": {
                    "format": "screph.learning-canvas-handoff.v1",
                    "route": "roi_result_to_dataset",
                }
            },
            geometry_v1=GeometryV1.rect(
                GeometryBounds(0, 0, 2, 2),
                source_size=(10, 10),
                source_revision="sha256:" + "7" * 64,
            ),
        )
        adapter = CanvasDatasetReceiptAdapter(
            resolve_store={a.draft_id: a, b.draft_id: b}.get,
            write_properties=lambda _id, props: setattr(
                element, "properties", dict(props)
            ),
            open_sample=lambda *_: None,
        )
        selection_context = {
            "project_ref": "project:a",
            "element_id": "frame",
            "geometry_revision": 1,
            "source_revision": 2,
            "source_ref": "capture:a",
            "frame_ref": "",
            "timeline_id": "",
            "timeline_revision": 0,
            "frame_index": -1,
        }
        adapter.freeze(
            "frame",
            store=a,
            class_id="class:part",
            source_ref="capture:a",
            source_digest="sha256:" + "7" * 64,
            geometry=element.geometry_v1.to_payload(),
            selection_context=selection_context,
        )
        workspace = SimpleNamespace(
            _main_window=SimpleNamespace(
                selection_manager=SimpleNamespace(get_element_by_id=lambda _id: element)
            ),
            canvas_dataset_receipts=adapter,
            _store=b,
            _artifacts=object(),
            _handled_cv_handoff_runs=set(),
            _canvas_controller=SimpleNamespace(
                image_source=SimpleNamespace(
                    source_ref="capture:a",
                    context=SimpleNamespace(source_image_sha256="sha256:" + "7" * 64),
                )
            ),
            _resolve_receipt_store=lambda dataset_id: {
                a.draft_id: a,
                b.draft_id: b,
            }.get(dataset_id),
            _cv_result_representation=lambda _store: "canonical_source_with_mask",
            _record_selector_dataset_binding=lambda *_args, **_kwargs: None,
            _finish_canvas_sample_import=lambda *_args, **_kwargs: None,
            _show_operation_failure=lambda message: (_ for _ in ()).throw(
                AssertionError(message)
            ),
        )
        seen = {}
        monkeypatch.setattr(
            "learning_workspace.workflows.canvas_handoff.prepare_cv_result_import",
            lambda _metadata, **kwargs: seen.update(kwargs) or object(),
        )
        monkeypatch.setattr(
            "learning_workspace.workflows.canvas_handoff.materialize_selector_import",
            lambda _plan, *, artifacts, store: seen.update(store=store)
            or _result(_sample()),
        )
        run_cv_result_handoff(
            workspace,
            {
                "element_id": "frame",
                "run_id": "run:a",
                "primary_output_kind": "mask",
                "spatial_provenance": {
                    "selection_context": selection_context,
                    "selection_geometry": element.geometry_v1.to_payload(),
                    "canonical_source_sha256": "sha256:" + "8" * 64,
                },
            },
        )
        assert seen["dataset_id"] == "dataset:a"
        assert seen["initial_class_id"] == "class:part"
        assert seen["store"] is a
        assert RECEIPT_KEY in element.properties


def test_old_cv_metadata_cannot_target_a_new_intent_with_the_same_element_id(
    tmp_path: Path, monkeypatch
):
    from types import SimpleNamespace
    from learning_workspace.workflows.canvas_handoff import run_cv_result_handoff

    with _store(tmp_path / "a.sqlite3", "dataset:a") as store:
        geometry = GeometryV1.rect(
            GeometryBounds(0, 0, 2, 2),
            source_size=(10, 10),
            source_revision="sha256:" + "a" * 64,
        )
        element = SimpleNamespace(
            properties={
                "learning_handoff": {
                    "format": "screph.learning-canvas-handoff.v1",
                    "route": "roi_result_to_dataset",
                }
            },
            geometry_v1=geometry,
        )
        adapter = CanvasDatasetReceiptAdapter(
            resolve_store={store.draft_id: store}.get,
            write_properties=lambda *_: None,
            open_sample=lambda *_: None,
        )
        old_context = {
            "project_ref": "project:a",
            "element_id": "frame",
            "geometry_revision": 1,
            "source_revision": 2,
            "source_ref": "capture:a",
            "frame_ref": "",
            "timeline_id": "",
            "timeline_revision": 0,
            "frame_index": -1,
        }
        new_context = dict(old_context, geometry_revision=2)
        adapter.freeze(
            "frame",
            store=store,
            class_id="class:part",
            source_ref="capture:a",
            source_digest="sha256:" + "a" * 64,
            geometry=geometry.to_payload(),
            selection_context=old_context,
        )
        adapter.clear_frozen_state()
        adapter.freeze(
            "frame",
            store=store,
            class_id="class:part",
            source_ref="capture:a",
            source_digest="sha256:" + "a" * 64,
            geometry=geometry.to_payload(),
            selection_context=new_context,
        )
        failures = []
        workspace = SimpleNamespace(
            _main_window=SimpleNamespace(
                selection_manager=SimpleNamespace(get_element_by_id=lambda _id: element)
            ),
            canvas_dataset_receipts=adapter,
            _artifacts=object(),
            _handled_cv_handoff_runs=set(),
            _canvas_controller=SimpleNamespace(
                image_source=SimpleNamespace(
                    source_ref="capture:a",
                    context=SimpleNamespace(source_image_sha256="sha256:" + "a" * 64),
                )
            ),
            _resolve_receipt_store=lambda dataset_id: (
                store if dataset_id == store.draft_id else None
            ),
            _cv_result_representation=lambda _store: "canonical_source_with_mask",
            _show_operation_failure=failures.append,
        )
        called = []
        monkeypatch.setattr(
            "learning_workspace.workflows.canvas_handoff.prepare_cv_result_import",
            lambda *_args, **_kwargs: called.append(True),
        )
        run_cv_result_handoff(
            workspace,
            {
                "element_id": "frame",
                "run_id": "run:old",
                "primary_output_kind": "mask",
                "spatial_provenance": {
                    "selection_context": old_context,
                    "selection_geometry": geometry.to_payload(),
                    "canonical_source_sha256": "sha256:" + "a" * 64,
                },
            },
        )
        assert not called
    assert failures and failures[-1] == QCoreApplication.translate(
        "CanvasDatasetReceipt", "CV result belongs to a different Canvas selection"
    )


def test_queued_direct_callback_cannot_use_a_new_intent_after_project_reset(
    monkeypatch, tmp_path: Path
):
    from types import SimpleNamespace
    from learning_workspace.workflows.canvas_handoff import (
        on_selector_element_created,
        run_direct_selector_handoff,
    )

    with _store(tmp_path / "a.sqlite3", "dataset:a") as store:
        geometry = GeometryV1.rect(
            GeometryBounds(0, 0, 2, 2),
            source_size=(10, 10),
            source_revision="sha256:" + "b" * 64,
        )
        element = SimpleNamespace(
            properties={
                "learning_handoff": {
                    "format": "screph.learning-canvas-handoff.v1",
                    "route": "dataset_direct",
                }
            },
            geometry_v1=geometry,
        )
        source = SimpleNamespace(
            source_ref="capture:a",
            context=SimpleNamespace(source_image_sha256="sha256:" + "b" * 64),
        )
        adapter = CanvasDatasetReceiptAdapter(
            resolve_store={store.draft_id: store}.get,
            write_properties=lambda *_: None,
            open_sample=lambda *_: None,
        )
        failures, scheduled = [], []
        workspace = SimpleNamespace(
            _main_window=SimpleNamespace(
                selection_manager=SimpleNamespace(get_element_by_id=lambda _id: element)
            ),
            _canvas_controller=SimpleNamespace(image_source=source),
            canvas_dataset_receipts=adapter,
            _ensure_dataset_for_quick_handoff=lambda: True,
            _resolve_quick_handoff_class=lambda **_kwargs: "class:part",
            _freeze_canvas_dataset_intent=lambda element_id, _source, class_id: adapter.freeze(
                element_id,
                store=store,
                class_id=class_id,
                source_ref="capture:a",
                source_digest="sha256:" + "b" * 64,
                geometry=geometry.to_payload(),
                selection_context={
                    "project_ref": "project:a",
                    "element_id": element_id,
                    "geometry_revision": 1,
                    "source_revision": 1,
                    "source_ref": "capture:a",
                    "frame_ref": "",
                    "timeline_id": "",
                    "timeline_revision": 0,
                    "frame_index": -1,
                },
            ),
            _show_operation_failure=failures.append,
        )
        workspace._run_direct_selector_handoff = lambda element_id, source, *, expected_intent_id=None: run_direct_selector_handoff(
            workspace, element_id, source, expected_intent_id=expected_intent_id
        )
        monkeypatch.setattr(
            "learning_workspace.workflows.canvas_handoff.QTimer.singleShot",
            lambda _delay, callback: scheduled.append(callback),
        )
        on_selector_element_created(workspace, "frame")
        assert len(scheduled) == 1
        adapter.clear_frozen_state()
        workspace._freeze_canvas_dataset_intent("frame", source, "class:part")
        scheduled[0]()
    assert failures and failures[-1] == QCoreApplication.translate(
        "LearningWorkspaceCoordinator",
        "The frozen Canvas target was replaced before this import could run.",
    )
