from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QLabel

from learning_workspace.training_preview_canvas import (
    PREVIEW_PRESENTATION_ID,
    TrainingPreviewCanvasController,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationFrame,
    CanvasPresentationKind,
    CanvasPresentationSpec,
)
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource


class _Result:
    ok = True
    primary_issue = None


class _ProjectionHub:
    def __init__(self) -> None:
        self.source_revision = 1
        self.context_revision = 1
        self.published = []
        self.cleared = []

    def register_overlay_definition(self, definition) -> None:
        self.definition = definition

    def publish_named_overlay(self, name, payload, **scope) -> bool:
        self.published.append((name, payload, scope))
        return True

    def clear_named_overlay(self, name, **scope) -> bool:
        self.cleared.append((name, scope))
        return True


class _View:
    def register_view_aid(self, definition, *, initial_payload) -> None:
        self.definition = definition
        self.payload = initial_payload


class _Pane:
    def __init__(self, pane_id: str) -> None:
        self.pane_id = pane_id
        self.canvas_view = _View()
        self.title_label = QLabel(pane_id)
        self.close_button = QLabel()
        self.close_button.setEnabled(pane_id != "primary")


class _Workspace:
    PRIMARY_PANE_ID = "primary"
    SINGLE_LAYOUT = "single"
    SPLIT_VERTICAL_LAYOUT = "split_vertical"

    def __init__(self) -> None:
        self.layout_mode = self.SINGLE_LAYOUT
        self._panes = {"primary": _Pane("primary")}
        self._active = "primary"
        self._initializers = []

    def panes(self):
        return tuple(self._panes.values())

    def pane(self, pane_id):
        return self._panes.get(pane_id)

    def primary_pane(self):
        return self._panes["primary"]

    def active_pane(self):
        return self._panes[self._active]

    def register_pane_initializer(self, owner, initializer) -> None:
        self._initializers.append((owner, initializer))
        for pane in self.panes():
            initializer(pane)

    def add_pane(self, pane_id):
        pane = _Pane(pane_id)
        self._panes[pane_id] = pane
        for _owner, initializer in self._initializers:
            initializer(pane)
        return _Result()

    def close_pane(self, pane_id):
        self._panes.pop(pane_id)
        self.layout_mode = self.SINGLE_LAYOUT
        return _Result()

    def set_layout(self, layout_mode):
        self.layout_mode = layout_mode
        return _Result()

    def activate_pane(self, pane_id):
        self._active = pane_id
        return _Result()

    def splitter_size_state(self):
        return {}

    def restore_splitter_size_state(self, _state):
        return 0


class _Presentations:
    SOURCE_PRESENTATION_ID = "source"

    def __init__(self) -> None:
        self._specs = {}
        self._frames = {}
        self._materials = {}
        self._assignments = {"primary": "source"}
        self.set_source(1, 1, 24, 16)

    def set_source(self, source_revision, context_revision, width, height) -> None:
        self._specs["source"] = CanvasPresentationSpec(
            presentation_id="source",
            kind="source",
            label="Source",
            source_revision=source_revision,
            context_revision=context_revision,
        )
        self._frames["source"] = CanvasPresentationFrame(
            presentation_id="source",
            kind=CanvasPresentationKind.SOURCE,
            source_revision=source_revision,
            context_revision=context_revision,
            content_revision=0,
            geometry=(width, height),
            material_revision=source_revision,
        )

    def spec(self, presentation_id):
        return self._specs.get(presentation_id)

    def frame(self, presentation_id):
        return self._frames.get(presentation_id)

    def assignment(self, pane_id):
        return self._assignments.get(pane_id, "source")

    def register_artifact_material(self, artifact_ref, material, **_kwargs):
        self._materials[artifact_ref] = material
        return SimpleNamespace(material=material)

    def discard_artifact_material(self, artifact_ref):
        return self._materials.pop(artifact_ref, None)

    def register(self, spec):
        self._specs[spec.presentation_id] = spec
        material = self._materials[spec.artifact_ref]
        self._frames[spec.presentation_id] = CanvasPresentationFrame(
            presentation_id=spec.presentation_id,
            kind=spec.kind,
            source_revision=spec.source_revision,
            context_revision=spec.context_revision,
            content_revision=spec.content_revision,
            geometry=material.geometry,
            material_revision=material.material_revision,
        )
        return spec

    def assign(self, pane_id, presentation_id):
        self._assignments[pane_id] = presentation_id
        return _Result()

    def remove(self, presentation_id):
        spec = self._specs.pop(presentation_id)
        self._frames.pop(presentation_id)
        self._materials.pop(spec.artifact_ref, None)
        for pane_id, assigned in tuple(self._assignments.items()):
            if assigned == presentation_id:
                self._assignments[pane_id] = "source"
        return _Result()


