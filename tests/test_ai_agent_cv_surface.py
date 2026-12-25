from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QSizePolicy, QVBoxLayout, QWidget

from ai_agent.contracts import (
    ActionResult,
    ActionStatus,
    AgentContextSnapshot,
)
from ai_agent.ui import cv_integration


_APP = QApplication.instance() or QApplication([])


class _Runtime:
    def __init__(self) -> None:
        self.requests = []

    def preview_action(self, request):
        self.requests.append(request)
        return ActionResult(
            status=ActionStatus.PREVIEW,
            kind="cv.explain_current_state",
            competence="cv",
            message="CV state snapshot: ready",
            preview_payload={
                "cv_state": {
                    "mode": {"method": "Edges"},
                    "pipeline": {"graph_nodes": 2},
                }
            },
        )


def _context(*, method: str = "Edges", nodes: str = "2"):
    return AgentContextSnapshot(
        source="cv",
        competence="cv",
        subject_type="cv_panel",
        subject_id=method,
        metadata={
            "context_chips": [
                {"label": "method", "value": method},
                {"label": "nodes", "value": nodes},
            ],
            "cv_state": {"mode": {"method": method}},
        },
    )


def _make_panel(monkeypatch):
    runtime = _Runtime()
    cv_panel = QWidget()
    cv_panel.mw = QWidget()
    contexts = [_context()]

    monkeypatch.setattr(
        cv_integration,
        "ensure_cv_agent_runtime",
        lambda _panel: runtime,
    )
    monkeypatch.setattr(
        cv_integration,
        "build_cv_agent_context",
        lambda _panel: contexts[-1],
    )
    return cv_integration.CVAgentPanel(cv_panel), runtime, contexts


def test_surface_refresh_exposes_read_only_context_chips_and_status(monkeypatch):
    panel, runtime, contexts = _make_panel(monkeypatch)

    assert panel.surface_state.status is ActionStatus.PREVIEW
    assert panel.surface_state.context_chips == (
        ("method", "Edges"),
        ("nodes", "2"),
    )
    assert "method: Edges" in panel.context_chips_label.text()
    assert "nodes: 2" in panel.context_chips_label.text()
    assert "preview" in panel.status_label.text()
    assert '"graph_nodes": 2' in panel.state_view.toPlainText()

    contexts.append(_context(method="OCR", nodes="5"))
    panel.refresh_state()

    assert len(runtime.requests) == 2
    assert panel.surface_state.context.subject_id == "OCR"
    assert panel.surface_state.context_chips == (("method", "OCR"), ("nodes", "5"))
    assert "method: OCR" in panel.context_chips_label.text()


def test_surface_keeps_all_rows_and_state_view_above_working_minimum(monkeypatch):
    panel, _runtime, _contexts = _make_panel(monkeypatch)
    host = QWidget()
    host_layout = QVBoxLayout(host)
    panel.setParent(host)
    host_layout.addWidget(panel)
    host.resize(720, panel.minimumHeight() + 22)
    host.show()
    _APP.processEvents()
    _APP.processEvents()

    assert (
        panel.sizePolicy().verticalPolicy()
        == QSizePolicy.Policy.MinimumExpanding
    )
    assert panel.minimumHeight() >= panel.sizeHint().height()
    assert panel.state_view.minimumHeight() > 0
    assert panel.state_view.height() >= panel.state_view.minimumHeight()
    assert panel.state_view.geometry().bottom() <= panel.contentsRect().bottom()
    assert all(
        widget.height() > 0
        for widget in (
            panel.context_label,
            panel.context_chips_label,
            panel.refresh_btn,
            panel.status_label,
            panel.state_view,
        )
    )

    host.resize(280, panel.minimumHeight() + 22)
    for _ in range(4):
        _APP.processEvents()
    assert panel.minimumHeight() >= panel.layout().totalHeightForWidth(
        panel.width()
    )
    assert panel.state_view.height() >= panel.state_view.minimumHeight()

    host.close()


def test_surface_workspace_command_does_not_submit_initial_task(monkeypatch):
    panel, runtime, _contexts = _make_panel(monkeypatch)
    captured = {}

    def _open(parent, **kwargs):
        captured["parent"] = parent
        captured.update(kwargs)

    monkeypatch.setattr(cv_integration, "open_cv_agent_workspace_window", _open)

    panel.open_workspace()

    assert captured["parent"] is panel.cv_panel.mw
    assert captured["runtime"] is runtime
    assert captured["context"].source == "cv"
    assert captured["submit_initial_task"] is False


def test_surface_explain_command_opens_workspace_and_submits_task(monkeypatch):
    panel, runtime, _contexts = _make_panel(monkeypatch)
    captured = {}

    def _open(parent, **kwargs):
        captured["parent"] = parent
        captured.update(kwargs)

    monkeypatch.setattr(cv_integration, "open_cv_agent_workspace_window", _open)

    panel.explain_in_workspace()

    assert captured["parent"] is panel.cv_panel.mw
    assert captured["runtime"] is runtime
    assert captured["context"].source == "cv"
    assert captured["submit_initial_task"] is True
    assert "CV" in captured["initial_task"]
