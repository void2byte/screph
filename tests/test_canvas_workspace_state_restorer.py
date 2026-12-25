from __future__ import annotations

from screen_selector.local_state_service import SelectorCanvasWorkspaceState
from screen_selector.selector.application.canvas.workspace.state_restorer import (CanvasWorkspaceStateRestorer)
from screen_selector.selector.domain.canvas_diagnostics import (
    CanvasIssueCategory,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationKind,
    CanvasPresentationSpec,
)


class _Label:
    def __init__(self, text: str) -> None:
        self.value = text

    def setText(self, text: str) -> None:
        self.value = text


class _Pane:
    def __init__(self, pane_id: str) -> None:
        self.pane_id = pane_id
        self.title_label = _Label(pane_id)
        self.presentation_display_mode = "result"

    def set_presentation_display_mode(self, mode: str) -> None:
        self.presentation_display_mode = str(mode)


class _Splitter:
    def __init__(self) -> None:
        self.values = [1, 1]

    def count(self) -> int:
        return len(self.values)

    def setSizes(self, values) -> None:
        self.values = list(values)


class _Workspace:
    def __init__(self) -> None:
        self.layout_mode = "single"
        self._panes = (_Pane("primary"),)
        self._active = "primary"
        self.linked = {"primary": True}
        self.crop_modes = {}
        self.root_splitter = _Splitter()

    def set_layout(self, layout: str) -> bool:
        self.layout_mode = str(layout)
        count = {
            "single": 1,
            "split_vertical": 2,
            "split_horizontal": 2,
            "three_pane": 3,
            "grid_2x2": 4,
        }[self.layout_mode]
        current = tuple(pane.pane_id for pane in self._panes)
        if len(current) > count:
            return False
        available = ("primary", "view_b", "view_c", "view_d")
        ids = current + tuple(
            pane_id for pane_id in available if pane_id not in current
        )[: count - len(current)]
        by_id = {pane.pane_id: pane for pane in self._panes}
        self._panes = tuple(by_id.get(pane_id, _Pane(pane_id)) for pane_id in ids)
        if self._active not in ids:
            self._active = "primary"
        return True

    def restore_pane_collection(self, pane_ids) -> bool:
        ids = tuple(str(pane_id) for pane_id in pane_ids)
        by_id = {pane.pane_id: pane for pane in self._panes}
        self._panes = tuple(by_id.get(pane_id, _Pane(pane_id)) for pane_id in ids)
        if self._active not in ids:
            self._active = "primary"
        return True

    def panes(self):
        return self._panes

    def pane(self, pane_id: str):
        return next(
            (pane for pane in self._panes if pane.pane_id == pane_id),
            None,
        )

    def active_pane(self):
        return self.pane(self._active)

    def activate_pane(self, pane_id: str) -> bool:
        if self.pane(pane_id) is None:
            return False
        self._active = pane_id
        return True

    def set_pane_linked(self, pane_id: str, linked: bool) -> None:
        self.linked[pane_id] = bool(linked)

    def set_crop_source_mode_for(self, pane_id: str, mode: str) -> None:
        self.crop_modes[pane_id] = str(mode)

    def set_crop_source_mode(self, mode: str) -> None:
        self.crop_modes["primary"] = str(mode)

    def splitters(self):
        return (self.root_splitter,)

    def restore_splitter_size_state(self, values) -> int:
        self.root_splitter.setSizes(values["root"])
        return 1


class _Controller:
    SOURCE_PRESENTATION_ID = "source"

    def __init__(self, *, reject_assignment=()) -> None:
        self.specs = {
            "source": CanvasPresentationSpec(
                "source",
                CanvasPresentationKind.SOURCE,
                "Source",
            )
        }
        self.assignments = {"primary": "source"}
        self.reject_assignment = tuple(reject_assignment)

    def spec(self, presentation_id: str):
        return self.specs.get(presentation_id)

    def restore_descriptor(self, spec):
        self.specs[spec.presentation_id] = spec
        return spec

    def remove(self, presentation_id: str) -> bool:
        if presentation_id not in self.specs or presentation_id == "source":
            return False
        self.specs.pop(presentation_id)
        return True

    def assignment(self, pane_id: str) -> str:
        return self.assignments.get(pane_id, "")

    def assign(self, pane_id: str, presentation_id: str) -> bool:
        if (pane_id, presentation_id) == self.reject_assignment:
            return False
        if presentation_id not in self.specs:
            return False
        self.assignments[pane_id] = presentation_id
        return True


