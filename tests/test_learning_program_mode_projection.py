from types import SimpleNamespace

import pytest

from learning_data import CLASSIFICATION_TASK_REF, DETECTION_TASK_REF, INSTANCE_SEGMENTATION_TASK_REF
from learning_workspace.program_mode_projection import current_program_mode, project_actions, refresh, transition_blocker
from learning_workspace.training_controller import ImageTrainingController
from learning_workspace.training_model_selector import TrainingModelSelector
from learning_workspace.training_panel import TrainingLaunchRequest


def test_mode_switch_preserves_configured_model_and_filters_featured_catalog(qtbot):
    selector = TrainingModelSelector()
    qtbot.addWidget(selector)
    selector.set_task(DETECTION_TASK_REF)
    selector.select_architecture("yolo11m")
    selector.set_program_mode("gui_automation")
    assert selector.architecture == "yolo11m"
    assert selector.model_combo.findData("rtdetr-l") == -1
    selector.set_program_mode("industrial")
    assert selector.architecture == "yolo11m"
    selector.set_program_mode("ground_robotics")
    assert selector.architecture == "yolo11m"
    assert selector.model_combo.count() == 1


def test_new_industrial_task_uses_policy_default(qtbot):
    selector = TrainingModelSelector()
    qtbot.addWidget(selector)
    selector.set_program_mode("industrial")
    selector.set_task(CLASSIFICATION_TASK_REF)
    assert selector.architecture == "convnext_tiny"


@pytest.mark.parametrize("mode,architecture,new_group", [
    ("gui_automation", "efficientnet_v2_s", "accuracy"),
    ("industrial", "mobilenet_v3_small", None),
])
def test_catalog_adds_nonextended_policy_catalog_model_through_real_controls(qtbot, mode, architecture, new_group):
    from PySide6.QtCore import QCoreApplication, Qt
    from training_experiments.model_catalog import training_model_definition

    selector = TrainingModelSelector()
    qtbot.addWidget(selector)
    selector.set_program_mode(mode)
    selector.set_task(CLASSIFICATION_TASK_REF)
    selector.show()
    qtbot.waitExposed(selector)
    assert not training_model_definition(CLASSIFICATION_TASK_REF, architecture).extended
    assert selector.model_combo.findData(architecture) == -1
    if new_group is not None:
        assert selector.group_combo.findData(new_group) == -1
    qtbot.mouseClick(selector.catalog_button, Qt.MouseButton.LeftButton)
    dialog = selector._catalog_dialog
    qtbot.waitExposed(dialog)
    item = next(group.child(index)
                for group_index in range(dialog.tree.topLevelItemCount())
                for group in (dialog.tree.topLevelItem(group_index),)
                for index in range(group.childCount())
                if group.child(index).data(0, Qt.ItemDataRole.UserRole) == ("model", architecture))
    assert " · расширенный каталог" in item.text(0)
    dialog.tree.scrollToItem(item)
    QCoreApplication.processEvents()
    qtbot.mouseClick(dialog.tree.viewport(), Qt.MouseButton.LeftButton, pos=dialog.tree.visualItemRect(item).center())
    assert dialog.add_button.isEnabled()
    assert "Добавить" in dialog.add_button.text()
    qtbot.mouseClick(dialog.add_button, Qt.MouseButton.LeftButton)
    assert architecture in selector._favorites
    assert selector.architecture == architecture
    assert selector.model_combo.findData(architecture) >= 0
    if new_group is not None:
        assert selector.group_combo.findData(new_group) >= 0
        assert selector.group_combo.currentData() == new_group
    dialog.reject()
    selector.set_program_mode("general")
    assert selector.architecture == architecture
    selector.set_program_mode(mode)
    assert selector.architecture == architecture


