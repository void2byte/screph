from types import SimpleNamespace

import hashlib
import json
import cv2
import numpy as np
import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QScrollArea

from screen_selector.selector.application.canvas.presentations.cache import (CanvasPresentationCache)
from screen_selector.selector.application.canvas.presentations.controller import (CanvasPresentationController)
from screen_selector.selector.application.canvas.presentations.project_artifact_material_loader import (ProjectCanvasArtifactMaterialLoader)
from screen_selector.selector.application.canvas.projection.hub import (CanvasProjectionHub)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasArtifactMaterial, CanvasPresentationFrame, CanvasPresentationKind,
    CanvasPresentationResolveRequest, CanvasPresentationSpec,
)
from screen_selector.selector.domain.presentation_processing import (
    PresentationProcessingState,
)
from screen_selector.selector.domain.display_transform import DisplayTransform
from screen_selector.selector.domain.image_source import CanvasImageSource
from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.project_cv_store import (
    get_artifact_storage,
)
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.ui.canvas.workspace import CanvasPaneWidget, CanvasWorkspaceWidget


class _Canonical(QObject):
    source_image_changed = Signal(object)

    def __init__(self):
        super().__init__()
        image = QImage(8, 6, QImage.Format.Format_RGBA8888)
        image.fill(QColor(10, 20, 30))
        self.image_source = CanvasImageSource.from_qimage(image, source_ref="fixture")
        self.source_revision = 2
        self.context_revision = 3


class _CanonicalWithoutImage(QObject):
    source_image_changed = Signal(object)

    def __init__(self):
        super().__init__()
        self.image_source = None
        self.source_revision = 0
        self.context_revision = 0


class _Pane(QObject):
    presentation_selected = Signal(str)

    def __init__(self, pane_id):
        super().__init__()
        self.pane_id = pane_id
        self.canvas_view = SimpleNamespace(apply_presentation_frame=self._apply)
        self.frame = None

    def _apply(self, frame):
        self.frame = frame
        return True

    def set_presentation_status(self, status):
        self.presentation_status = status

    def set_presentation_choices(self, choices, current):
        self.choices = choices

    def set_current_presentation(self, current):
        self.current = current

    def set_status_badges(self, badges, issues):
        self.badges = badges


class _Workspace(QObject):
    pane_added = Signal(object)
    pane_removed = Signal(str)
    PRIMARY_PANE_ID = "primary"

    def __init__(self):
        super().__init__()
        self._panes = {name: _Pane(name) for name in ("primary", "view_b", "view_c", "view_d")}
        self.layout_mode = "grid_2x2"
        self._active_pane_id = "primary"

    def panes(self): return tuple(self._panes.values())
    def pane(self, pane_id): return self._panes.get(pane_id)
    def active_pane(self): return self.pane(self._active_pane_id)
    def activate_pane(self, pane_id):
        if pane_id not in self._panes:
            return False
        self._active_pane_id = pane_id
        return True
    def set_single_layout(self): self.single = True; return True
    def set_layout(self, layout):
        result = self.set_single_layout() if layout == "single" else True
        if result is False:
            return False
        self.layout_mode = str(layout)
        return True


def test_presentation_identity_is_independent_of_pane_assignment():
    canonical, workspace = _Canonical(), _Workspace()
    controller = CanvasPresentationController(canvas_controller=canonical, workspace=workspace)
    spec = CanvasPresentationSpec(
        presentation_id="contrast", kind="display_transform", label="Contrast",
        canonical_source_ref="fixture", source_revision=2, context_revision=3,
        display_options={"low": 15, "high": 190, "channel": "rgb"},
    )
    controller.register(spec)
    controller.assign("primary", "contrast")
    controller.assign("view_b", "contrast")
    assert controller.assignment("primary") == controller.assignment("view_b") == "contrast"
    assert workspace.pane("primary").frame is workspace.pane("view_b").frame