def _artifact_descriptor() -> dict:
    return CanvasPresentationSpec(
        "artifact-a",
        CanvasPresentationKind.RASTER_ARTIFACT,
        "Artifact A",
        artifact_ref="project://artifact-a",
    ).to_dict()


def test_restore_commits_core_and_reports_recoverable_section_issue() -> None:
    workspace = _Workspace()
    controller = _Controller()
    state = SelectorCanvasWorkspaceState(
        layout="split_vertical",
        active_pane_id="view_b",
        presentation_descriptors=(_artifact_descriptor(),),
        assignments={"primary": "source", "view_b": "artifact-a"},
        display_modes={"view_b": "inverted"},
        linked={"primary": True, "view_b": False},
        labels={"view_b": "Comparison", "missing": "stale"},
        splitter_sizes_by_path={"root": (300, 700)},
    )

    result = CanvasWorkspaceStateRestorer(
        workspace=workspace,
        presentation_controller=controller,
    ).restore(state)

    assert result.ok
    assert result.value.layout == "split_vertical"
    assert result.value.active_pane_id == "view_b"
    assert result.value.restored_presentations == ("artifact-a",)
    assert result.value.restored_splitters == 1
    assert controller.assignment("view_b") == "artifact-a"
    assert workspace.pane("view_b").presentation_display_mode == "inverted"
    assert workspace.root_splitter.values == [300, 700]
    assert [issue.code for issue in result.issues] == [
        "canvas_restore_labels_failed"
    ]


def test_restore_core_failure_rolls_back_to_usable_original_state() -> None:
    workspace = _Workspace()
    controller = _Controller(reject_assignment=("view_b", "artifact-a"))
    state = SelectorCanvasWorkspaceState(
        layout="split_vertical",
        active_pane_id="view_b",
        presentation_descriptors=(_artifact_descriptor(),),
        assignments={"view_b": "artifact-a"},
    )

    result = CanvasWorkspaceStateRestorer(
        workspace=workspace,
        presentation_controller=controller,
    ).restore(state)

    assert not result.ok
    assert result.issues[0].code == "canvas_presentation_assignment_rejected"
    assert result.issues[0].category is CanvasIssueCategory.USER_REJECTION
    assert result.issues[0].context["layout"] == "split_vertical"
    assert workspace.layout_mode == "single"
    assert tuple(pane.pane_id for pane in workspace.panes()) == ("primary",)
    assert workspace.active_pane().pane_id == "primary"
    assert controller.spec("artifact-a") is None
    assert controller.assignment("primary") == "source"


def test_restore_skips_stale_assignment_and_active_pane_with_typed_issues() -> None:
    workspace = _Workspace()
    controller = _Controller()
    state = SelectorCanvasWorkspaceState(
        layout="single",
        active_pane_id="view_d",
        assignments={"view_d": "source"},
    )

    result = CanvasWorkspaceStateRestorer(
        workspace=workspace,
        presentation_controller=controller,
    ).restore(state)

    assert result.ok
    assert result.value.active_pane_id == "primary"
    assert {issue.code for issue in result.issues} == {
        "canvas_restore_assignment_pane_missing",
        "canvas_restore_active_pane_missing",
    }
    assert all(
        issue.category is CanvasIssueCategory.STALE_INPUT
        for issue in result.issues
    )


def test_restore_recreates_saved_holes_order_and_assignments() -> None:
    workspace = _Workspace()
    controller = _Controller()
    state = SelectorCanvasWorkspaceState(
        layout="three_pane",
        pane_order=("primary", "view_d", "view_b"),
        active_pane_id="view_d",
        assignments={
            "primary": "source",
            "view_d": "source",
            "view_b": "source",
        },
        labels={"view_d": "Evidence D", "view_b": "Processed B"},
    )

    result = CanvasWorkspaceStateRestorer(
        workspace=workspace,
        presentation_controller=controller,
    ).restore(state)

    assert result.ok
    assert workspace.layout_mode == "three_pane"
    assert tuple(pane.pane_id for pane in workspace.panes()) == (
        "primary",
        "view_d",
        "view_b",
    )
    assert workspace.active_pane().pane_id == "view_d"
    assert workspace.pane("view_d").title_label.value == "Evidence D"
    assert controller.assignment("view_d") == "source"
    assert controller.assignment("view_b") == "source"
