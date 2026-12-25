"""Learning language changes retain selected catalog IDs and authored data."""
from pathlib import Path
from types import SimpleNamespace
from PySide6.QtCore import QCoreApplication, QObject, QTranslator, Signal
from PySide6.QtWidgets import QWidget, QVBoxLayout, QToolBar

from learning_workspace.detection_panel import DetectionDatasetPanel
from learning_workspace.training_panel import ImageTrainingPanel
from training_experiments.model_catalog import DETECTION_TASK_REF
from learning_workspace.display_mode import LearningDisplayMode
from learning_workspace.ui_translations import UiTranslations
from learning_workspace.workflows.layout import build_context_toolbar
from learning_workspace.workflows.annotation_tools import build_canvas_annotation_actions


class Canvas(QObject):
    objects_changed = Signal(str, object)
    selection_changed = Signal(str)
    tool_changed = Signal(str)
    undo_stack_changed = Signal(object)
    operation_failed = Signal(str)
    tool = "select"
    current_sample_id = selected_object_id = ""
    undo_stack = None

    def mutation_available(self):
        return True


def test_learning_annotation_actions_retranslate_without_switching_tool(qtbot):
    app = QCoreApplication.instance()
    page = QWidget()
    qtbot.addWidget(page)
    workspace = QObject(page)
    workspace._main_window = page
    workspace.workspace_toolbar = QToolBar(page)
    workspace._ui_translations = UiTranslations(page, "LearningWorkspaceCoordinator")
    changes = []
    workspace._arm_detection_tool = changes.append
    workspace._arm_segmentation_tool = changes.append
    workspace._sync_canvas_annotation_actions = lambda: None
    build_canvas_annotation_actions(workspace)
    workspace._detection_rectangle_action.setChecked(True)
    en = QTranslator()
    assert en.load(str(Path(__file__).resolve().parents[1] / "i18n/en_US_auto.qm"))
    app.installTranslator(en)
    try:
        app.processEvents()
        assert workspace._detection_select_action.text() == "ML · Select object"
        assert workspace._detection_rectangle_action.text() == "ML · Rectangle"
        assert workspace._segmentation_prompt_box_action.text() == "ML · Box prompt"
        assert workspace._detection_rectangle_action.isChecked()
        assert changes == []
    finally:
        app.removeTranslator(en)
        app.processEvents()


def test_learning_widgets_switch_to_english_without_rebuilding_or_changing_data(qtbot):
    app = QCoreApplication.instance()
    root = Path(__file__).resolve().parents[1] / "i18n"
    ru, en = QTranslator(), QTranslator()
    assert ru.load(str(root / "ru_RU_auto.qm"))
    assert en.load(str(root / "en_US_auto.qm"))
    app.installTranslator(ru)
    try:
        canvas = Canvas()
        detection = DetectionDatasetPanel(canvas)
        training = ImageTrainingPanel()
        page = QWidget()
        qtbot.addWidget(page)
        mode_changes = []
        workspace = SimpleNamespace(learning_page=page, learning_layout=QVBoxLayout(page),
            _ui_translations=UiTranslations(page, "LearningWorkspaceCoordinator"),
            _display_mode=LearningDisplayMode.SIMPLE,
            _on_display_mode_changed=mode_changes.append, _navigate_correction=lambda _: None,
            _sync_correction_navigation=lambda: None, _update_context_label=lambda: None)
        build_context_toolbar(workspace)
        qtbot.addWidget(detection)
        qtbot.addWidget(training)
        training.model_selector.set_task(DETECTION_TASK_REF)
        model_id = training.model_selector.architecture
        training.epochs_spin.setValue(7)
        detection.dataset_combo.addItem("Мой датасет", "authored-id")
        changes = []
        training.model_selector.architecture_changed.connect(changes.append)
        assert training.workspace_tabs.tabText(0) == "Запуск"
        app.installTranslator(en)
        app.processEvents()
        assert training.workspace_tabs.tabText(0) == "Start"
        assert training.workspace_tabs.tabText(2) == "Model"
        assert training.next_step_advanced_button.text() == "Advanced settings"
        assert training.model_selector.title() == "Trainable model"
        assert workspace.display_mode_label.text() == "Interface:"
        assert workspace.display_mode_combo.currentData() == "simple"
        assert mode_changes == []
        assert training.model_selector.architecture == model_id
        assert training.epochs_spin.value() == 7
        assert changes == []
        assert detection.dataset_combo.currentText() == "Мой датасет"
        assert detection.dataset_combo.currentData() == "authored-id"
        assert detection.rectangle_button.accessibleName() == "Box (R)"
        assert detection.rectangle_button.text() == ""
        assert detection.rectangle_button.property("compactIconGlyph") == "rectangle"
        assert "Box (R)" in detection.rectangle_button.toolTip()
        assert not any("\u0400" <= char <= "\u04ff" for char in training.model_selector.summary_label.text())
        app.removeTranslator(en)
        app.processEvents()
        assert training.workspace_tabs.tabText(0) == "Запуск"
        assert detection.rectangle_button.accessibleName() == "Рамка (R)"
        assert training.model_selector.architecture == model_id
        assert changes == []
    finally:
        app.removeTranslator(en)
        app.removeTranslator(ru)
        app.processEvents()
