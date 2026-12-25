from types import SimpleNamespace
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage
import pytest

from screen_selector.selector.application.canvas.presentations.controller import (CanvasPresentationController)
from screen_selector.selector.domain.canvas_presentation import CanvasPresentationSpec, CanvasPresentationStatus
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.presentation_processing import (
    PresentationProcessingState, PresentationProcessingStatus,
)


class _Canonical(QObject):
    source_image_changed = Signal(object)
    def __init__(self):
        super().__init__()
        image = QImage(5, 4, QImage.Format.Format_RGBA8888); image.fill(0)
        self.image_source = CanvasImageSource.from_qimage(image, source_ref="source")
        self.source_revision = 1; self.context_revision = 2


class _Pane(QObject):
    presentation_selected = Signal(str)
    def __init__(self):
        super().__init__(); self.pane_id = "primary"
        self.canvas_view = SimpleNamespace(apply_presentation_frame=lambda _frame: True)
    def set_presentation_status(self, value): self.presentation_status = value
    def set_presentation_choices(self, *_args): pass
    def set_current_presentation(self, *_args): pass
    def set_status_badges(self, *_args): pass


class _Workspace(QObject):
    pane_added = Signal(object); pane_removed = Signal(str); PRIMARY_PANE_ID = "primary"
    def __init__(self): super().__init__(); self._pane = _Pane()
    def panes(self): return (self._pane,)
    def pane(self, pane_id): return self._pane if pane_id == "primary" else None
    def set_single_layout(self): pass


def _controller(): return CanvasPresentationController(canvas_controller=_Canonical(), workspace=_Workspace())


def test_processing_state_and_processed_spec_roundtrip_without_pixels():
    assert "PySide6" not in Path(
        "screen_selector/selector/domain/presentation_processing.py"
    ).read_text(encoding="utf-8")
    state = PresentationProcessingState(
        status=PresentationProcessingStatus.DIRTY, state_revision=1,
        input_source_revision=2, input_context_revision=3,
        draft_recipe={"steps": [{"method_key": "preprocess_gamma", "params": {"gamma": 1.2}}]},
    )
    assert PresentationProcessingState.from_dict(state.to_dict()) == state
    spec = CanvasPresentationSpec(
        presentation_id="processed", kind="processed_raster", label="Processed",
        source_revision=2, context_revision=3, processing=state.to_dict(),
        upstream_presentation_ids=("source",),
    )
    restored = CanvasPresentationSpec.from_dict(spec.to_dict())
    assert restored.kind.value == "processed_raster"
    assert "payload" not in str(restored.to_dict()).lower()


def test_one_controller_owns_dependencies_and_rejects_missing_self_and_cycles():
    controller = _controller()
    with pytest.raises(ValueError, match="itself"):
        CanvasPresentationSpec(
            presentation_id="self", kind="processed_raster", label="Self",
            source_revision=1, context_revision=2,
            upstream_presentation_ids=("self",),
        )
    with pytest.raises(ValueError, match="Missing upstream"):
        controller.register(CanvasPresentationSpec(
            presentation_id="missing", kind="processed_raster", label="Missing",
            source_revision=1, context_revision=2, upstream_presentation_ids=("unknown",),
        ))
    a = CanvasPresentationSpec(
        presentation_id="a", kind="processed_raster", label="A",
        source_revision=1, context_revision=2, upstream_presentation_ids=("source",),
    )
    b = CanvasPresentationSpec(
        presentation_id="b", kind="processed_raster", label="B",
        source_revision=1, context_revision=2, upstream_presentation_ids=("a",),
    )
    controller.register(a); controller.register(b)
    assert controller.dependencies("b") == ("a",)
    assert controller.dependents("a") == ("b",)
    with pytest.raises(ValueError, match="cycle"):
        controller.update(CanvasPresentationSpec(
            presentation_id="a", kind="processed_raster", label="A",
            source_revision=1, context_revision=2, upstream_presentation_ids=("b",),
        ))
    controller.remove("a")
    assert controller.spec("b").status is CanvasPresentationStatus.UNAVAILABLE