@pytest.mark.parametrize("mode,task_ref,expected", [
    ("industrial", CLASSIFICATION_TASK_REF, "convnext_tiny"),
    ("industrial", DETECTION_TASK_REF, "fasterrcnn_resnet50_fpn_v2"),
    ("industrial", INSTANCE_SEGMENTATION_TASK_REF, "maskrcnn_resnet50_fpn_v2"),
    ("general", CLASSIFICATION_TASK_REF, "mobilenet_v3_small"),
    ("general", DETECTION_TASK_REF, "fasterrcnn_mobilenet_v3_large_320_fpn"),
    ("general", INSTANCE_SEGMENTATION_TASK_REF, "maskrcnn_resnet50_fpn"),
])
def test_full_catalog_recommends_mode_default_and_retranslates_selected_row(qtbot, mode, task_ref, expected):
    from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTranslator
    from learning_workspace.training_model_selector import TrainingModelCatalogDialog, TRAINING_MODEL_RECOMMENDED_ROLE

    dialog = TrainingModelCatalogDialog(task_ref=task_ref, favorites=set(), program_mode=mode)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    recommended = []
    for group_index in range(dialog.tree.topLevelItemCount()):
        group = dialog.tree.topLevelItem(group_index)
        for child_index in range(group.childCount()):
            item = group.child(child_index)
            architecture = item.data(0, Qt.ItemDataRole.UserRole)[1]
            if item.data(0, TRAINING_MODEL_RECOMMENDED_ROLE):
                recommended.append(architecture)
                selected = item
            assert (" · рекомендуется" in item.text(0)) == bool(item.data(0, TRAINING_MODEL_RECOMMENDED_ROLE))
    assert recommended == [expected]
    dialog.tree.scrollToItem(selected)
    QCoreApplication.processEvents()
    qtbot.waitUntil(lambda: not dialog.tree.visualItemRect(selected).isEmpty()
                   and dialog.tree.viewport().rect().contains(dialog.tree.visualItemRect(selected).center()))
    qtbot.mouseClick(dialog.tree.viewport(), Qt.MouseButton.LeftButton, pos=dialog.tree.visualItemRect(selected).center())
    assert dialog.tree.currentItem() is selected

    class CatalogTranslator(QTranslator):
        def translate(self, context, source, disambiguation=None, n=-1):
            return " · recommended for this mode" if context == "TrainingModelCatalogDialog" and source == " · рекомендуется" else ""

    application = QCoreApplication.instance()
    translator = CatalogTranslator()
    application.installTranslator(translator)
    try:
        application.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
        assert " · recommended for this mode" in selected.text(0)
        assert dialog.tree.currentItem() is selected
        assert selected.data(0, Qt.ItemDataRole.UserRole) == ("model", expected)
        assert selected.data(0, TRAINING_MODEL_RECOMMENDED_ROLE)
        assert dialog.select_button.isEnabled()
    finally:
        application.removeTranslator(translator)
        dialog.reject()


def test_unavailable_classifier_catalog_explains_mode_and_recovery_without_replacing_model(qtbot):
    from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTranslator

    selector = TrainingModelSelector()
    qtbot.addWidget(selector)
    selector.set_task(CLASSIFICATION_TASK_REF)
    retained = selector.architecture
    selector.set_program_mode("uav")
    selector.show()
    qtbot.mouseClick(selector.catalog_button, Qt.MouseButton.LeftButton)
    dialog = selector._catalog_dialog
    qtbot.waitUntil(dialog.isVisible)
    assert dialog.tree.topLevelItemCount() == 0
    assert dialog.availability_label.isVisible()
    assert dialog.availability_label.property("reasonCode") == "mission_classification_contract_missing"
    explanation = dialog.availability_label.text()
    assert "контракт классификации" in explanation
    assert "General" in explanation
    assert "датасет детекции или сегментации" in explanation
    assert not dialog.search_edit.isEnabled()
    assert not dialog.select_button.isEnabled()
    assert not dialog.add_button.isEnabled()
    assert selector.architecture == retained

    class CatalogTranslator(QTranslator):
        def translate(self, context, source, disambiguation=None, n=-1):
            return "Translated unavailable task and recovery" if context == "TrainingModelCatalogDialog" and source == explanation else ""

    translator = CatalogTranslator()
    application = QCoreApplication.instance()
    application.installTranslator(translator)
    try:
        application.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
        assert dialog.availability_label.text() == "Translated unavailable task and recovery"
        assert selector.architecture == retained
    finally:
        application.removeTranslator(translator)
        dialog.reject()
        application.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qtbot.waitUntil(lambda: selector._catalog_dialog is None)
    selector.set_program_mode("general")
    assert selector.architecture == retained
    qtbot.mouseClick(selector.catalog_button, Qt.MouseButton.LeftButton)
    dialog = selector._catalog_dialog
    assert sum(dialog.tree.topLevelItem(i).childCount() for i in range(dialog.tree.topLevelItemCount())) == 7
    assert not dialog.availability_label.isVisible()
    assert dialog.search_edit.isEnabled()
    dialog.reject()