def test_active_pane_presentation_change_respects_gesture_finalize_result():
    canonical, workspace = _Canonical(), _Workspace()
    workspace.active_pane = lambda: workspace.pane("primary")
    controller = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    target = CanvasPresentationSpec(
        presentation_id="target",
        kind="display_transform",
        label="Target",
        canonical_source_ref="fixture",
        source_revision=2,
        context_revision=3,
    )
    controller.register(target)
    calls = []
    session = SimpleNamespace(
        gesture_owner_pane_id="primary",
        cancel_active_gesture=(
            lambda *, reason: calls.append(reason) or False
        ),
    )
    controller.set_interaction_session(session)

    rejected = controller.assign("primary", "target")
    assert not rejected.ok
    assert rejected.primary_issue.code == "canvas_gesture_finalize_rejected"
    assert controller.assignment("primary") == "source"
    assert calls == ["canvas_presentation_assignment_changed"]

    session.cancel_active_gesture = lambda *, reason: calls.append(reason) or True
    assert controller.assign("primary", "target").ok
    assert controller.assignment("primary") == "target"


def test_remove_keeps_registry_and_assignment_when_gesture_finalize_fails():
    canonical, workspace = _Canonical(), _Workspace()
    workspace.active_pane = lambda: workspace.pane("primary")
    controller = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    target = CanvasPresentationSpec(
        presentation_id="target",
        kind="display_transform",
        label="Target",
        canonical_source_ref="fixture",
        source_revision=2,
        context_revision=3,
    )
    controller.register(target)
    assert controller.assign("primary", "target").ok
    controller.set_interaction_session(
        SimpleNamespace(
            gesture_owner_pane_id="primary",
            cancel_active_gesture=lambda *, reason: False,
        )
    )

    rejected = controller.remove("target")
    assert not rejected.ok
    assert rejected.primary_issue.code == "canvas_gesture_finalize_rejected"
    assert controller.spec("target") == target
    assert controller.assignment("primary") == "target"


def test_display_transform_registration_rolls_back_when_assignment_is_rejected():
    canonical, workspace = _Canonical(), _Workspace()
    workspace.active_pane = lambda: workspace.pane("primary")
    controller = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    controller.set_interaction_session(
        SimpleNamespace(
            gesture_owner_pane_id="primary",
            cancel_active_gesture=lambda *, reason: False,
        )
    )

    result = controller.set_display_transform_for_pane(
        "primary",
        DisplayTransform(channel="gray"),
    )
    assert not result.ok
    assert result.primary_issue.code == "canvas_gesture_finalize_rejected"

    assert tuple(spec.presentation_id for spec in controller.specs()) == ("source",)
    assert controller.assignment("primary") == "source"


@pytest.mark.parametrize("transform", [DisplayTransform(), DisplayTransform(channel="gray")])
def test_unchanged_display_transform_does_not_republish_frame(transform):
    canonical, workspace = _Canonical(), _Workspace()
    controller = CanvasPresentationController(canvas_controller=canonical, workspace=workspace)
    assert controller.set_display_transform_for_pane("primary", transform).ok
    assignment = controller.assignment("primary")
    spec = controller.spec(assignment)
    events = []
    controller.frame_changed.connect(lambda *_args: events.append("frame"))
    controller.assignment_changed.connect(lambda *_args: events.append("assignment"))
    assert controller.set_display_transform_for_pane("primary", transform).ok
    assert controller.spec(assignment) == spec
    assert not events


def test_display_transform_result_reports_assignment_rejection_without_mutation():
    canonical, workspace = _Canonical(), _Workspace()
    controller = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    controller.set_interaction_session(
        SimpleNamespace(
            gesture_owner_pane_id="primary",
            cancel_active_gesture=lambda *, reason: False,
        )
    )

    result = controller.try_set_display_transform_for_pane(
        "primary",
        DisplayTransform(channel="gray"),
    )

    assert not result.ok
    assert result.issues[0].code == "canvas_gesture_finalize_rejected"
    assert result.issues[0].category.value == "user_rejection"
    assert result.issues[0].context["pane_id"] == "primary"
    assert tuple(spec.presentation_id for spec in controller.specs()) == ("source",)
    assert controller.assignment("primary") == "source"


