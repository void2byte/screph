"""Behavioral coverage for visible, reusable Canvas dataset destinations."""

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt, QTranslator
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from learning_data import (
    ClassificationDraftStore,
    DetectionDraftStore,
    SegmentationDraftStore,
    ImageClassDefinition,
)
from learning_workspace.coordinator import LearningWorkspaceCoordinator
from learning_workspace.dataset_choice import DatasetChoice
from learning_workspace.dataset_target_bar import CanvasDatasetTargetBar
from screen_selector.selector.ui.canvas.rendering.dataset_presentation import (DatasetPresentation)
from screen_selector.selector.application.creation_tools import (
    interaction_mode_for_creation,
)
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.geometry import GeometryV1
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from visual_authoring import GeometryBounds
from screen_selector.selector.persistence.serializers import (
    screen_element_from_dict,
    screen_element_to_dict,
)
from schemas.project_validation import canonical_project_schema_validator
from test_learning_workspace_gui import _main_window


@pytest.fixture
def workspace(qtbot, tmp_path):
    for name in ("parts", "defects"):
        path = tmp_path / "datasets" / name / "draft.sqlite3"
        path.parent.mkdir(parents=True)
        with ClassificationDraftStore.create(
            path, draft_id=f"dataset:{name}", name=name
        ) as store:
            store.add_classes(
                tuple(
                    ImageClassDefinition(f"class:{name}:{key}", key, color)
                    for key, color in (("one", "#2277cc"), ("two", "#cc7722"))
                ),
                expected_revision=store.revision,
            )
    window = _main_window()
    qtbot.addWidget(window)
    image = QImage(60, 40, QImage.Format.Format_RGBA8888)
    image.fill(QColor("#8090a0"))
    for x in range(image.width()):
        for y in range(image.height()):
            image.setPixelColor(x, y, QColor(x * 4, y * 6, 120))
    context = CanvasImageContext.from_image_size(
        width=60,
        height=40,
        capture_context={
            "source_image_ref": "source/full.png",
            "source_image_sha256": "sha256:" + "5" * 64,
        },
    )
    window.canvas_controller.set_image_source(
        CanvasImageSource.from_qimage(
            image,
            context=context,
            source_ref=context.source_image_ref,
        )
    )
    elements = {
        str(i): ScreenElement(
            2 + i * 10,
            3,
            9 + i * 10,
            14,
            id=str(i),
            uuid_val=f"area-{i}",
            name=f"Area {i}",
            properties={
                "learning_handoff": {
                    "format": "screph.learning-canvas-handoff.v1",
                    "route": "dataset_direct",
                }
            },
        )
        for i in range(3)
    }
    for element in elements.values():
        element.geometry_v1 = GeometryV1.rect(
            GeometryBounds(element.x1, element.y1, element.x2, element.y2),
            source_size=(60, 40),
            source_revision=context.source_image_sha256,
        )
    window.selection_manager = SimpleNamespace(get_element_by_id=elements.get)
    window.canvas_controller.update_element = lambda e: elements.__setitem__(e.id, e)
    owner = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    owner._ensure_project_scope(open_canvas_sample=False)
    owner._select_handoff_dataset(
        str(tmp_path / "datasets" / "parts" / "draft.sqlite3")
    )
    yield owner, window, elements
    owner.shutdown()


def test_successive_areas_use_the_highlighted_dataset_and_last_class(
    workspace, monkeypatch
):
    owner, window, elements = workspace
    source = window.canvas_controller.image_source
    choices = []

    def choose(menu, _position):
        choices.append(menu)
        return next(a for a in menu.actions() if a.data() == "class:parts:two")

    monkeypatch.setattr(
        "learning_workspace.workflows.canvas_handoff._exec_quick_class_menu", choose
    )
    for element_id in ("0", "1"):
        class_id = owner._resolve_quick_handoff_class(prompt="Choose class")
        assert class_id == "class:parts:two"
        owner._freeze_canvas_dataset_intent(element_id, source, class_id)
        owner._run_direct_selector_handoff(element_id, source)

    assert len(choices) == 1
    assert window.canvas_controller.image_source is source
    samples = owner.current_store.list_samples(limit=10)
    assert len(samples) == 2
    assert all(sample.state.label_id == "class:parts:two" for sample in samples)
    assert owner.dataset_target_bar.class_combo.currentData() == "class:parts:two"
    assert owner.dataset_panel.class_button("class:parts:two").isChecked()
    assert (
        owner.dataset_panel.dataset_combo.currentData() == owner._current_database_path
    )
    for key in ("0", "1"):
        annotation = elements[key].properties["learning_annotation"]
        assert annotation["class_id"] == "class:parts:two"
        assert annotation["class_name"] == "two"
        assert (
            annotation["dataset_id"]
            == elements[key].properties["learning_dataset"]["dataset_id"]
        )