def test_mode_catalog_can_select_nonextended_model_in_an_unfeatured_group(qtbot):
    selector = TrainingModelSelector()
    qtbot.addWidget(selector)
    selector.set_program_mode("gui_automation")
    selector.set_task(CLASSIFICATION_TASK_REF)
    selector.select_architecture("efficientnet_v2_s")
    assert selector.architecture == "efficientnet_v2_s"
    assert selector.group_combo.currentData() == "accuracy"


def test_initial_projection_reads_current_snapshot_and_explicit_revision(qtbot):
    from PySide6.QtGui import QAction
    action = QAction()
    calls = []
    workspace = SimpleNamespace(
        _main_window=SimpleNamespace(program_mode_transition_service=SimpleNamespace(
            last_result=SimpleNamespace(effective_mode="uav"),
            publish_current_state=lambda: SimpleNamespace(effective_mode="general"),
        )),
        training_panel=SimpleNamespace(set_program_mode=calls.append, training_task_ref=""),
        _training_data_locked=lambda: False,
        _sync_canvas_annotation_actions=lambda **kwargs: project_actions(workspace, **kwargs),
        demo_dataset_action=action,
        tr=lambda value: value,
    )
    refresh(workspace)
    assert calls == ["general"]
    assert action.isEnabled()
    refresh(workspace, program_mode="uav", projection_revision=7)
    assert current_program_mode(workspace) == "uav"
    assert workspace._program_mode_projection_revision == 7
    assert not action.isEnabled()
    refresh(workspace)
    assert workspace._program_mode_projection_revision == 7
    refresh(workspace, program_mode="general", projection_revision=6)
    assert current_program_mode(workspace) == "general"
    assert action.isEnabled()


@pytest.mark.parametrize("mode", ["uav", "ground_robotics", "", "unknown"])
def test_controller_gates_direct_start_before_runtime_or_dataset_mutation(tmp_path, mode):
    controller = ImageTrainingController(workspace_root=tmp_path, program_mode_provider=lambda: mode)
    request = TrainingLaunchRequest(
        task_ref=CLASSIFICATION_TASK_REF, database_path=str(tmp_path / "draft.db"),
        artifact_root=str(tmp_path), draft_id="dataset:test", expected_revision=0,
        architecture="mobilenet_v3_small", pretrained=False, epochs=1, batch_size=2,
        learning_rate=0.001, image_size=64, validation_fraction=0.2,
        test_fraction=0.1, seed=42, device="cpu", augmentation=False,
    )
    with pytest.raises(ValueError):
        controller.start(request)
    assert not controller.is_running
    assert controller._request is None
    assert not (tmp_path / "draft.db").exists()
    controller.shutdown()


def test_subject_state_and_cancel_do_not_depend_on_current_task_policy():
    workspace = SimpleNamespace(
        _training_controller=SimpleNamespace(is_running=True, is_probing_environment=False),
        _program_mode_context="ground_robotics",
    )
    assert transition_blocker(workspace) == "learning_operation_active"