class _CanvasAdapter:
    def __init__(self, hub, presentations) -> None:
        self._hub = hub
        self._presentations = presentations

    def open_preview_image(self, path):
        image = QImage(str(path))
        self._hub.source_revision += 1
        self._hub.context_revision += 1
        self._presentations.set_source(
            self._hub.source_revision,
            self._hub.context_revision,
            image.width(),
            image.height(),
        )
        return CanvasImageSource.from_qimage(
            image,
            context=CanvasImageContext.from_image_size(
                width=image.width(),
                height=image.height(),
            ),
            source_ref=str(path),
        )


def test_training_preview_uses_existing_canvas_panes_and_restores_layout(
    qtbot,
    tmp_path,
) -> None:
    source_path = tmp_path / "source.png"
    transformed_path = tmp_path / "transformed.png"
    source = QImage(24, 16, QImage.Format.Format_RGB32)
    source.fill(QColor("#1d4ed8"))
    transformed = QImage(24, 16, QImage.Format.Format_RGB32)
    transformed.fill(QColor("#dc2626"))
    assert source.save(str(source_path), "PNG")
    assert transformed.save(str(transformed_path), "PNG")

    hub = _ProjectionHub()
    workspace = _Workspace()
    presentations = _Presentations()
    canvas_controller = SimpleNamespace(projection_hub=hub)
    controller = TrainingPreviewCanvasController(
        canvas_controller=canvas_controller,
        workspace=workspace,
        presentation_controller=presentations,
        canvas_adapter=_CanvasAdapter(hub, presentations),
    )
    qtbot.addWidget(workspace.primary_pane().title_label)

    controller.show(
        {
            "sample_id": "sample:one",
            "source_image_path": str(source_path),
            "transformed_image_path": str(transformed_path),
            "transformed_image_digest": "sha256:" + "1" * 64,
        },
        preview_seed=42,
        experiment_digest="sha256:" + "2" * 64,
        source_overlay={"classification": None, "detections": []},
        transformed_overlay={"classification": None, "detections": []},
    )

    assert controller.active
    assert workspace.layout_mode == workspace.SPLIT_VERTICAL_LAYOUT
    assert tuple(pane.pane_id for pane in workspace.panes()) == (
        "primary",
        "view_b",
    )
    assert presentations.assignment("view_b") == PREVIEW_PRESENTATION_ID
    assert len(hub.published) == 2
    assert all(entry[2]["scope"] == "presentation" for entry in hub.published)

    controller.close()

    assert not controller.active
    assert tuple(pane.pane_id for pane in workspace.panes()) == ("primary",)
    assert workspace.layout_mode == workspace.SINGLE_LAYOUT
    assert presentations.assignment("primary") == "source"
    assert workspace.primary_pane().title_label.text() == "primary"
    assert not workspace.primary_pane().close_button.isEnabled()


def test_training_preview_preserves_an_existing_comparison_pane(
    qtbot,
    tmp_path,
) -> None:
    source_path = tmp_path / "source.png"
    transformed_path = tmp_path / "transformed.png"
    source = QImage(24, 16, QImage.Format.Format_RGB32)
    source.fill(QColor("#1d4ed8"))
    transformed = QImage(24, 16, QImage.Format.Format_RGB32)
    transformed.fill(QColor("#dc2626"))
    assert source.save(str(source_path), "PNG")
    assert transformed.save(str(transformed_path), "PNG")

    hub = _ProjectionHub()
    workspace = _Workspace()
    workspace.add_pane("view_b")
    workspace.set_layout(workspace.SPLIT_VERTICAL_LAYOUT)
    secondary = workspace.pane("view_b")
    secondary.title_label.setText("Пользовательское сравнение")
    secondary.close_button.setEnabled(True)
    workspace.activate_pane("view_b")
    presentations = _Presentations()
    presentations.assign("view_b", "source")
    controller = TrainingPreviewCanvasController(
        canvas_controller=SimpleNamespace(projection_hub=hub),
        workspace=workspace,
        presentation_controller=presentations,
        canvas_adapter=_CanvasAdapter(hub, presentations),
    )
    qtbot.addWidget(workspace.primary_pane().title_label)

    controller.show(
        {
            "sample_id": "sample:one",
            "source_image_path": str(source_path),
            "transformed_image_path": str(transformed_path),
            "transformed_image_digest": "sha256:" + "1" * 64,
        },
        preview_seed=42,
        experiment_digest="sha256:" + "2" * 64,
        source_overlay={"classification": None, "detections": []},
        transformed_overlay={"classification": None, "detections": []},
    )

    assert presentations.assignment("view_b") == PREVIEW_PRESENTATION_ID
    assert not secondary.close_button.isEnabled()

    controller.close()

    assert tuple(pane.pane_id for pane in workspace.panes()) == (
        "primary",
        "view_b",
    )
    assert workspace.layout_mode == workspace.SPLIT_VERTICAL_LAYOUT
    assert presentations.assignment("view_b") == "source"
    assert secondary.title_label.text() == "Пользовательское сравнение"
    assert secondary.close_button.isEnabled()
    assert workspace.active_pane() is secondary