def test_explicit_choices_override_defaults_and_restore_per_dataset(
    workspace, qtbot, monkeypatch
):
    owner, window, elements = workspace
    monkeypatch.setattr(
        "learning_workspace.workflows.canvas_handoff._exec_quick_class_menu",
        lambda *_: pytest.fail("A highlighted class must not prompt again"),
    )
    qtbot.mouseClick(
        owner.dataset_panel.class_button("class:parts:two"), Qt.MouseButton.LeftButton
    )
    bar = owner.dataset_target_bar
    parts_path = owner._current_database_path
    defects_index = next(
        i
        for i in range(bar.dataset_combo.count())
        if "defects" in bar.dataset_combo.itemData(i)
    )
    bar.dataset_combo.setCurrentIndex(defects_index)
    bar.dataset_combo.activated.emit(defects_index)
    assert owner.current_store.draft_id == "dataset:defects"
    assert bar.class_combo.currentIndex() == -1
    class_index = bar.class_combo.findData("class:defects:one")
    bar.class_combo.setCurrentIndex(class_index)
    bar.class_combo.activated.emit(class_index)
    owner._freeze_canvas_dataset_intent(
        "0", window.canvas_controller.image_source, "class:defects:one"
    )
    owner._run_direct_selector_handoff("0", window.canvas_controller.image_source)
    assert (
        elements["0"].properties["learning_annotation"]["class_id"]
        == "class:defects:one"
    )
    owner._select_handoff_dataset(parts_path)
    assert bar.class_combo.currentData() == "class:parts:two"
    assert owner.dataset_panel.class_button("class:parts:two").isChecked()
    owner._freeze_canvas_dataset_intent(
        "1", window.canvas_controller.image_source, "class:parts:two"
    )
    owner._run_direct_selector_handoff("1", window.canvas_controller.image_source)
    assert (
        elements["1"].properties["learning_annotation"]["class_id"] == "class:parts:two"
    )


def test_cancel_or_failed_import_does_not_label_canvas_area(workspace, monkeypatch):
    owner, window, elements = workspace
    monkeypatch.setattr(
        "learning_workspace.workflows.canvas_handoff._exec_quick_class_menu",
        lambda *_: None,
    )
    assert owner._resolve_quick_handoff_class(prompt="Choose class") is None
    assert owner.current_store.summary().sample_count == 0
    assert "learning_dataset" not in elements["0"].properties
    owner._set_handoff_class("class:parts:one")
    failures = []
    monkeypatch.setattr(owner, "_show_operation_failure", failures.append)

    def fail(*_args, **_kwargs):
        raise ValueError("Import rejected")

    monkeypatch.setattr(
        "learning_workspace.workflows.canvas_handoff.materialize_selector_import", fail
    )
    owner._freeze_canvas_dataset_intent(
        "1", window.canvas_controller.image_source, "class:parts:one"
    )
    owner._run_direct_selector_handoff("1", window.canvas_controller.image_source)
    assert failures == ["Import rejected"]
    assert owner.current_store.summary().sample_count == 0
    assert "learning_dataset" not in elements["1"].properties
    assert "learning_annotation" not in elements["1"].properties


def test_target_toolbar_follows_dataset_tool_and_failed_open_restores_selection(
    workspace, monkeypatch
):
    owner, _window, _elements = workspace
    owner._on_dataset_target_mode_changed(
        interaction_mode_for_creation("dataset_area", "rect").value
    )
    assert not owner.dataset_target_bar.isHidden()
    path = owner._current_database_path
    failures = []
    monkeypatch.setattr(owner, "_show_operation_failure", failures.append)
    owner._select_handoff_dataset(path + ".missing")
    assert failures
    assert owner.dataset_target_bar.dataset_combo.currentData() == path
    owner._on_dataset_target_mode_changed("idle")
    assert owner.dataset_target_bar.isHidden()