def test_canonical_source_capture_ignores_primary_pane_assignment():
    canonical, workspace = _Canonical(), _Workspace()
    controller = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    controller.register(
        CanvasPresentationSpec(
            presentation_id="contrast",
            kind="display_transform",
            label="Contrast",
            canonical_source_ref="fixture",
            source_revision=2,
            context_revision=3,
            display_options={"low": 15, "high": 190, "channel": "gray"},
        )
    )
    assert controller.assign("primary", "contrast").ok

    capture = controller.canonical_source_capture()

    assert capture is not None
    assert capture.presentation_id == "source"
    assert capture.pane_id == "primary"
    assert capture.image.pixelColor(0, 0).getRgb()[:3] == (10, 20, 30)


def test_geometry_only_source_pane_remains_interaction_eligible_at_startup():
    workspace = _Workspace()

    controller = CanvasPresentationController(
        canvas_controller=_CanonicalWithoutImage(),
        workspace=workspace,
    )

    frame = controller.frame("source")
    status = workspace.pane("primary").presentation_status
    assert frame.status.value == "unavailable"
    assert frame.canvas_interaction_eligible is True
    assert status.canvas_read_only is False
    assert status.unmapped is False


def test_ready_frame_rejected_by_view_makes_pane_ineligible(caplog):
    canonical, workspace = _Canonical(), _Workspace()
    controller = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    controller.register(
        CanvasPresentationSpec(
            presentation_id="contrast",
            kind="display_transform",
            label="Contrast",
            canonical_source_ref="fixture",
            source_revision=2,
            context_revision=3,
            display_options={"low": 15, "high": 190, "channel": "rgb"},
        )
    )
    workspace.pane("view_b").canvas_view.apply_presentation_frame = (
        lambda _frame: False
    )

    assert controller.assign("view_b", "contrast").ok

    status = workspace.pane("view_b").presentation_status
    assert status.status.value == "invalid"
    assert status.stale is True
    assert status.canvas_read_only is True
    assert status.unmapped is True
    assert status.issues[0].code == "presentation_frame_rejected"
    assert "Canvas presentation frame rejected by pane" in caplog.text


def test_cache_rejects_late_result_for_changed_descriptor():
    cache = CanvasPresentationCache()
    spec = CanvasPresentationSpec(presentation_id="p", kind="source", label="P", source_revision=1)
    changed = CanvasPresentationSpec(presentation_id="p", kind="source", label="P", source_revision=1, content_revision=1)
    request = CanvasPresentationResolveRequest("p", 1, 0, 0, spec.descriptor_hash, 1)
    frame = CanvasPresentationFrame("p", CanvasPresentationKind.SOURCE, 1, 0, 0)
    assert cache.put(request, changed, frame) is False
    assert cache.get(changed) is None


def test_source_display_a_display_b_and_diff_can_be_assigned_together():
    canonical, workspace = _Canonical(), _Workspace()
    controller = CanvasPresentationController(canvas_controller=canonical, workspace=workspace)
    for presentation_id, low, high in (("display-a", 10, 220), ("display-b", 40, 170)):
        controller.register(CanvasPresentationSpec(
            presentation_id=presentation_id, kind="display_transform", label=presentation_id,
            source_revision=2, context_revision=3,
            display_options={"channel": "rgb", "low": low, "high": high},
        ))
    diff = controller.create_pair_composite("display-a", "display-b", mode="absolute_diff")
    for pane_id, presentation_id in zip(
        ("primary", "view_b", "view_c", "view_d"),
        ("source", "display-a", "display-b", diff.presentation_id),
    ):
        assert controller.assign(pane_id, presentation_id).ok
    assert {workspace.pane(pane).frame.presentation_id for pane in workspace._panes} == {
        "source", "display-a", "display-b", diff.presentation_id,
    }


