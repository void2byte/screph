"""Refactoring contracts exercised through the Qt input boundary.

These journeys protect document behavior independently of the tool/controller
decomposition: preview, cancellation, source identity, history and projection.
"""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.domain.dataset_annotations import (
    DATASET_ANNOTATION_FORMAT,
)
from screen_selector.selector.ui.authoring.frames.geometry import nudge
from test_canvas_select_drag import scene as source_scene
from test_canvas_frame_picking import _mark_dataset
from test_selector_canvas_selection_area_multi_selection import (
    _add_element,
    _mouse_press,
    _mouse_move,
    _mouse_drag_move,
    _mouse_release,
)


@pytest.fixture
def scene(source_scene):
    canvas, view, frame, feature, history = source_scene
    history.setParent(canvas)
    yield source_scene
    # Drain visible-window focus/paint events while the document and its undo
    # commands still have a live QObject owner; qtbot then destroys the view.
    view.close()
    QApplication.processEvents()
    history.stack.clear()


def _send(view, *events):
    for event in events:
        QApplication.sendEvent(view, event)


def _geometry(canvas, subject):
    item = (
        canvas.elements_map if subject.kind.value == "element" else canvas.features_map
    )[subject.id]
    return (
        item.geometry_v1
        if subject.kind.value == "element"
        else item.geometry.geometry_v1
    )


def _annotate(item):
    _mark_dataset(item)
    item.properties["learning_annotation"] = {
        "format": DATASET_ANNOTATION_FORMAT,
        "dataset_id": "buttons",
        "class_id": "class:part",
        "class_name": "Part",
    }


@pytest.mark.parametrize("kind", ("ordinary", "dataset", "feature"))
def test_resize_from_outside_fill_uses_shared_transaction_and_undo(scene, kind):
    canvas, view, frame, feature, history = scene
    item = feature if kind == "feature" else frame
    if kind == "dataset":
        _annotate(item)
    subject = (
        SelectionSubject.feature(item.id)
        if kind == "feature"
        else SelectionSubject.element(item.id)
    )
    original = _geometry(canvas, subject)
    bounds = original.bounds
    x, y = bounds.left - 6, (bounds.top + bounds.bottom) / 2
    canvas.set_mode("resize")
    _send(view, _mouse_press(x, y, Qt.KeyboardModifier.NoModifier))
    assert canvas._universal_resize_target.subject == subject
    assert canvas.selection_subject == subject
    _send(view, _mouse_drag_move(x - 5, y), _mouse_release(x - 5, y))
    assert _geometry(canvas, subject).bounds.left == round(x - 5)
    assert history.stack.count() == 1
    assert history.undo().ok
    assert _geometry(canvas, subject) == original


@pytest.mark.parametrize("mode", ("select", "move", "resize"))
@pytest.mark.parametrize("cancel", (False, True))
def test_geometry_preview_publishes_cv_pending_then_clears_it(scene, mode, cancel):
    canvas, view, frame, _feature, history = scene
    pending = []
    committed = []
    canvas.element_geometry_edit_pending.connect(pending.append)
    canvas.element_geometry_committed.connect(committed.append)
    original = frame.geometry_v1
    canvas.set_mode(mode)
    x, y = (10, 25) if mode == "resize" else (20, 20)
    _send(
        view,
        _mouse_press(x, y, Qt.KeyboardModifier.NoModifier),
        _mouse_drag_move(x + 10, y),
    )
    assert any(event["pending"] for event in pending)
    assert not committed and history.stack.count() == 0
    if cancel:
        _send(
            view,
            QKeyEvent(
                QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
            ),
        )
    _send(view, _mouse_release(x + 10, y))
    assert pending[-1]["pending"] is False
    assert all(event["element_id"] == frame.id for event in pending)
    assert len(committed) == (0 if cancel else 1)
    assert history.stack.count() == (0 if cancel else 1)
    if cancel:
        assert frame.geometry_v1 == original


@pytest.mark.parametrize("kind", ("ordinary", "dataset", "feature"))
@pytest.mark.parametrize("mode", ("select", "universal"))
def test_qt_click_move_undo_redo_preserves_subject_identity_and_authored_data(
    scene, kind, mode
):
    canvas, view, frame, feature, history = scene
    item = feature if kind == "feature" else frame
    if kind == "dataset":
        _annotate(frame)
    item.name = "Authored name"
    item.description_human = "Authored description"
    subject = (
        SelectionSubject.feature(item.id)
        if kind == "feature"
        else SelectionSubject.element(item.id)
    )
    original = _geometry(canvas, subject)
    properties = deepcopy(item.properties)
    canvas.set_mode(mode)
    view.resize(220, 160)
    view.show()
    canvas.update_view()
    point = 70 if kind == "feature" else 25
    _send(
        view,
        _mouse_move(point, point),
        _mouse_press(point, point, Qt.KeyboardModifier.NoModifier),
        _mouse_release(point, point),
    )
    assert canvas.selection_subject == subject
    assert history.stack.count() == 0
    _send(
        view,
        _mouse_press(point, point, Qt.KeyboardModifier.NoModifier),
        _mouse_drag_move(point + 20, point + 10),
    )
    assert history.stack.count() == 0
    assert _geometry(canvas, subject).geometry_revision == original.geometry_revision
    _send(view, _mouse_release(point + 20, point + 10))
    committed = _geometry(canvas, subject)
    assert committed.bounds == original.translated(20, 10).bounds
    assert committed.source_revision == original.source_revision
    assert committed.geometry_revision == original.geometry_revision + 1
    assert history.stack.count() == 1
    assert history.undo().ok
    assert _geometry(canvas, subject) == original
    assert history.redo().ok
    assert _geometry(canvas, subject) == committed
    current = (
        canvas.elements_map if subject.kind.value == "element" else canvas.features_map
    )[subject.id]
    assert current.name == "Authored name"
    assert current.description_human == "Authored description"
    for key, value in properties.items():
        assert current.properties[key] == value


