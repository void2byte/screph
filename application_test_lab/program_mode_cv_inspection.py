"""Visible CV, task-catalog and Canvas inspection in the managed application."""

from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QScrollArea


def reveal(widget):
    """Scroll existing surfaces without changing their availability."""
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QScrollArea):
            parent.ensureWidgetVisible(widget)
        parent = parent.parentWidget()


def show_capture_tab(run, page):
    run.selector.showNormal()
    run.selector.raise_()
    run.selector.capture_dock.show()
    tabs = run.selector.capture_tabs
    index = tabs.indexOf(page)
    if index < 0:
        raise AssertionError("Requested real application tab is missing")
    QTest.mouseClick(tabs.tabBar(), Qt.MouseButton.LeftButton,
                     pos=tabs.tabBar().tabRect(index).center())


def inspect_popup(run, combo, name):
    reveal(combo)
    QTest.mouseClick(combo, Qt.MouseButton.LeftButton)
    yield run.wait(combo.view().isVisible, name + " choices opened")
    path = str(run.output / (name + ".png"))
    if not combo.view().window().grab().save(path):
        raise RuntimeError("Could not capture visible choices: " + name)
    QTest.keyClick(combo.view(), Qt.Key.Key_Escape)
    yield run.wait(lambda: not combo.view().isVisible(), name + " choices closed")
    return path


def prepare_cv_inspection(run):
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE

    tabs = run.selector.capture_tabs
    run.defer(tabs.setCurrentIndex, tabs.currentIndex())
    run.defer(run.selector.restoreGeometry, run.selector.saveGeometry())
    combo = run.panel.single_method_box
    selected = combo.currentData(MODE_KEY_ROLE)
    run.defer(lambda: combo.setCurrentIndex(combo.findData(selected, MODE_KEY_ROLE)))
    run.panel.mode_box.setCurrentIndex(run.panel.mode_box.findData("single_method", MODE_KEY_ROLE))
    target = combo.findData("OmniParser", MODE_KEY_ROLE)
    if target < 0:
        raise AssertionError("General UI contribution OmniParser is absent")
    combo.setCurrentIndex(target)
    # A non-default value makes a silent reset distinguishable from retention.
    confidence = run.panel.method_params_editor.parameter_widget("confidence")
    if confidence is None:
        raise AssertionError("OmniParser confidence control is absent")
    confidence.setValue(0.47)
    run.inspection_method_params = deepcopy(run.panel.method_params_editor.get_params())


