"""Detach the real Assistant bridge before CVPanel shutdown and Qt deletion.

Use the existing presentation-panel factory and real Qt senders/bridge. This
qualifies orderly panel shutdown, not raw deletion without shutdown, running
CV/LLM jobs, or the complete Selector/Application close and autosave workflow.
"""

import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from shiboken6 import isValid

from ai_agent.integrations.cv_signal_bridge import install_cv_signal_bridge
from tests.test_cv_panel_roles import _presentation


@pytest.fixture
def panel(qapp):
    # The test deliberately deletes these C++ widgets while retaining wrappers.
    # Collect the factory's widgets instead of letting qtbot close them twice.
    owned = []
    instance = None
    try:
        instance = _presentation(SimpleNamespace(addWidget=owned.append))
        yield instance
    finally:
        if instance is not None and isValid(instance):
            instance.shutdown()
        for widget in reversed(owned):
            if isValid(widget):
                widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


@pytest.mark.parametrize("entry", ["shutdown", "close"])
def test_bridge_detaches_before_panel_resources_and_native_destruction(
    panel, monkeypatch, caplog, entry
):
    runtime = SimpleNamespace(publish_event=Mock())
    bridge = install_cv_signal_bridge(panel, runtime)
    assert install_cv_signal_bridge(panel, runtime) is bridge
    foreign_result, foreign_mode = Mock(), Mock()
    destroyed = []
    panel.result_ready.connect(foreign_result)
    panel.mode_box.currentIndexChanged.connect(foreign_mode)
    panel.destroyed.connect(lambda *_: destroyed.append(True))
    payload = {"metrics": {"status": "ok"}}

    # Positive controls for the actual panel signal and a child sender.
    panel.result_ready.emit(payload)
    panel.mode_box.currentIndexChanged.emit(panel.mode_box.currentIndex())
    assert runtime.publish_event.call_count == 2
    foreign_result.assert_called_once_with(payload)
    foreign_mode.assert_called_once()
    runtime.publish_event.reset_mock()
    foreign_result.reset_mock()
    foreign_mode.reset_mock()

    disconnect = Mock(wraps=bridge.disconnect)
    monkeypatch.setattr(bridge, "disconnect", disconnect)
    shutdown_states = []
    original_shutdown = panel.auto_tune_tasks.shutdown

    def observe_resource_shutdown():
        shutdown_states.append(bridge.connected)
        panel.result_ready.emit(payload)
        original_shutdown()

    monkeypatch.setattr(panel.auto_tune_tasks, "shutdown", observe_resource_shutdown)
    caplog.set_level(logging.ERROR, logger="ai_agent.integrations.cv_signal_bridge")
    if entry == "close":
        assert panel.close()
    else:
        panel.shutdown()

    assert shutdown_states == [False]
    assert not bridge.connected
    assert not bridge._connections
    assert panel.context_ports._closed
    runtime.publish_event.assert_not_called()
    foreign_result.assert_called_once_with(payload)  # Not a blanket disconnect.
    foreign_mode.assert_not_called()

    panel.result_ready.emit(payload)
    panel.mode_box.currentIndexChanged.emit(panel.mode_box.currentIndex())
    assert foreign_result.call_count == 2
    foreign_mode.assert_called_once()
    runtime.publish_event.assert_not_called()
    panel.shutdown()
    disconnect.assert_called_once_with()

    # Match parent-owned native destruction after the explicit shutdown phase.
    parent = panel.parentWidget()
    parent.deleteLater()
    QCoreApplication.sendPostedEvents(parent, QEvent.Type.DeferredDelete.value)
    assert not isValid(panel)
    assert destroyed == [True]  # Independent destroyed subscribers survive.
    disconnect.assert_called_once_with()  # No late bridge callback on a dead sender.
    assert not [
        record for record in caplog.records
        if record.name == "ai_agent.integrations.cv_signal_bridge"
        and record.levelno >= logging.ERROR
    ]
