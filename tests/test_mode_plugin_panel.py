"""Actual CVPanel composition with offline plugins; no runtime app is launched."""
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QMenu, QVBoxLayout, QWidget

from mode_plugins.catalog import PluginRegistry, get_registry
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.panel.workspace_refresh import refresh_cv_mode_workspaces
from screen_selector.program_submode import CONTEXTS_SETTING_KEY
from screen_selector.selector.ui.cv_panel import CVPanel
from tests.test_cv_program_mode_image_projection import _Settings
from mode_plugins.welding.widgets import WeldingWorkspace


@pytest.mark.parametrize("trigger", ["initial", "language_change"])
def test_deferred_extension_refresh_does_not_outlive_qt_owner(qapp, monkeypatch, trigger):
    from shiboken6 import isValid
    from mode_plugins.qt_host import install_panel_extensions
    parent = QWidget()
    panel = QWidget(parent)
    panel.context_ports = SimpleNamespace(close_callbacks=[])
    manager = install_panel_extensions(panel, QVBoxLayout(panel))
    refreshed = []
    monkeypatch.setattr(manager, "refresh", lambda: refreshed.append(isValid(manager)))
    if trigger == "language_change":
        qapp.processEvents()
        assert refreshed == [True]
        refreshed.clear()
        manager.eventFilter(panel, QEvent(QEvent.Type.LanguageChange))
    parent.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(manager)
    qapp.processEvents()
    assert refreshed == []


def _real_panel(qtbot, monkeypatch, context):
    parent = QWidget()
    qtbot.addWidget(parent)
    parent.settings_manager = _Settings()
    parent.settings_manager.mode = "industrial"
    parent.settings_manager.values.update({
        "selector.app_mode": "industrial", CONTEXTS_SETTING_KEY: {"industrial": context},
    })
    parent._selector_file_menu = QMenu(parent)
    parent.action_handler = SimpleNamespace(
        main_window_ref=parent, _current_program_mode=lambda: parent.settings_manager.mode,
    )
    layout = QVBoxLayout(parent)
    panel = CVPanel(parent)
    qtbot.addWidget(panel)
    parent.cv_panel_widget = panel
    layout.addWidget(panel)
    pixels = np.full((120, 160, 3), 180, dtype=np.uint8)
    pixels[:, 70:78] = 20
    snapshot = CVPanelInputSnapshot(
        image=pixels, rect=(0., 0., 160., 120.),
        canonical_source_ref="fixture:panel-plates", source_revision=4, context_revision=2,
    )
    # Replace only the owner's source acquisition after real CVPanel setup.
    # The extension still goes through QtExtensionHost and receives its copy.
    monkeypatch.setattr(panel.context_ports.input, "capture_selected_roi", lambda _panel: snapshot)
    monkeypatch.setattr(panel.context_ports.input, "capture_full_image", lambda _panel: snapshot)
    parent.resize(1100, 850)
    parent.show()
    return parent, panel, snapshot


def _switch_context(parent, panel, context):
    parent.settings_manager.set_setting(CONTEXTS_SETTING_KEY, {"industrial": context})
    failures = refresh_cv_mode_workspaces(panel, context="test_mode_plugin_panel")
    assert not failures, failures
    assert panel.extension_host.error == ""


def _shutdown_real_panel(panel, qtbot):
    """Retire plugin owners and wait for worker acknowledgements before Qt delete."""
    from runtime.qt_jobs import QtJobController
    jobs = panel.findChildren(QtJobController)
    panel.shutdown()
    qtbot.waitUntil(lambda: all(not job.is_running for job in jobs), timeout=5000)
    assert panel.extension_host.closed
    assert panel.context_ports._closed
    assert all(job.cleanup_complete for job in jobs)


