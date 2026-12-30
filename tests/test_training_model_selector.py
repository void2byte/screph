from __future__ import annotations

import pytest
from PySide6.QtCore import Qt, QTranslator
from PySide6.QtWidgets import QLabel

from learning_workspace.training_panel import ImageTrainingPanel
from learning_workspace.training_model_selector import TrainingModelCatalogDialog, TrainingModelSelector
from training_experiments.model_catalog import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    training_model_definition,
    training_model_group,
)


class _Settings:
    def __init__(self) -> None:
        self.values: dict[str, object] = {}

    def get_setting(self, key, default=None, *, expected_type=None):
        value = self.values.get(key, default)
        assert expected_type is None or isinstance(value, expected_type)
        return value

    def set_setting(self, key, value) -> bool:
        self.values[key] = value
        return True


def _tree_model_item(tree, architecture: str):
    for group_index in range(tree.topLevelItemCount()):
        group = tree.topLevelItem(group_index)
        for child_index in range(group.childCount()):
            child = group.child(child_index)
            payload = child.data(0, Qt.ItemDataRole.UserRole)
            if payload == ("model", architecture):
                return child
    raise AssertionError(f"Model is absent from catalog: {architecture}")


def test_selector_groups_main_models_and_keeps_recipe_independent(qtbot) -> None:
    selector = TrainingModelSelector()
    qtbot.addWidget(selector)
    selector.set_task(CLASSIFICATION_TASK_REF)

    assert selector.group_combo.currentData() == "compact"
    assert selector.architecture == "mobilenet_v3_small"
    assert [
        selector.group_combo.itemData(index)
        for index in range(selector.group_combo.count())
    ] == ["compact", "balanced", "accuracy"]

    selector.group_combo.setCurrentIndex(selector.group_combo.findData("balanced"))

    assert {
        selector.model_combo.itemData(index)
        for index in range(selector.model_combo.count())
    } == {"efficientnet_b0", "convnext_tiny"}
    assert "Универсальные" in selector.summary_label.text()

    changes: list[str] = []
    selector.architecture_changed.connect(changes.append)
    selector.select_architecture("mobilenet_v3_small")
    changes.clear()
    selector.select_architecture("convnext_tiny")
    assert changes == ["convnext_tiny"]


def test_training_recipe_never_replaces_the_selected_model(qtbot) -> None:
    panel = ImageTrainingPanel()
    qtbot.addWidget(panel)
    panel.model_selector.set_task(CLASSIFICATION_TASK_REF)
    panel.model_selector.select_architecture("convnext_tiny")

    panel.simple_preset_combo.setCurrentIndex(
        panel.simple_preset_combo.findData("quick")
    )

    assert panel.training_architecture == "convnext_tiny"
    assert panel.epochs_spin.value() == 2


def test_group_and_model_help_use_non_modal_shared_help_dialog(qtbot) -> None:
    selector = TrainingModelSelector()
    qtbot.addWidget(selector)
    selector.set_task(CLASSIFICATION_TASK_REF)
    selector.show()

    qtbot.mouseClick(selector.group_help_button, Qt.MouseButton.LeftButton)
    group_help = selector.group_help_button._dialog
    assert group_help is not None
    assert group_help.isVisible()
    assert not group_help.isModal()

    qtbot.mouseClick(selector.model_help_button, Qt.MouseButton.LeftButton)
    model_help = selector.model_help_button._dialog
    assert model_help is not None
    assert model_help.isVisible()
    assert not model_help.isModal()

    selector.group_combo.setCurrentIndex(selector.group_combo.findData("balanced"))
    qtbot.mouseClick(selector.model_help_button, Qt.MouseButton.LeftButton)
    changed_model_help = selector.model_help_button._dialog
    assert changed_model_help is not None
    assert changed_model_help is not model_help
    assert changed_model_help.objectName().endswith("efficientnet_b0")


