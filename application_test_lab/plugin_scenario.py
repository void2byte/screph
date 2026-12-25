"""Real, explicitly selected personal-plugin GUI lifecycle. No plugin imports.

Connect intentionally retains its committed preference for a managed restart.
Mount consumes its hashed receipt in a different process, then restores the
Selector context and drains every owned manager/Code window. The coordinator
owns shutdown/restart; this module never launches a child application.
"""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import re
from time import monotonic
import psutil

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QAction, QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QAbstractButton, QApplication, QDialogButtonBox, QDockWidget,
                              QFileDialog, QLabel, QLineEdit, QMenu, QMessageBox,
                              QTabWidget, QToolButton, QWidget)
from shiboken6 import isValid

from .journeys.base import LiveJourneyExecution, PrerequisiteUnavailable
from .plugin_scenario_catalog import CONNECT_ID, MOUNT_ID
from .reports import write_document
from .runtime_cleanup import register_runtime_cleanup

FORMAT = "screph.test-plugin-connection.v1"
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.:-]{0,127}\Z")


def create(context, parameters=None, parent=None, *, scenario_id=CONNECT_ID):
    if scenario_id not in {CONNECT_ID, MOUNT_ID}:
        raise ValueError("Unknown personal plugin scenario")
    return LiveJourneyExecution(context, scenario_id=scenario_id, parameters=parameters or {},
        journey=_connect if scenario_id == CONNECT_ID else _mount, parent=parent,
        prepare=False, manage_canvas=False)


def _require(run, label, expected, actual):
    run.check(label, expected, actual, matches=expected == actual)


def _input(run):
    from application_plugins.manifest import read_manifest
    from utils.app_paths import get_runtime_file
    from .journeys.explorer_items_runtime import require_disposable_settings
    require_disposable_settings(run)
    raw = str(run.parameters.get("plugin_path", ""))
    identity = str(run.parameters.get("plugin_id", ""))
    if not raw or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,127}", identity):
        raise PrerequisiteUnavailable("Select an explicit trusted plugin_path and plugin_id")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise ValueError("plugin_path must be absolute")
    if path.name == "screph-plugin.json":
        path = path.parent
    manifest = read_manifest(path)
    _require(run, "Selected passive manifest identity", identity, manifest.id)
    override = os.environ.get("SCREPH_CONFIG_DIR", "")
    if not override:
        raise PrerequisiteUnavailable("An isolated SCREPH_CONFIG_DIR is required")
    config = Path(override).resolve(strict=True)
    settings_path = Path(run.selector.settings_manager.settings_path).resolve()
    if not settings_path.is_relative_to(config) or settings_path != get_runtime_file("settings_modules", "settings.json").resolve():
        raise ValueError("Live settings do not belong to the selected isolated profile")
    if run.context.workspace_root.resolve().is_relative_to(manifest.root) or config.is_relative_to(manifest.root):
        raise ValueError("Test workspace and configuration must be outside plugin sources")
    run.final_evidence.update(plugin_id=identity, plugin_root=str(manifest.root),
        manifest_sha256=manifest.sha256, entry_points=sorted(manifest.entry_points),
        process_id=os.getpid(), process_create_time=psutil.Process().create_time(),
        isolated_settings_path=str(settings_path), model_requests=0)
    return manifest, config, settings_path


def _manager():
    from application_plugins.manager_widget import PluginManagerDialog
    values = [widget for widget in QApplication.topLevelWidgets()
              if isinstance(widget, PluginManagerDialog) and isValid(widget)]
    if len(values) > 1:
        raise RuntimeError("Ambiguous personal plugin manager")
    return values[0] if values else None