def test_dependency_frames_are_committed_before_any_graph_signal_is_emitted():
    canonical, workspace = _Canonical(), _Workspace()
    controller = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    for presentation_id, channel in (("display-a", "gray"), ("display-b", "red")):
        controller.register(
            CanvasPresentationSpec(
                presentation_id=presentation_id,
                kind="display_transform",
                label=presentation_id,
                source_revision=2,
                context_revision=3,
                display_options={"channel": channel, "low": 10, "high": 220},
            )
        )

    observed = []
    target_id = "pair-atomic"

    def observe(presentation_id, _frame):
        observed.append(presentation_id)
        assert controller.frame("display-a") is not None
        assert controller.frame("display-b") is not None
        assert controller.frame(target_id) is not None

    controller.frame_changed.connect(observe)
    controller.register(
        CanvasPresentationSpec(
            presentation_id=target_id,
            kind="pair_composite",
            label="Atomic pair",
            source_revision=2,
            context_revision=3,
            display_options={
                "presentation_ids": ["display-a", "display-b"],
                "mode": "absolute_diff",
            },
        )
    )

    assert observed == ["display-a", "display-b", target_id]


def test_artifact_material_replacement_invalidates_cached_dependents():
    canonical, workspace = _Canonical(), _Workspace()
    controller = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    first = QImage(8, 6, QImage.Format.Format_RGBA8888)
    first.fill(QColor(20, 30, 40))
    controller.register_artifact_material(
        "artifact-a",
        CanvasArtifactMaterial(
            first,
            "image",
            "rgba8",
            (8, 6),
            "canvas_image",
            material_revision=1,
            source_revision=2,
            context_revision=3,
        ),
    )
    controller.register(
        CanvasPresentationSpec(
            presentation_id="artifact-a",
            kind="raster_artifact",
            label="Artifact A",
            source_revision=2,
            context_revision=3,
            artifact_ref="artifact-a",
        )
    )
    comparison = controller.create_pair_composite(
        "source",
        "artifact-a",
        mode="absolute_diff",
    )
    assert controller.frame(comparison.presentation_id).status.value == "ready"

    second = first.copy()
    second.fill(QColor(90, 80, 70))
    controller.register_artifact_material(
        "artifact-a",
        CanvasArtifactMaterial(
            second,
            "image",
            "rgba8",
            (8, 6),
            "canvas_image",
            material_revision=2,
            source_revision=2,
            context_revision=3,
        ),
    )

    assert controller.frame(comparison.presentation_id).status.value == "stale"
    assert (
        controller.frame(comparison.presentation_id).issues[0].code
        == "upstream_material_changed"
    )


def test_removing_one_presentation_preserves_shared_artifact_material():
    canonical, workspace = _Canonical(), _Workspace()
    controller = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    image = QImage(8, 6, QImage.Format.Format_RGBA8888)
    image.fill(QColor(25, 50, 75))
    material = CanvasArtifactMaterial(
        image,
        "image",
        "rgba8",
        (8, 6),
        "canvas_image",
        material_revision=1,
        source_revision=2,
        context_revision=3,
    )
    controller.register_artifact_material("shared-artifact", material)
    for presentation_id in ("shared-a", "shared-b"):
        controller.register(
            CanvasPresentationSpec(
                presentation_id=presentation_id,
                kind="raster_artifact",
                label=presentation_id,
                source_revision=2,
                context_revision=3,
                artifact_ref="shared-artifact",
            )
        )

    assert controller.remove("shared-a").ok
    assert controller.artifact_material("shared-artifact") is material

    assert controller.remove("shared-b").ok
    assert controller.artifact_material("shared-artifact") is None


