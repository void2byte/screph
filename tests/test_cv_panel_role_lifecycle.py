from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from screen_selector.cv.panel.context_ports import (
    CallbackResultPort,
    CVPanelContextPorts,
    DisabledHistoryPort,
    DisabledOverlayPort,
    LocalCVPanelSettingsPort,
    LocalCVPanelStatePort,
)


class _Emitter(QObject):
    changed = Signal(int)


class _Jobs:
    def __init__(self):
        self.shutdown_calls = 0

    def submit(self, request, callback):
        del request, callback
        return True

    def cancel(self, reason=""):
        del reason
        return True

    def shutdown(self):
        self.shutdown_calls += 1


class _UnusedInput:
    def capture_selected_roi(self, panel):
        del panel
        return None

    def capture_full_image(self, panel):
        del panel
        return None


class _UnusedRecipe:
    pass


class _Dialog:
    def __init__(self):
        self.closed = 0

    def close(self):
        self.closed += 1


def test_shutdown_disconnects_external_signals_jobs_and_dialogs_once(qtbot):
    from screen_selector.cv.panel.context_adapters import build_presentation_panel_ports
    from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
    from screen_selector.cv.panel.execution_context import CVExecutionContextToken, CVPanelExecutionContext
    from screen_selector.selector.ui.cv_panel import CVPanel
    import numpy as np
    from PySide6.QtWidgets import QWidget

    token = CVExecutionContextToken("presentation:p", 0, 0, 0, "p", 1)
    context = CVPanelExecutionContext.presentation_full_image(
        owner_id=token.owner_id, context_token=token
    )
    snapshot = CVPanelInputSnapshot(
        np.zeros((4, 4, 3), dtype=np.uint8),
        (0, 0, 4, 4),
        "source",
        0,
        0,
        presentation_id="source",
        material_revision=1,
        applied_pipeline_revision=1,
    )
    parent = QWidget()
    qtbot.addWidget(parent)
    panel = CVPanel(
        parent,
        execution_context=context,
        context_ports=build_presentation_panel_ports(
            context=context, input_provider=lambda: snapshot
        ),
    )
    qtbot.addWidget(panel)
    emitter = _Emitter()
    calls = []
    slot = calls.append
    panel.bind_external_signal(emitter.changed, slot)
    panel.bind_external_signal(emitter.changed, slot)
    dialog = _Dialog()
    panel._cv_owned_dialogs.append(dialog)
    jobs = panel.context_ports.jobs

    emitter.changed.emit(1)
    panel.shutdown()
    panel.shutdown()
    emitter.changed.emit(2)

    assert calls == [1]
    assert panel.context_ports._closed is True
    assert getattr(jobs, "_active_request", None) is None
    assert dialog.closed == 1


def test_context_ports_close_is_idempotent():
    jobs = _Jobs()
    ports = CVPanelContextPorts(
        input=_UnusedInput(),
        settings=LocalCVPanelSettingsPort(),
        state=LocalCVPanelStatePort(),
        result=CallbackResultPort(),
        history=DisabledHistoryPort(),
        overlay=DisabledOverlayPort(),
        recipe=_UnusedRecipe(),
        jobs=jobs,
    )
    ports.close()
    ports.close()
    assert jobs.shutdown_calls == 1
