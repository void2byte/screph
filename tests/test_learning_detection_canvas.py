from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QApplication, QScrollArea

from learning_data import (
    DetectionDraftStore,
    DetectionReviewState,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
)
from learning_workspace.detection_canvas import (
    DETECTION_OVERLAY_ID,
    RECTANGLE_TOOL,
    SELECT_TOOL,
    DetectionCanvasController,
)
from project_core import ArtifactRecord
from screen_selector.selector.application.canvas.workspace.active_view_binding import (CanvasActiveViewBinding)
from screen_selector.selector.application.canvas.interaction.router import (CanvasInteractionRouter)
from screen_selector.selector.application.canvas.projection.hub import (CanvasProjectionHub)
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.ui.canvas.workspace import (
    CanvasPaneWidget,
    CanvasWorkspaceWidget,
)


_APP = QApplication.instance() or QApplication([])


class _PointerEvent:
    def __init__(self, x: float, y: float, *, pressed: bool) -> None:
        self._position = QPointF(x, y)
        self._pressed = pressed

    def position(self) -> QPointF:
        return QPointF(self._position)

    def button(self):
        return Qt.MouseButton.LeftButton

    def buttons(self):
        return (
            Qt.MouseButton.LeftButton
            if self._pressed
            else Qt.MouseButton.NoButton
        )

    def modifiers(self):
        return Qt.KeyboardModifier.NoModifier


class _CanvasController:
    def __init__(self, view: CanvasWidgetView, hub: CanvasProjectionHub) -> None:
        self.primary_view = view
        self.view = view
        self.projection_hub = hub
        self.document_tool_handler = None
        self.document_gesture_recipient = None
        self.image_source = None
        self.selector_events: list[str] = []
        self.interaction_session = None
        self.element_controller = SimpleNamespace(view=view)
        self.edge_controller = SimpleNamespace(view=view)
        self.feature_controller = SimpleNamespace(view=view)

    def set_external_interaction_routing(self, _enabled: bool) -> None:
        pass

    def activate_interaction_view(self, context) -> bool:
        self.view = context.view
        self.element_controller.view = context.view
        self.edge_controller.view = context.view
        self.feature_controller.view = context.view
        return True

    def set_document_tool_handler(self, handler: object | None) -> None:
        previous = self.document_tool_handler
        if previous is not None and previous is not handler:
            previous.cancel_canvas_interaction("document_tool_changed")
        self.document_tool_handler = handler

    def begin_document_gesture(self, recipient: object | None) -> None:
        self.document_gesture_recipient = recipient

    def end_document_gesture(self) -> None:
        self.document_gesture_recipient = None

    def finalize_interaction_for_view_switch(self, *, trigger: str) -> bool:
        recipient = self.document_gesture_recipient
        return True if recipient is None else recipient.cancel_canvas_interaction(trigger)

    def handle_mouse_press(self, _event) -> None:
        self.selector_events.append("press")

    def handle_mouse_move(self, _event) -> None:
        self.selector_events.append("move")

    def handle_mouse_release(self, _event) -> None:
        self.selector_events.append("release")

    def handle_mouse_double_click(self, _event) -> None:
        self.selector_events.append("double_click")

    def handle_mouse_wheel(self, _event) -> None:
        pass


def _pane(pane_id: str) -> CanvasPaneWidget:
    view = CanvasWidgetView()
    scroll = QScrollArea()
    scroll.setWidget(view)
    return CanvasPaneWidget(
        pane_id=pane_id,
        canvas_view=view,
        scroll_area=scroll,
        read_only=False,
        label=pane_id,
    )


def _canvas_system():
    primary = _pane("primary")
    workspace = CanvasWorkspaceWidget(primary_pane=primary)
    hub = CanvasProjectionHub()
    hub.publish_source(
        None,
        CanvasImageContext.empty(),
        source_revision=1,
        context_revision=1,
    )
    hub.register_pane("primary", primary.canvas_view, visibility_owner=primary)
    workspace.set_pane_factory(lambda pane_id, _label: _pane(pane_id))
    workspace.set_pane_lifecycle(
        attach=lambda pane: hub.register_pane(
            pane.pane_id,
            pane.canvas_view,
            visibility_owner=pane,
        ),
        detach=hub.unregister_pane,
    )
    controller = _CanvasController(primary.canvas_view, hub)
    main_window = SimpleNamespace()
    binding = CanvasActiveViewBinding(
        canvas_controller=controller,
        workspace=workspace,
        main_window=main_window,
        projection_hub=hub,
    )
    router = CanvasInteractionRouter(
        canvas_controller=controller,
        workspace=workspace,
        active_view_binding=binding,
        main_window=main_window,
    )
    controller.interaction_session = router.interaction_session
    detection = DetectionCanvasController(controller, workspace)
    return workspace, controller, router, detection