def inspect_cv_mode(run, mode):
    from screen_selector.cv.panel.constants import (
        HEADER_ROLE, METHOD_UNAVAILABLE_ROLE, MODE_KEY_ROLE,
    )
    from screen_selector.cv.task_catalog.ui import CVTaskCatalogWidget
    from screen_selector.selector.application.creation_tools import CREATION_INTENT_CATALOG

    visit = mode + "-" + str(len(run.final_evidence.get("cv_surface_inspection", [])))
    show_capture_tab(run, run.selector.cv_panel_scroll)
    yield run.wait(run.panel.isVisible, "CV panel visible in " + mode)
    combo = run.panel.single_method_box
    available = {combo.itemData(i, MODE_KEY_ROLE) for i in range(combo.count())
                 if not combo.itemData(i, HEADER_ROLE) and not combo.itemData(i, METHOD_UNAVAILABLE_ROLE)}
    common = {"Edges", "Color", "Contours", "Text / OCR", "SAM-Mobile", "Target-Track-KLT"}
    run.check("Common image contributions " + mode, sorted(common), sorted(available),
              matches=common <= available)
    ui = {"OmniParser", "UI-Layout-Local", "Text Anchor Region"}
    expected_ui = ui if mode in {"general", "gui_automation"} else set()
    run.check("UI-only new image contributions " + mode, sorted(expected_ui), sorted(ui & available),
              matches=(ui & available) == expected_ui)
    run.check("Depth contribution " + mode, mode != "gui_automation", "Depth" in available,
              matches=("Depth" in available) == (mode != "gui_automation"))
    run.check("Unavailable selected image method retained " + mode, "OmniParser",
              combo.currentData(MODE_KEY_ROLE), matches=combo.currentData(MODE_KEY_ROLE) == "OmniParser")
    unavailable = bool(combo.currentData(METHOD_UNAVAILABLE_ROLE))
    run.check("Selected image method blocker " + mode, not bool(expected_ui), unavailable,
              matches=unavailable == (not bool(expected_ui)))
    selected_enabled = bool(combo.model().flags(combo.model().index(combo.currentIndex(), 0))
                            & Qt.ItemFlag.ItemIsEnabled)
    run.check("Selected image method row enabled " + mode, bool(expected_ui), selected_enabled,
              matches=selected_enabled == bool(expected_ui))
    run.check("Retained image method parameters " + mode, run.inspection_method_params,
              run.panel.method_params_editor.get_params(),
              matches=run.panel.method_params_editor.get_params() == run.inspection_method_params)
    reveal(combo)
    yield run.settle()
    method_screenshot = run.screenshot(visit + "-image-method")
    method_choices = yield from inspect_popup(run, combo, visit + "-image-choices")

    domains = {}
    for domain in ("gui_automation", "industrial", "uav"):
        workspace = getattr(run.panel, domain + "_cv_workspace")
        expected = mode == "general" or mode == domain
        run.check("Domain panel visibility " + mode + "/" + domain, expected, not workspace.isHidden(),
                  matches=(not workspace.isHidden()) == expected)
        snapshot = ""
        if expected:
            reveal(workspace)
            yield run.settle()
            run.check("Domain panel reachable " + mode + "/" + domain, True, workspace.isVisible(),
                      matches=workspace.isVisible())
            snapshot = run.screenshot(visit + "-domain-" + domain)
        domains[domain] = {"visible": not workspace.isHidden(), "screenshot": snapshot}

    tools = run.selector.tools_panel
    intents = {}
    for descriptor in CREATION_INTENT_CATALOG:
        action = tools.creation_intent_actions[descriptor.intent]
        expected = not descriptor.is_feature or mode in {"general", "gui_automation"}
        intents[descriptor.intent.value] = {"enabled": action.isEnabled(), "text": action.text()}
        run.check("Canvas creation intent " + mode + "/" + descriptor.intent.value,
                  expected, action.isEnabled(), matches=action.isEnabled() == expected)
    code = tools.recording_codegen_btn
    expected = mode in {"general", "gui_automation"}
    run.check("Windows UI recording entry " + mode, expected, not code.isHidden(),
              matches=(not code.isHidden()) == expected)
    intent_combo = tools.creation_intent_combo
    intent_screenshot = yield from inspect_popup(run, intent_combo, visit + "-canvas-intents")

    # Open the actual task dialog from the existing pipeline toolbar.
    run.panel.mode_box.setCurrentIndex(run.panel.mode_box.findData("pipeline_linear", MODE_KEY_ROLE))
    editor = run.panel.pipeline_editor
    reveal(editor.task_catalog_btn)
    yield run.settle()
    QTest.mouseClick(editor.task_catalog_btn, Qt.MouseButton.LeftButton)
    yield run.wait(lambda: getattr(editor, "_task_catalog_dialog", None) is not None,
                   "Task catalog opened in " + mode)
    dialog = editor._task_catalog_dialog
    run.defer(lambda: getattr(editor, "_task_catalog_dialog", None) and editor._task_catalog_dialog.close())
    widget = dialog.findChild(CVTaskCatalogWidget)
    tasks = {widget.task_box.itemData(i) for i in range(widget.task_box.count())}
    expected_tasks = {"cv.extract_text", "cv.segment_by_color", "cv.detect_edges_contours",
                      "cv.segment_foreground", "cv.analyze_shapes_layout"}
    if mode != "industrial":
        expected_tasks.add("cv.find_components")
    if mode in {"general", "gui_automation"}:
        expected_tasks.add("cv.map_ui_elements")
    run.check("Task catalog subject projection " + mode, sorted(expected_tasks), sorted(tasks),
              matches=tasks == expected_tasks)
    task_screenshot = str(run.output / (visit + "-task-catalog.png"))
    if not dialog.grab().save(task_screenshot):
        raise RuntimeError("Could not capture the actual task dialog")
    task_choices = yield from inspect_popup(run, widget.task_box, visit + "-task-choices")
    dialog.reject()
    yield run.wait(lambda: getattr(editor, "_task_catalog_dialog", None) is None,
                   "Task catalog closed in " + mode)
    run.panel.mode_box.setCurrentIndex(run.panel.mode_box.findData("single_method", MODE_KEY_ROLE))
    run.check("Retained image parameters after switching authoring views " + mode,
              run.inspection_method_params, run.panel.method_params_editor.get_params(),
              matches=run.panel.method_params_editor.get_params() == run.inspection_method_params)

    capture = run.selector.screen_capture_widget
    show_capture_tab(run, capture)
    yield run.wait(capture.isVisible, "Capture remains reachable in " + mode)
    sources = capture.controller.view.ui_manager.source_panel.source_type_combo
    source_ids = [sources.itemData(i) for i in range(sources.count())]
    expected_sources = ["screen", "camera", "media_files", "stream"]
    run.check("Capture sources remain common " + mode, expected_sources,
              source_ids, matches=source_ids == expected_sources)
    reveal(sources)
    capture_screenshot = run.screenshot(visit + "-capture")
    source_choices = yield from inspect_popup(run, sources, visit + "-capture-choices")
    run.final_evidence.setdefault("cv_surface_inspection", []).append({
        "mode": mode, "available_methods": sorted(available),
        "selected_method": combo.currentData(MODE_KEY_ROLE), "selected_unavailable": unavailable,
        "selected_method_params": deepcopy(run.panel.method_params_editor.get_params()),
        "method_screenshot": method_screenshot, "method_choices_screenshot": method_choices,
        "domains": domains, "canvas_intents": intents,
        "canvas_intents_screenshot": intent_screenshot,
        "tasks": sorted(tasks), "task_screenshot": task_screenshot,
        "task_choices_screenshot": task_choices,
        "capture_sources": source_ids, "capture_screenshot": capture_screenshot,
        "capture_choices_screenshot": source_choices,
    })
