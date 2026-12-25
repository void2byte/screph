from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt
from PySide6.QtGui import QFocusEvent
from PySide6.QtWidgets import QApplication, QScrollArea, QSplitter

from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.ui.canvas.workspace import (
    CanvasPaneWidget,
    CanvasWorkspaceWidget,
)

_APP = QApplication.instance() or QApplication([])


def _pane(
    pane_id: str,
    label: str,
    *,
    read_only: bool,
) -> CanvasPaneWidget:
    view = CanvasWidgetView()
    scroll = QScrollArea()
    scroll.setWidget(view)
    scroll.setWidgetResizable(False)
    return CanvasPaneWidget(
        pane_id=pane_id,
        canvas_view=view,
        scroll_area=scroll,
        read_only=read_only,
        linked=True,
        label=label,
    )


def _workspace() -> CanvasWorkspaceWidget:
    workspace = CanvasWorkspaceWidget(
        primary_pane=_pane("primary", "View A", read_only=False)
    )
    workspace.set_pane_factory(
        lambda pane_id, label: _pane(
            pane_id,
            label,
            read_only=True,
        )
    )
    return workspace


def test_workspace_supports_single_two_three_and_four_pane_layouts() -> None:
    workspace = _workspace()
    events: list[str] = []
    workspace.layout_changed.connect(events.append)

    workspace.set_split_vertical_layout()
    assert workspace.layout_mode == "split_vertical"
    assert [pane.pane_id for pane in workspace.panes()] == ["primary", "view_b"]
    assert isinstance(workspace._content_widget, QSplitter)
    assert workspace._content_widget.orientation() == Qt.Orientation.Horizontal
    assert all(not pane.header.isHidden() for pane in workspace.panes())
    assert workspace.pane("view_b").read_only is True

    workspace.set_split_horizontal_layout()
    assert len(workspace.panes()) == 2
    assert workspace._content_widget.orientation() == Qt.Orientation.Vertical

    workspace.set_three_pane_layout()
    assert workspace.layout_mode == "three_pane"
    assert [pane.pane_id for pane in workspace.panes()] == [
        "primary",
        "view_b",
        "view_c",
    ]
    assert len(workspace.splitters()) == 2

    workspace.set_grid_2x2_layout()
    assert workspace.layout_mode == "grid_2x2"
    assert [pane.title_label.text() for pane in workspace.panes()] == [
        QCoreApplication.translate("CanvasWorkspaceWidget", title)
        for title in ("View A", "View B", "View C", "View D")
    ]
    assert len(workspace.panes()) == 4
    assert len(workspace.splitters()) == 3
    assert events == [
        "split_vertical",
        "split_horizontal",
        "three_pane",
        "grid_2x2",
    ]


def test_grid_splitter_sizes_roundtrip_by_structural_path(qtbot) -> None:
    workspace = _workspace()
    qtbot.addWidget(workspace)
    workspace.resize(1000, 700)
    workspace.set_grid_2x2_layout()
    workspace.show()
    _APP.processEvents()

    splitters = workspace._splitters_by_path()
    assert tuple(splitters) == ("root", "root/0", "root/1")
    splitters["root"].setSizes([250, 450])
    splitters["root/0"].setSizes([650, 350])
    splitters["root/1"].setSizes([300, 700])
    _APP.processEvents()
    saved = workspace.splitter_size_state()

    for splitter in splitters.values():
        splitter.setSizes([1, 1])
    _APP.processEvents()
    assert workspace.splitter_size_state() != saved

    assert workspace.restore_splitter_size_state(saved) == 3
    _APP.processEvents()
    assert workspace.splitter_size_state() == saved


def test_layout_menu_actions_change_and_track_workspace_layout(qtbot) -> None:
    workspace = _workspace()
    qtbot.addWidget(workspace)
    removed = []
    attached = []
    detached = []
    workspace.pane_removed.connect(removed.append)
    workspace.set_pane_lifecycle(
        attach=lambda pane: attached.append(pane.pane_id),
        detach=detached.append,
    )

    workspace.layout_actions[workspace.SPLIT_VERTICAL_LAYOUT].trigger()

    assert workspace.layout_mode == workspace.SPLIT_VERTICAL_LAYOUT
    assert workspace.layout_actions[workspace.SPLIT_VERTICAL_LAYOUT].isChecked()
    assert len(workspace.panes()) == 2

    workspace.set_grid_2x2_layout()

    assert workspace.layout_actions[workspace.GRID_LAYOUT].isChecked()
    assert not workspace.layout_actions[workspace.SPLIT_VERTICAL_LAYOUT].isChecked()

    retained_b = workspace.pane("view_b")
    workspace.layout_actions[workspace.SPLIT_HORIZONTAL_LAYOUT].trigger()

    assert workspace.layout_mode == workspace.SPLIT_HORIZONTAL_LAYOUT
    assert tuple(pane.pane_id for pane in workspace.panes()) == (
        "primary",
        "view_b",
    )
    assert workspace.pane("view_b") is retained_b
    assert workspace._content_widget.orientation() == Qt.Orientation.Vertical
    assert removed == ["view_c", "view_d"]
    assert detached == ["view_c", "view_d"]

    workspace.layout_actions[workspace.SINGLE_LAYOUT].trigger()

    assert workspace.layout_mode == workspace.SINGLE_LAYOUT
    assert workspace.panes() == (workspace.primary_pane(),)
    assert workspace.layout_actions[workspace.SINGLE_LAYOUT].isChecked()
    assert workspace.primary_pane().header.isHidden()
    assert removed == ["view_c", "view_d", "view_b"]
    assert attached == ["view_b", "view_c", "view_d"]
    assert detached == ["view_c", "view_d", "view_b"]