class _OwnedWindow:
    """Use production close admission; keep the live plan until native drain."""
    def __init__(self, window, label):
        self.window, self.label = window, label
        self.deadline = None
        self.timed_out = False
        self.before_close = None

    def cleanup_ready(self):
        if not isValid(self.window):
            return True
        if self.deadline is None:
            self.deadline = monotonic() + 45
            if self.before_close is not None:
                self.before_close()
            self.window.close()
        if monotonic() >= self.deadline:
            self.timed_out = True
            # The completion assertion fails; the managed process shutdown
            # owner still retains the native resource instead of deleting it.
            return True
        return not isValid(self.window)

    def cleanup_evidence(self):
        return {"owner": self.label, "cleanup_complete": not isValid(self.window),
                "timed_out": self.timed_out}


def _open_manager(run):
    if _manager() is not None:
        raise PrerequisiteUnavailable("Close the existing Extensions manager before this scenario")
    action = run.selector.findChild(QAction, "applicationPluginsAction")
    if action is None or not action.isEnabled():
        raise RuntimeError("Selector Extensions QAction is unavailable")
    action.trigger()
    yield run.wait(lambda: _manager() is not None, "Extensions opened through Selector menu")
    manager = _manager()
    run.manager_lease = _OwnedWindow(manager, "application_plugins.manager")
    register_runtime_cleanup(run, run.manager_lease)
    yield run.wait(lambda: not manager._jobs, "Extensions filesystem jobs drained")
    run.manager = manager


def _capture(run, window, name):
    path = run.output / (name + ".png")
    if not window.grab().save(str(path)):
        raise RuntimeError("Could not capture " + name)
    return {"path": str(path), "sha256": sha256(path.read_bytes()).hexdigest()}


def _drain(run, lease):
    yield run.wait(lease.cleanup_ready, "Owned window drained: " + lease.label, 50)
    _require(run, "Native window cleanup: " + lease.label, True, not isValid(lease.window))