def test_session_artifact_restore_expires_pixels_without_using_runtime_cache():
    canonical, workspace = _Canonical(), _Workspace()
    controller = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    image = QImage(8, 6, QImage.Format.Format_RGBA8888)
    image.fill(QColor(40, 50, 60))
    controller.register_artifact_material(
        "session-artifact",
        CanvasArtifactMaterial(
            image,
            "image",
            "rgba8",
            (8, 6),
            "canvas_image",
            material_revision=1,
            source_revision=2,
            context_revision=3,
        ),
    )
    controller.register(
        CanvasPresentationSpec(
            presentation_id="session-artifact",
            kind="raster_artifact",
            label="Session artifact",
            canonical_source_ref="fixture",
            source_revision=2,
            context_revision=3,
            artifact_ref="session-artifact",
        )
    )
    descriptor = next(
        item
        for item in controller.export_safe_descriptors()
        if item["presentation_id"] == "session-artifact"
    )
    assert (
        descriptor["provenance"]["persistence_policy"]["retention"]
        == "session"
    )

    reopened = CanvasPresentationController(
        canvas_controller=_Canonical(),
        workspace=_Workspace(),
    )
    restored = reopened.restore_descriptor(
        CanvasPresentationSpec.from_dict(descriptor)
    )

    assert reopened.artifact_material("session-artifact") is None
    assert restored.status.value == "unavailable"
    assert restored.issues[0].code == "presentation_session_material_expired"
    assert reopened.frame("session-artifact").status.value == "unavailable"


def test_project_artifact_reopen_loads_material_without_old_runtime_cache():
    canonical, workspace = _Canonical(), _Workspace()
    controller = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    image = QImage(8, 6, QImage.Format.Format_RGBA8888)
    image.fill(QColor(60, 70, 80))
    material = CanvasArtifactMaterial(
        image,
        "image",
        "rgba8",
        (8, 6),
        "canvas_image",
        material_revision=5,
        artifact_revision=3,
        source_revision=2,
        context_revision=3,
        provenance={
            "storage_class": "project_artifact",
            "durable_artifact_ref": "artifacts/cv/durable.png",
        },
    )
    controller.register_artifact_material("project-artifact", material)
    controller.register(
        CanvasPresentationSpec(
            presentation_id="project-artifact",
            kind="raster_artifact",
            label="Project artifact",
            canonical_source_ref="fixture",
            source_revision=2,
            context_revision=3,
            artifact_ref="project-artifact",
        )
    )
    descriptor = next(
        item
        for item in controller.export_safe_descriptors()
        if item["presentation_id"] == "project-artifact"
    )
    assert (
        descriptor["provenance"]["durable_artifact_ref"]
        == "artifacts/cv/durable.png"
    )
    assert descriptor["provenance"]["material_revision"] == 5
    loaded_specs = []

    class _Loader:
        def load_canvas_material(self, spec):
            loaded_specs.append(spec.presentation_id)
            return material

    reopened = CanvasPresentationController(
        canvas_controller=_Canonical(),
        workspace=_Workspace(),
        project_artifact_loader=_Loader(),
    )
    restored = reopened.restore_descriptor(
        CanvasPresentationSpec.from_dict(descriptor)
    )

    assert loaded_specs == ["project-artifact"]
    assert restored.status.value == "ready"
    assert restored.issues == ()
    assert reopened.artifact_material("project-artifact") is material
    assert reopened.frame("project-artifact").status.value == "ready"
    assert reopened.frame("project-artifact").material_revision == 5


