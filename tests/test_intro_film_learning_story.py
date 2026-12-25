"""Source/geometry evidence and cancellation of native film owner calls."""
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QWidget

from application_test_lab.intro_film.agent_recordings.learning_story import (
    _ExpectedStoryDialog, _QueuedOwnerCall, _radio_click_position, LearningStory, verify_detection_copy,
)
from learning_data import DetectionDraftStore, ImageClassDefinition
from learning_workspace.selector_import import materialize_selector_import, prepare_selector_import
from project_core import ArtifactStore
from screen_selector.selector.domain.geometry import GeometryV1
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from visual_authoring import GeometryBounds


def _source(color="#144522", ref="film:source"):
    image = QImage(24, 16, QImage.Format.Format_RGBA8888)
    image.fill(QColor(color))
    context = CanvasImageContext.from_image_size(width=24, height=16, capture_context={
        "source_image_ref": ref, "source_image_sha256": "sha256:" + "b" * 64,
    })
    return CanvasImageSource.from_qimage(image, context=context, source_ref=ref)


@pytest.fixture
def detection_copy(tmp_path):
    source = _source()
    artifacts = ArtifactStore(tmp_path / "artifacts")
    store = DetectionDraftStore.create(tmp_path / "draft.sqlite3", draft_id="dataset:film", name="Film")
    expected = {"бананы": {"x": 2, "y": 3, "w": 6, "h": 7},
                "человек": {"x": 12, "y": 4, "w": 8, "h": 9}}
    store.add_classes(tuple(ImageClassDefinition(f"class:{index}", name, "#ef4444")
                            for index, name in enumerate(expected)), expected_revision=store.revision)
    for definition in store.list_classes():
        bbox = expected[definition.name]
        bounds = GeometryBounds(bbox["x"], bbox["y"], bbox["x"] + bbox["w"], bbox["y"] + bbox["h"])
        geometry = GeometryV1.rect(bounds, source_size=(24, 16), source_revision=source.context.source_image_sha256)
        materialize_selector_import(prepare_selector_import(source, dataset_id=store.draft_id,
                                    geometry=geometry, initial_class_id=definition.class_id),
                                    artifacts=artifacts, store=store)
    yield store, artifacts, source, expected
    store.close()


def test_owned_detection_copy_reads_pixels_source_and_both_final_boxes(detection_copy):
    store, artifacts, source, expected = detection_copy
    sample, actual, receipt = verify_detection_copy(store, artifacts, source, expected)
    assert sample.state.object_count == 2
    assert actual == expected
    assert receipt["media_sha256"] == sample.content_sha256
    assert receipt["artifact_ref"] == sample.artifact_ref
    assert {item["class_name"] for item in receipt["imports"]} == set(expected)
    assert all(item["source_ref"] == source.source_ref for item in receipt["imports"])


@pytest.mark.parametrize("color,ref,error", [
    ("#ffaabb", "film:source", "pixels differ"),
    ("#144522", "film:other-source", "source identity differs"),
])
def test_same_size_photo_cannot_substitute_pixels_or_identity(detection_copy, color, ref, error):
    store, artifacts, _source_original, expected = detection_copy
    with pytest.raises(RuntimeError, match=error):
        verify_detection_copy(store, artifacts, _source(color, ref), expected)


def test_box_readback_rejects_geometry_changed_after_import(detection_copy):
    store, artifacts, source, expected = detection_copy
    wrong = {name: dict(bbox) for name, bbox in expected.items()}
    wrong["человек"]["w"] -= 2
    with pytest.raises(RuntimeError, match="boxes or classes differ"):
        verify_detection_copy(store, artifacts, source, wrong)


