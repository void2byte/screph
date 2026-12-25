"""Exercise the actual Industrial menu and common process owner in the live Lab."""
import json
from pathlib import Path
from hashlib import sha256

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QFileDialog
from shiboken6 import isValid

from application_test_lab.journeys.generated_code_runtime import _plain
from application_test_lab.runtime_cleanup import RuntimeWindowCleanup, register_runtime_cleanup
from application_test_lab.ros_film.workflow_actions import NativeQtActions, NativePanelFocus
from .demo import begin, finish
from .screenshots import capture


class OwnedWorkbench:
    def __init__(self, window):
        self.cleanup = RuntimeWindowCleanup(window)

    def cleanup_ready(self):
        return self.cleanup.settled()

    def cleanup_evidence(self):
        return self.cleanup.evidence()


def picker(ex, manifest):
    previous = QApplication.testAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, True)
    ex.defer(QApplication.setAttribute, Qt.ApplicationAttribute.AA_DontUseNativeDialogs, previous)
    timer = QTimer(ex)
    timer.setInterval(100)
    def choose():
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, QFileDialog):
            dialog.setDirectory(str(manifest.parent))
            dialog.selectFile(str(manifest))
            dialog.accept()
    timer.timeout.connect(choose)
    timer.start()
    ex.defer(timer.stop)
    return timer


def menu_action(ex, actions, action):
    selector = ex.selector
    menu = selector._selector_file_menu
    if not action.isVisible() or not action.isEnabled():
        raise AssertionError("The Industrial menu action is unavailable")
    if hasattr(ex, "recording"):
        ex.set_host(selector)
    yield from actions.click(selector.menuBar(),
                             position=lambda: selector.menuBar().actionGeometry(menu.menuAction()).center())
    yield ex.wait(menu.isVisible, "File menu is visible", 5)
    yield from actions.click(menu, position=lambda: menu.actionGeometry(action).center())


def payload(window):
    state = window.controller.refresh_state()
    return _plain(state.control_snapshot.state) if state.control_snapshot is not None else {}


def package_processes(cwd):
    import os
    import psutil
    found = []
    for process in psutil.Process(os.getpid()).children(recursive=True):
        try:
            if Path(process.cwd()).resolve() == Path(cwd).resolve():
                found.append(process.pid)
        except (psutil.Error, OSError):
            continue
    return sorted(found)


def capture_child_started(cwd):
    import os
    import psutil
    for process in psutil.Process(os.getpid()).children(recursive=True):
        try:
            if Path(process.cwd()).resolve() == Path(cwd).resolve() and "cncvision.batch_capture" in process.cmdline():
                return True
        except (psutil.Error, OSError):
            pass
    return False


