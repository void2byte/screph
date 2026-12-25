from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox

from learning_data import ClassificationDraftStore, ImageClassDefinition
from learning_workspace.classification_panel import ClassificationDatasetPanel
from learning_workspace.dataset_choice import DatasetChoice
from learning_workspace.dataset_selection_ui import decorate_dataset_choices
from project_core import ArtifactStore


def test_dataset_choice_decoration_marks_only_the_current_dataset(qtbot) -> None:
    combo = QComboBox()
    qtbot.addWidget(combo)
    choices = (
        DatasetChoice(
            "C:/datasets/one.sqlite3", "dataset:one", "One", "classification"
        ),
        DatasetChoice(
            "C:/datasets/two.sqlite3", "dataset:two", "Two", "classification"
        ),
    )
    for choice in choices:
        combo.addItem(choice.name, choice.database_path)
    emitted_indexes: list[int] = []
    combo.currentIndexChanged.connect(emitted_indexes.append)

    decorate_dataset_choices(combo, choices, current_path=choices[1].database_path)

    assert combo.currentIndex() == 1
    assert emitted_indexes == []
    assert combo.itemData(0, Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Unchecked
    assert combo.itemData(1, Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked
    assert not combo.itemData(0, Qt.ItemDataRole.FontRole).bold()
    assert combo.itemData(1, Qt.ItemDataRole.FontRole).bold()
    assert not combo.itemData(1, Qt.ItemDataRole.DecorationRole).isNull()

    decorate_dataset_choices(combo, choices, current_path="C:/datasets/missing.sqlite3")

    assert combo.currentIndex() == -1
    assert emitted_indexes == []
    assert all(
        combo.itemData(index, Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Unchecked
        for index in range(combo.count())
    )


def test_classification_class_selection_is_visible_without_sample_selection(
    qtbot, tmp_path
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    first_database = tmp_path / "first.sqlite3"
    second_database = tmp_path / "second.sqlite3"
    with (
        ClassificationDraftStore.create(
            first_database, draft_id="dataset:first", name="First"
        ) as first_store,
        ClassificationDraftStore.create(
            second_database, draft_id="dataset:second", name="Second"
        ) as second_store,
    ):
        first_store.add_classes(
            (ImageClassDefinition("class:first", "First", "#22c55e"),),
            expected_revision=first_store.revision,
        )
        second_store.add_classes(
            (ImageClassDefinition("class:first", "First", "#22c55e"),),
            expected_revision=second_store.revision,
        )
        panel = ClassificationDatasetPanel()
        qtbot.addWidget(panel)
        panel.bind(first_store, artifacts)
        button = panel.class_button("class:first")

        assert button is not None and button.isEnabled()
        with qtbot.waitSignal(panel.class_selected, timeout=1000) as emission:
            qtbot.mouseClick(button, Qt.MouseButton.LeftButton)

        assert emission.args == ["class:first"]
        assert button.isChecked()
        assert first_store.summary().labeled_sample_count == 0

        panel.refresh_after_import()
        assert panel.class_button("class:first").isChecked()

        panel.bind(second_store, artifacts)
        assert not panel.class_button("class:first").isChecked()
