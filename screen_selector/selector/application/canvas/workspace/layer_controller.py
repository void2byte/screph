"""Validate and apply runtime selector canvas layer presentation state."""

from __future__ import annotations

from PySide6.QtCore import QObject, QT_TRANSLATE_NOOP, Signal

from screen_selector.selector.domain.canvas_layers import (
    CanvasLayerStack,
    CanvasLayerState,
    default_canvas_layer_stack,
)


class CanvasLayerController(QObject):
    state_changed = Signal(object)
    stack_changed = Signal(object)
    project_state_changed = Signal(object)

    def __init__(
        self,
        *,
        canvas_view,
        canvas_controller=None,
        projection_hub=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._canvas_view = canvas_view
        self._canvas_controller = canvas_controller
        self._projection_hub = projection_hub
        self._stack = default_canvas_layer_stack()
        if self._projection_hub is not None:
            self._projection_hub.publish_layer_stack(self._stack)

    @property
    def states(self) -> tuple[CanvasLayerState, ...]:
        return self._stack.layers

    @property
    def stack(self) -> CanvasLayerStack:
        return self._stack

    def set_layer_state(
        self,
        layer_id: str,
        visible: bool,
        opacity: float,
        locked: bool = False,
    ) -> None:
        history_before = self._capture_project_history_before()
        normalized_id = str(layer_id or "").strip()
        previous = self._stack.state(normalized_id)
        state = CanvasLayerState(
            layer_id=normalized_id,
            visible=bool(visible),
            opacity=float(opacity),
            locked=bool(locked),
        ).normalized()
        if state == previous:
            return
        self._stack = self._stack.replace_state(state)
        if self._projection_hub is not None:
            self._projection_hub.publish_layer_stack(self._stack)
        else:
            self._canvas_view.set_canvas_layer_state(state)
        if state.locked and not previous.locked:
            self._reset_active_edit_state(normalized_id)
        self.state_changed.emit(state)
        self.stack_changed.emit(self._stack)
        if state.visible != previous.visible or state.opacity != previous.opacity:
            self.project_state_changed.emit(self.project_state())
        self._record_project_history(history_before, QT_TRANSLATE_NOOP(
            "HistoryEntry",
            "Изменить слой canvas",
        ))

    def set_layer_order(self, layer_ids: tuple[str, ...]) -> None:
        history_before = self._capture_project_history_before()
        reordered = self._stack.reordered(layer_ids)
        if reordered == self._stack:
            return
        setter = getattr(self._canvas_view, "set_canvas_layer_stack", None)
        if not callable(setter):
            raise RuntimeError("Canvas view does not support runtime layer ordering.")
        self._stack = reordered
        if self._projection_hub is not None:
            self._projection_hub.publish_layer_stack(reordered)
        else:
            setter(reordered)
        self.stack_changed.emit(reordered)
        self.project_state_changed.emit(self.project_state())
        self._record_project_history(history_before, QT_TRANSLATE_NOOP(
            "HistoryEntry",
            "Изменить порядок слоёв",
        ))

    def _capture_project_history_before(self):
        controller = self._canvas_controller
        gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
        if gateway is None:
            return None
        return self.project_state()

    def _record_project_history(self, before, label: str) -> None:
        if not isinstance(before, dict):
            return
        controller = self._canvas_controller
        gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
        if gateway is None:
            return
        gateway.record_layer_state_applied(
            before,
            self.project_state(),
            label=label,
        )

    def project_state(self) -> dict[str, object]:
        return self._stack.to_project_payload()

    def replace_stack_silently(self, stack: CanvasLayerStack) -> None:
        """Install a prepared/checkpointed runtime stack without projection."""
        if not isinstance(stack, CanvasLayerStack):
            raise TypeError("stack must be CanvasLayerStack")
        self._stack = stack

    def publish_stack(self) -> None:
        if self._projection_hub is not None:
            self._projection_hub.publish_layer_stack(self._stack)
        else:
            self._canvas_view.set_canvas_layer_stack(self._stack)
        for state in self._stack.layers:
            self.state_changed.emit(state)
        self.stack_changed.emit(self._stack)

    def restore_project_state(self, payload: object) -> None:
        restored = CanvasLayerStack.from_project_payload(payload)
        runtime_layers = tuple(
            CanvasLayerState(
                layer_id=state.layer_id,
                visible=state.visible,
                opacity=state.opacity,
                locked=False,
            )
            for state in restored.layers
        )
        restored = CanvasLayerStack(runtime_layers).normalized()
        self._stack = restored
        if self._projection_hub is not None:
            self._projection_hub.publish_layer_stack(restored)
        else:
            self._canvas_view.set_canvas_layer_stack(restored)
        for state in restored.layers:
            self.state_changed.emit(state)
        self.stack_changed.emit(restored)

    def _reset_active_edit_state(self, layer_id: str) -> None:
        controller = self._canvas_controller
        if controller is None:
            return
        if layer_id == "features":
            feature_controller = getattr(
                controller,
                "feature_controller",
                None,
            )
            if feature_controller is not None:
                feature_controller.reset_state()
        if layer_id == "annotations":
            element_controller = getattr(
                controller,
                "element_controller",
                None,
            )
            edge_controller = getattr(controller, "edge_controller", None)
            if element_controller is not None:
                element_controller.reset_state()
            if edge_controller is not None:
                edge_controller.reset_state()
        if hasattr(controller, "update_view"):
            controller.update_view()
