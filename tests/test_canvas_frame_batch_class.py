"""Learning frame batches preserve ownership and reject stale or frozen work."""

from types import SimpleNamespace
import pytest

from learning_data import ImageClassDefinition, NewDetectionObject
from learning_workspace.canvas_frame_batch_commands import (
    plan_class_change,
    apply_class_change,
    undo_class_change,
)
from learning_workspace.canvas_dataset_receipts import (
    CanvasDatasetReceiptAdapter,
    RECEIPT_KEY,
    freeze_dataset_intent,
    receipt_from_materialized,
)
from visual_authoring import GeometryBounds
from test_canvas_dataset_receipts import _store, _sample, _result


@pytest.fixture
def batch(tmp_path):
    with _store(tmp_path / "draft.sqlite3", "dataset:batch") as store:
        store.add_classes(
            (ImageClassDefinition("class:new", "New", "#775533"),),
            expected_revision=store.revision,
        )
        store.import_batch(
            classes=(), samples=(_sample(),), expected_revision=store.revision
        )
        frames = []
        for index in range(2):
            annotation_id = f"object:{index}"
            store.add_object(
                NewDetectionObject(
                    annotation_id,
                    "sample:one",
                    "class:part",
                    GeometryBounds(1, 1, 4, 4),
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
            receipt = receipt_from_materialized(
                intent, _result(_sample(), annotation_id)
            )
            frames.append(
                SimpleNamespace(
                    id=str(index), name=str(index), properties={RECEIPT_KEY: receipt}
                )
            )
        by_id = {f.id: f for f in frames}
        adapter = CanvasDatasetReceiptAdapter(
            resolve_store={store.draft_id: store}.get,
            write_properties=lambda key, props: setattr(
                by_id[key], "properties", props
            ),
            open_sample=lambda *_: None,
        )
        yield store, adapter, frames


def test_class_batch_and_undo_touch_only_learning_annotations(batch):
    store, adapter, frames = batch
    assert apply_class_change(
        adapter, plan_class_change(adapter, frames), "class:new", current_frames=frames
    )
    assert all(
        store.get_object(f"object:{i}").class_id == "class:new" for i in range(2)
    )
    assert undo_class_change(adapter, current_frames=frames)
    assert all(
        store.get_object(f"object:{i}").class_id == "class:part" for i in range(2)
    )


@pytest.mark.parametrize("failure", ["stale", "frozen"])
def test_batch_refuses_stale_or_frozen_dataset_without_partial_changes(batch, failure):
    store, adapter, frames = batch
    plan = plan_class_change(adapter, frames)
    if failure == "stale":
        store.update_object(
            "object:0",
            bounds=GeometryBounds(2, 2, 5, 5),
            expected_revision=store.revision,
        )
    else:
        adapter._can_mutate = lambda: False
    with pytest.raises(ValueError):
        apply_class_change(adapter, plan, "class:new", current_frames=frames)
    assert all(
        store.get_object(f"object:{i}").class_id == "class:part" for i in range(2)
    )


def test_batch_undo_preserves_later_canvas_properties(batch):
    store, adapter, frames = batch
    apply_class_change(
        adapter, plan_class_change(adapter, frames), "class:new", current_frames=frames
    )
    frames[0].properties["description_metadata"] = {"text": "edited later"}
    assert undo_class_change(adapter, current_frames=frames)
    assert frames[0].properties["description_metadata"] == {"text": "edited later"}
    assert frames[0].properties[RECEIPT_KEY]["class_id"] == "class:part"


@pytest.mark.parametrize("blocked_at", ("before_dialog", "before_apply", None))
def test_class_dialog_uses_document_policy_before_show_and_before_apply(
    batch, qtbot, monkeypatch, blocked_at
):
    from PySide6.QtWidgets import QDialog, QWidget
    from learning_workspace import canvas_frame_batch
    from screen_selector.selector.domain.selection_subject import SelectionSubject

    store, adapter, frames = batch
    view = QWidget()
    qtbot.addWidget(view)
    checks, shown, messages = [], [], []

    def reason(subjects, *, geometry):
        assert not geometry
        assert tuple(s.id for s in subjects) == ("0", "1")
        checks.append(True)
        if blocked_at == "before_dialog" or (blocked_at == "before_apply" and shown):
            return "Frame locked"
        return ""

    canvas = SimpleNamespace(
        view=view,
        elements_cache={f.id: f for f in frames},
        frame_document=SimpleNamespace(reason=reason),
        _object_marquee_context_token=lambda: "source:one",
        update_view=lambda: None,
    )

    def choose(dialog):
        shown.append(True)
        dialog.classes.setCurrentIndex(dialog.classes.findData("class:new"))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(canvas_frame_batch.CanvasFrameClassDialog, "exec", choose)
    for level in ("information", "warning"):
        monkeypatch.setattr(
            canvas_frame_batch.notifications,
            level,
            lambda *args: messages.append(args[-1]),
        )
    canvas_frame_batch.assign_class_dialog(
        SimpleNamespace(canvas_dataset_receipts=adapter),
        canvas,
        tuple(SelectionSubject.element(f.id) for f in frames),
    )
    assert len(checks) == (1 if blocked_at == "before_dialog" else 2)
    assert messages == (["Frame locked"] if blocked_at else [])
    expected = "class:part" if blocked_at else "class:new"
    assert all(store.get_object(f"object:{i}").class_id == expected for i in range(2))


def test_batch_menu_undo_revalidates_document_policy(batch, qtbot, monkeypatch):
    from PySide6.QtWidgets import QMenu, QWidget
    from learning_workspace import canvas_frame_batch
    from screen_selector.selector.domain.selection_subject import SelectionSubject

    store, adapter, frames = batch
    apply_class_change(
        adapter, plan_class_change(adapter, frames), "class:new", current_frames=frames
    )
    view = QWidget()
    qtbot.addWidget(view)
    policy = {"reason": "Frame locked"}
    messages = []
    canvas = SimpleNamespace(
        view=view,
        elements_cache={f.id: f for f in frames},
        update_view=lambda: None,
        frame_document=SimpleNamespace(
            reason=lambda *_args, **_kwargs: policy["reason"]
        ),
    )
    monkeypatch.setattr(
        canvas_frame_batch.notifications,
        "warning",
        lambda *args: messages.append(args[-1]),
    )
    menu = QMenu(view)
    canvas_frame_batch.add_batch_actions(
        menu,
        SimpleNamespace(canvas_dataset_receipts=adapter),
        canvas,
        tuple(SelectionSubject.element(f.id) for f in frames),
    )
    (undo,) = [
        a for a in menu.actions() if a.objectName() == "frameAction_dataset_undo"
    ]
    undo.trigger()
    assert messages == ["Frame locked"] and adapter.last_frame_batch is not None
    assert store.get_object("object:0").class_id == "class:new"
    policy["reason"] = ""
    undo.trigger()
    assert store.get_object("object:0").class_id == "class:part"


def test_class_assignment_does_not_acknowledge_a_stale_geometry_receipt(batch):
    store, adapter, frames = batch
    before = frames[0].properties[RECEIPT_KEY]["annotation_revision"]
    store.update_object(
        "object:0", bounds=GeometryBounds(3, 3, 6, 6), expected_revision=store.revision
    )
    plan = plan_class_change(adapter, frames)
    assert plan.conflicts
    with pytest.raises(ValueError):
        apply_class_change(adapter, plan, "class:new", current_frames=frames)
    assert store.get_object("object:1").class_id == "class:part"
    assert frames[0].properties[RECEIPT_KEY]["annotation_revision"] == before


def test_batch_rolls_back_database_if_one_annotation_fails(batch, monkeypatch):
    store, adapter, frames = batch
    revision = store.revision
    original = store.update_object

    def update(key, **kwargs):
        if key == "object:1":
            raise ValueError("Concurrent annotation failure")
        return original(key, **kwargs)

    monkeypatch.setattr(store, "update_object", update)
    with pytest.raises(ValueError, match="Concurrent"):
        apply_class_change(
            adapter,
            plan_class_change(adapter, frames),
            "class:new",
            current_frames=frames,
        )
    assert store.revision == revision
    assert store.get_object("object:0").class_id == "class:part"
    assert adapter.last_frame_batch is None


@pytest.mark.parametrize("task", ["classification", "segmentation"])
def test_class_batch_uses_each_task_owner_and_restores_class(tmp_path, task):
    from learning_data import (
        ClassificationDraftStore,
        SegmentationDraftStore,
        BinaryInstanceMask,
        NewSegmentationInstance,
    )

    factory = (
        ClassificationDraftStore if task == "classification" else SegmentationDraftStore
    )
    with factory.create(
        tmp_path / "task.sqlite3", draft_id="dataset:task", name="Task"
    ) as store:
        store.import_batch(
            classes=(
                ImageClassDefinition("class:part", "Part", "#224466"),
                ImageClassDefinition("class:new", "New", "#557788"),
            ),
            samples=(_sample(),),
            expected_revision=store.revision,
        )
        annotation_id = None
        if task == "classification":
            store.set_label(
                ("sample:one",), "class:part", expected_revision=store.revision
            )
            read_class = lambda: store.get_sample("sample:one").state.label_id
        else:
            annotation_id = "instance:one"
            store.add_instance(
                NewSegmentationInstance(
                    instance_id=annotation_id,
                    sample_id="sample:one",
                    class_id="class:part",
                    mask=BinaryInstanceMask.from_foreground_indices(
                        width=10, height=10, indices=(11, 12, 21, 22)
                    ),
                ),
                expected_revision=store.revision,
            )
            read_class = lambda: store.get_instance(annotation_id).class_id
        intent = freeze_dataset_intent(
            store=store,
            class_id="class:part",
            source_ref="capture:a",
            source_digest="sha256:" + "5" * 64,
            geometry={},
        )
        frame = SimpleNamespace(
            id="1",
            name="one",
            properties={
                RECEIPT_KEY: receipt_from_materialized(
                    intent, _result(_sample(), annotation_id)
                )
            },
        )
        adapter = CanvasDatasetReceiptAdapter(
            resolve_store=lambda _: store,
            write_properties=lambda _key, props: setattr(frame, "properties", props),
            open_sample=lambda *_: None,
        )
        apply_class_change(
            adapter,
            plan_class_change(adapter, (frame,)),
            "class:new",
            current_frames=(frame,),
        )
        assert read_class() == "class:new"
        assert undo_class_change(adapter, current_frames=(frame,))
        assert read_class() == "class:part"