def _artifact(index: int) -> ArtifactRecord:
    return ArtifactRecord(
        artifact_ref=f"datasets/canvas/media/{index}.png",
        content_sha256=f"sha256:{index:064x}",
        size_bytes=100,
        media_type="image/png",
        file_ext="png",
        created_at="2026-08-23T10:00:00Z",
        producer="test.learning_detection_canvas",
    )


def _open_sample(
    controller: _CanvasController,
    detection: DetectionCanvasController,
    store: DetectionDraftStore,
    sample_id: str,
) -> None:
    sample = store.get_sample(sample_id)
    context = CanvasImageContext.from_image_size(
        width=sample.width,
        height=sample.height,
        capture_context={
            "source_image_ref": sample.artifact_ref,
            "source_image_sha256": sample.content_sha256,
            "source_mode": "learning",
            "dataset_id": store.draft_id,
            "sample_id": sample.sample_id,
        },
    )
    controller.image_source = SimpleNamespace(context=context)
    controller.projection_hub.publish_source(
        None,
        context,
        source_revision=controller.projection_hub.source_revision + 1,
        context_revision=controller.projection_hub.context_revision + 1,
    )
    detection.open_sample(sample_id)


def _store(tmp_path: Path) -> DetectionDraftStore:
    store = DetectionDraftStore.create(
        tmp_path / "detection.sqlite3",
        draft_id="dataset:canvas-detection",
        name="Canvas detection",
    )
    revision = store.add_classes(
        (
            ImageClassDefinition("class:defect", "Defect", "#ef4444"),
            ImageClassDefinition("class:dog", "Dog", "#3b82f6"),
        ),
        expected_revision=store.revision,
    )
    store.add_samples(
        tuple(
            ImageSampleImport(
                sample_id=f"sample:{index}",
                artifact=_artifact(index),
                width=200,
                height=100,
                original_name=f"sample-{index}.png",
                source_kind=MediaSourceKind.FILE,
                source_ref=f"file:sample:{index}",
            )
            for index in (1, 2)
        ),
        expected_revision=revision,
    )
    return store


def test_detection_rectangle_is_authored_and_projected_on_existing_canvas(
    tmp_path: Path,
) -> None:
    workspace, controller, router, detection = _canvas_system()
    with _store(tmp_path) as store:
        detection.bind(store)
        detection.activate()
        _open_sample(controller, detection, store, "sample:1")
        detection.set_tool(RECTANGLE_TOOL)
        primary = workspace.primary_pane().canvas_view

        primary.mouse_press_signal.emit(_PointerEvent(10, 15, pressed=True))
        primary.mouse_move_signal.emit(_PointerEvent(80, 65, pressed=True))
        primary.mouse_release_signal.emit(_PointerEvent(80, 65, pressed=False))

        objects = store.list_objects("sample:1")
        assert len(objects) == 1
        assert objects[0].bounds.to_bbox_payload() == {
            "x": 10,
            "y": 15,
            "w": 70,
            "h": 50,
        }
        payload = primary.view_aid_payload(DETECTION_OVERLAY_ID)
        assert payload["objects"][0]["object_id"] == objects[0].object_id
        assert payload["objects"][0]["selected"] is True
        assert router.gesture_owner_pane_id is None
        assert controller.document_tool_handler is detection


def test_detection_overlay_initializes_new_canvas_pane_before_projection_replay(
    tmp_path: Path,
) -> None:
    workspace, controller, _router, detection = _canvas_system()
    with _store(tmp_path) as store:
        detection.bind(store)
        detection.activate()
        _open_sample(controller, detection, store, "sample:1")
        detection.set_tool(RECTANGLE_TOOL)
        primary = workspace.primary_pane().canvas_view
        primary.mouse_press_signal.emit(_PointerEvent(5, 6, pressed=True))
        primary.mouse_release_signal.emit(_PointerEvent(25, 36, pressed=False))

        result = workspace.set_split_vertical_layout()

        assert result.ok
        secondary = workspace.pane("view_b").canvas_view
        payload = secondary.view_aid_payload(DETECTION_OVERLAY_ID)
        assert len(payload["objects"]) == 1
        assert payload == primary.view_aid_payload(DETECTION_OVERLAY_ID)