def _enter_directory(dialog, requested):
    """Use the real chooser's path editor, including Unicode text input."""
    edit = dialog.findChild(QLineEdit, "fileNameEdit")
    if edit is None or not edit.isVisible() or not edit.isEnabled():
        return False
    dialog.setDirectory(str(requested.parent))
    edit.setFocus()
    QTest.keyClick(edit, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    event = QInputMethodEvent()
    event.setCommitString(str(requested))
    QApplication.sendEvent(edit, event)
    return True


def _chooser_snapshot(dialog, requested):
    edit = dialog.findChild(QLineEdit, "fileNameEdit")
    selected = dialog.selectedFiles()
    exact = len(selected) == 1 and os.path.normcase(os.path.abspath(selected[0])) == os.path.normcase(str(requested))
    return {"directory": dialog.directory().absolutePath(), "selected_files": selected,
            "path_text": edit.text() if edit else "", "requested_root": str(requested), "exact": exact}


def _connect(run):
    from application_plugins.catalog import load_contributions
    from application_plugins.preferences import list_connections
    manifest, config, settings_path = _input(run)
    if any(item["id"] == manifest.id for item in list_connections(run.selector.settings_manager)):
        raise PrerequisiteUnavailable("Connect phase requires this plugin to be disconnected in the isolated profile")
    # Freeze admission before the GUI trust edit, without clearing any registry.
    _require(run, "Plugin is not active before explicit connection", False,
        any(item.id == manifest.id for item in load_contributions("code")))
    yield from _open_manager(run)
    manager = run.manager
    previous_native = QApplication.testAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, True)
    run.defer(QApplication.setAttribute, Qt.ApplicationAttribute.AA_DontUseNativeDialogs, previous_native)
    answered, dialog_errors, owned_dialogs = [], [], []
    def reject_owned_dialogs():
        responder.stop()
        active = QApplication.activeModalWidget()
        if isinstance(active, (QFileDialog, QMessageBox)) and active.parentWidget() is manager:
            active.reject()
        for dialog in owned_dialogs:
            if isValid(dialog) and dialog.isVisible():
                dialog.reject()
    run.manager_lease.before_close = reject_owned_dialogs
    responder = QTimer(run)
    responder.setInterval(40)
    handled, configured = set(), set()
    stable, chooser_evidence = {}, []
    run.final_evidence["directory_chooser"] = chooser_evidence
    def answer():
        dialog = QApplication.activeModalWidget()
        if dialog is None or id(dialog) in handled:
            return
        try:
            if isinstance(dialog, QFileDialog) and dialog.parentWidget() is manager:
                if id(dialog) not in configured:
                    if not _enter_directory(dialog, manifest.root):
                        return
                    configured.add(id(dialog))
                    owned_dialogs.append(dialog)
                    def accepted(selected_dialog=dialog):
                        snapshot = _chooser_snapshot(selected_dialog, manifest.root)
                        chooser_evidence.append({"phase": "accepted", **snapshot})
                        if not snapshot["exact"]:
                            dialog_errors.append("Accepted chooser path differs from the requested plugin root")
                    dialog.accepted.connect(accepted)
                snapshot = _chooser_snapshot(dialog, manifest.root)
                if not snapshot["exact"]:
                    stable[id(dialog)] = 0
                    if len(chooser_evidence) < 20:
                        chooser_evidence.append(snapshot)
                    return
                stable[id(dialog)] = stable.get(id(dialog), 0) + 1
                if stable[id(dialog)] < 2:
                    return
                buttons = dialog.findChild(QDialogButtonBox)
                button = buttons.button(QDialogButtonBox.StandardButton.Open) if buttons else None
                if button is None and buttons:
                    button = next((item for item in buttons.buttons()
                                   if buttons.buttonRole(item) == QDialogButtonBox.ButtonRole.AcceptRole), None)
                if button is None:
                    raise RuntimeError("Real directory chooser has no accept control")
                if not button.isEnabled() or not button.isVisible():
                    return
                chooser_evidence.append({"phase": "before_accept", **snapshot})
                _require(run, "Actual directory chooser selects the requested plugin root", True, snapshot["exact"])
                handled.add(id(dialog))
                answered.append("QFileDialog.accept_control")
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            elif isinstance(dialog, QMessageBox) and dialog.parentWidget() is manager:
                if dialog_errors or str(manifest.root) not in dialog.text() or manifest.title not in dialog.text():
                    dialog_errors.append("Trust confirmation does not identify the requested plugin root and title")
                    dialog.reject()
                    return
                button = dialog.button(QMessageBox.StandardButton.Yes)
                if button is None:
                    raise RuntimeError("Trust confirmation has no Yes control")
                # A film may lease this exact, already-validated trust dialog
                # for readable presentation. It never supplies the decision:
                # the original explicit Yes action remains below.
                gate = getattr(run, "connection_dialog_gate", None)
                if callable(gate) and not gate(dialog):
                    return
                handled.add(id(dialog))
                owned_dialogs.append(dialog)
                answered.append("QMessageBox.trust_yes")
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        except Exception as error:
            dialog_errors.append(str(error))
            dialog.reject()
    responder.timeout.connect(answer)
    responder.start()
    run.defer(responder.stop)
    click_timer = QTimer(run)
    click_timer.setSingleShot(True)
    def click_connect():
        if run.done or run.cancel_requested or not isValid(manager) or manager._closing:
            return
        QTest.mouseClick(manager.connect_button, Qt.MouseButton.LeftButton)
    click_timer.timeout.connect(click_connect)
    run.defer(click_timer.stop)
    click_timer.start(0)
    yield run.wait(lambda: len(answered) == 2 or bool(dialog_errors), "Folder selected and local Python trust explicitly confirmed", 30)
    _require(run, "Native dialog automation errors", [], dialog_errors)
    yield run.wait(lambda: not manager._jobs and any(item["id"] == manifest.id for item in list_connections(run.selector.settings_manager)),
                   "Trusted connection persisted through actual manager controls", 30)
    responder.stop()
    connection = next(item for item in list_connections() if item["id"] == manifest.id)
    _require(run, "Durable connection root", str(manifest.root), connection["path"])
    _require(run, "Durable connection manifest SHA-256", manifest.sha256, connection["manifest_sha256"])
    _require(run, "Durable connection enabled and trusted", (True, True), (connection["enabled"], connection["trusted"]))
    _require(run, "Connection does not hot-load Code contribution", False,
        any(item.id == manifest.id for item in load_contributions("code")))
    data = {"format": FORMAT, "process_id": os.getpid(), "process_create_time": psutil.Process().create_time(), "plugin_id": manifest.id,
            "plugin_root": str(manifest.root), "manifest_sha256": manifest.sha256,
            "config_root": str(config), "settings_path": str(settings_path),
            "connection": connection, "restart_required": True, "dialogs": answered}
    receipt_path = write_document(run.output / "connection.json", data)
    run.final_evidence.update(connection_receipt=str(receipt_path),
        connection_receipt_sha256=sha256(receipt_path.read_bytes()).hexdigest(),
        durable_connection=connection, restart_required=True,
        restart_notice=manager.note.text(), manager_screenshot=_capture(run, manager, "extensions-connected"))
    yield from _drain(run, run.manager_lease)


