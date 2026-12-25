from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWizard, QWizardPage

from learning_data import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
)
from learning_workspace.dataset_wizard import (
    DatasetSourceChoice,
    LearningDatasetWizard,
    LearningDatasetWizardResult,
)


def _add_class(qtbot, wizard: LearningDatasetWizard, name: str) -> None:
    wizard.classes_page.class_name_edit.setText(name)
    qtbot.mouseClick(
        wizard.classes_page.add_button,
        Qt.MouseButton.LeftButton,
    )


def test_goal_first_wizard_collects_a_complete_classification_setup(qtbot) -> None:
    wizard = LearningDatasetWizard(capture_available=False)
    qtbot.addWidget(wizard)
    wizard.show()

    assert len(wizard.pageIds()) == 3
    assert wizard.goal_page.task_ref == CLASSIFICATION_TASK_REF
    assert not wizard.source_page.source_buttons[
        DatasetSourceChoice.ANNOTATIONS
    ].isEnabled()
    assert not wizard.source_page.source_buttons[
        DatasetSourceChoice.CAPTURE_TIMELINE
    ].isEnabled()
    assert not wizard.source_page.source_buttons[
        DatasetSourceChoice.CANVAS_AREA
    ].isEnabled()
    assert wizard.minimumSize().width() >= 620
    assert wizard.minimumSize().height() >= 520
    assert wizard.goal_page.name_edit.accessibleName()
    assert wizard.goal_page.description_edit.accessibleName()
    assert wizard.classes_page.class_list.accessibleName()

    voice_editors = []
    wizard.voice_input_requested.connect(voice_editors.append)
    qtbot.mouseClick(
        wizard.goal_page.description_voice_button,
        Qt.MouseButton.LeftButton,
    )
    assert voice_editors == [wizard.goal_page.description_edit]

    next_button = wizard.button(QWizard.WizardButton.NextButton)
    assert not next_button.isEnabled()
    wizard.goal_page.name_edit.setText("Surface defects")
    wizard.goal_page.description_edit.setPlainText(
        "Factory camera frames for surface inspection."
    )
    assert next_button.isEnabled()

    wizard.goal_page.description_edit.setPlainText("x" * 4001)
    assert not next_button.isEnabled()
    assert wizard.goal_page.description_counter.text() == "4001 / 4000"
    wizard.goal_page.description_edit.setPlainText(
        "Factory camera frames for surface inspection."
    )
    assert next_button.isEnabled()

    wizard.next()
    wizard.source_page.source_buttons[DatasetSourceChoice.FOLDER].setChecked(True)
    wizard.next()
    assert wizard.currentPage() is wizard.classes_page
    assert wizard.classes_page.minimum_class_count == 0
    finish_button = wizard.button(QWizard.WizardButton.FinishButton)
    assert finish_button.isEnabled()
    _add_class(qtbot, wizard, "Scratch")
    _add_class(qtbot, wizard, "Dent")
    _add_class(qtbot, wizard, "scratch")
    assert wizard.classes_page.class_names == ("Scratch", "Dent")
    assert "уже добавлен" in wizard.classes_page.issue_label.text()

    assert wizard.values() == LearningDatasetWizardResult(
        name="Surface defects",
        task_ref=CLASSIFICATION_TASK_REF,
        source=DatasetSourceChoice.FOLDER,
        class_names=("Scratch", "Dent"),
        description="Factory camera frames for surface inspection.",
    )


def test_wizard_minimum_size_keeps_every_page_above_its_content_floor(
    qtbot,
) -> None:
    wizard = LearningDatasetWizard(capture_available=False)
    qtbot.addWidget(wizard)
    wizard.resize(wizard.minimumSize())
    wizard.show()

    for page_id in wizard.pageIds():
        wizard.setCurrentId(page_id)
        QApplication.processEvents()
        page = wizard.currentPage()
        assert page.width() >= page.minimumSizeHint().width()
        assert page.height() >= page.minimumSizeHint().height()


def test_goal_first_wizard_exposes_supported_detection_sources(qtbot) -> None:
    wizard = LearningDatasetWizard(
        capture_available=True,
        capture_frame_count=42,
    )
    qtbot.addWidget(wizard)
    wizard.goal_page.name_edit.setText("Parts")
    wizard.goal_page.task_buttons[DETECTION_TASK_REF].setChecked(True)
    wizard._sync_task_dependent_pages(0)

    assert wizard.source_page.source_buttons[
        DatasetSourceChoice.ANNOTATIONS
    ].isEnabled()
    assert wizard.source_page.source_buttons[
        DatasetSourceChoice.CAPTURE_TIMELINE
    ].isEnabled()
    assert "42" in wizard.source_page.capture_status.text()
    assert wizard.classes_page.minimum_class_count == 0

    wizard.source_page.source_buttons[DatasetSourceChoice.ANNOTATIONS].setChecked(True)
    wizard._sync_task_dependent_pages(0)
    assert wizard.classes_page.minimum_class_count == 0
    assert wizard.values().source is DatasetSourceChoice.ANNOTATIONS


def test_quick_handoff_fixes_known_canvas_source_and_skips_source_page(
    qtbot,
) -> None:
    wizard = LearningDatasetWizard(
        capture_available=False,
        canvas_area_available=True,
        fixed_source=DatasetSourceChoice.CANVAS_AREA,
    )
    qtbot.addWidget(wizard)

    assert len(wizard.pageIds()) == 2
    assert wizard.source is DatasetSourceChoice.CANVAS_AREA
    assert wizard.source_page is None
    wizard.show()
    QApplication.processEvents()
    assert [
        page for page in wizard.findChildren(QWizardPage) if page.isVisible()
    ] == [wizard.currentPage()]
    wizard.goal_page.name_edit.setText("Current selection")
    wizard.goal_page.task_buttons[DETECTION_TASK_REF].setChecked(True)
    wizard._sync_task_dependent_pages(0)
    assert wizard.classes_page.minimum_class_count == 0
    assert "текущего выделения" in wizard.classes_page.requirement_label.text()


@pytest.mark.parametrize(
    "result",
    (
        lambda: LearningDatasetWizardResult(
            name="Duplicate classes",
            task_ref=DETECTION_TASK_REF,
            source=DatasetSourceChoice.FILES,
            class_names=("Object", "object"),
        ),
        lambda: LearningDatasetWizardResult(
            name="Unsupported import",
            task_ref=CLASSIFICATION_TASK_REF,
            source=DatasetSourceChoice.ANNOTATIONS,
            class_names=("A", "B"),
        ),
    ),
)
def test_wizard_result_rejects_incomplete_or_ambiguous_setup(result) -> None:
    with pytest.raises(ValueError):
        result()


@pytest.mark.parametrize(
    ("task_ref", "class_names"),
    (
        (CLASSIFICATION_TASK_REF, ()),
        (CLASSIFICATION_TASK_REF, ("Current",)),
        (DETECTION_TASK_REF, ()),
        (DETECTION_TASK_REF, ("Current object",)),
    ),
)
def test_draft_can_start_with_only_classes_known_now(task_ref, class_names) -> None:
    result = LearningDatasetWizardResult(
        name="Incremental labels",
        task_ref=task_ref,
        source=DatasetSourceChoice.CANVAS_AREA,
        class_names=class_names,
    )

    assert result.class_names == class_names