def workflow(ex, workspace, recording):
    from ide_interaction.codegen.industrial_package import inspect_industrial_package
    from ide_interaction.codegen.runtime_target import FINAL_CODE_TARGET_ID, FINAL_CODE_RECEIPT_CHANNEL
    from screen_selector.selector.application.industrial_program_service import SETTING, require_industrial

    original = workspace / "industrial-program.json"
    package = inspect_industrial_package(original)
    fixture = ex.output / "industrial-input"
    fixture.mkdir()
    for name, content in package.files.items():
        destination = fixture / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
    # Literal demo configuration only; all executable/resource bytes remain
    # exactly those written by the embedded Code agent.
    document = json.loads(original.read_text(encoding="utf-8"))
    document["arguments"] = [*package.arguments, "--demo-batch"]
    manifest = fixture / "industrial-demo.json"
    manifest.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
    inspect_industrial_package(manifest)
    ex.preserve_setting(SETTING, "")
    selector = ex.selector
    ex.panel_focus = NativePanelFocus(ex)
    actions = ex.presentation if hasattr(ex, "recording") else NativeQtActions(ex)
    combo = selector.program_mode_combo
    previous_mode = combo.currentData()
    if previous_mode != "general":
        yield from actions.choose(combo, "general")
    from PySide6.QtGui import QAction
    action = selector.findChild(QAction, "industrialProgramOpen")
    yield ex.wait(lambda: action is None or not action.isVisible(), "Industrial action hidden in General", 3)
    try:
        require_industrial(selector.action_handler)
    except RuntimeError:
        blocked = True
    else:
        blocked = False
    ex.check("Application guard rejects Industrial launch outside its mode", True, blocked)
    yield from actions.choose(combo, "industrial")
    yield ex.wait(lambda: selector.findChild(QAction, "industrialProgramOpen") is not None,
                  "Industrial plugin mounted", 5)
    action = selector.findChild(QAction, "industrialProgramOpen")
    yield ex.wait(action.isVisible, "Industrial action visible in Industrial", 5)
    yield from begin(ex, "auto_industrial_launch", selector)
    timer = picker(ex, manifest)
    try:
        yield from menu_action(ex, actions, action)
        yield ex.wait(lambda: getattr(selector, "_industrial_program_preparation", None) is None
                      and getattr(selector, "_run_inspection_window", None) is not None,
                      "Checked package opened the real Run and inspect", 60)
    finally:
        timer.stop()
    window = selector._run_inspection_window
    owned = OwnedWorkbench(window)
    register_runtime_cleanup(ex, owned)
    window.resize(1600, 960)
    window.show()
    if hasattr(ex, "recording"):
        window.showMaximized()
        ex.set_host(window)
    target = next(window.target_list.item(i) for i in range(window.target_list.count())
                  if window.target_list.item(i).data(Qt.ItemDataRole.UserRole) == FINAL_CODE_TARGET_ID)
    window.target_list.scrollToItem(target)
    yield from actions.click(window.target_list.viewport(),
                             position=lambda: window.target_list.visualItemRect(target).center())
    yield ex.wait(window.attach_button.isEnabled, "Industrial target is ready", 10)
    yield from actions.click(window.attach_button)
    yield ex.wait(window.start_button.isEnabled, "Industrial session attached", 10)
    yield from actions.click(window.start_button)
    yield ex.wait(lambda: payload(window).get("running") and payload(window).get("protocol_event_count", 0) >= 1,
                  "The real CNC GUI sent its readiness event", 35)
    running = payload(window)
    yield ex.wait(lambda: capture_child_started(running["cwd"]), "Hosted batch capture process started", 15)
    process_ids = package_processes(running["cwd"])
    ex.check("Industrial package owns live child processes", True, bool(process_ids))
    ex.check("One actual application launch", 1, running["run_generation"])
    session_id = window.controller.state.session.session_id
    rejected = selector.program_mode_transition_service.transition("general")
    ex.check("Active Industrial process blocks a direct mode transition", False, rejected.ok)
    ex.check("Industrial mode remains selected", "industrial", combo.currentData())
    capture(ex, window, ex.output / "industrial-running.png")
    yield from finish(ex)
    window.showMinimized()
    selector.showMinimized()
    yield ex.wait(lambda: selector.isMinimized() and window.isMinimized(), "Screph windows minimized", 5)
    ex.check("The same child processes survive minimization", process_ids, package_processes(running["cwd"]))
    selector.showNormal()
    if hasattr(ex, "recording"):
        selector.showMaximized()
    yield from menu_action(ex, actions, action)
    yield ex.wait(lambda: window.isVisible() and not window.isMinimized(), "Existing workbench reopened", 5)
    ex.check("Reopen preserves the session", session_id, window.controller.state.session.session_id)
    ex.check("Reopen does not restart the program", 1, payload(window)["run_generation"])
    ex.check("Reopen does not duplicate child processes", process_ids, package_processes(running["cwd"]))
    yield from begin(ex, "auto_industrial_stop", window)
    yield from actions.click(window.stop_button)
    yield ex.wait(lambda: bool(payload(window).get("terminal_state")), "CNC process stopped through common owner", 20)
    terminal = payload(window)
    state = window.controller.state
    samples = state.inspection_snapshot.latest_samples if state.inspection_snapshot else ()
    receipt = next((sample.inline_payload.get("receipt") for sample in samples
                    if sample.channel_id == FINAL_CODE_RECEIPT_CHANNEL), None)
    if receipt is None:
        raise AssertionError("The stopped Industrial process has no terminal receipt")
    clean = not terminal["forced_termination"] and receipt["process_tree_cleanup"] and not receipt["process_tree_cleanup_error"]
    ex.check("Industrial Stop drained its complete process tree without force", True, bool(clean))
    yield ex.wait(lambda: not package_processes(running["cwd"]), "No Industrial package child remains", 10)
    capture(ex, window, ex.output / "industrial-stopped.png")
    ex.final_evidence["industrial_runtime"] = _plain({"manifest": str(manifest),
        "source_manifest": str(original), "source_manifest_sha256": sha256(original.read_bytes()).hexdigest(),
        "running": running, "terminal": terminal, "receipt": receipt, "process_ids": process_ids,
        "screenshots": [str(ex.output / "industrial-running.png"), str(ex.output / "industrial-stopped.png")],
        "session_id": session_id, "reopen_without_restart": True, "mode_transition": rejected.as_dict()})
    yield from finish(ex)
    if hasattr(ex, "recording"):
        ex.set_host(selector)
    yield ex.wait(owned.cleanup_ready, "Industrial workbench and snapshot cleanup", 35)
    owned.cleanup.require_complete()
    if combo.currentData() != previous_mode:
        yield from actions.choose(combo, previous_mode)