def test_cancel_before_queued_native_owner_does_not_enter_dialog(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    ex = SimpleNamespace(selector=host, cancel_requested=False, done=False)
    entered = []
    call = _QueuedOwnerCall(ex, lambda: entered.append(True))
    ex.cancel_requested = True
    qtbot.waitUntil(lambda: call.done)
    assert not entered
    assert not call.running
    call.close()
    call.close()


def test_queued_native_owner_error_is_returned_to_journey(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    ex = SimpleNamespace(selector=host, cancel_requested=False, done=False)
    def fail():
        raise ValueError("owner refused import")
    call = _QueuedOwnerCall(ex, fail)
    qtbot.waitUntil(lambda: call.done)
    with pytest.raises(ValueError, match="owner refused import"):
        call.check()
    call.close()


@pytest.mark.parametrize("kind", ["geometry", "dataset"])
def test_owned_native_exec_is_leased_before_guard_inspection_and_real_commit(qtbot, tmp_path, kind):
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialog, QWizard
    from application_test_lab.dialog_guard import LiveDialogGuard
    from screen_selector.selector.ui.dialogs.geometry_change_dialog import GeometryChangeDialog
    from learning_workspace.dataset_wizard import DatasetSourceChoice, LearningDatasetWizard
    from learning_data import DETECTION_TASK_REF

    host = QWidget()
    qtbot.addWidget(host)
    guard = LiveDialogGuard(tmp_path, grace_ms=0)
    guard.start()
    cleanup = []
    ex = SimpleNamespace(parameters={}, selector=host, context=SimpleNamespace(dialog_guard=guard),
                         cancel_requested=False, done=False, defer=lambda call: cleanup.append(call))
    host.learning_workspace = SimpleNamespace()
    story = LearningStory(ex, {})
    dialogs, evidence = [], []
    dialog_type = GeometryChangeDialog if kind == "geometry" else LearningDatasetWizard
    name = "canvasGeometryChangeDialog" if kind == "geometry" else "learningDatasetWizard"
    def native_owner():
        dialog = (GeometryChangeDialog(element_name="Unit copy", parent=host) if kind == "geometry"
                  else LearningDatasetWizard(capture_available=False, canvas_area_available=True,
                      fixed_source=DatasetSourceChoice.CANVAS_AREA, parent=host))
        dialogs.append(dialog)
        qtbot.addWidget(dialog)
        if kind == "dataset":
            dialog.resize(1400, dialog.height())
        result = dialog.exec()
        return result
    call, lease = story._queue_modal(dialog_type, name, native_owner)
    def interact():
        dialog = dialogs[0]
        try:
            assert call.running and lease.dialog is dialog
            assert dialog in guard._dialog_deadlines
            guard.inspect()
            assert dialog.isVisible() and not guard.records
            if kind == "geometry":
                QTest.mouseClick(dialog.commit_button, Qt.MouseButton.LeftButton)
                evidence.append(dialog.decision().commit)
            else:
                dialog.goal_page.name_edit.setText("Unit copy")
                task = dialog.goal_page.task_buttons[DETECTION_TASK_REF]
                QTest.mouseClick(task, Qt.MouseButton.LeftButton, pos=task.rect().center())
                assert not task.isChecked()  # The stretched-widget center misses its native hit area.
                QTest.mouseClick(task, Qt.MouseButton.LeftButton, pos=_radio_click_position(task))
                assert dialog.goal_page.task_ref == DETECTION_TASK_REF
                QTest.mouseClick(dialog.button(QWizard.WizardButton.NextButton), Qt.MouseButton.LeftButton)
                dialog.classes_page.class_name_edit.setText("Unit class")
                QTest.mouseClick(dialog.classes_page.add_button, Qt.MouseButton.LeftButton)
                assert dialog.button(QWizard.WizardButton.FinishButton).isEnabled()
                QTest.mouseClick(dialog.button(QWizard.WizardButton.FinishButton), Qt.MouseButton.LeftButton)
                evidence.append(dialog.values().class_names == ("Unit class",)
                                and dialog.values().task_ref == DETECTION_TASK_REF)
        finally:
            if dialog.isVisible():
                dialog.reject()
    QTimer.singleShot(25, interact)
    try:
        qtbot.waitUntil(lambda: call.done, timeout=3000)
        call.check()
        lease.check()
        assert call.result == int(QDialog.DialogCode.Accepted)
        assert evidence == [True]
        assert lease.closed and not guard._dialog_deadlines and not guard.records
    finally:
        call.close()
        lease.close()
        guard.close()


def test_story_dialog_lease_ignores_other_type_parent_and_name(qtbot):
    from PySide6.QtWidgets import QDialog
    from screen_selector.selector.ui.dialogs.geometry_change_dialog import GeometryChangeDialog
    host, other_host = QWidget(), QWidget()
    qtbot.addWidget(host)
    qtbot.addWidget(other_host)
    leased, released = [], []
    guard = SimpleNamespace(defer_dialog=lambda widget, _: leased.append(widget),
                            release_dialog=lambda widget: released.append(widget))
    story = SimpleNamespace(ex=SimpleNamespace(selector=host, context=SimpleNamespace(dialog_guard=guard),
        defer=lambda _: None), transients=[])
    lease = _ExpectedStoryDialog(story, GeometryChangeDialog, "canvasGeometryChangeDialog")
    foreign = [GeometryChangeDialog(element_name="Foreign parent", parent=other_host),
               GeometryChangeDialog(element_name="Foreign name", parent=host), QDialog(host)]
    foreign[1].setObjectName("anotherGeometryDialog")
    foreign[2].setObjectName("canvasGeometryChangeDialog")
    try:
        for dialog in foreign:
            qtbot.addWidget(dialog)
            dialog.show()
        assert not leased and lease.dialog is None and not story.transients
        lease.close()
        assert all(dialog.isVisible() for dialog in foreign)
        assert not released
    finally:
        lease.close()
        for dialog in foreign:
            dialog.close()


def test_film_handoff_selects_each_native_class_without_requiring_a_popup(qtbot, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPushButton, QVBoxLayout
    from learning_workspace.coordinator import LearningWorkspaceCoordinator
    from learning_workspace.workflows.dataset_target import resolve_class

    source = _source()
    artifacts = ArtifactStore(tmp_path / "artifacts")
    store = DetectionDraftStore.create(tmp_path / "draft.sqlite3", draft_id="dataset:film", name="Film")
    expected = {"бананы": {"x": 2, "y": 3, "w": 6, "h": 7},
                "человек": {"x": 12, "y": 4, "w": 8, "h": 9}}
    store.add_classes(tuple(ImageClassDefinition(f"class:{i}", name, "#ef4444")
                      for i, name in enumerate(expected)), expected_revision=store.revision)
    elements = {}
    for index, bbox in enumerate(expected.values()):
        bounds = GeometryBounds(bbox["x"], bbox["y"], bbox["x"] + bbox["w"], bbox["y"] + bbox["h"])
        elements[str(index)] = SimpleNamespace(geometry_v1=GeometryV1.rect(bounds, source_size=(24, 16),
                                                    source_revision=source.context.source_image_sha256))
    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    intents, selected, imports = {}, [], []
    co = SimpleNamespace(current_store=store, _store=store, _handoff_classes={},
        detection_canvas=SimpleNamespace(current_class_id=store.list_classes()[0].class_id),
        activate=lambda **_: None, _canvas_controller=SimpleNamespace(image_source=source),
        _main_window=SimpleNamespace(selection_manager=SimpleNamespace(get_element_by_id=elements.get)),
        _ensure_dataset_for_quick_handoff=lambda: True,
        canvas_dataset_receipts=SimpleNamespace(intent_for=intents.get),
        detection_panel=SimpleNamespace(classes_layout=layout))
    def select(class_id):
        co._handoff_classes[store.draft_id] = class_id
        co.detection_canvas.current_class_id = class_id
        selected.append(class_id)
    for definition in store.list_classes():
        button = QPushButton(definition.name, host)
        button.setProperty("class_id", definition.class_id)
        button.clicked.connect(lambda _checked=False, identity=definition.class_id: select(identity))
        layout.addWidget(button)
    def unexpected_popup(**_):
        pytest.fail("An explicitly selected class must not require a popup")
    co._choose_quick_handoff_class = unexpected_popup
    co._resolve_quick_handoff_class = lambda **kwargs: resolve_class(co, **kwargs)
    def freeze(identity, _source, class_id):
        intents[identity] = SimpleNamespace(class_id=class_id, dataset_id=store.draft_id)
    co._freeze_canvas_dataset_intent = freeze
    def materialize(identity, actual_source):
        class_id = intents[identity].class_id
        materialize_selector_import(prepare_selector_import(actual_source, dataset_id=store.draft_id,
            task_ref=store.summary().task_ref, geometry=elements[identity].geometry_v1,
            initial_class_id=class_id), artifacts=artifacts, store=store)
        imports.append(class_id)
    co._run_direct_selector_handoff = materialize
    co.import_frame = lambda identity: LearningWorkspaceCoordinator.import_frame(co, identity)
    host.learning_workspace = co
    def click(button):
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        yield None
    ex = SimpleNamespace(parameters={}, selector=host, cancel_requested=False, done=False, defer=lambda _: None,
                         presentation=SimpleNamespace(click=click))
    def wait(predicate, _label, seconds):
        qtbot.waitUntil(predicate, timeout=int(seconds * 1000))
        return None
    ex.wait = wait
    story = LearningStory(ex, {})
    try:
        for index, name in enumerate(expected):
            for _ in story._import(str(index), name):
                pass
        definitions = [item.class_id for item in store.list_classes()]
        assert selected == imports == definitions
        sample, actual, receipt = verify_detection_copy(store, artifacts, source, expected)
        assert sample.state.object_count == 2 and actual == expected
        assert len(store.list_samples(limit=10)) == 1
        assert len(receipt["imports"]) == 2
    finally:
        for call in story.calls:
            call.close()
        store.close()


def test_learning_story_stop_uses_current_canvas_fixture_owners(qtbot):
    from unittest.mock import Mock
    from application_test_lab.canvas.scene import CanvasScene
    from test_selector_canvas_selection_area_multi_selection import _make_controller

    canvas, view, _frame, _feature = _make_controller()
    qtbot.addWidget(view)
    canvas.set_mode("create")
    scene = CanvasScene.__new__(CanvasScene)
    scene.canvas = canvas
    original_ids = set(canvas.elements_map)
    host = QWidget()
    qtbot.addWidget(host)
    host.learning_workspace = SimpleNamespace()
    ex = SimpleNamespace(parameters={}, selector=host, canvas=canvas, scene=scene,
                         presentation=SimpleNamespace(set_host=Mock()), defer=lambda _: None)
    story = LearningStory(ex, {})
    call, lease = Mock(), Mock()
    story.calls.append(call)
    story.dialog_leases.append(lease)
    story.request_stop()
    call.close.assert_called_once_with()
    lease.close.assert_called_once_with()
    assert canvas.mode.value == "select"
    assert set(canvas.elements_map) == original_ids
    assert canvas.program_mode_transition_blocker() is None