def test_classification_controls_release_reference_when_unbound_and_rebuild_after_deletion(qtbot, tmp_path):
    from PySide6.QtCore import QCoreApplication, QEvent
    from learning_data import ClassificationDraftStore, ImageClassDefinition
    from learning_workspace.classification_panel import ClassificationDatasetPanel
    from project_core import ArtifactStore

    panel = ClassificationDatasetPanel()
    qtbot.addWidget(panel)
    artifacts = ArtifactStore(tmp_path / "artifacts")
    with ClassificationDraftStore.create(tmp_path / "draft.sqlite3", draft_id="dataset:lifecycle", name="Lifecycle") as store:
        store.add_classes((ImageClassDefinition(class_id="class:object", name="Object", color="#123456"),),
                          expected_revision=store.revision)
        panel.bind(store, artifacts)
        clear_button = panel.clear_class_button
        assert clear_button is not None
        assert panel.class_button("class:object") is not None
        panel.bind(None, None)
        assert panel.clear_class_button is None
        assert panel.class_button("class:object") is None
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        panel.set_mode_editable(False)
        panel.set_mode_editable(True)
        panel.bind(store, artifacts)
        assert panel.clear_class_button is not None
        assert panel.clear_class_button is not clear_button
        assert panel.class_button("class:object") is not None
        panel.set_mode_editable(False)
        assert not panel.clear_class_button.isEnabled()
        panel.set_mode_editable(True)
        assert panel.clear_class_button.isEnabled()
        panel.bind(None, None)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        panel.set_mode_editable(False)
        panel.close()


def test_flowers_actions_project_their_own_task_across_opened_dataset_tasks(qtbot):
    from PySide6.QtGui import QAction

    panel = SimpleNamespace(set_program_mode=lambda mode: None, training_task_ref=DETECTION_TASK_REF)
    workspace = SimpleNamespace(
        training_panel=panel, _training_data_locked=lambda: False,
        _sync_canvas_annotation_actions=lambda **kwargs: project_actions(workspace, **kwargs), demo_dataset_action=QAction(),
        demo_training_suite_action=QAction(), tr=lambda value: value,
    )
    for task in (DETECTION_TASK_REF, INSTANCE_SEGMENTATION_TASK_REF, CLASSIFICATION_TASK_REF):
        panel.training_task_ref = task
        for mode in ("general", "gui_automation", "industrial", "uav", "general"):
            refresh(workspace, program_mode=mode)
            assert workspace.demo_dataset_action.isEnabled() == (mode == "general")
            assert workspace.demo_training_suite_action.isEnabled() == (mode == "general")
    workspace._training_data_locked = lambda: True
    refresh(workspace, program_mode="general")
    assert not workspace.demo_dataset_action.isEnabled()
    assert not workspace.demo_training_suite_action.isEnabled()


def test_unavailable_opened_task_does_not_block_new_dataset_wizard(qtbot):
    from PySide6.QtGui import QAction

    workspace = SimpleNamespace(
        training_panel=SimpleNamespace(set_program_mode=lambda mode: None,
                                       training_task_ref=CLASSIFICATION_TASK_REF),
        _training_data_locked=lambda: False,
        _sync_canvas_annotation_actions=lambda **kwargs: project_actions(workspace, **kwargs),
        new_dataset_action=QAction(), import_files_action=QAction(),
        tr=lambda value: value,
    )
    refresh(workspace, program_mode="uav")
    assert workspace.new_dataset_action.isEnabled()
    assert not workspace.import_files_action.isEnabled()
    assert "mission_classification_contract_missing" in workspace.import_files_action.toolTip()
    workspace._training_data_locked = lambda: True
    refresh(workspace, program_mode="uav")
    assert not workspace.new_dataset_action.isEnabled()


def test_failed_rollback_does_not_authorize_cached_learning_context():
    workspace = SimpleNamespace(
        _program_mode_context="general",
        _main_window=SimpleNamespace(program_mode_transition_service=SimpleNamespace(
            projection_error="program_mode_projection_restore_failed",
        )),
    )
    with pytest.raises(ValueError, match="program_mode_projection_restore_failed"):
        current_program_mode(workspace)