def test_detection_undo_is_scoped_per_sample(tmp_path: Path) -> None:
    workspace, controller, _router, detection = _canvas_system()
    with _store(tmp_path) as store:
        detection.bind(store)
        detection.activate()
        _open_sample(controller, detection, store, "sample:1")
        detection.set_tool(RECTANGLE_TOOL)
        first_stack = detection.undo_stack
        view = workspace.primary_pane().canvas_view
        view.mouse_press_signal.emit(_PointerEvent(5, 5, pressed=True))
        view.mouse_release_signal.emit(_PointerEvent(25, 25, pressed=False))
        assert first_stack.canUndo()

        _open_sample(controller, detection, store, "sample:2")
        second_stack = detection.undo_stack
        assert second_stack is not first_stack
        assert not second_stack.canUndo()

        _open_sample(controller, detection, store, "sample:1")
        detection.undo_stack.undo()
        assert store.list_objects("sample:1") == ()
        detection.undo_stack.redo()
        assert len(store.list_objects("sample:1")) == 1


def test_selected_detection_box_moves_and_resizes_on_the_same_canvas(
    tmp_path: Path,
) -> None:
    workspace, controller, _router, detection = _canvas_system()
    with _store(tmp_path) as store:
        detection.bind(store)
        detection.activate()
        _open_sample(controller, detection, store, "sample:1")
        detection.set_tool(RECTANGLE_TOOL)
        view = workspace.primary_pane().canvas_view
        view.mouse_press_signal.emit(_PointerEvent(20, 20, pressed=True))
        view.mouse_release_signal.emit(_PointerEvent(60, 50, pressed=False))
        object_id = store.list_objects("sample:1")[0].object_id
        detection.set_tool(SELECT_TOOL)

        view.mouse_press_signal.emit(_PointerEvent(40, 35, pressed=True))
        view.mouse_move_signal.emit(_PointerEvent(50, 40, pressed=True))
        view.mouse_release_signal.emit(_PointerEvent(50, 40, pressed=False))
        moved = store.get_object(object_id)
        assert moved.bounds.to_bbox_payload() == {
            "x": 30,
            "y": 25,
            "w": 40,
            "h": 30,
        }

        view.mouse_press_signal.emit(_PointerEvent(70, 55, pressed=True))
        view.mouse_move_signal.emit(_PointerEvent(90, 70, pressed=True))
        view.mouse_release_signal.emit(_PointerEvent(90, 70, pressed=False))
        resized = store.get_object(object_id)
        assert resized.bounds.to_bbox_payload() == {
            "x": 30,
            "y": 25,
            "w": 60,
            "h": 45,
        }

        detection.undo_stack.undo()
        assert store.get_object(object_id).bounds == moved.bounds
        detection.undo_stack.undo()
        assert store.get_object(object_id).bounds.to_bbox_payload() == {
            "x": 20,
            "y": 20,
            "w": 40,
            "h": 30,
        }


def test_selected_detection_object_can_be_reclassified_with_undo(
    tmp_path: Path,
) -> None:
    workspace, controller, _router, detection = _canvas_system()
    with _store(tmp_path) as store:
        detection.bind(store)
        detection.activate()
        _open_sample(controller, detection, store, "sample:1")
        detection.set_tool(RECTANGLE_TOOL)
        view = workspace.primary_pane().canvas_view
        view.mouse_press_signal.emit(_PointerEvent(5, 5, pressed=True))
        view.mouse_release_signal.emit(_PointerEvent(25, 25, pressed=False))
        object_id = detection.selected_object_id

        assert detection.update_selected(class_id="class:dog")
        assert store.get_object(object_id).class_id == "class:dog"
        detection.undo_stack.undo()
        assert store.get_object(object_id).class_id == "class:defect"


def test_detection_review_and_exclusion_share_sample_undo_history(
    tmp_path: Path,
) -> None:
    workspace, controller, _router, detection = _canvas_system()
    with _store(tmp_path) as store:
        detection.bind(store)
        detection.activate()
        _open_sample(controller, detection, store, "sample:1")
        detection.set_tool(RECTANGLE_TOOL)
        view = workspace.primary_pane().canvas_view
        view.mouse_press_signal.emit(_PointerEvent(5, 5, pressed=True))
        view.mouse_release_signal.emit(_PointerEvent(25, 25, pressed=False))

        detection.set_current_review_state(DetectionReviewState.APPROVED)
        assert (
            store.get_sample("sample:1").state.review_state
            is DetectionReviewState.APPROVED
        )
        detection.set_current_excluded(True)
        assert store.get_sample("sample:1").state.excluded is True

        detection.undo_stack.undo()
        restored = store.get_sample("sample:1").state
        assert restored.excluded is False
        assert restored.review_state is DetectionReviewState.APPROVED
        detection.undo_stack.undo()
        assert (
            store.get_sample("sample:1").state.review_state
            is DetectionReviewState.UNREVIEWED
        )