def test_actual_cv_panel_welding_review_survives_cnc_context_round_trip(qtbot, monkeypatch):
    parent, panel, source = _real_panel(qtbot, monkeypatch, "welding")
    try:
        qtbot.waitUntil(lambda: "welding" in panel.extension_host.mounts, timeout=10000)
        host = panel.extension_host
        assert host.error == "" and not host.failed_installs
        workspace = panel.findChild(WeldingWorkspace)
        assert workspace is not None and workspace.isVisible()
        assert workspace.open_action in parent._selector_file_menu.actions()
        assert workspace.save_action in parent._selector_file_menu.actions()
        assert not hasattr(panel, "industrial_cv_workspace")
        qtbot.mouseClick(workspace.capture, Qt.MouseButton.LeftButton)
        assert workspace.review.source.ref == source.canonical_source_ref
        qtbot.mouseClick(workspace.run, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: not workspace.jobs.is_running, timeout=5000)
        assert workspace.candidates.count() == 1, workspace.status.text()
        qtbot.mouseClick(workspace.accept, Qt.MouseButton.LeftButton)
        accepted = workspace.review
        assert accepted.candidates[0].status == "accepted"
        assert not np.shares_memory(workspace._snapshot.image, source.image)

        _switch_context(parent, panel, "cnc_planar")
        assert "cnc" in host.mounts
        assert not workspace.isVisible() and not workspace.isEnabled()
        assert not workspace.open_action.isVisible() and not workspace.open_action.isEnabled()
        cnc = panel.findChild(QWidget, "cncPlanarWorkspace")
        assert cnc is not None and cnc.isVisible()
        assert not hasattr(parent, "_industrial_program_preparation")
        assert not hasattr(parent, "_run_inspection_window")
        assert workspace.review == accepted

        _switch_context(parent, panel, "welding")
        assert panel.findChild(WeldingWorkspace) is workspace
        assert workspace.isVisible() and workspace.isEnabled()
        assert workspace.review == accepted
        assert workspace.accept.isEnabled()
        assert not cnc.isVisible() and not cnc.isEnabled()
        assert workspace.review.source.digest == accepted.source.digest
    finally:
        _shutdown_real_panel(panel, qtbot)


def test_actual_parent_contribution_loses_host_ports_while_surface_is_suppressed(qtbot, monkeypatch):
    original = get_registry()
    captured = {}
    industrial = original.mode("industrial")
    def capture_host(host):
        captured["host"] = host
        return industrial.install(host)
    specs = [
        replace(spec, install=capture_host) if spec.id == industrial.id else spec
        for mode in original.modes() for spec in original.contexts(mode.mode)
    ]
    registry = PluginRegistry(specs)
    monkeypatch.setattr("mode_plugins.catalog.get_registry", lambda: registry)
    monkeypatch.setattr("mode_plugins.qt_host.get_registry", lambda: registry)
    parent, panel, source = _real_panel(qtbot, monkeypatch, "default")
    try:
        qtbot.waitUntil(lambda: industrial.id in panel.extension_host.mounts, timeout=10000)
        assert panel.extension_host.error == "" and not panel.extension_host.failed_installs
        parent_host = captured["host"]
        old_widget = panel.industrial_cv_workspace
        assert parent_host.image_snapshot().source_ref == source.canonical_source_ref
        assert parent_host.service("industrial.program").parent is parent
        preferences = parent_host.service("plugin.preferences")
        _switch_context(parent, panel, "welding")
        assert not old_widget.isVisible() and not old_widget.isEnabled()
        with pytest.raises(RuntimeError, match="extension_context_inactive"):
            parent_host.image_snapshot()
        with pytest.raises(RuntimeError, match="extension_context_inactive"):
            parent_host.service("industrial.program")
        with pytest.raises(RuntimeError, match="extension_context_inactive"):
            preferences.snapshot()
        from PySide6.QtGui import QAction
        from mode_plugins.api import PluginHandle
        for mutation in (lambda: parent_host.add_widget(QWidget()),
                         lambda: parent_host.add_action(QAction(parent)),
                         lambda: parent_host.own_lifecycle(PluginHandle())):
            with pytest.raises(RuntimeError, match="extension_context_inactive"):
                mutation()
        assert not hasattr(parent, "_industrial_program_preparation")
        _switch_context(parent, panel, "default")
        assert panel.industrial_cv_workspace is old_widget
        assert old_widget.isVisible() and old_widget.isEnabled()
        assert parent_host.image_snapshot().source_ref == source.canonical_source_ref
    finally:
        _shutdown_real_panel(panel, qtbot)
