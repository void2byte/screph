from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QApplication, QScrollArea

from learning_data import (
    BinaryInstanceMask,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
    NewSegmentationInstance,
    SegmentationDraftStore,
    SegmentationSceneDisposition,
)
from learning_workspace.segmentation_canvas import (
    BRUSH_ADD_TOOL,
    BRUSH_ERASE_TOOL,
    PROMPT_BOX_TOOL,
    PROMPT_NEGATIVE_TOOL,
    PROMPT_POSITIVE_TOOL,
    POLYGON_TOOL,
    SEGMENTATION_OVERLAY_ID,
    SELECT_TOOL,
    SegmentationCanvasController,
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
        return Qt.MouseButton.LeftButton if self._pressed else Qt.MouseButton.NoButton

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
    segmentation = SegmentationCanvasController(controller, workspace)
    return workspace, controller, router, segmentation


def _artifact(index: int) -> ArtifactRecord:
    return ArtifactRecord(
        artifact_ref=f"datasets/canvas-segmentation/media/{index}.png",
        content_sha256=f"sha256:{index:064x}",
        size_bytes=100,
        media_type="image/png",
        file_ext="png",
        created_at="2026-08-24T10:00:00Z",
        producer="test.learning_segmentation_canvas",
    )


def _open_sample(
    controller: _CanvasController,
    segmentation: SegmentationCanvasController,
    store: SegmentationDraftStore,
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
    segmentation.open_sample(sample_id)


def _store(tmp_path: Path) -> SegmentationDraftStore:
    store = SegmentationDraftStore.create(
        tmp_path / "segmentation.sqlite3",
        draft_id="dataset:canvas-segmentation",
        name="Canvas segmentation",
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


def _click(view: CanvasWidgetView, x: float, y: float) -> None:
    view.mouse_press_signal.emit(_PointerEvent(x, y, pressed=True))
    view.mouse_release_signal.emit(_PointerEvent(x, y, pressed=False))


def _drag(
    view: CanvasWidgetView,
    start: tuple[float, float],
    end: tuple[float, float],
) -> None:
    view.mouse_press_signal.emit(_PointerEvent(*start, pressed=True))
    view.mouse_move_signal.emit(_PointerEvent(*end, pressed=True))
    view.mouse_release_signal.emit(_PointerEvent(*end, pressed=False))


def test_polygon_mask_is_authored_and_projected_on_existing_canvas(
    tmp_path: Path,
) -> None:
    workspace, controller, router, segmentation = _canvas_system()
    with _store(tmp_path) as store:
        segmentation.bind(store)
        segmentation.activate()
        _open_sample(controller, segmentation, store, "sample:1")
        segmentation.set_tool(POLYGON_TOOL)
        view = workspace.primary_pane().canvas_view

        _click(view, 10, 10)
        _click(view, 70, 10)
        _click(view, 40, 60)
        assert segmentation.finish_polygon()

        instances = store.list_instances("sample:1")
        assert len(instances) == 1
        assert instances[0].mask.contains_pixel(40, 20)
        assert not instances[0].mask.contains_pixel(5, 5)
        payload = view.view_aid_payload(SEGMENTATION_OVERLAY_ID)
        assert payload["instances"][0]["instance_id"] == instances[0].instance_id
        assert payload["instances"][0]["selected"] is True
        assert router.gesture_owner_pane_id is None
        assert controller.document_tool_handler is segmentation


def test_brush_stroke_has_no_gaps_and_is_one_undo_step(tmp_path: Path) -> None:
    workspace, controller, _router, segmentation = _canvas_system()
    with _store(tmp_path) as store:
        segmentation.bind(store)
        segmentation.activate()
        _open_sample(controller, segmentation, store, "sample:1")
        segmentation.set_tool(BRUSH_ADD_TOOL)
        segmentation.set_brush_radius(2.0)
        view = workspace.primary_pane().canvas_view

        view.mouse_press_signal.emit(_PointerEvent(10, 20, pressed=True))
        view.mouse_move_signal.emit(_PointerEvent(70, 20, pressed=True))
        view.mouse_release_signal.emit(_PointerEvent(70, 20, pressed=False))

        mask = store.list_instances("sample:1")[0].mask
        assert all(mask.contains_pixel(x, 20) for x in range(10, 70))
        assert segmentation.undo_stack.count() == 1
        segmentation.undo_stack.undo()
        assert store.list_instances("sample:1") == ()
        segmentation.undo_stack.redo()
        assert len(store.list_instances("sample:1")) == 1


def test_eraser_deletes_empty_instance_and_undo_restores_it(tmp_path: Path) -> None:
    workspace, controller, _router, segmentation = _canvas_system()
    with _store(tmp_path) as store:
        segmentation.bind(store)
        segmentation.activate()
        _open_sample(controller, segmentation, store, "sample:1")
        segmentation.set_tool(BRUSH_ADD_TOOL)
        segmentation.set_brush_radius(3.0)
        view = workspace.primary_pane().canvas_view
        _click(view, 30, 30)
        created = store.list_instances("sample:1")[0]

        segmentation.set_tool(BRUSH_ERASE_TOOL)
        segmentation.set_brush_radius(8.0)
        _click(view, 30, 30)

        assert store.list_instances("sample:1") == ()
        segmentation.undo_stack.undo()
        restored = store.list_instances("sample:1")
        assert len(restored) == 1
        assert restored[0].mask == created.mask


def test_exact_mask_hit_test_does_not_select_a_bounding_box_hole(
    tmp_path: Path,
) -> None:
    workspace, controller, _router, segmentation = _canvas_system()
    with _store(tmp_path) as store:
        mask = BinaryInstanceMask.from_foreground_indices(
            width=200,
            height=100,
            indices=(10 * 200 + 10, 20 * 200 + 20),
        )
        store.add_instance(
            NewSegmentationInstance(
                "instance:sparse",
                "sample:1",
                "class:defect",
                mask,
            ),
            expected_revision=store.revision,
        )
        segmentation.bind(store)
        segmentation.activate()
        _open_sample(controller, segmentation, store, "sample:1")
        segmentation.set_tool(SELECT_TOOL)
        view = workspace.primary_pane().canvas_view

        _click(view, 15, 15)
        assert segmentation.selected_instance_id == ""
        _click(view, 10.2, 10.2)
        assert segmentation.selected_instance_id == "instance:sparse"


def test_undo_new_mask_restores_previous_empty_scene_state(tmp_path: Path) -> None:
    workspace, controller, _router, segmentation = _canvas_system()
    with _store(tmp_path) as store:
        segmentation.bind(store)
        segmentation.activate()
        _open_sample(controller, segmentation, store, "sample:1")
        segmentation.set_tool(POLYGON_TOOL)
        assert segmentation.mark_current_empty()
        assert (
            store.get_sample("sample:1").state.disposition
            is SegmentationSceneDisposition.EMPTY
        )
        view = workspace.primary_pane().canvas_view
        _click(view, 10, 10)
        _click(view, 40, 10)
        _click(view, 20, 40)
        assert segmentation.finish_polygon()

        segmentation.undo_stack.undo()
        assert store.list_instances("sample:1") == ()
        assert (
            store.get_sample("sample:1").state.disposition
            is SegmentationSceneDisposition.EMPTY
        )


def test_segmentation_overlay_initializes_new_canvas_pane(tmp_path: Path) -> None:
    workspace, controller, _router, segmentation = _canvas_system()
    with _store(tmp_path) as store:
        segmentation.bind(store)
        segmentation.activate()
        _open_sample(controller, segmentation, store, "sample:1")
        segmentation.set_tool(POLYGON_TOOL)
        view = workspace.primary_pane().canvas_view
        _click(view, 5, 5)
        _click(view, 25, 5)
        _click(view, 15, 25)
        assert segmentation.finish_polygon()

        result = workspace.set_split_vertical_layout()

        assert result.ok
        secondary = workspace.pane("view_b").canvas_view
        assert secondary.view_aid_payload(
            SEGMENTATION_OVERLAY_ID
        ) == view.view_aid_payload(SEGMENTATION_OVERLAY_ID)


def test_prompt_points_and_box_share_existing_canvas_and_clear_on_sample_change(
    tmp_path: Path,
) -> None:
    workspace, controller, _router, segmentation = _canvas_system()
    with _store(tmp_path) as store:
        segmentation.bind(store)
        segmentation.activate()
        _open_sample(controller, segmentation, store, "sample:1")
        view = workspace.primary_pane().canvas_view

        segmentation.set_tool(PROMPT_POSITIVE_TOOL)
        _click(view, 40, 30)
        segmentation.set_tool(PROMPT_NEGATIVE_TOOL)
        _click(view, 80, 50)
        segmentation.set_tool(PROMPT_BOX_TOOL)
        _drag(view, (20, 10), (110, 75))

        state = segmentation.prompt_state
        assert state.sample_id == "sample:1"
        assert state.points == ((40.0, 30.0, 1), (80.0, 50.0, 0))
        assert state.box == (20.0, 10.0, 110.0, 75.0)
        assert state.ready
        assert store.list_instances("sample:1") == ()
        payload = view.view_aid_payload(SEGMENTATION_OVERLAY_ID)
        assert payload["prompt"] == {
            "points": state.points,
            "box": state.box,
        }

        _open_sample(controller, segmentation, store, "sample:2")

        assert not segmentation.prompt_state.ready
        assert segmentation.prompt_state.points == ()
        assert segmentation.prompt_state.box is None