def _names(value):
    items = [item.strip() for item in str(value or "").split(",") if item.strip()]
    if len(items) > 32 or len(items) != len(set(items)) or any(not _NAME.fullmatch(item) for item in items):
        raise ValueError("Invalid contributed-widget object names")
    return items


def _widget(roots, name, cls=QWidget):
    matches = []
    for root in roots:
        if isinstance(root, cls) and root.objectName() == name:
            matches.append(root)
        matches.extend(root.findChildren(cls, name))
    # A contribution may register both a parent and its child.
    matches = list({id(widget): widget for widget in matches}.values())
    if len(matches) != 1:
        raise AssertionError(f"Expected one contributed widget {name}, got {len(matches)}")
    return matches[0]


def _activate_page(run, tabs, page):
    index = tabs.indexOf(page)
    if index < 0:
        return
    bar = tabs.tabBar()
    if bar.isVisible():
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(index).center())
        yield run.wait(lambda: tabs.currentIndex() == index, "Visible contribution tab selected")
        return
    parent = tabs.parentWidget()
    while parent is not None and not isinstance(parent, QDockWidget):
        parent = parent.parentWidget()
    if parent is None or not hasattr(parent, "output_actions") or index >= len(parent.output_actions):
        raise AssertionError("Contributed Code page has no user-reachable navigation action")
    if tabs.currentIndex() == index and not parent.isHidden():
        return
    action = parent.output_actions[index]
    if not action.isEnabled() or not action.isVisible():
        raise AssertionError("Contributed Code page action is unavailable")
    button = parent.footer.widgetForAction(action)
    if button is not None and button.isEnabled() and button.isVisible():
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    else:
        extension = parent.footer.findChild(QToolButton, "qt_toolbar_ext_button")
        if extension is None or not extension.isVisible() or not extension.isEnabled():
            raise AssertionError("Contributed Code page has no reachable footer or overflow control")
        click_timer = QTimer(run)
        click_timer.setSingleShot(True)
        def menu():
            popup = QApplication.activePopupWidget()
            return popup if isinstance(popup, QMenu) and action in popup.actions() else None
        def open_overflow():
            if not run.done and not run.cancel_requested and isValid(extension):
                QTest.mouseClick(extension, Qt.MouseButton.LeftButton)
        def close_overflow():
            click_timer.stop()
            popup = menu()
            if popup is not None:
                popup.close()
        click_timer.timeout.connect(open_overflow)
        run.defer(close_overflow)
        click_timer.start(0)
        def exposed_button():
            current = parent.footer.widgetForAction(action)
            return current if current is not None and current.isVisible() and current.isEnabled() else None
        # Docked Qt toolbars can expand into additional rows; floating or
        # constrained toolbars use a popup. Both are genuine extension-button
        # pathways and must keep the requested QAction as the target.
        yield run.wait(lambda: menu() is not None or exposed_button() is not None,
                       "Actual footer overflow exposes the contribution action", 8)
        popup = menu()
        if popup is not None:
            rectangle = popup.actionGeometry(action)
            if rectangle.isEmpty() or not popup.rect().contains(rectangle.center()):
                raise AssertionError("Contributed Code page action has no visible overflow menu item")
            QTest.mouseClick(popup, Qt.MouseButton.LeftButton, pos=rectangle.center())
        else:
            QTest.mouseClick(exposed_button(), Qt.MouseButton.LeftButton)
    yield run.wait(lambda: tabs.currentIndex() == index and not parent.isHidden(),
                   "Contribution page selected through footer navigation")
    extension = parent.footer.findChild(QToolButton, "qt_toolbar_ext_button")
    if extension is not None and extension.isVisible() and extension.isCheckable() and extension.isChecked():
        QTest.mouseClick(extension, Qt.MouseButton.LeftButton)
        yield run.wait(lambda: not extension.isChecked(), "Expanded footer collapsed after page selection")


