from __future__ import annotations

from types import SimpleNamespace

from screen_selector.selector.application.canvas.presentations.comparison_service import (CanvasComparisonService)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasArtifactMaterial,
    CanvasPresentationKind,
    CanvasPresentationSpec,
)
from screen_selector.selector.domain.canvas_diagnostics import (
    CanvasIssueCategory,
)


class _Workspace:
    def __init__(
        self,
        *,
        reject_layout: bool = False,
        raise_after_layout: str = "",
    ) -> None:
        self.layout_mode = "single"
        self.reject_layout = reject_layout
        self.raise_after_layout = raise_after_layout
        self.layout_calls = []
        self.activated = []
        self._panes = (SimpleNamespace(pane_id="primary"),)
        self._active_pane_id = "primary"

    def set_layout(self, layout: str) -> bool:
        self.layout_calls.append(layout)
        if self.reject_layout:
            return False
        self.layout_mode = layout
        count = {
            "single": 1,
            "split_vertical": 2,
            "split_horizontal": 2,
            "three_pane": 3,
            "grid_2x2": 4,
        }[layout]
        pane_ids = ("primary", "view_b", "view_c", "view_d")
        self._panes = tuple(
            SimpleNamespace(pane_id=pane_id) for pane_id in pane_ids[:count]
        )
        if not any(pane.pane_id == self._active_pane_id for pane in self._panes):
            self._active_pane_id = "primary"
        if layout == self.raise_after_layout:
            raise RuntimeError("layout failed after pane creation")
        return True

    def panes(self):
        return self._panes

    def activate_pane(self, pane_id: str) -> bool:
        self.activated.append(pane_id)
        if not any(pane.pane_id == pane_id for pane in self._panes):
            return False
        self._active_pane_id = pane_id
        return True

    def active_pane(self):
        return next(
            pane for pane in self._panes if pane.pane_id == self._active_pane_id
        )

    def pane(self, pane_id: str):
        return next(
            (pane for pane in self._panes if pane.pane_id == pane_id),
            None,
        )


class _Controller:
    SOURCE_PRESENTATION_ID = "source"

    def __init__(
        self,
        *,
        reject_assignment: tuple[str, str] | None = None,
        raise_after_register: bool = False,
    ) -> None:
        self.specs = {
            "source": CanvasPresentationSpec(
                "source", CanvasPresentationKind.SOURCE, "Source"
            ),
            "one": CanvasPresentationSpec(
                "one", CanvasPresentationKind.PROCESSED_RASTER, "One"
            ),
        }
        self.registered = []
        self.removed = []
        self.assignment_calls = []
        self.assigned = {"primary": "source"}
        self.materials = {}
        self.material_records = {}
        self.reject_assignment = reject_assignment
        self.raise_after_register = raise_after_register

    def spec(self, presentation_id: str):
        return self.specs.get(presentation_id)

    def register(self, spec: CanvasPresentationSpec):
        self.registered.append(spec.presentation_id)
        self.specs[spec.presentation_id] = spec
        if self.raise_after_register:
            raise RuntimeError("registration failed after mutation")
        return spec

    def update(self, spec: CanvasPresentationSpec):
        if spec.presentation_id not in self.specs:
            raise KeyError(spec.presentation_id)
        self.specs[spec.presentation_id] = spec
        return spec

    def artifact_material_record(self, artifact_ref: str):
        return self.material_records.get(artifact_ref)

    def register_artifact_material(
        self,
        artifact_ref,
        material,
        *,
        retention=None,
        owner="canvas.presentation",
    ):
        resolved_retention = retention or "session"
        record = SimpleNamespace(
            artifact_ref=artifact_ref,
            material=material,
            retention=resolved_retention,
            owner=owner,
        )
        self.materials[artifact_ref] = material
        self.material_records[artifact_ref] = record
        return record

    def discard_artifact_material(self, artifact_ref):
        self.materials.pop(artifact_ref, None)
        return self.material_records.pop(artifact_ref, None)

    def remove(self, presentation_id: str) -> bool:
        if presentation_id == "source" or presentation_id not in self.specs:
            return False
        self.removed.append(presentation_id)
        self.specs.pop(presentation_id)
        for pane_id, assigned in tuple(self.assigned.items()):
            if assigned == presentation_id:
                self.assigned[pane_id] = "source"
        return True

    def assignment(self, pane_id: str) -> str:
        return self.assigned.get(pane_id, "")

    def assign(self, pane_id: str, presentation_id: str) -> bool:
        self.assignment_calls.append((pane_id, presentation_id))
        if self.reject_assignment == (pane_id, presentation_id):
            return False
        if presentation_id not in self.specs:
            return False
        self.assigned[pane_id] = presentation_id
        return True


def _material(revision: int) -> CanvasArtifactMaterial:
    return CanvasArtifactMaterial(
        payload=object(),
        material_kind="image",
        pixel_format="gray8",
        geometry=(4, 3),
        space="canvas_image",
        material_revision=revision,
    )


