from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QScrollArea

from screen_selector.selector.application.canvas.workspace.transaction import (CanvasWorkspaceMutationRejected, CanvasWorkspaceRollbackError, CanvasWorkspaceTransaction)
from screen_selector.selector.application.canvas.presentations.comparison_service import (CanvasComparisonService)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationKind,
    CanvasPresentationSpec,
)
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.ui.canvas.workspace import (
    CanvasPaneWidget,
    CanvasWorkspaceWidget,
)


_APP = QApplication.instance() or QApplication([])


def _pane(pane_id: str, label: str) -> CanvasPaneWidget:
    view = CanvasWidgetView()
    scroll = QScrollArea()
    scroll.setWidget(view)
    return CanvasPaneWidget(
        pane_id=pane_id,
        canvas_view=view,
        scroll_area=scroll,
        label=label,
    )


def _workspace() -> CanvasWorkspaceWidget:
    workspace = CanvasWorkspaceWidget(primary_pane=_pane("primary", "View A"))
    workspace.set_pane_factory(_pane)
    return workspace


class _Controller(QObject):
    presentation_registered = Signal(object)
    presentation_removed = Signal(str)
    assignment_changed = Signal(str, str)

    def __init__(
        self,
        *,
        reject_assignment: tuple[str, str] | None = None,
        reject_remove: bool = False,
    ):
        super().__init__()
        self._specs = {
            "source": CanvasPresentationSpec(
                "source",
                CanvasPresentationKind.SOURCE,
                "Source",
            )
        }
        self._assignments = {"primary": "source"}
        self._reject_assignment = reject_assignment
        self._reject_remove = reject_remove

    def spec(self, presentation_id: str):
        return self._specs.get(presentation_id)

    def register(self, spec):
        self._specs[spec.presentation_id] = spec
        self.presentation_registered.emit(spec)
        return spec

    def remove(self, presentation_id: str) -> bool:
        if self._reject_remove:
            return False
        if presentation_id not in self._specs or presentation_id == "source":
            return False
        self._specs.pop(presentation_id)
        for pane_id, assigned in tuple(self._assignments.items()):
            if assigned == presentation_id:
                self._assignments[pane_id] = "source"
        self.presentation_removed.emit(presentation_id)
        return True

    def assignment(self, pane_id: str) -> str:
        return self._assignments.get(pane_id, "")

    def assign(self, pane_id: str, presentation_id: str) -> bool:
        if self._reject_assignment == (pane_id, presentation_id):
            return False
        if presentation_id not in self._specs:
            return False
        self._assignments[pane_id] = presentation_id
        self.assignment_changed.emit(pane_id, presentation_id)
        return True


def _working_spec() -> CanvasPresentationSpec:
    return CanvasPresentationSpec(
        "working",
        CanvasPresentationKind.PROCESSED_RASTER,
        "Working",
    )


def test_transaction_publishes_one_immutable_final_workspace_envelope(qtbot):
    workspace = _workspace()
    qtbot.addWidget(workspace)
    controller = _Controller()
    legacy_layout = []
    legacy_active = []
    legacy_added = []
    attached = []
    controller_events = []
    commits = []
    workspace.layout_changed.connect(legacy_layout.append)
    workspace.active_pane_changed.connect(
        lambda pane: legacy_active.append(pane.pane_id)
    )
    workspace.pane_added.connect(lambda pane: legacy_added.append(pane.pane_id))
    workspace.pane_attached.connect(lambda pane: attached.append(pane.pane_id))
    workspace.workspace_committed.connect(commits.append)
    controller.presentation_registered.connect(
        lambda spec: controller_events.append(("registered", spec.presentation_id))
    )
    controller.assignment_changed.connect(
        lambda pane_id, presentation_id: controller_events.append(
            (pane_id, presentation_id)
        )
    )

    with CanvasWorkspaceTransaction(
        workspace=workspace,
        presentation_controller=controller,
        operation="test.comparison",
    ) as transaction:
        transaction.set_layout("split_vertical")
        transaction.register(_working_spec())
        transaction.assign("primary", "working")
        transaction.assign("view_b", "source")
        transaction.activate("view_b")
        transaction.commit()

    assert attached == ["view_b"]
    assert legacy_layout == []
    assert legacy_active == []
    assert legacy_added == []
    assert controller_events == []
    assert len(commits) == 1
    envelope = commits[0]
    assert envelope.operation == "test.comparison"
    assert envelope.revision == 1
    assert envelope.before.layout == "single"
    assert envelope.before.pane_ids == ("primary",)
    assert envelope.after.layout == "split_vertical"
    assert envelope.after.active_pane_id == "view_b"
    assert envelope.added_pane_ids == ("view_b",)
    assert envelope.assignments_before == (("primary", "source"),)
    assert envelope.assignments_after == (
        ("primary", "working"),
        ("view_b", "source"),
    )
    assert envelope.registered_presentation_ids == ("working",)
    assert not envelope.rolled_back
    with pytest.raises(AttributeError):
        envelope.operation = "changed"