def _show_contribution(run, root):
    current = root
    pages = []
    while current.parentWidget() is not None:
        parent = current.parentWidget()
        if isinstance(parent, QTabWidget):
            pages.append((parent, current))
        # QTabWidget owns its pages through an internal stacked widget.
        grandparent = parent.parentWidget()
        if isinstance(grandparent, QTabWidget) and grandparent.indexOf(current) >= 0:
            pages.append((grandparent, current))
        current = parent
    # Reveal outer tabs first: the inner tab bar is genuinely hidden until its
    # containing CV/application page has been selected.
    for tabs, page in reversed(pages):
        yield from _activate_page(run, tabs, page)


def _visibility(widget):
    from .guided_tour.visibility import clipped_rect
    rectangle = clipped_rect(widget, widget.window(), allow_disabled=True)
    return {"object_name": widget.objectName(), "rect": widget.rect().getRect(),
            "visible_rect": rectangle.getRect(), "visible_region_empty": widget.visibleRegion().isEmpty(),
            "visible": widget.isVisible(), "enabled": widget.isEnabled(),
            "center_reachable": rectangle.contains(widget.rect().center()) and not widget.visibleRegion().isEmpty()}


def _reveal(run, widget, *, control=False):
    from .ros_film.workflow_actions import NativePanelFocus, NativeQtActions
    yield from _show_contribution(run, widget)
    if not hasattr(run, "panel_focus"):
        run.panel_focus = NativePanelFocus(run)
    actions = NativeQtActions(run)
    actions.reveal(widget)
    yield run.settle()
    def ready():
        # Mode switches and dock layouts can finish after the first reveal.
        # Re-evaluate the real scroll route instead of waiting on stale geometry.
        actions.reveal(widget)
        current = _visibility(widget)
        from .guided_tour.visibility import _visibility_details
        run.final_evidence["navigation_probe"] = {
            **current, "ancestors": _visibility_details(widget, widget.window())}
        return current["visible"] and not current["visible_region_empty"] and (
            current["center_reachable"] if control else current["visible_rect"][2] >= widget.width() - 2)
    yield run.wait(ready, "Contribution is genuinely revealed: " + widget.objectName(), 8)
    if control:
        from .demo_gestures import _click_point
        _click_point(widget, widget.window(), lambda: widget.rect().center())
    run.final_evidence.setdefault("visible_contributions", []).append(_visibility(widget))


def _read_connection(run, manifest):
    path = Path(str(run.parameters.get("connection_receipt", "")))
    digest = str(run.parameters.get("connection_receipt_sha256", ""))
    if not path.is_absolute() or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise PrerequisiteUnavailable("Select the exact connect-phase receipt and its SHA-256")
    with path.open("rb") as source:
        raw = source.read(65537)
    if len(raw) > 65536 or sha256(raw).hexdigest() != digest:
        raise ValueError("Connection evidence integrity mismatch")
    receipt = json.loads(raw)
    if (receipt.get("format") != FORMAT or receipt.get("plugin_id") != manifest.id
            or receipt.get("plugin_root") != str(manifest.root) or receipt.get("manifest_sha256") != manifest.sha256
            or receipt.get("restart_required") is not True):
        raise ValueError("Connection evidence does not identify this manifest")
    _require(run, "Mount runs in a different managed process", False,
             (receipt.get("process_id"), receipt.get("process_create_time")) ==
             (os.getpid(), psutil.Process().create_time()))
    from application_plugins.preferences import list_connections
    current = next((item for item in list_connections() if item["id"] == manifest.id), None)
    _require(run, "Restart preserved the exact trusted connection", receipt["connection"], current)
    run.final_evidence.update(connection_receipt=str(path), connection_receipt_sha256=digest,
                              connect_process_id=receipt["process_id"])