def test_comparison_rejects_more_presentations_than_layout_before_mutation() -> None:
    workspace = _Workspace()
    controller = _Controller()
    service = CanvasComparisonService(
        workspace=workspace,
        presentation_controller=controller,
    )

    result = service.open_canvas_comparison(
        ("one", "source", "one"),
        layout="split_vertical",
    )

    assert not result.ok
    assert result.primary_issue.code == "canvas_comparison_capacity_exceeded"
    assert workspace.layout_calls == []
    assert controller.assignment_calls == []


def test_result_api_returns_stable_codes_for_expected_rejections() -> None:
    workspace = _Workspace()
    controller = _Controller()
    service = CanvasComparisonService(
        workspace=workspace,
        presentation_controller=controller,
    )

    capacity = service.try_open_canvas_comparison(
        ("one", "source"),
        layout="single",
    )
    missing = service.try_open_canvas_comparison(
        ("plugin-presentation",),
        layout="single",
    )
    pixels = service.try_open_canvas_comparison(
        (object(),),
        layout="single",
    )

    assert not capacity.ok
    assert capacity.issues[0].code == "canvas_comparison_capacity_exceeded"
    assert capacity.issues[0].category is CanvasIssueCategory.USER_REJECTION
    assert missing.issues[0].code == "canvas_presentation_missing"
    assert missing.issues[0].category is CanvasIssueCategory.STALE_INPUT
    assert pixels.issues[0].code == "canvas_comparison_payload_invalid"
    assert workspace.layout_calls == []
    assert controller.assignment_calls == []


def test_result_api_reports_commit_failure_after_transaction_rollback() -> None:
    workspace = _Workspace()
    controller = _Controller(reject_assignment=("view_b", "source"))
    service = CanvasComparisonService(
        workspace=workspace,
        presentation_controller=controller,
    )

    result = service.try_open_canvas_comparison(
        ("one",),
        layout="split_vertical",
    )

    assert not result.ok
    assert result.issues[0].code == "canvas_presentation_assignment_rejected"
    assert result.issues[0].context["presentation_id"] == "source"
    assert workspace.layout_mode == "single"
    assert controller.assignment("primary") == "source"


def test_comparison_resets_unused_grid_panes_to_source() -> None:
    workspace = _Workspace()
    controller = _Controller()
    service = CanvasComparisonService(
        workspace=workspace,
        presentation_controller=controller,
    )

    result = service.open_canvas_comparison(("one",), layout="grid_2x2")
    assert result.ok
    assert result.value == ("one",)

    assert controller.assignment_calls == [
        ("primary", "one"),
        ("view_b", "source"),
        ("view_c", "source"),
        ("view_d", "source"),
    ]


def test_comparison_uses_three_pane_capacity_and_assigns_every_place() -> None:
    workspace = _Workspace()
    controller = _Controller()
    service = CanvasComparisonService(
        workspace=workspace,
        presentation_controller=controller,
    )

    result = service.open_canvas_comparison(
        ("one", "source", "one"),
        layout="three_pane",
        active_pane_id="view_c",
    )

    assert result.ok
    assert result.value == ("one", "source", "one")
    assert workspace.layout_mode == "three_pane"
    assert tuple(pane.pane_id for pane in workspace.panes()) == (
        "primary",
        "view_b",
        "view_c",
    )
    assert workspace.active_pane().pane_id == "view_c"
    assert controller.assignment_calls == [
        ("primary", "one"),
        ("view_b", "source"),
        ("view_c", "one"),
    ]


def test_comparison_surfaces_layout_and_activation_rejections() -> None:
    controller = _Controller()
    rejected = CanvasComparisonService(
        workspace=_Workspace(reject_layout=True),
        presentation_controller=controller,
    )
    layout_result = rejected.open_canvas_comparison(("one",), layout="single")
    assert not layout_result.ok
    assert layout_result.primary_issue.code == "canvas_workspace_layout_rejected"

    workspace = _Workspace()
    service = CanvasComparisonService(
        workspace=workspace,
        presentation_controller=controller,
    )
    activation_result = service.open_canvas_comparison(
        ("one",),
        layout="single",
        active_pane_id="missing",
    )
    assert not activation_result.ok
    assert activation_result.primary_issue.code == "canvas_workspace_pane_missing"

    assert workspace.layout_mode == "single"
    assert workspace.active_pane().pane_id == "primary"
    assert controller.assignment("primary") == "source"