def test_layout_factory_failure_rolls_back_without_detaching_primary(qtbot) -> None:
    workspace = CanvasWorkspaceWidget(
        primary_pane=_pane("primary", "View A", read_only=False)
    )
    qtbot.addWidget(workspace)
    created = []
    removed = []
    workspace.pane_added.connect(lambda pane: created.append(pane.pane_id))
    workspace.pane_removed.connect(removed.append)

    def failing_factory(pane_id: str, label: str):
        if pane_id == "view_c":
            raise RuntimeError("replica construction failed")
        return _pane(pane_id, label, read_only=True)

    workspace.set_pane_factory(failing_factory)

    with pytest.raises(RuntimeError, match="replica construction failed"):
        workspace.set_grid_2x2_layout()

    assert workspace.layout_mode == workspace.SINGLE_LAYOUT
    assert workspace.panes() == (workspace.primary_pane(),)
    assert workspace._content_widget is workspace.primary_pane()
    assert workspace.layout().indexOf(workspace.primary_pane()) >= 0
    assert created == ["view_b"]
    assert removed == ["view_b"]


def test_pane_lifecycle_failure_rolls_back_external_registrations(qtbot) -> None:
    workspace = CanvasWorkspaceWidget(
        primary_pane=_pane("primary", "View A", read_only=False)
    )
    qtbot.addWidget(workspace)
    registered: set[str] = set()
    detached: list[str] = []

    workspace.set_pane_factory(
        lambda pane_id, label: _pane(
            pane_id,
            label,
            read_only=True,
        )
    )

    def attach(pane: CanvasPaneWidget) -> None:
        registered.add(pane.pane_id)
        if pane.pane_id == "view_c":
            raise RuntimeError("projection registration failed")

    def detach(pane_id: str) -> None:
        detached.append(pane_id)
        registered.discard(pane_id)

    workspace.set_pane_lifecycle(attach=attach, detach=detach)

    with pytest.raises(RuntimeError, match="projection registration failed"):
        workspace.set_grid_2x2_layout()

    assert workspace.layout_mode == workspace.SINGLE_LAYOUT
    assert workspace.panes() == (workspace.primary_pane(),)
    assert registered == set()
    assert detached == ["view_c", "view_b"]


def test_batch_detach_failure_restores_external_and_internal_collection(qtbot) -> None:
    workspace = CanvasWorkspaceWidget(
        primary_pane=_pane("primary", "View A", read_only=False)
    )
    qtbot.addWidget(workspace)
    registered: set[str] = set()
    fail_detach = False

    workspace.set_pane_factory(
        lambda pane_id, label: _pane(pane_id, label, read_only=True)
    )

    def attach(pane: CanvasPaneWidget) -> None:
        registered.add(pane.pane_id)

    def detach(pane_id: str) -> None:
        if fail_detach and pane_id == "view_c":
            raise RuntimeError("projection detach failed")
        registered.discard(pane_id)

    workspace.set_pane_lifecycle(attach=attach, detach=detach)
    assert workspace.set_grid_2x2_layout().ok
    original_panes = workspace.panes()
    removed = []
    workspace.pane_removed.connect(removed.append)
    fail_detach = True

    with pytest.raises(RuntimeError, match="projection detach failed"):
        workspace.retain_panes(("primary",))

    assert workspace.layout_mode == "grid_2x2"
    assert workspace.panes() == original_panes
    assert registered == {"view_b", "view_c", "view_d"}
    assert removed == []