def _select(picker, mode, context):
    action = picker.findChild(QAction, "programContext_" + mode + "_" + context)
    if action is None or not action.isEnabled():
        raise RuntimeError("Live mode/context QAction is unavailable")
    action.trigger()


def _mode(run, manifest):
    from mode_plugins.catalog import get_registry
    from mode_plugins.surfaces import CV_BLOCK_SURFACES
    from screen_selector.cv.extension_policy import panel_context, panel_policy
    from mode_plugins.surfaces import available_surfaces
    registry = get_registry()
    mode = str(run.parameters.get("engine_mode", "gui_automation"))
    candidates = [item for item in registry.contexts(mode) if item.id == manifest.id]
    _require(run, "Fresh registry contains one selected mode plugin", 1, len(candidates))
    spec = candidates[0]
    if run.parameters.get("context_id"):
        _require(run, "Selected plugin context", run.parameters["context_id"], spec.context)
    picker = run.selector.program_mode_combo
    original = picker.selection(picker.currentIndex())
    run.defer(_select, picker, *original)
    _select(picker, mode, "default")
    yield run.wait(lambda: panel_context(run.panel) == (mode, "default"), "Base context admitted through real picker")
    baseline = {identity: (getattr(run.panel, CV_BLOCK_SURFACES[identity]).isHidden(),
                          getattr(run.panel, CV_BLOCK_SURFACES[identity]).display_mode())
                for identity in available_surfaces(run.panel)}
    _select(picker, mode, spec.context)
    yield run.wait(lambda: panel_context(run.panel) == (mode, spec.context), "Personal context admitted through real picker")
    yield run.settle()
    host = run.panel.extension_host
    if host.error:
        raise RuntimeError(host.error)
    mount = host.mounts.get(manifest.id)
    if mount is None:
        raise AssertionError("Selected plugin has no actual CVPanel mount")
    roots = list(mount.containers.values())
    for name in _names(run.parameters.get("selector_widgets")):
        widget = _widget(roots, name)
        yield from _reveal(run, widget)
        _require(run, "Selector contribution is actually visible: " + name, False, widget.visibleRegion().isEmpty())
    policy = panel_policy(run.panel)
    hidden = {}
    for identity in policy.hidden_surfaces & baseline.keys():
        block = getattr(run.panel, CV_BLOCK_SURFACES[identity], None)
        if block is not None:
            hidden[identity] = block.isHidden()
            _require(run, "CV surface hidden by declared policy: " + identity, True, block.isHidden())
    run.final_evidence.update(mode=mode, context_id=spec.context,
        policy={"allowed_steps": sorted(policy.allowed_steps) if policy.allowed_steps is not None else None,
                "hidden_surfaces": sorted(policy.hidden_surfaces), "allow_temporal_structure": policy.allow_temporal_structure},
        hidden_blocks=hidden, selector_screenshot=_capture(run, run.selector, "selector-plugin"))
    _select(picker, mode, "default")
    yield run.wait(lambda: panel_context(run.panel) == (mode, "default"), "Base context restored through real picker")
    yield run.settle()
    restored = {identity: (getattr(run.panel, CV_BLOCK_SURFACES[identity]).isHidden(),
                          getattr(run.panel, CV_BLOCK_SURFACES[identity]).display_mode()) for identity in baseline}
    _require(run, "Plugin policy visibility and user layouts restored", baseline, restored)
    run.final_evidence["selector_restored_screenshot"] = _capture(run, run.selector, "selector-restored")
    _select(picker, *original)
    yield run.wait(lambda: panel_context(run.panel) == original, "Original Selector mode and context restored")


