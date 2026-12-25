"""Choose an existing CV Python through the real settings page and launch its worker."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton
from shiboken6 import isValid

from .base import PrerequisiteUnavailable


def existing_python(ex):
    from gui.runtime_python_environment_dialog import RuntimePythonEnvironmentDialog
    from runtime.dependencies import RuntimeDependencyService
    from runtime.qt_jobs import QtJobController
    from screen_selector.cv.programmable.code_process import execute_code
    from screen_selector.cv.programmable.runtime_selection import selected_cv_python
    from settings_modules.settings_manager import SettingsManager

    main = ex.context.application.main_window
    settings = ex.selector.settings_manager
    config_root = Path(os.environ["SCREPH_CONFIG_DIR"]).resolve()
    settings_path = Path(settings.settings_path).resolve()
    if main.settings_manager is not settings or not settings_path.is_relative_to(config_root):
        raise AssertionError("Runtime scenario requires the shared isolated settings owner")
    ex.preserve_setting("runtime_dependencies.components", settings.get_setting("runtime_dependencies.components"))
    visible, page_index = main.isVisible(), main.pages.currentIndex()
    ex.defer(main.setVisible, visible)
    ex.defer(main._select_page_index, page_index)
    main.show()
    main.open_runtime_dependencies_settings("cv.runtime")
    page = main.runtime_dependencies_tab
    yield ex.wait(lambda: not page._status_job.is_running, "Initial runtime inspection completed", seconds=180)
    choose = page.findChild(QPushButton, "runtimePythonChoose_cv.runtime")
    if choose is None or not choose.isEnabled():
        raise AssertionError("CV Python selection is unavailable in the real settings page")
    QTest.mouseClick(choose, Qt.MouseButton.LeftButton)
    dialog = next((item for item in page.findChildren(RuntimePythonEnvironmentDialog) if item.isVisible()), None)
    if dialog is None:
        raise AssertionError("Python chooser did not open")
    ex.defer(lambda: dialog.close() if isValid(dialog) else None)
    yield ex.wait(lambda: not dialog._job.is_running, "Existing Python candidates inspected", seconds=180)
    candidates = list(dialog._candidates)
    valid_rows = [row for row, result in enumerate(candidates) if result.is_valid]
    if not valid_rows:
        raise PrerequisiteUnavailable("No existing Python satisfies the CV component; packages were not installed")
    row = valid_rows[0]
    chosen = candidates[row]
    item = dialog.candidates_table.item(row, 0)
    QTest.mouseClick(dialog.candidates_table.viewport(), Qt.MouseButton.LeftButton,
                     pos=dialog.candidates_table.visualItemRect(item).center())
    ex.check("Existing candidate shows its exact path, version and suitability", chosen.path,
             {"path": item.text(), "version": chosen.version, "status": chosen.status},
             matches=item.text() == chosen.path and bool(chosen.version) and dialog.select_button.isEnabled())
    if ex.parameters.get("screenshots", True):
        image = ex.output / "existing-python-selection.png"
        if not dialog.grab().save(str(image)):
            raise AssertionError("Cannot save the Python chooser screenshot")
        ex.final_evidence["chooser_screenshot"] = str(image)
    QTest.mouseClick(dialog.select_button, Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: not page._status_job.is_running, "Selected Python readiness refreshed", seconds=180)
    policy = page._service.load_policy()["cv.runtime"]
    ex.check("Selection pins the existing interpreter in the current settings contract", chosen.path, policy,
             matches=policy["selected_source"] == "custom" and policy["custom_path"] == chosen.path)
    if not settings.save_settings():
        raise AssertionError("Cannot persist the selected Python")
    reloaded = SettingsManager(str(settings_path))
    command = RuntimeDependencyService(settings_manager=reloaded).python_command_for_component("cv.runtime")
    ex.check("A fresh settings owner restores the exact Python choice", [chosen.path], command,
             matches=command == [chosen.path])
    executable = selected_cv_python(panel=ex.panel)
    results = []
    job = QtJobController(ex)
    job.finished.connect(results.append)
    ex.defer(job.shutdown)

    def run_worker(_request, token):
        token.checkpoint()
        return execute_code(
            "import sys\ndef process(inputs):\n    return {'python': sys.executable, 'prefix': sys.prefix}\n",
            {}, python_executable=executable, timeout_seconds=15.0, memory_limit_mb=4096,
            cancel_requested=lambda: token.is_cancelled,
        )

    job.start("verify_selected_existing_python", run_worker)
    yield ex.wait(lambda: bool(results) and not job.is_running, "The selected CV worker returned", seconds=30)
    result = results[0]
    if not result.ok:
        raise AssertionError(result.error.message if result.error else "Selected CV worker failed")
    actual = result.value["python"]
    ex.check("The actual CV worker used the selected interpreter", chosen.path, result.value,
             matches=os.path.normcase(os.path.abspath(actual)) == os.path.normcase(os.path.abspath(chosen.path)))
    ex.final_evidence.update(
        selected_python=chosen.path, python_version=chosen.version,
        worker=result.value, candidate_count=len(candidates),
        qualification="Existing Windows environment: real settings chooser, persisted choice and actual CV worker; no package changes",
    )