def test_programmatic_smaller_layout_requires_explicit_retention() -> None:
    workspace = _workspace()
    removed: list[str] = []
    workspace.pane_removed.connect(removed.append)
    workspace.set_grid_2x2_layout()

    rejected = workspace.set_single_layout()

    assert not rejected.ok
    assert tuple(pane.pane_id for pane in workspace.panes()) == (
        "primary",
        "view_b",
        "view_c",
        "view_d",
    )
    assert removed == []

    assert workspace.retain_panes(("primary",)).ok

    assert workspace.panes() == (workspace.primary_pane(),)
    assert workspace.layout_mode == "single"
    assert workspace.header.isHidden()
    assert workspace.primary_pane().header.isHidden()
    assert workspace.findChildren(QSplitter) == []
    assert removed == ["view_b", "view_c", "view_d"]


def test_active_close_and_link_actions_are_explicit() -> None:
    workspace = _workspace()
    workspace.set_grid_2x2_layout()
    active_events = []
    link_events = []
    workspace.active_pane_changed.connect(active_events.append)
    workspace.pane_linked_changed.connect(
        lambda pane_id, linked: link_events.append((pane_id, linked))
    )

    assert workspace.activate_pane("view_c").ok
    assert workspace.active_pane().pane_id == "view_c"
    assert workspace.set_pane_linked("view_c", False).ok
    assert workspace.pane("view_c").linked is False
    retained_b = workspace.pane("view_b")
    retained_d = workspace.pane("view_d")
    assert workspace.close_pane("view_c").ok

    assert workspace.layout_mode == "three_pane"
    assert tuple(pane.pane_id for pane in workspace.panes()) == (
        "primary",
        "view_b",
        "view_d",
    )
    assert workspace.pane("view_b") is retained_b
    assert workspace.pane("view_d") is retained_d
    assert workspace.active_pane() is workspace.primary_pane()
    assert active_events[0].pane_id == "view_c"
    assert active_events[-1] is workspace.primary_pane()
    assert link_events == [("view_c", False)]
    close_result = workspace.close_pane("primary")
    assert not close_result.ok
    assert (
        close_result.primary_issue.code
        == "canvas_workspace_primary_pane_close_rejected"
    )


def test_close_publishes_only_selected_identity_and_preserves_assignments() -> None:
    workspace = _workspace()
    assert workspace.set_grid_2x2_layout().ok
    assignments = {
        "primary": "source",
        "view_b": "processed-b",
        "view_c": "artifact-c",
        "view_d": "segmentation-d",
    }
    detached = []

    def remove_assignment(pane_id: str) -> None:
        detached.append(pane_id)
        assignments.pop(pane_id, None)

    workspace.pane_detached.connect(remove_assignment)

    assert workspace.close_pane("view_c").ok

    assert detached == ["view_c"]
    assert assignments == {
        "primary": "source",
        "view_b": "processed-b",
        "view_d": "segmentation-d",
    }


def test_restore_collection_supports_holes_and_saved_secondary_order() -> None:
    workspace = _workspace()

    restored = workspace.restore_pane_collection(
        ("primary", "view_d", "view_b")
    )

    assert restored.ok
    assert restored.value == ("primary", "view_d", "view_b")
    assert workspace.layout_mode == "three_pane"
    assert tuple(pane.pane_id for pane in workspace.panes()) == restored.value
    assert workspace.pane("view_c") is None


def test_primary_pane_cannot_be_removed_from_viewport_link_group() -> None:
    workspace = _workspace()
    primary = workspace.primary_pane()
    events = []
    workspace.pane_linked_changed.connect(
        lambda pane_id, linked: events.append((pane_id, linked))
    )

    assert workspace.set_pane_linked("primary", False).ok

    assert primary.linked is True
    assert primary.link_button.isChecked() is True
    assert primary.link_button.isEnabled() is False
    assert events == []


def test_secondary_view_suppresses_document_interaction_signals() -> None:
    pane = _pane("view_b", "View B", read_only=True)
    view = pane.canvas_view
    presses = []
    moves = []
    releases = []
    pointers = []
    view.mouse_press_signal.connect(presses.append)
    view.mouse_move_signal.connect(moves.append)
    view.mouse_release_signal.connect(releases.append)
    view.viewport_pointer_moved.connect(pointers.append)

    press = MagicMock()
    press.button.return_value = Qt.MouseButton.LeftButton
    press.position.return_value = QPointF(10.0, 10.0)
    press.globalPosition.return_value = QPointF(10.0, 10.0)
    move = MagicMock()
    move.position.return_value = QPointF(12.0, 11.0)
    move.globalPosition.return_value = QPointF(12.0, 11.0)
    release = MagicMock()
    release.button.return_value = Qt.MouseButton.LeftButton
    release.position.return_value = QPointF(12.0, 11.0)

    view.mousePressEvent(press)
    view.mouseMoveEvent(move)
    view.mouseReleaseEvent(release)

    assert presses == []
    assert moves == []
    assert releases == []
    assert pointers == [move]
    press.accept.assert_called_once()
    move.accept.assert_called_once()
    release.accept.assert_called_once()


