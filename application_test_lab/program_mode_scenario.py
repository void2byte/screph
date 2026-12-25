"""Whole-program projection through the normal settings buttons, without jobs."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from .journeys.base import LiveJourneyExecution


SCENARIO_ID = "app.program-mode.projection"


def create(context, parameters=None, parent=None):
    return LiveJourneyExecution(
        context, scenario_id=SCENARIO_ID, parameters=parameters or {},
        journey=_journey, parent=parent, prepare=False, manage_canvas=False,
    )


def _click_mode(run, mode):
    button = run.mode_tab._mode_buttons[mode]
    run.settings_page.scroll.ensureWidgetVisible(button)
    run.main.showNormal()
    run.main.raise_()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)


def _save_dialog(run):
    from screen_selector.selector.ui.dialogs.save_settings_dialog import SaveSettingsDialog

    dialog = QApplication.activeModalWidget()
    return dialog if isinstance(dialog, SaveSettingsDialog) else None


def _cv_catalogs(run, mode):
    from screen_selector.cv.panel.constants import (
        HEADER_ROLE, METHOD_UNAVAILABLE_ROLE, MODE_KEY_ROLE, UI_MODE_NO_PROCESSING,
    )
    from screen_selector.cv.panel.method_catalog import available_single_method_keys

    evidence = []
    for index, panel in enumerate(run.selector.findChildren(type(run.panel))):
        expected = set(available_single_method_keys(panel))
        combo = panel.single_method_box
        actual = {
            combo.itemData(i, MODE_KEY_ROLE) for i in range(combo.count())
            if not combo.itemData(i, HEADER_ROLE)
            and not combo.itemData(i, METHOD_UNAVAILABLE_ROLE)
        }
        # "No processing" is the picker's mode entry, not a catalog operation.
        offers_mode = bool(getattr(combo, "allows_no_processing", False))
        run.check(f"CV picker mode entry {mode}/{index}", offers_mode, UI_MODE_NO_PROCESSING in actual,
                  matches=(UI_MODE_NO_PROCESSING in actual) == offers_mode)
        actual.discard(UI_MODE_NO_PROCESSING)
        run.check(f"CV catalog {mode}/{index}", sorted(expected), sorted(actual),
                  matches=actual == expected)
        evidence.append({"panel": index, "role": str(panel.execution_context.role),
                         "methods": sorted(actual)})
    run.check("Live CV panels observed " + mode, "at least primary panel", len(evidence),
              matches=bool(evidence))
    return evidence


def _learning_catalog_ids(dialog):
    tree = dialog.tree
    return [tree.topLevelItem(group).child(model).data(0, Qt.ItemDataRole.UserRole)[1]
            for group in range(tree.topLevelItemCount())
            for model in range(tree.topLevelItem(group).childCount())]


def _close_learning_catalog(selector):
    dialog = selector._catalog_dialog
    if dialog is not None:
        dialog.reject()


def _restore_language(page, language):
    page.language_combo.setCurrentIndex(page.language_combo.findData(language))


def _visual_checks(run):
    page = run.settings_page
    original_theme = page.theme_combo.currentIndex()
    original_language = page.language_combo.currentData()
    original_size = run.main.size()
    run.defer(run.main.resize, original_size)
    run.defer(_restore_language, page, original_language)
    run.defer(page.theme_combo.setCurrentIndex, original_theme)
    run.audit.watch("language", lambda: page.language_combo.currentData())
    run.audit.watch("theme", lambda: page.theme_combo.currentIndex())
    evidence = []
    for theme, language in (("light", "ru_RU"), ("dark", "en_US")):
        page.theme_combo.setCurrentIndex(page._theme_index_for_mode(theme))
        language_index = page.language_combo.findData(language)
        if language_index < 0:
            raise RuntimeError("Supported language choice absent: " + language)
        page.language_combo.setCurrentIndex(language_index)
        yield run.settle(0.3)
        run.main.resize(run.main.minimumSizeHint().expandedTo(run.main.minimumSize()))
        page.scroll.ensureWidgetVisible(run.mode_tab)
        yield run.settle()
        settings_image = str(run.output / (theme + "-settings-minimum.png"))
        if not run.main.grab().save(settings_image):
            raise RuntimeError("Could not capture minimum-size settings")
        QTimer.singleShot(0, run.selector.action_handler.open_save_settings)
        yield run.wait(lambda: _save_dialog(run) is not None, "Visual save dialog " + theme)
        dialog = _save_dialog(run)
        dialog.resize(dialog.minimumSizeHint().expandedTo(dialog.minimumSize()))
        yield run.settle()
        controls = {}
        for name in ("target_combo", "apply_button", "cancel_button"):
            control = getattr(dialog, name)
            rectangle = control.rect().translated(control.mapTo(dialog, control.rect().topLeft()))
            controls[name] = {"rect": rectangle.getRect(), "visible": control.isVisible(),
                              "enabled": control.isEnabled()}
            run.check("Minimum save control " + theme + "/" + name, "visible within dialog",
                      controls[name], matches=control.isVisible() and dialog.rect().contains(rectangle))
        screenshot = str(run.output / (theme + "-save-minimum.png"))
        if not dialog.grab().save(screenshot):
            raise RuntimeError("Could not capture minimum-size save dialog")
        evidence.append({"theme": theme, "language": page.language_combo.currentData(),
                         "settings_size": run.main.size().toTuple(),
                         "save_size": dialog.size().toTuple(), "controls": controls,
                         "apply_text": dialog.apply_button.text(), "screenshot": screenshot,
                         "settings_screenshot": settings_image})
        QTest.mouseClick(dialog.cancel_button, Qt.MouseButton.LeftButton)
        yield run.wait(lambda: _save_dialog(run) is None, "Visual save dialog closed " + theme)
    run.final_evidence["visual_checks"] = evidence


def _journey(run):
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE, get_current_algo_ui_mode
    from screen_selector.cv.pipeline.models import pipeline_spec_semantic_digest
    from screen_selector.selector.application.save_profile_service import (
        iter_save_target_descriptors, save_profile_to_dict,
    )
    from training_experiments.model_catalog import training_models_for_task
    from training_experiments.training_mode_policy import TrainingModelExposure, training_mode_policy

    run.main = run.context.application.main_window
    from .program_mode_dialogs import ProgramModeDialogLeases

    run.mode_dialog_leases = ProgramModeDialogLeases(run)
    old_row = run.main.nav_list.currentRow()
    old_visible = run.main.isVisible()
    run.defer(run.main.setVisible, old_visible)
    run.defer(run.main.nav_list.setCurrentRow, old_row)
    run.main.showNormal()
    settings_index = next(i for i, spec in enumerate(run.main._page_specs)
                          if spec["attr"] == "settings_tab")
    settings_row = next(i for i, (_item, index) in enumerate(run.main._nav_items)
                        if index == settings_index)
    item = run.main.nav_list.item(settings_row)
    run.main.nav_list.scrollToItem(item)
    QTest.mouseClick(run.main.nav_list.viewport(), Qt.MouseButton.LeftButton,
                     pos=run.main.nav_list.visualItemRect(item).center())
    yield run.wait(lambda: getattr(run.main, "settings_tab", None) is not None,
                   "General settings page opened")
    run.settings_page = run.main.settings_tab
    run.mode_tab = run.settings_page.program_mode_tab
    QTest.mouseClick(run.mode_tab.refresh_status_button, Qt.MouseButton.LeftButton)
    original_mode = run.selector.action_handler._current_program_mode()
    run.audit.watch("program_mode", run.selector.action_handler._current_program_mode)
    run.defer(_click_mode, run, original_mode)
    original_profile = run.selector.action_handler.get_save_profile()
    run.audit.watch("save_profile", lambda: save_profile_to_dict(run.selector.action_handler.get_save_profile()))
    run.defer(run.selector.action_handler.set_save_profile, original_profile)
    _click_mode(run, "general")
    yield run.settle()

    # Select the same real authoring controls used by a person. No CV/model
    # execution is requested; no machine or project mode is assigned directly.
    editor = run.panel.pipeline_linear_editor
    original_spec = editor.get_spec()
    run.audit.watch("pipeline_draft", lambda: pipeline_spec_semantic_digest(editor.get_spec()))
    run.defer(editor.set_spec, original_spec, silent=True)
    for checkbox in (run.panel.auto_recalculate_result_chk, run.panel.auto_apply_future_chk):
        run.preserve_check(checkbox, False)
    old_ui_mode = get_current_algo_ui_mode(run.panel)
    run.defer(run.panel.mode_box.setCurrentIndex, run.panel.mode_box.currentIndex())
    pipeline_index = run.panel.mode_box.findData("pipeline_linear", MODE_KEY_ROLE)
    if pipeline_index < 0:
        raise RuntimeError("Linear pipeline authoring control is absent")
    run.panel.mode_box.setCurrentIndex(pipeline_index)
    preset_index = next((i for i in range(editor.preset_box.count())
                         if (editor.preset_box.itemData(i) or {}).get("name") == "Edges → Contours"), -1)
    if preset_index < 0:
        raise RuntimeError("Built-in General pipeline preset is absent")
    editor.preset_box.setCurrentIndex(preset_index)
    yield run.settle()
    retained_draft = pipeline_spec_semantic_digest(editor.get_spec())
    run.check("Configured draft exists", "two steps", len(editor.get_spec().steps),
              matches=len(editor.get_spec().steps) == 2)

    learning = run.selector.learning_workspace
    if learning.current_store is not None:
        raise RuntimeError("This qualification requires a fresh isolated Learning workspace")
    run.audit.watch("learning_store_open", lambda: learning.current_store is not None)
    learning.demo_dataset_action.trigger()
    yield run.wait(lambda: learning.current_store is not None, "Bundled dataset opened", 30)
    run.defer(learning._close_store)
    model_selector = learning.training_panel.model_selector
    run.defer(_close_learning_catalog, model_selector)
    architecture = model_selector.architecture
    if not architecture:
        raise RuntimeError("Learning model selection is unresolved")

    QTimer.singleShot(0, run.selector.action_handler.open_save_settings)
    yield run.wait(lambda: _save_dialog(run) is not None, "General save profile opened")
    dialog = _save_dialog(run)
    run.defer(dialog.reject)
    pyag_index = dialog.target_combo.findData("pyautogui")
    run.check("General GUI consumer", "PyAutoGUI choice", pyag_index, matches=pyag_index >= 0)
    dialog.target_combo.setCurrentIndex(pyag_index)
    QTest.mouseClick(dialog.apply_button, Qt.MouseButton.LeftButton)
    yield run.wait(lambda: _save_dialog(run) is None, "General consumer preference applied")
    retained_profile = save_profile_to_dict(run.selector.action_handler.get_save_profile())

    inspect_surfaces = bool(run.parameters.get("inspect_surfaces", False))
    if inspect_surfaces:
        from .program_mode_cv_inspection import prepare_cv_inspection
        from .program_mode_learning_inspection import prepare_learning_inspection

        prepare_cv_inspection(run)
        prepare_learning_inspection(run)

    evidence = []
    for mode in ("general", "gui_automation", "industrial", "uav", "general"):
        _click_mode(run, mode)
        yield run.settle(0.2)
        runtime = run.selector.program_mode_transition_service.publish_current_state().program_runtime
        run.check("Whole-program alignment " + mode, mode, runtime.get("program_mode"),
                  matches=runtime.get("aligned") and runtime.get("program_mode") == mode)
        run.check("Mode indicator " + mode, mode, run.selector.program_mode_combo.currentData(),
                  matches=run.selector.program_mode_combo.currentData() == mode)
        run.check("Retained pipeline draft " + mode, retained_draft,
                  pipeline_spec_semantic_digest(editor.get_spec()),
                  matches=pipeline_spec_semantic_digest(editor.get_spec()) == retained_draft)
        run.check("Retained Learning model " + mode, architecture, model_selector.architecture,
                  matches=model_selector.architecture == architecture)
        run.check("Learning mode " + mode, mode, learning.training_panel._program_mode,
                  matches=learning.training_panel._program_mode == mode)
        revision = run.selector.program_mode_transition_service.projection_revision
        run.check("Learning projection revision " + mode, revision,
                  learning._program_mode_projection_revision,
                  matches=learning._program_mode_projection_revision == revision)
        policy = training_mode_policy(mode)
        model_policy = policy.task_policy(model_selector.task_ref)
        expected_models = [
            item.architecture for item in training_models_for_task(model_selector.task_ref)
            if item.group_id == model_selector.group_combo.currentData()
            and (item.architecture == architecture
                 or model_policy.model_policy(item.architecture).exposure is TrainingModelExposure.FEATURED
                 or (model_policy.model_policy(item.architecture).exposure is TrainingModelExposure.CATALOG
                     and item.architecture in model_selector._favorites))
        ]
        actual_models = [model_selector.model_combo.itemData(i)
                         for i in range(model_selector.model_combo.count())]
        run.check("Learning model catalog " + mode, expected_models, actual_models,
                  matches=actual_models == expected_models)
        cv_catalogs = _cv_catalogs(run, mode)
        QTest.mouseClick(model_selector.catalog_button, Qt.MouseButton.LeftButton)
        yield run.wait(lambda: model_selector._catalog_dialog is not None
                       and model_selector._catalog_dialog.isVisible(),
                       "Learning full catalog opened in " + mode)
        catalog_dialog = model_selector._catalog_dialog
        expected_full_models = sorted(
            item.architecture for item in training_models_for_task(model_selector.task_ref)
            if model_policy.model_policy(item.architecture).exposure is not TrainingModelExposure.UNAVAILABLE
        )
        actual_full_models = sorted(_learning_catalog_ids(catalog_dialog))
        run.check("Learning full model catalog " + mode, expected_full_models, actual_full_models,
                  matches=actual_full_models == expected_full_models)
        learning_screenshot = str(run.output / (mode + "-learning-" + str(len(evidence)) + ".png"))
        if not catalog_dialog.grab().save(learning_screenshot):
            raise RuntimeError("Could not capture Learning catalog")
        catalog_dialog.reject()
        yield run.wait(lambda: model_selector._catalog_dialog is None,
                       "Learning full catalog closed in " + mode)
        run.check("Retained save preferences " + mode, retained_profile,
                  save_profile_to_dict(run.selector.action_handler.get_save_profile()),
                  matches=save_profile_to_dict(run.selector.action_handler.get_save_profile()) == retained_profile)
        QTimer.singleShot(0, run.selector.action_handler.open_save_settings)
        yield run.wait(lambda: _save_dialog(run) is not None, "Save profile opened in " + mode)
        dialog = _save_dialog(run)
        actual_targets = [dialog.target_combo.itemData(i) for i in range(dialog.target_combo.count())]
        expected_targets = [item.id for item in iter_save_target_descriptors(mode)]
        run.check("Consumer catalog " + mode, expected_targets, actual_targets,
                  matches=actual_targets == expected_targets)
        consumer_screenshot = str(run.output / (mode + "-consumers-" + str(len(evidence)) + ".png"))
        if not dialog.grab().save(consumer_screenshot):
            raise RuntimeError("Could not capture project consumer dialog")
        QTest.mouseClick(dialog.cancel_button, Qt.MouseButton.LeftButton)
        yield run.wait(lambda: _save_dialog(run) is None, "Save profile closed in " + mode)
        evidence.append({
            "mode": mode, "aligned": runtime["aligned"],
            "projection_revision": run.selector.program_mode_transition_service.projection_revision,
            "consumers": actual_targets, "learning_policy": policy.canonical_digest,
            "architecture": architecture, "pipeline_digest": retained_draft,
            "learning_model_choices": actual_models,
            "learning_full_catalog": actual_full_models, "cv_catalogs": cv_catalogs,
            "learning_screenshot": learning_screenshot, "consumer_screenshot": consumer_screenshot,
            "screenshot": run.screenshot(mode + "-" + str(len(evidence))),
        })
        if inspect_surfaces:
            from .program_mode_cv_inspection import inspect_cv_mode
            from .program_mode_learning_inspection import inspect_learning_mode
            from .program_mode_sequence_inspection import inspect_sequence_mode

            yield from inspect_cv_mode(run, mode)
            yield from inspect_sequence_mode(run, mode)
            yield from inspect_learning_mode(run, mode)

    yield from _visual_checks(run)
    ground = run.mode_tab._mode_buttons["ground_robotics"]
    run.check("Ground Robotics remains deferred", False, ground.isEnabled(), matches=not ground.isEnabled())
    before_mode = run.selector.action_handler._current_program_mode()
    QTest.mouseClick(ground, Qt.MouseButton.LeftButton)
    yield run.settle()
    run.check("Deferred button does not change mode", before_mode,
              run.selector.action_handler._current_program_mode(),
              matches=run.selector.action_handler._current_program_mode() == before_mode)
    run.main.close()
    yield run.wait(lambda: not run.main.isVisible(), "Settings hidden while Selector remains open")
    run.context.application.tray_app._actions["settings"].trigger()
    yield run.wait(run.main.isVisible, "Settings reopened through tray")
    run.check("Reopened mode owner", "same Selector coordinator",
              run.mode_tab._active_element_selector() is run.selector,
              matches=run.mode_tab._active_element_selector() is run.selector)
    run.final_evidence.update(modes=evidence, original_ui_mode=old_ui_mode,
                              deferred_mode_checked=True, settings_reopened=True,
                              model_execution_requested=False)