def test_project_artifact_loader_failure_has_distinct_restore_issue():
    descriptor = CanvasPresentationSpec(
        presentation_id="durable-failure",
        kind="raster_artifact",
        label="Durable failure",
        canonical_source_ref="fixture",
        source_revision=2,
        context_revision=3,
        artifact_ref="durable-failure",
        provenance={
            "persistence_policy": {
                "retention": "project_artifact",
                "owner": "project_artifact_store",
                "storage": "project_artifact_ref",
                "restore_behavior": "load_project_artifact",
            }
        },
    )

    def fail_loader(_spec):
        raise OSError("durable payload checksum mismatch")

    reopened = CanvasPresentationController(
        canvas_controller=_Canonical(),
        workspace=_Workspace(),
        project_artifact_loader=fail_loader,
    )
    restored = reopened.restore_descriptor(descriptor)

    assert restored.status.value == "unavailable"
    assert restored.issues[0].code == "presentation_project_artifact_load_failed"
    assert "checksum mismatch" in restored.issues[0].message


def test_project_artifact_reopen_uses_real_project_store_without_runtime_cache(
    tmp_path,
):
    project_file = tmp_path / "project.json"
    project_file.write_text("{}", encoding="utf-8")
    _root_name, root_path = get_artifact_storage(str(project_file))
    store = ArtifactStore(root_path)
    artifact_ref = "canvas/presentations/durable.png"
    bgr = np.zeros((6, 8, 3), dtype=np.uint8)
    bgr[:, :] = (20, 40, 60)
    encoded_ok, encoded = cv2.imencode(".png", bgr)
    assert encoded_ok
    payload = encoded.tobytes()
    store.write_bytes(artifact_ref, payload)
    descriptor = CanvasPresentationSpec(
        presentation_id="real-durable",
        kind="raster_artifact",
        label="Real durable",
        canonical_source_ref="fixture",
        source_revision=2,
        context_revision=3,
        artifact_ref="real-durable-runtime-alias",
        provenance={
            "durable_artifact_ref": artifact_ref,
            "durable_artifact_sha256": hashlib.sha256(payload).hexdigest(),
            "geometry": [8, 6],
            "persistence_policy": {
                "retention": "project_artifact",
                "owner": "project_artifact_store",
                "storage": "project_artifact_ref",
                "restore_behavior": "load_project_artifact",
            },
        },
    )
    reopened = CanvasPresentationController(
        canvas_controller=_Canonical(),
        workspace=_Workspace(),
        project_artifact_loader=ProjectCanvasArtifactMaterialLoader(
            lambda: project_file
        ),
    )

    restored = reopened.restore_descriptor(descriptor)

    assert restored.status.value == "ready"
    assert reopened.frame("real-durable").status.value == "ready"
    material = reopened.artifact_material("real-durable-runtime-alias")
    assert material is not None
    assert material.geometry == (8, 6)
    assert tuple(material.payload[0, 0]) == (60, 40, 20)


def test_reproducible_display_restore_validates_source_and_rebinds_revisions():
    descriptor = CanvasPresentationSpec(
        presentation_id="restored-display",
        kind="display_transform",
        label="Restored display",
        canonical_source_ref="fixture",
        source_revision=99,
        context_revision=88,
        display_options={"channel": "gray", "low": 10, "high": 220},
    )
    controller = CanvasPresentationController(
        canvas_controller=_Canonical(),
        workspace=_Workspace(),
    )

    restored = controller.restore_descriptor(descriptor)

    assert restored.source_revision == 2
    assert restored.context_revision == 3
    assert controller.frame("restored-display").status.value == "ready"


def test_restore_never_binds_descriptor_to_another_canonical_source():
    descriptor = CanvasPresentationSpec(
        presentation_id="foreign-display",
        kind="display_transform",
        label="Foreign display",
        canonical_source_ref="another-source",
        source_revision=2,
        context_revision=3,
    )
    controller = CanvasPresentationController(
        canvas_controller=_Canonical(),
        workspace=_Workspace(),
    )

    restored = controller.restore_descriptor(descriptor)

    assert restored.status.value == "unavailable"
    assert restored.issues[0].code == "presentation_source_mismatch"
    assert controller.frame("foreign-display").status.value == "unavailable"