def test_class_snapshot_roundtrip_and_rejects_wrong_dataset(workspace):
    owner, window, elements = workspace
    owner._set_handoff_class("class:parts:two")
    owner._freeze_canvas_dataset_intent(
        "0", window.canvas_controller.image_source, "class:parts:two"
    )
    owner._run_direct_selector_handoff("0", window.canvas_controller.image_source)
    payload = screen_element_to_dict(elements["0"])
    restored = screen_element_from_dict(payload)
    assert (
        restored.properties["learning_annotation"]
        == elements["0"].properties["learning_annotation"]
    )
    validator = canonical_project_schema_validator().evolve(
        schema={
            "$ref": "https://screph.local/schemas/screph-project-0.3.0.schema.json#/$defs/gui_element"
        }
    )
    assert list(validator.iter_errors(payload)) == []
    invalid = deepcopy(payload)
    invalid["properties"]["learning_annotation"]["class_name"] = " "
    assert list(validator.iter_errors(invalid))
    invalid = deepcopy(payload)
    invalid["properties"]["learning_annotation"]["dataset_id"] = "dataset:wrong"
    with pytest.raises(ValueError, match="another dataset"):
        screen_element_from_dict(invalid)
    invalid["properties"].pop("learning_dataset")
    assert list(validator.iter_errors(invalid))
    with pytest.raises(ValueError, match="requires a dataset binding"):
        screen_element_from_dict(invalid)


def test_target_bar_is_visible_when_dataset_tool_was_selected_before_startup(
    qtbot, tmp_path
):
    window = _main_window()
    qtbot.addWidget(window)
    window.canvas_controller.mode = interaction_mode_for_creation(
        "dataset_area", "rect"
    )
    owner = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    try:
        assert not owner.dataset_target_bar.isHidden()
    finally:
        owner.shutdown()


@pytest.mark.parametrize("store_type", (DetectionDraftStore, SegmentationDraftStore))
def test_object_annotation_panels_and_target_share_the_selected_class(
    workspace, tmp_path, store_type
):
    owner, _window, _elements = workspace
    database = tmp_path / "datasets" / "objects" / "draft.sqlite3"
    with store_type.create(
        database, draft_id="dataset:objects", name="Objects"
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:object", "Object", "#229988"),),
            expected_revision=store.revision,
        )
    owner._refresh_dataset_choices(
        preferred_path=str(database), open_canvas_sample=False
    )
    assert owner.dataset_target_bar.class_combo.currentData() == "class:object"
    assert owner.dataset_panel._canvas.current_class_id == "class:object"
    assert any(
        owner.dataset_panel.classes_layout.itemAt(i).widget().isChecked()
        for i in range(owner.dataset_panel.classes_layout.count())
    )
    owner._handoff_classes["dataset:objects"] = "class:deleted"
    owner._sync_dataset_target()
    owner._sync_dataset_target()
    assert owner.dataset_target_bar.class_combo.currentIndex() == -1


@pytest.mark.parametrize("locale", ("en_US", "zh_CN"))
def test_live_translation_preserves_target_identity_and_translates_canvas_caption(
    qtbot, locale
):
    bar = CanvasDatasetTargetBar()
    qtbot.addWidget(bar)
    bar.set_datasets(
        (DatasetChoice("parts", "dataset:parts", "Parts", "classification"),),
        current_path="parts",
    )
    bar.set_classes(
        (ImageClassDefinition("bolt", "Bolt", "#335599"),),
        current_class_id="bolt",
        available=True,
    )
    bar.show()
    translator = QTranslator()
    assert translator.load(
        str(Path(__file__).parents[1] / "i18n" / f"{locale}_auto.qm")
    )
    application = QApplication.instance()
    application.installTranslator(translator)
    try:
        expected = translator.translate("CanvasDatasetTargetBar", "Датасет:")
        assert expected and expected != "Датасет:"
        qtbot.waitUntil(lambda: bar.dataset_label.text() == expected)
        assert bar.dataset_combo.currentData() == "parts"
        assert bar.class_combo.currentData() == "bolt"
        caption = DatasetPresentation(
            dataset_id="dataset:parts",
            dataset_name="Parts",
            class_id="bolt",
            class_name="Bolt",
        ).caption
        assert "Parts" in caption and "Bolt" in caption
        assert len(caption.splitlines()) == 2
        assert "Датасет" not in caption
    finally:
        application.removeTranslator(translator)