def test_successful_rollback_hides_all_transient_state(qtbot):
    workspace = _workspace()
    qtbot.addWidget(workspace)
    controller = _Controller(reject_assignment=("view_b", "source"))
    legacy_events = []
    attached = []
    detached = []
    controller_events = []
    commits = []
    workspace.layout_changed.connect(lambda value: legacy_events.append(value))
    workspace.pane_added.connect(
        lambda pane: legacy_events.append(f"added:{pane.pane_id}")
    )
    workspace.pane_removed.connect(
        lambda pane_id: legacy_events.append(f"removed:{pane_id}")
    )
    workspace.pane_attached.connect(lambda pane: attached.append(pane.pane_id))
    workspace.pane_detached.connect(detached.append)
    workspace.workspace_committed.connect(commits.append)
    controller.presentation_registered.connect(
        lambda spec: controller_events.append(("registered", spec.presentation_id))
    )
    controller.presentation_removed.connect(
        lambda presentation_id: controller_events.append(
            ("removed", presentation_id)
        )
    )
    controller.assignment_changed.connect(
        lambda pane_id, presentation_id: controller_events.append(
            (pane_id, presentation_id)
        )
    )

    with pytest.raises(CanvasWorkspaceMutationRejected):
        with CanvasWorkspaceTransaction(
            workspace=workspace,
            presentation_controller=controller,
            operation="test.rollback",
        ) as transaction:
            transaction.set_layout("split_vertical")
            transaction.register(_working_spec())
            transaction.assign("primary", "working")
            transaction.assign("view_b", "source")
            transaction.commit()

    assert workspace.layout_mode == "single"
    assert tuple(pane.pane_id for pane in workspace.panes()) == ("primary",)
    assert controller.spec("working") is None
    assert controller.assignment("primary") == "source"
    assert attached == ["view_b"]
    assert detached == ["view_b"]
    assert legacy_events == []
    assert controller_events == []
    assert commits == []

    workspace.set_split_vertical_layout()
    assert legacy_events == ["added:view_b", "split_vertical"]


def test_comparison_to_smaller_template_has_no_hidden_removal_or_assignment(qtbot):
    workspace = _workspace()
    qtbot.addWidget(workspace)
    assert workspace.set_grid_2x2_layout().ok
    controller = _Controller()
    for pane in workspace.panes():
        assert controller.assign(pane.pane_id, "source")
    assignments_before = dict(controller._assignments)
    panes_before = workspace.panes()
    service = CanvasComparisonService(
        workspace=workspace,
        presentation_controller=controller,
    )

    result = service.open_canvas_comparison(
        ("source",),
        layout="split_vertical",
    )

    assert not result.ok
    assert result.primary_issue.code == "canvas_workspace_layout_rejected"
    assert workspace.layout_mode == "grid_2x2"
    assert workspace.panes() == panes_before
    assert controller._assignments == assignments_before


def test_incomplete_rollback_publishes_residual_state_and_error(qtbot):
    workspace = _workspace()
    qtbot.addWidget(workspace)
    controller = _Controller(
        reject_assignment=("view_b", "source"),
        reject_remove=True,
    )
    commits = []
    controller_events = []
    workspace.workspace_committed.connect(commits.append)
    controller.presentation_registered.connect(
        lambda spec: controller_events.append(("registered", spec.presentation_id))
    )

    with pytest.raises(CanvasWorkspaceRollbackError, match="rollback was incomplete"):
        with CanvasWorkspaceTransaction(
            workspace=workspace,
            presentation_controller=controller,
            operation="test.incomplete_rollback",
        ) as transaction:
            transaction.set_layout("split_vertical")
            transaction.register(_working_spec())
            transaction.assign("primary", "working")
            transaction.assign("view_b", "source")
            transaction.commit()

    assert workspace.layout_mode == "single"
    assert controller.assignment("primary") == "source"
    assert controller.spec("working") is not None
    assert controller_events == []
    assert len(commits) == 1
    envelope = commits[0]
    assert envelope.rolled_back
    assert envelope.rollback_errors == (
        "remove_presentation:working",
        "postcondition_remove_presentation:working",
    )
    assert envelope.changed