def test_processed_state_input_must_match_declared_dependency():
    canonical, workspace = _Canonical(), _Workspace()
    controller = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )

    with pytest.raises(ValueError, match="input_presentation_id"):
        controller.create_processed_raster(
            input_presentation_id="source",
            state=PresentationProcessingState(
                input_presentation_id="another-presentation",
                input_source_revision=2,
                input_context_revision=3,
            ),
        )


def test_reset_assigns_source_before_collapsing_guarded_layout():
    canonical, workspace = _Canonical(), _Workspace()
    controller = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    controller.register(
        CanvasPresentationSpec(
            presentation_id="broken",
            kind="processed_raster",
            label="Broken",
            source_revision=2,
            context_revision=3,
            status="unavailable",
        )
    )
    assert controller.assign("primary", "broken").ok
    layout_assignments = []
    workspace.set_single_layout = lambda: layout_assignments.append(
        controller.assignment("primary")
    )

    assert controller.reset_to_source().ok

    assert layout_assignments == ["source"]


def test_reset_does_not_mutate_assignment_when_gesture_cannot_finalize():
    canonical, workspace = _Canonical(), _Workspace()
    workspace.active_pane = lambda: workspace.pane("primary")
    controller = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    controller.register(
        CanvasPresentationSpec(
            presentation_id="working",
            kind="display_transform",
            label="Working",
            source_revision=2,
            context_revision=3,
        )
    )
    assert controller.assign("primary", "working").ok
    layout_calls = []
    workspace.set_single_layout = lambda: layout_calls.append(True) or True
    controller.set_interaction_session(
        SimpleNamespace(
            gesture_owner_pane_id="primary",
            cancel_active_gesture=lambda *, reason: False,
        )
    )

    result = controller.reset_to_source()
    assert not result.ok
    assert result.primary_issue.code == "canvas_gesture_finalize_rejected"
    assert controller.assignment("primary") == "working"
    assert layout_calls == []


def test_reset_result_has_stable_rejection_code_and_context():
    canonical, workspace = _Canonical(), _Workspace()
    controller = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    controller.set_interaction_session(
        SimpleNamespace(
            gesture_owner_pane_id="view_b",
            cancel_active_gesture=lambda *, reason: False,
        )
    )

    result = controller.try_reset_to_source()

    assert not result.ok
    assert result.issues[0].code == "canvas_gesture_finalize_rejected"
    assert result.issues[0].category.value == "user_rejection"
    assert result.issues[0].context["pane_id"] == "view_b"


def test_real_workspace_renders_four_presentations_in_central_canvas():
    app = QApplication.instance() or QApplication([])
    canonical = _Canonical()

    def pane(pane_id, label):
        view = CanvasWidgetView()
        view.apply_source_projection(
            canonical.image_source,
            canonical.image_source.context,
            source_revision=2,
            context_revision=3,
        )
        scroll = QScrollArea()
        scroll.setWidget(view)
        return CanvasPaneWidget(
            pane_id=pane_id, canvas_view=view, scroll_area=scroll, label=label,
        )

    workspace = CanvasWorkspaceWidget(primary_pane=pane("primary", "A"))
    workspace.set_pane_factory(pane)
    controller = CanvasPresentationController(canvas_controller=canonical, workspace=workspace)
    workspace.set_grid_2x2_layout()
    for presentation_id, channel in (("display-a", "gray"), ("display-b", "red")):
        controller.register(CanvasPresentationSpec(
            presentation_id=presentation_id, kind="display_transform", label=presentation_id,
            source_revision=2, context_revision=3,
            display_options={"channel": channel, "low": 10, "high": 220},
        ))
    diff = controller.create_pair_composite("display-a", "display-b", mode="absolute_diff")
    for pane_id, presentation_id in zip(
        ("primary", "view_b", "view_c", "view_d"),
        ("source", "display-a", "display-b", diff.presentation_id),
    ):
        controller.assign(pane_id, presentation_id)
    app.processEvents()
    assert workspace.layout_mode == "grid_2x2"
    assert tuple(item.canvas_view.presentation_id for item in workspace.panes()) == (
        "source", "display-a", "display-b", diff.presentation_id,
    )
    assert all(item.canvas_view.base_image is not None for item in workspace.panes())
    workspace.deleteLater()