def test_comparison_rolls_back_layout_registration_and_assignments() -> None:
    workspace = _Workspace()
    controller = _Controller(reject_assignment=("view_c", "source"))
    service = CanvasComparisonService(
        workspace=workspace,
        presentation_controller=controller,
    )
    new_spec = CanvasPresentationSpec(
        "two",
        CanvasPresentationKind.PROCESSED_RASTER,
        "Two",
    )

    result = service.open_canvas_comparison(
        (new_spec, "one"),
        layout="grid_2x2",
        active_pane_id="view_b",
    )
    assert not result.ok
    assert result.primary_issue.code == "canvas_presentation_assignment_rejected"

    assert workspace.layout_mode == "single"
    assert tuple(pane.pane_id for pane in workspace.panes()) == ("primary",)
    assert workspace.active_pane().pane_id == "primary"
    assert controller.spec("two") is None
    assert controller.removed == ["two"]
    assert controller.assignment("primary") == "source"


def test_comparison_rolls_back_layout_that_raises_after_creating_panes() -> None:
    workspace = _Workspace(raise_after_layout="grid_2x2")
    controller = _Controller()
    service = CanvasComparisonService(
        workspace=workspace,
        presentation_controller=controller,
    )

    result = service.open_canvas_comparison(("one",), layout="grid_2x2")
    assert not result.ok
    assert result.primary_issue.code == "canvas_comparison_commit_failed"

    assert workspace.layout_mode == "single"
    assert tuple(pane.pane_id for pane in workspace.panes()) == ("primary",)
    assert controller.assignment("primary") == "source"


def test_comparison_removes_registration_that_raises_after_mutation() -> None:
    workspace = _Workspace()
    controller = _Controller(raise_after_register=True)
    service = CanvasComparisonService(
        workspace=workspace,
        presentation_controller=controller,
    )
    new_spec = CanvasPresentationSpec(
        "two",
        CanvasPresentationKind.PROCESSED_RASTER,
        "Two",
    )

    result = service.open_canvas_comparison((new_spec,), layout="single")
    assert not result.ok
    assert result.primary_issue.code == "canvas_comparison_commit_failed"

    assert controller.spec("two") is None
    assert controller.removed == ["two"]
    assert controller.assignment("primary") == "source"


def test_evidence_materials_registry_and_descriptor_update_roll_back_together():
    workspace = _Workspace()
    controller = _Controller(reject_assignment=("view_b", "source"))
    old_spec = CanvasPresentationSpec(
        "one",
        CanvasPresentationKind.RASTER_ARTIFACT,
        "Old evidence",
        artifact_ref="evidence-one",
    )
    controller.specs["one"] = old_spec
    old_material = _material(1)
    controller.register_artifact_material(
        "evidence-one",
        old_material,
        owner="existing.owner",
    )
    updated_spec = CanvasPresentationSpec(
        "one",
        CanvasPresentationKind.RASTER_ARTIFACT,
        "Updated evidence",
        artifact_ref="evidence-one",
    )
    extra_spec = CanvasPresentationSpec(
        "two",
        CanvasPresentationKind.RASTER_ARTIFACT,
        "Additional evidence",
        artifact_ref="evidence-two",
    )
    service = CanvasComparisonService(
        workspace=workspace,
        presentation_controller=controller,
    )

    result = service.open_canvas_comparison(
        (updated_spec,),
        layout="split_vertical",
        artifact_materials={
            "evidence-one": _material(2),
            "evidence-two": _material(1),
        },
        registry_presentations=(updated_spec, extra_spec),
        replace_existing=True,
    )
    assert not result.ok
    assert result.primary_issue.code == "canvas_presentation_assignment_rejected"

    assert workspace.layout_mode == "single"
    assert controller.spec("one") == old_spec
    assert controller.spec("two") is None
    assert controller.materials == {"evidence-one": old_material}
    restored = controller.artifact_material_record("evidence-one")
    assert restored.owner == "existing.owner"


def test_comparison_registers_non_visible_evidence_descriptors_atomically():
    workspace = _Workspace()
    controller = _Controller()
    service = CanvasComparisonService(
        workspace=workspace,
        presentation_controller=controller,
    )
    specs = tuple(
        CanvasPresentationSpec(
            f"evidence-{index}",
            CanvasPresentationKind.RASTER_ARTIFACT,
            f"Evidence {index}",
        )
        for index in range(4)
    )

    opened = service.open_canvas_comparison(
        specs[:2],
        layout="split_vertical",
        registry_presentations=specs,
    )

    assert opened.ok
    assert opened.value == ("evidence-0", "evidence-1")
    assert all(controller.spec(spec.presentation_id) == spec for spec in specs)
    assert controller.assignment("primary") == "evidence-0"
    assert controller.assignment("view_b") == "evidence-1"


def test_result_api_rejects_invalid_material_before_workspace_mutation():
    workspace = _Workspace()
    controller = _Controller()
    service = CanvasComparisonService(
        workspace=workspace,
        presentation_controller=controller,
    )

    result = service.try_open_canvas_comparison(
        ("one",),
        layout="single",
        artifact_materials={"bad": object()},
    )

    assert not result.ok
    assert result.issues[0].code == "canvas_comparison_material_invalid"
    assert workspace.layout_calls == []