def _application(run, manifest):
    yield from _open_manager(run)
    manager = run.manager
    mount = manager.plugin_host.mounts.get(manifest.id)
    if mount is None or mount.failed or manifest.id in manager.plugin_host.errors:
        raise AssertionError("Application contribution did not install: " + str(manager.plugin_host.errors))
    roots = list(mount.widgets)
    for name in _names(run.parameters.get("application_widgets")):
        widget = _widget(roots, name)
        yield from _reveal(run, widget)
        _require(run, "Application contribution is visible: " + name, True, widget.isVisible())
    button_name = str(run.parameters.get("counter_button", ""))
    label_name = str(run.parameters.get("counter_label", ""))
    if bool(button_name) != bool(label_name):
        raise ValueError("Select both counter_button and counter_label")
    if button_name:
        button, label = _widget(roots, button_name, QAbstractButton), _widget(roots, label_name, QLabel)
        states = [item.strip() for item in str(run.parameters.get("counter_expected", "0,1,2")).split(",")]
        if not 2 <= len(states) <= 6 or any(not item or len(item) > 160 for item in states):
            raise ValueError("counter_expected must contain an initial state and 1 to 5 expected click states")
        _require(run, "Contributed counter initial text", states[0], label.text())
        observed = [label.text()]
        for click, expected in enumerate(states[1:], start=1):
            yield from _reveal(run, button, control=True)
            _require(run, f"Counter control is visible and enabled before click {click}", True,
                button.isVisible() and button.isEnabled() and button.visibleRegion().contains(button.rect().center()))
            QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=button.rect().center())
            yield run.wait(lambda expected=expected: label.text() == expected,
                           f"Contributed counter state after actual click {click}")
            observed.append(label.text())
        run.final_evidence["counter"] = {"button": button_name, "label": label_name,
            "expected_states": states, "observed_states": observed, "clicks": len(states) - 1}
    run.final_evidence["application_screenshot"] = _capture(run, manager, "application-plugin")
    yield from _drain(run, run.manager_lease)