def test_yolo_model_help_explains_public_agpl_scope_without_confirmation(
    qtbot,
) -> None:
    selector = TrainingModelSelector()
    qtbot.addWidget(selector)
    selector.set_task(DETECTION_TASK_REF)
    selector.select_architecture("yolo11n")
    selector.show()

    qtbot.mouseClick(selector.model_help_button, Qt.MouseButton.LeftButton)

    dialog = selector.model_help_button._dialog
    assert dialog is not None
    assert dialog.isVisible()
    assert not dialog.isModal()
    steps = dialog.findChild(QLabel, "learningQuickHelpSteps")
    note = dialog.findChild(QLabel, "learningQuickHelpNote")
    assert steps is not None
    assert note is not None
    assert "AGPL-3.0-only" in steps.text()
    assert "отдельное лицензионное подтверждение" in note.text()
    assert "не требуется" in note.text()


def test_extended_catalog_searches_and_adds_a_qualified_model(qtbot) -> None:
    settings = _Settings()
    selector = TrainingModelSelector(settings_manager=settings)
    qtbot.addWidget(selector)
    selector.set_task(CLASSIFICATION_TASK_REF)
    selector.show()

    qtbot.mouseClick(selector.add_model_button, Qt.MouseButton.LeftButton)
    dialog = selector._catalog_dialog
    assert dialog is not None
    assert dialog.isVisible()
    assert not dialog.isModal()
    qtbot.waitUntil(dialog.search_edit.hasFocus)
    assert dialog.tree.topLevelItemCount() == 3

    resnet50 = _tree_model_item(dialog.tree, "resnet50")
    assert dialog.tree.itemWidget(resnet50, 1) is not None
    dialog.search_edit.setText("отраслевой baseline")
    assert not resnet50.isHidden()
    dialog.tree.setCurrentItem(resnet50)
    assert dialog.add_button.isEnabled()
    qtbot.mouseClick(dialog.add_button, Qt.MouseButton.LeftButton)

    assert selector.architecture == "resnet50"
    assert settings.values["learning.training.additional_models"] == ["resnet50"]
    assert not dialog.add_button.isEnabled()

    with pytest.raises(ValueError, match="Unsupported training model"):
        selector.select_architecture("arbitrary.pt")


def test_catalog_translates_help_details_and_search_without_changing_selection(qapp, qtbot):
    model = training_model_definition(CLASSIFICATION_TASK_REF, "resnet50")
    group = training_model_group(model.group_id)
    labels = {
        model.best_for: "Industry baseline",
        model.limitation: "Higher resource use",
        group.display_name: "General purpose",
        group.summary: "Common use cases",
        group.tradeoff: "More memory",
    }

    class CatalogTranslator(QTranslator):
        def isEmpty(self):
            return False

        def translate(self, context, source, disambiguation=None, n=-1):
            return labels.get(source, source) if context == "TrainingModelSelector" else source

    dialog = TrainingModelCatalogDialog(task_ref=CLASSIFICATION_TASK_REF, favorites=set())
    qtbot.addWidget(dialog)
    item = _tree_model_item(dialog.tree, model.architecture)
    dialog.tree.setCurrentItem(item)
    translator = CatalogTranslator()
    qapp.installTranslator(translator)
    try:
        dialog._retranslate_catalog()
        dialog.search_edit.setText("industry baseline")
        assert not item.isHidden() and dialog.tree.currentItem() is item
        assert labels[model.best_for] in dialog.details_label.text()
        assert labels[model.limitation] in dialog.details_label.text()
        button = dialog.tree.itemWidget(item.parent(), 1)
        assert labels[group.display_name] in button.toolTip()
        button.open_help()
        assert labels[group.summary] in [label.text() for label in button._dialog.findChildren(QLabel)]
        assert labels[group.tradeoff] in button._dialog.findChild(QLabel, "learningQuickHelpSteps").text()
    finally:
        qapp.removeTranslator(translator)