@pytest.mark.parametrize("mode", ("select", "universal", "move"))
def test_qt_escape_rolls_back_a_mixed_selection_without_history_or_partial_revision(
    scene, mode
):
    canvas, view, frame, feature, history = scene
    _mark_dataset(frame)
    subjects = (
        SelectionSubject.element(frame.id),
        SelectionSubject.feature(feature.id),
    )
    originals = {subject: _geometry(canvas, subject) for subject in subjects}
    canvas.set_mode(mode)
    canvas.set_selection_set(subjects=subjects)
    view.show()
    _send(
        view,
        _mouse_press(25, 25, Qt.KeyboardModifier.NoModifier),
        _mouse_drag_move(45, 35),
    )
    assert _geometry(canvas, subjects[0]).bounds != originals[subjects[0]].bounds
    _send(
        view,
        QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
        ),
    )
    assert history.stack.count() == 0
    assert all(
        _geometry(canvas, subject) == before for subject, before in originals.items()
    )
    # A late release from the cancelled gesture must not resurrect it.
    _send(view, _mouse_release(45, 35))
    assert history.stack.count() == 0
    assert all(
        _geometry(canvas, subject) == before for subject, before in originals.items()
    )


@pytest.mark.parametrize("kind", ("ordinary", "dataset", "feature"))
def test_qt_resize_then_undo_keeps_unrelated_geometry_and_selection_editable(
    scene, kind
):
    canvas, view, frame, feature, history = scene
    if kind == "dataset":
        _mark_dataset(frame)
    subject = (
        SelectionSubject.feature(feature.id)
        if kind == "feature"
        else SelectionSubject.element(frame.id)
    )
    other = (
        SelectionSubject.element(frame.id)
        if kind == "feature"
        else SelectionSubject.feature(feature.id)
    )
    original, unrelated = _geometry(canvas, subject), _geometry(canvas, other)
    canvas.set_mode("universal")
    view.show()
    x, y = (60, 70) if kind == "feature" else (10, 25)
    _send(
        view,
        _mouse_move(x, y),
        _mouse_press(x, y, Qt.KeyboardModifier.NoModifier),
        _mouse_drag_move(x - 5, y),
        _mouse_release(x - 5, y),
    )
    assert history.stack.count() == 1
    assert _geometry(canvas, subject).bounds.width == original.bounds.width + 5
    assert _geometry(canvas, other) == unrelated
    assert history.undo().ok
    assert _geometry(canvas, subject) == original
    # The next input must use the objects restored by undo, not captured references.
    _send(
        view,
        _mouse_press(x + 10, y, Qt.KeyboardModifier.NoModifier),
        _mouse_release(x + 10, y),
    )
    assert canvas.selection_subject == subject
    assert nudge(canvas, (subject,), 1, 0)
    assert _geometry(canvas, subject).bounds == original.translated(1, 0).bounds


class _UnrelatedPayload:
    def __deepcopy__(self, memo):
        raise AssertionError("A one-frame edit copied an unrelated document object")


@pytest.mark.parametrize("kind", ("ordinary", "feature", "mixed"))
def test_geometry_history_is_bounded_to_edited_subjects(scene, kind):
    canvas, view, frame, feature, history = scene
    unrelated = _add_element(canvas, "unrelated", (120, 120, 140, 140))
    unrelated.properties["unrelated_payload"] = _UnrelatedPayload()
    subjects = (
        SelectionSubject.element(frame.id),
        SelectionSubject.feature(feature.id),
    )
    chosen = (
        subjects
        if kind == "mixed"
        else subjects[:1] if kind == "ordinary" else subjects[1:]
    )
    originals = {subject: _geometry(canvas, subject) for subject in chosen}
    assert nudge(canvas, chosen, 3, 2)
    assert history.stack.count() == 1
    assert history.undo().ok
    assert all(
        _geometry(canvas, subject) == geometry
        for subject, geometry in originals.items()
    )
    assert canvas.elements_map[unrelated.id] is unrelated


def test_pointer_hover_reads_prepared_dataset_status_without_store_queries(scene):
    canvas, view, frame, feature, history = scene
    second = _add_element(canvas, "second", (100, 10, 140, 40))
    calls = []
    for item in (frame, second):
        _annotate(item)
        item.properties["learning_dataset_receipt"] = {"sample_id": item.id}

    def projection(*args, **kwargs):
        calls.append(args)
        return SimpleNamespace(state="imported")

    canvas.main_window_logic.canvas_dataset_receipts = SimpleNamespace(
        projection=projection
    )
    canvas.elements_changed_signal.emit()
    canvas.update_view()
    view.show()
    calls.clear()
    for _ in range(3):
        _send(view, _mouse_move(25, 25), _mouse_move(120, 25))
    assert calls == [], "Pointer refresh must consume a prepared Learning projection"