def _code(run, manifest):
    from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file
    from ide_interaction.codegen.gui.codegen_window import CodegenWindow
    from ide_interaction.codegen.editor_host.monaco_widget import inspect_monaco_widget_prerequisites
    from ide_interaction.codegen.local_state_service import get_codegen_local_state_path
    if QApplication.platformName() != "windows" or not inspect_monaco_widget_prerequisites().ready_for_runtime:
        raise PrerequisiteUnavailable("Actual Windows Qt/Monaco assets are required for Code contribution qualification")
    if any(isinstance(window, CodegenWindow) for window in QApplication.topLevelWidgets()):
        raise PrerequisiteUnavailable("Close pre-existing Code windows before contribution qualification")
    local_state = Path(get_codegen_local_state_path())
    old_state = local_state.read_bytes() if local_state.is_file() else None
    def restore_local_state():
        if old_state is None:
            local_state.unlink(missing_ok=True)
        else:
            local_state.parent.mkdir(parents=True, exist_ok=True)
            local_state.write_bytes(old_state)
    run.defer(restore_local_state)
    workspace = run.output / "code-workspace"
    workspace.mkdir()
    source = workspace / "PLUGIN_CHECK.md"
    source.write_text("# Plugin UI qualification\nNo model task is submitted by this scenario.\n", encoding="utf-8")
    window = open_codegen_workspace_file(workspace, source, settings_manager=run.selector.settings_manager)
    lease = _OwnedWindow(window, "code.plugin_workspace")
    register_runtime_cleanup(run, lease)
    widget = window.codegen_widget
    window.resize(1280, 840)
    window.showNormal()
    window.raise_()
    window.activateWindow()
    yield run.settle(.3)
    if widget.workspace_center_host.width() < 640:
        splitter = widget._main_splitter
        handle = splitter.handle(1)
        point = handle.rect().center()
        QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseMove(handle, point + QPoint(-120, 0), delay=30)
        QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=point)
        yield run.settle()
        if widget.workspace_center_host.width() < 640:
            window.resize(1440, 900)
            yield run.settle()
    editor_host = widget.editor_session_controller.host
    yield run.wait(lambda: bool(editor_host.bridge.is_ready and editor_host.bridge.applied_configuration),
                   "Actual Monaco bridge and configuration settled before visual checks", 40)
    yield run.wait(lambda: widget.editor_session_controller.is_bound_to_path(source), "Actual Code editor opened the owned qualification file", 40)
    mount = widget.code_plugin_host.mounts.get(manifest.id)
    if mount is None or mount.failed or manifest.id in widget.code_plugin_host.errors:
        raise AssertionError("Code contribution did not install: " + str(widget.code_plugin_host.errors))
    roots = list(mount.widgets)
    if roots:
        yield from _show_contribution(run, roots[0])
        if widget.code_panel.isVisible():
            # The existing dock header is the user's way to give a contributed
            # tool the center pane without obscuring the Agent sidebar.
            maximize = window.runtime_console_dock.maximize_button
            from .demo_gestures import _click_point
            point = _click_point(maximize, window, lambda: maximize.rect().center())
            QTest.mouseClick(maximize, Qt.MouseButton.LeftButton, pos=point)
            yield run.settle()
    for name in _names(run.parameters.get("code_widgets")):
        contributed = _widget(roots, name)
        yield from _reveal(run, contributed)
        _require(run, "Code contribution is visible: " + name, True, contributed.isVisible())
    stage_button = str(run.parameters.get("code_stage_button", ""))
    if stage_button:
        button = _widget(roots, stage_button, QAbstractButton)
        yield from _reveal(run, button, control=True)
        original = widget.chat_input.toPlainText()
        controls = (widget.codegen_chat_backend_combo.currentData(), widget.agent_tool_policy_combo.currentData(),
                    widget.agent_terminal_approval_checkbox.isChecked())
        _require(run, "Code owner is idle before plugin draft action", False, widget.code_workspace_owner.port().snapshot()["busy"])
        QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=button.rect().center())
        yield run.wait(lambda: widget.chat_input.toPlainText() != original, "Plugin button stages a draft through actual Code port")
        _require(run, "Draft action did not start model or runtime", False, widget._tasks.any_running())
        _require(run, "Draft action preserved backend and permissions", controls,
            (widget.codegen_chat_backend_combo.currentData(), widget.agent_tool_policy_combo.currentData(),
             widget.agent_terminal_approval_checkbox.isChecked()))
        run.final_evidence["code_draft"] = {"button": stage_button,
            "sha256": sha256(widget.chat_input.toPlainText().encode()).hexdigest(),
            "characters": len(widget.chat_input.toPlainText()), "task_submitted": False}
        yield from _reveal(run, button, control=True)
    run.final_evidence["code_geometry"] = {"window": window.size().toTuple(),
        "center_width": widget.workspace_center_host.width(), "splitter_sizes": widget._main_splitter.sizes()}
    run.final_evidence.update(code_workspace=str(workspace), code_screenshot=_capture(run, window, "code-plugin"))
    yield from _drain(run, lease)


def _mount(run):
    manifest, _config, _settings_path = _input(run)
    _read_connection(run, manifest)
    requirements = {"mode": ("selector_widgets", "context_id"),
                    "code": ("code_widgets", "code_stage_button"),
                    "application": ("application_widgets", "counter_button", "counter_label")}
    for host, parameters in requirements.items():
        if host not in manifest.entry_points and any(run.parameters.get(name) for name in parameters):
            raise ValueError("Requested UI checks have no declared " + host + " entry point")
    if "mode" in manifest.entry_points:
        yield from _mode(run, manifest)
    if "application" in manifest.entry_points:
        yield from _application(run, manifest)
    if "code" in manifest.entry_points:
        yield from _code(run, manifest)
    run.final_evidence["qualification"] = "live_gui_contributions_and_declared_policy_only"
