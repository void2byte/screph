"""Bounded inspection of real Learning controls; no model or training execution."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QWizard

from learning_data import (
    CLASSIFICATION_TASK_REF, DETECTION_TASK_REF, INSTANCE_SEGMENTATION_TASK_REF,
)

from .program_mode_cv_inspection import reveal, show_capture_tab


# Acceptance inventory is intentionally independent of the projection policy.
CATALOG_MODELS = {
    CLASSIFICATION_TASK_REF: {
        "mobilenet_v3_small", "efficientnet_b0", "convnext_tiny", "efficientnet_v2_s",
        "resnet50", "resnet18", "swin_v2_t",
    },
    DETECTION_TASK_REF: {
        "fasterrcnn_mobilenet_v3_large_320_fpn", "fasterrcnn_resnet50_fpn_v2",
        "ssdlite320_mobilenet_v3_large", "retinanet_resnet50_fpn_v2",
        "fcos_resnet50_fpn", "yolo11n", "yolo11s", "yolo11m", "rtdetr-l",
    },
    INSTANCE_SEGMENTATION_TASK_REF: {
        "maskrcnn_resnet50_fpn", "maskrcnn_resnet50_fpn_v2", "yolo11n-seg", "yolo11s-seg",
    },
}


@dataclass
class LearningInspection:
    databases: dict[str, str]
    classification_architecture: str
    classification_revision: int
    classification_draft_id: str
    observations: int = 0


def _select_combo(combo, value):
    """Use keyboard selection on the public combo, including its real signals."""
    index = combo.findData(value)
    if index < 0:
        raise AssertionError("Inspection control does not contain " + str(value))
    if combo.currentData() == value:
        return
    reveal(combo)
    combo.setFocus()
    QTest.mouseClick(combo, Qt.MouseButton.LeftButton)
    view = combo.view()
    QTest.keyClick(view, Qt.Key.Key_Home)
    for _ in range(index):
        QTest.keyClick(view, Qt.Key.Key_Down)
    QTest.keyClick(view, Qt.Key.Key_Return)
    if combo.currentData() != value:
        raise AssertionError("Real combo selection did not select " + str(value))


def _restore_dataset(workspace, path):
    combo = workspace.dataset_panel.dataset_combo
    if workspace.current_store is not None and combo.findData(path) >= 0:
        _select_combo(combo, path)


def _close_catalog(selector):
    if selector._catalog_dialog is not None:
        selector._catalog_dialog.reject()


def _wizard():
    from learning_workspace.dataset_wizard import LearningDatasetWizard
    dialog = QApplication.activeModalWidget()
    return dialog if isinstance(dialog, LearningDatasetWizard) else None


def _close_wizard():
    dialog = _wizard()
    if dialog is not None:
        dialog.reject()


def _snapshot(run, widget, name):
    path = str(run.output / (name + ".png"))
    if not widget.isVisible() or not widget.grab().save(path):
        raise RuntimeError("Could not capture visible Learning surface: " + name)
    return path


def prepare_learning_inspection(run):
    """Call once after Flowers opens in General; creates only empty fixture drafts."""
    from learning_workspace.workflows.datasets import create_empty_dataset

    workspace = run.selector.learning_workspace
    store = workspace.current_store
    if store is None or workspace.training_panel.training_task_ref != CLASSIFICATION_TASK_REF:
        raise AssertionError("Learning inspection requires the opened Flowers classification draft")
    source = str(workspace._current_database_path)
    selector = workspace.training_panel.model_selector
    state = LearningInspection(
        {CLASSIFICATION_TASK_REF: source}, selector.architecture,
        store.revision, store.draft_id,
    )
    # Authorized setup uses the same canonical store owner as the New dataset wizard.
    for task, name in ((DETECTION_TASK_REF, "Mode inspection detection"),
                       (INSTANCE_SEGMENTATION_TASK_REF, "Mode inspection segmentation")):
        database, _, _, _ = create_empty_dataset(
            workspace, name=name, task_ref=task, class_names=("inspection object",),
        )
        state.databases[task] = database
    choices = workspace._discover_datasets()
    for panel in (workspace.classification_panel, workspace.detection_panel, workspace.segmentation_panel):
        panel.set_dataset_choices(choices, current_path=source)
    # Inspection may restore a catalog-only classification choice via the real catalog.
    # Restore its incidental favorite customization in this disposable lab session.
    favorites = set(selector._favorites)
    run.defer(setattr, selector, "_favorites", favorites)
    if selector._settings_manager is not None:
        key = "learning.training.additional_models"
        stored = selector._settings_manager.get_setting(key, [], expected_type=list)
        run.defer(selector._settings_manager.set_setting, key, stored)
    run.defer(_restore_dataset, workspace, source)
    run.defer(_close_catalog, selector)
    run.defer(_close_wizard)
    run.learning_inspection = state
    run.final_evidence["learning_inspection_setup"] = {
        "databases": dict(state.databases), "classification_architecture": selector.architecture,
        "classification_revision": store.revision, "empty_fixture_tasks": 2,
        "model_execution_requested": False,
    }


def _catalog_ids(dialog):
    result = []
    for index in range(dialog.tree.topLevelItemCount()):
        group = dialog.tree.topLevelItem(index)
        for child_index in range(group.childCount()):
            payload = group.child(child_index).data(0, Qt.ItemDataRole.UserRole)
            if isinstance(payload, tuple) and payload[0] == "model":
                result.append(str(payload[1]))
    return result


def _catalog_recommendations(dialog):
    from learning_workspace.training_model_selector import TRAINING_MODEL_RECOMMENDED_ROLE
    return [str(group.child(child_index).data(0, Qt.ItemDataRole.UserRole)[1])
            for group_index in range(dialog.tree.topLevelItemCount())
            for group in (dialog.tree.topLevelItem(group_index),)
            for child_index in range(group.childCount())
            if group.child(child_index).data(0, TRAINING_MODEL_RECOMMENDED_ROLE)]


def _restore_architecture(run, selector, architecture):
    if selector.architecture == architecture:
        return
    index = selector.model_combo.findData(architecture)
    if index >= 0:
        _select_combo(selector.model_combo, architecture)
        return
    # A task change selects its own default. Restore the original through the same
    # visible catalog a user would use; never write selector/model state directly.
    reveal(selector.catalog_button)
    QTest.mouseClick(selector.catalog_button, Qt.MouseButton.LeftButton)
    yield run.wait(lambda: selector._catalog_dialog is not None and selector._catalog_dialog.isVisible(),
                   "Classification restoration catalog opened")
    dialog = selector._catalog_dialog
    item = None
    for group_index in range(dialog.tree.topLevelItemCount()):
        group = dialog.tree.topLevelItem(group_index)
        for child_index in range(group.childCount()):
            child = group.child(child_index)
            if child.data(0, Qt.ItemDataRole.UserRole) == ("model", architecture):
                item = child
    if item is None:
        raise AssertionError("Original classification model is absent from restoration catalog")
    dialog.tree.scrollToItem(item)
    QTest.mouseClick(dialog.tree.viewport(), Qt.MouseButton.LeftButton,
                     pos=dialog.tree.visualItemRect(item).center())
    QTest.mouseClick(dialog.select_button, Qt.MouseButton.LeftButton)
    yield run.wait(lambda: selector._catalog_dialog is None, "Classification restoration catalog closed")


def inspect_learning_mode(run, mode):
    """Generator called in each mode observation; returns to Flowers and its model."""
    from training_experiments.model_catalog import training_models_for_task
    from training_experiments.training_mode_policy import TrainingModelExposure, training_mode_policy

    workspace = run.selector.learning_workspace
    state = run.learning_inspection
    state.observations += 1
    prefix = f"{mode}-{state.observations}-learning"
    show_capture_tab(run, workspace.learning_page)
    yield run.wait(workspace.learning_page.isVisible, "Real Learning tab visible in " + mode)
    panel = workspace.training_panel
    tabs = panel.workspace_tabs
    QTest.mouseClick(tabs.tabBar(), Qt.MouseButton.LeftButton,
                     pos=tabs.tabBar().tabRect(tabs.indexOf(panel.setup_scroll)).center())
    task_evidence = []
    for task_ref, database in state.databases.items():
        _select_combo(workspace.dataset_panel.dataset_combo, database)
        yield run.wait(lambda: str(workspace._current_database_path) == database
                       and panel.training_task_ref == task_ref,
                       "Actual dataset selection " + mode + "/" + task_ref)
        selector = panel.model_selector
        if task_ref == CLASSIFICATION_TASK_REF:
            yield from _restore_architecture(run, selector, state.classification_architecture)
        available = not (mode == "uav" and task_ref == CLASSIFICATION_TASK_REF)
        source_models = {item.architecture for item in training_models_for_task(task_ref)}
        run.check("Independent qualified catalog " + task_ref, sorted(CATALOG_MODELS[task_ref]),
                  sorted(source_models), matches=source_models == CATALOG_MODELS[task_ref])
        policy = training_mode_policy(mode).task_policy(task_ref)
        short_models = [selector.model_combo.itemData(i) for i in range(selector.model_combo.count())]
        expected_short = [item.architecture for item in training_models_for_task(task_ref)
                          if item.group_id == selector.group_combo.currentData()
                          and (item.architecture == selector.architecture
                               or policy.model_policy(item.architecture).exposure is TrainingModelExposure.FEATURED
                               or (policy.model_policy(item.architecture).exposure is TrainingModelExposure.CATALOG
                                   and item.architecture in selector._favorites))]
        run.check("Visible featured model choices " + mode + "/" + task_ref,
                  expected_short, short_models, matches=short_models == expected_short)
        reveal(selector)
        yield run.settle()
        run.check("Learning model controls reachable " + mode + "/" + task_ref,
                  True, selector.catalog_button.isVisible(), matches=selector.catalog_button.isVisible())
        surface = _snapshot(run, run.selector, prefix + "-" + task_ref.split(".")[0] + "-controls")
        QTest.mouseClick(selector.catalog_button, Qt.MouseButton.LeftButton)
        yield run.wait(lambda: selector._catalog_dialog is not None and selector._catalog_dialog.isVisible(),
                       "Actual full Learning catalog " + mode + "/" + task_ref)
        dialog = selector._catalog_dialog
        actual_full = set(_catalog_ids(dialog))
        expected_full = CATALOG_MODELS[task_ref] if available else set()
        run.check("Full model inventory " + mode + "/" + task_ref,
                  sorted(expected_full), sorted(actual_full), matches=actual_full == expected_full)
        recommended = _catalog_recommendations(dialog)
        expected_recommended = [policy.default_model_architecture] if available else []
        run.check("Full catalog recommendation matches current mode " + mode + "/" + task_ref,
                  expected_recommended, recommended, matches=recommended == expected_recommended)
        reason = dialog.availability_label.text()
        if not available:
            run.check("Unavailable classifier reason and recovery visible " + mode,
                      "mission_classification_contract_missing with General and alternative task recovery",
                      {"reason": reason, "visible": dialog.availability_label.isVisible()},
                      matches=(dialog.availability_label.isVisible() and bool(reason)
                               and dialog.availability_label.property("reasonCode") == "mission_classification_contract_missing"
                               and "General" in reason))
            run.check("Unavailable classifier preserved " + mode, state.classification_architecture,
                      selector.architecture, matches=selector.architecture == state.classification_architecture)
            run.check("Unavailable classifier new training disabled " + mode, False,
                      panel.start_button.isEnabled(), matches=not panel.start_button.isEnabled())
            run.check("Unavailable classifier annotation disabled " + mode, False,
                      workspace.classification_panel.add_class_button.isEnabled(),
                      matches=not workspace.classification_panel.add_class_button.isEnabled())
        catalog_screenshot = _snapshot(run, dialog, prefix + "-" + task_ref.split(".")[0] + "-catalog")
        button_box = dialog.findChild(QDialogButtonBox)
        QTest.mouseClick(button_box.button(QDialogButtonBox.StandardButton.Close), Qt.MouseButton.LeftButton)
        yield run.wait(lambda: selector._catalog_dialog is None, "Actual full Learning catalog closed")
        actions = {name: {"enabled": getattr(workspace, name).isEnabled(),
                          "visible": getattr(workspace, name).isVisible(),
                          "tooltip": getattr(workspace, name).toolTip()}
                   for name in ("new_dataset_action", "demo_dataset_action", "demo_training_suite_action",
                                "training_environment_menu_action", "import_files_action", "import_folder_action")}
        run.check("New dataset remains available " + mode + "/" + task_ref, True,
                  workspace.new_dataset_action.isEnabled(), matches=workspace.new_dataset_action.isEnabled())
        expected_demo = mode == "general"
        run.check("Demo action mode gate " + mode + "/" + task_ref, expected_demo,
                  workspace.demo_dataset_action.isEnabled(),
                  matches=workspace.demo_dataset_action.isEnabled() == expected_demo)
        suite = workspace.demo_training_suite_action
        expected_suite = expected_demo and suite.isVisible()
        run.check("Demo training suite mode and presentation gate " + mode + "/" + task_ref,
                  expected_suite, suite.isEnabled(), matches=suite.isEnabled() == expected_suite)
        expected_import = available and not workspace._training_data_locked()
        for name in ("import_files_action", "import_folder_action",
                     "add_data_files_menu_action", "add_data_folder_menu_action"):
            action = getattr(workspace, name)
            expected_enabled = expected_import and action.isVisible()
            run.check("Current draft import action " + mode + "/" + task_ref + "/" + name,
                      expected_enabled, action.isEnabled(), matches=action.isEnabled() == expected_enabled)
        task_evidence.append({
            "task_ref": task_ref, "database": database, "architecture": selector.architecture,
            "group_choices": [selector.group_combo.itemData(i) for i in range(selector.group_combo.count())],
            "featured_choices": short_models, "full_catalog": sorted(actual_full), "full_count": len(actual_full),
            "recommended_architectures": recommended,
            "unavailable_reason": reason, "actions": actions,
            "start_enabled": panel.start_button.isEnabled(), "stop_enabled": panel.cancel_button.isEnabled(),
            "resume_enabled": panel.resume_button.isEnabled(), "readiness": panel.readiness_label.text(),
            "controls_screenshot": surface, "catalog_screenshot": catalog_screenshot,
        })

    _select_combo(workspace.dataset_panel.dataset_combo, state.databases[CLASSIFICATION_TASK_REF])
    yield run.wait(lambda: panel.training_task_ref == CLASSIFICATION_TASK_REF, "Flowers selected again")
    yield from _restore_architecture(run, panel.model_selector, state.classification_architecture)
    run.check("Flowers draft and configured model preserved " + mode,
              (state.classification_draft_id, state.classification_revision, state.classification_architecture),
              (workspace.current_store.draft_id, workspace.current_store.revision, panel.model_selector.architecture),
              matches=(workspace.current_store.draft_id == state.classification_draft_id
                       and workspace.current_store.revision == state.classification_revision
                       and panel.model_selector.architecture == state.classification_architecture))
    new_dataset_button = workspace.workspace_toolbar.widgetForAction(workspace.new_dataset_action)
    reveal(new_dataset_button)
    QTimer.singleShot(0, lambda: QTest.mouseClick(new_dataset_button, Qt.MouseButton.LeftButton))
    yield run.wait(lambda: _wizard() is not None, "Real New dataset wizard opened in " + mode)
    wizard = _wizard()
    task_buttons = {task: {"enabled": button.isEnabled(), "visible": button.isVisible(), "text": button.text()}
                    for task, button in wizard.goal_page.task_buttons.items()}
    expected_enabled = {task for task in CATALOG_MODELS
                        if not (mode == "uav" and task == CLASSIFICATION_TASK_REF)}
    actual_enabled = {task for task, info in task_buttons.items() if info["enabled"]}
    run.check("New dataset task buttons " + mode, sorted(expected_enabled), sorted(actual_enabled),
              matches=actual_enabled == expected_enabled and all(info["visible"] for info in task_buttons.values()))
    wizard_screenshot = _snapshot(run, wizard, prefix + "-new-dataset")
    QTest.mouseClick(wizard.button(QWizard.WizardButton.CancelButton), Qt.MouseButton.LeftButton)
    yield run.wait(lambda: _wizard() is None, "Real New dataset wizard closed in " + mode)
    controller = workspace._training_controller
    run.check("Inspection starts no ML execution " + mode, False,
              controller.is_running or controller.is_probing_environment,
              matches=not controller.is_running and not controller.is_probing_environment)
    evidence = {"mode": mode, "observation": state.observations, "tasks": task_evidence,
                "wizard_tasks": task_buttons, "wizard_enabled_count": len(actual_enabled),
                "wizard_screenshot": wizard_screenshot, "returned_to_classification": True,
                "model_execution_requested": False}
    run.final_evidence.setdefault("learning_surface_inspection", []).append(evidence)
    return evidence