def test_focus_loss_cancels_local_pan_and_space_state() -> None:
    pane = _pane("primary", "View A", read_only=False)
    view = pane.canvas_view
    focus_losses = []
    view.interaction_focus_lost.connect(lambda: focus_losses.append(True))
    key_press = MagicMock()
    key_press.key.return_value = Qt.Key.Key_Space
    key_press.isAutoRepeat.return_value = False
    view.keyPressEvent(key_press)
    pointer_press = MagicMock()
    pointer_press.button.return_value = Qt.MouseButton.LeftButton
    pointer_press.position.return_value = QPointF(1.0, 1.0)
    pointer_press.globalPosition.return_value = QPointF(10.0, 10.0)
    view.mousePressEvent(pointer_press)
    assert view.input_state().is_panning is True
    assert view.input_state().space_pan_active is True

    view.focusOutEvent(
        QFocusEvent(
            QEvent.Type.FocusOut,
            Qt.FocusReason.ActiveWindowFocusReason,
        )
    )

    assert view.input_state().is_panning is False
    assert view.input_state().space_pan_active is False
    assert view.input_state().is_profile_dragging is False
    assert view.cursor().shape() == Qt.CursorShape.ArrowCursor
    assert focus_losses == [True]


def test_layout_rejects_unsupported_mode_and_missing_factory() -> None:
    primary = _pane("primary", "View A", read_only=False)
    workspace = CanvasWorkspaceWidget(primary_pane=primary)

    result = workspace.set_layout("three_up")
    assert not result.ok
    assert result.primary_issue.code == "canvas_workspace_layout_unsupported"
    with pytest.raises(RuntimeError, match="factory"):
        workspace.set_split_vertical_layout()


def test_rejected_layout_action_restores_checked_state_and_publishes_issue() -> None:
    workspace = _workspace()
    assert workspace.set_grid_2x2_layout().ok
    assert workspace.activate_pane("view_b").ok
    workspace.set_activation_guard(lambda _pane: False, owner=workspace)
    observed = []
    workspace.command_failed.connect(observed.append)

    workspace.layout_actions[workspace.SINGLE_LAYOUT].trigger()

    assert workspace.layout_mode == workspace.GRID_LAYOUT
    assert workspace.layout_actions[workspace.GRID_LAYOUT].isChecked()
    assert not workspace.layout_actions[workspace.SINGLE_LAYOUT].isChecked()
    assert len(observed) == 1
    assert observed[0].code == "canvas_workspace_layout_rejected"
    assert observed[0].context["active_pane_id"] == "view_b"
    assert observed[0].context["capacity"] == 1


def test_reorder_and_readd_preserve_stable_pane_identity() -> None:
    workspace = _workspace()
    assert workspace.set_grid_2x2_layout().ok
    pane_b = workspace.pane("view_b")
    pane_d = workspace.pane("view_d")
    pane_b.set_linked(False)
    pane_d.title_label.setText("Evidence D")

    assert workspace.close_pane("view_c").ok
    assert workspace.reorder_panes(("primary", "view_d", "view_b")).ok

    assert tuple(pane.pane_id for pane in workspace.panes()) == (
        "primary",
        "view_d",
        "view_b",
    )
    assert workspace.pane("view_b") is pane_b
    assert workspace.pane("view_b").linked is False
    assert workspace.pane("view_d") is pane_d
    assert workspace.pane("view_d").title_label.text() == "Evidence D"

    added = workspace.add_pane()
    assert added.ok and added.value == "view_c"
    assert workspace.layout_mode == "grid_2x2"
    assert tuple(pane.pane_id for pane in workspace.panes()) == (
        "primary",
        "view_d",
        "view_b",
        "view_c",
    )


def test_main_window_composition_keeps_one_document_controller() -> None:
    source = Path("screen_selector/selector/ui/shell/main_window_setup.py").read_text(
        encoding="utf-8"
    )
    composition_source = Path(
        "screen_selector/selector/application/canvas/composition.py"
    ).read_text(encoding="utf-8")

    assert source.count("CanvasController(") == 1
    assert "create_replica_pane" in source
    factory_source = source.split("def create_replica_pane", 1)[1].split(
        "def attach_replica_pane",
        1,
    )[0]
    assert "CanvasController(" not in factory_source
    assert "CanvasWidgetView()" in factory_source
    assert "read_only=False" in factory_source
    assert "._selection_style" not in factory_source
    assert ".selection_style()" in factory_source
    assert "projection_hub.register_pane" not in factory_source
    assert "CanvasSubsystemFactory().create(" in source
    assert "workspace.set_pane_lifecycle(" in composition_source
    assert "CanvasInteractionSession" in composition_source
    assert "CanvasInteractionRouter" in composition_source