def test_assignment_change_clears_previous_presentation_scoped_overlay():
    canonical = _Canonical()
    view = CanvasWidgetView()
    scroll = QScrollArea()
    scroll.setWidget(view)
    pane = CanvasPaneWidget(
        pane_id="primary",
        canvas_view=view,
        scroll_area=scroll,
        label="A",
    )
    workspace = CanvasWorkspaceWidget(primary_pane=pane)
    hub = CanvasProjectionHub()
    canonical.projection_hub = hub
    hub.publish_source(
        canonical.image_source,
        canonical.image_source.context,
        source_revision=2,
        context_revision=3,
    )
    hub.register_pane("primary", view, visibility_owner=pane)
    controller = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    controller.register(
        CanvasPresentationSpec(
            presentation_id="contrast",
            kind="display_transform",
            label="Contrast",
            source_revision=2,
            context_revision=3,
            display_options={"channel": "gray", "low": 0, "high": 255},
        )
    )
    assert controller.assign("primary", "contrast").ok
    frame = controller.frame("contrast")
    payload = {"regions": [{"evidence_id": "component-1"}]}
    assert hub.publish_named_overlay(
        "component_evidence",
        payload,
        scope="presentation",
        source_revision=2,
        context_revision=3,
        presentation_id="contrast",
        material_revision=frame.material_revision,
    )
    assert view.component_evidence_overlay == payload

    assert controller.assign("primary", "source").ok

    assert view.component_evidence_overlay == {}


def test_mask_pane_capture_uses_visible_material_without_source_fallback():
    app = QApplication.instance() or QApplication([])
    canonical = _Canonical()

    def pane(pane_id, label):
        view = CanvasWidgetView()
        view.apply_source_projection(
            canonical.image_source,
            canonical.image_source.context,
            source_revision=2,
            context_revision=3,
        )
        scroll = QScrollArea()
        scroll.setWidget(view)
        return CanvasPaneWidget(
            pane_id=pane_id,
            canvas_view=view,
            scroll_area=scroll,
            label=label,
        )

    workspace = CanvasWorkspaceWidget(primary_pane=pane("primary", "Source"))
    workspace.set_pane_factory(pane)
    controller = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    workspace.set_split_vertical_layout()
    mask = np.zeros((6, 8), dtype=np.uint8)
    mask[5, 7] = 255
    controller.register_artifact_material(
        "mask-result",
        CanvasArtifactMaterial(
            mask,
            "mask",
            "u8",
            (8, 6),
            "canvas_image",
            material_revision=9,
            source_revision=2,
            context_revision=3,
        ),
    )
    controller.register(
        CanvasPresentationSpec(
            presentation_id="mask-result",
            kind="mask_overlay",
            label="Mask result",
            source_revision=2,
            context_revision=3,
            artifact_ref="mask-result",
        )
    )
    assert controller.assign("view_b", "mask-result").ok
    app.processEvents()

    capture = controller.presentation_capture_for_pane("view_b")

    assert capture is not None
    assert capture.presentation_id == "mask-result"
    assert capture.material_kind == "mask"
    assert capture.image.pixelColor(0, 0).getRgb()[:3] == (0, 0, 0)
    assert capture.image.pixelColor(7, 5).getRgb()[:3] == (255, 255, 255)
    assert capture.image.pixelColor(0, 0).getRgb()[:3] != (10, 20, 30)
    assert capture.cv_metadata()["display_mode"] == "result"
    assert capture.cv_metadata()["presentation_descriptor"]["kind"] == "mask_overlay"
    json.dumps(capture.cv_metadata())
    workspace.deleteLater()
