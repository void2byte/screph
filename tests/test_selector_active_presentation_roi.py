from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QImage

from screen_selector.cv.async_ops.processing import (
    CVApplyRequest,
    CVApplyWorkerResult,
    readonly_image_snapshot,
)
from screen_selector.cv.async_ops.scheduler import CVExecutionScheduler
from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
from screen_selector.cv.panel.execution_context import (
    CVExecutionContextToken,
    CVExecutionOwnerRequest,
)
from screen_selector.cv.panel.roles import CVExecutionResourceClass
from screen_selector.selector.application.canvas.presentations.controller import (CanvasPresentationController)
from screen_selector.selector.application.canvas.presentations.roi_source_router import (CanvasRoiSourceRouter)
from screen_selector.selector.application.creation_tools import (
    CreationIntent,
    CreationSpec,
)
from screen_selector.selector.application.region_draft import (
    RegionDraft,
    RegionDraftContext,
    RegionDraftOwnerToken,
)
from screen_selector.selector.application.presentation_processing_controller import (
    PresentationProcessingController,
)
from screen_selector.selector.domain.canvas_presentation import CanvasPresentationSpec
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.shared.selection_context import SelectionContextToken
from runtime.qt_jobs import JobStatus


def test_pinned_canonical_input_survives_blocked_inspection_and_split_layout(qtbot):
    from PySide6.QtWidgets import QLabel, QPushButton, QCheckBox, QWidget
    from screen_selector.selector.application.canvas.presentations.roi_source_router import RoiSourceDescriptor
    window = QWidget()
    qtbot.addWidget(window)
    window.canvas_controller = _Canonical()
    router = CanvasRoiSourceRouter.__new__(CanvasRoiSourceRouter)
    QObject.__init__(router, window)
    notifications = []
    full = QCheckBox(window)
    full.setChecked(True)
    panel = SimpleNamespace(roi_source_status_label=QLabel(window), apply_now_btn=QPushButton(window),
        apply_to_full_image_chk=full, context_ports=SimpleNamespace(jobs=SimpleNamespace(is_running=False)),
        frame_trials=SimpleNamespace(pinned=True, source_changed=lambda: notifications.append("source")))
    router._panel, router._main_window = panel, window
    router._workspace = SimpleNamespace(layout_mode="three_pane")
    blocked = RoiSourceDescriptor(False, presentation_id="trial-reference", code="presentation_not_ready")
    router._update_panel_status(blocked)
    router._invalidate_previous_input(blocked)
    assert full.isChecked() and full.isEnabled() and panel.apply_now_btn.isEnabled()
    assert not panel.roi_source_status_label.property("blocked")
    assert notifications == ["source"]
    window.canvas_controller.image_source = None
    router._update_panel_status(blocked)
    assert full.isChecked() and not full.isEnabled() and not panel.apply_now_btn.isEnabled()


class _Canonical(QObject):
    source_image_changed = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        image = QImage(6, 4, QImage.Format.Format_RGBA8888)
        image.fill(QColor(220, 10, 20))
        context = CanvasImageContext.from_image_size(
            width=6,
            height=4,
            capture_context={
                "source_image_ref": "active-roi-fixture",
                "source_split_group_id": "capture:ultimate-source",
            },
        )
        self.image_source = CanvasImageSource.from_qimage(
            image,
            context=context,
            source_ref="active-roi-fixture",
        )
        self.source_revision = 3
        self.context_revision = 5
        self.selection_subject = SelectionSubject.element("roi")

    def build_selection_context_token(self, element_id):
        return SelectionContextToken(
            project_ref="project",
            element_id=str(element_id or ""),
            geometry_revision=7,
            source_revision=self.source_revision,
            source_ref=self.image_source.source_ref,
        )


class _Pane(QObject):
    presentation_selected = Signal(str)

    def __init__(self, pane_id: str) -> None:
        super().__init__()
        self.pane_id = pane_id
        self.frame = None
        self.canvas_view = SimpleNamespace(apply_presentation_frame=self._apply)

    def _apply(self, frame):
        self.frame = frame
        return True

    def set_presentation_status(self, value):
        self.presentation_status = value

    def set_presentation_choices(self, *_args):
        pass

    def set_current_presentation(self, value):
        self.current_presentation = value

    def set_status_badges(self, *_args):
        pass


class _Workspace(QObject):
    pane_added = Signal(object)
    pane_removed = Signal(str)
    active_pane_changed = Signal(object)
    layout_changed = Signal(str)
    PRIMARY_PANE_ID = "primary"
    SINGLE_LAYOUT = "single"

    def __init__(self) -> None:
        super().__init__()
        self._panes = {
            name: _Pane(name) for name in ("primary", "view_b")
        }
        self._active = self._panes["primary"]
        self.layout_mode = "split_vertical"

    def panes(self):
        return tuple(self._panes.values())

    def pane(self, pane_id):
        return self._panes.get(pane_id)

    def active_pane(self):
        return self._active

    def activate(self, pane_id):
        self._active = self._panes[pane_id]
        self.active_pane_changed.emit(self._active)

    def set_single_layout(self):
        self.layout_mode = self.SINGLE_LAYOUT
        self.layout_changed.emit(self.layout_mode)


class _Selection:
    def __init__(self) -> None:
        self.selected_element_id = "roi"
        self._element = ScreenElement(1, 1, 5, 4, id="roi")

    def get_element_by_id(self, element_id):
        return self._element if element_id == "roi" else None


class _Label:
    def setText(self, value):
        self.text = value

    def setVisible(self, value):
        self.visible = bool(value)

    def setProperty(self, *_args):
        pass

    def style(self):
        return SimpleNamespace(unpolish=lambda _widget: None, polish=lambda _widget: None)


class _Button:
    def setEnabled(self, value):
        self.enabled = bool(value)


class _Jobs:
    def __init__(self) -> None:
        self.is_running = True
        self.cancellations = []

    def cancel(self, reason):
        self.cancellations.append(reason)
        return True


def _publish_blue_processing_result(processing, presentation_id):
    snapshot = processing.input_snapshot(presentation_id)
    presentation_panel = SimpleNamespace(
        execution_context=SimpleNamespace(method_catalog_mode="general")
    )
    recipe = DefaultCVPanelRecipePort().capture(
        panel=presentation_panel,
        input_snapshot=snapshot,
        mode="_PreprocessBrightnessContrast",
        ui_mode="single_method",
        params={"alpha": 1.0, "beta": 0},
        pipeline_json="",
        method_flow_json="",
        settings_snapshot={},
        recipe_id="presentation:blue:1",
        presentation=True,
    )
    request = CVApplyRequest(
        image=readonly_image_snapshot(snapshot.image),
        mode="_PreprocessBrightnessContrast",
        ui_mode="single_method",
        pipeline_runtime="",
        params_json=json.dumps({"alpha": 1.0, "beta": 0}),
        settings_json="{}",
        owner_id=f"presentation:{presentation_id}",
        execution_recipe_json=json.dumps(recipe.to_dict(), sort_keys=True),
        execution_recipe_hash=recipe.recipe_hash,
        roi_rect=snapshot.rect,
        is_full_image=True,
        context_revision="fixture",
    )
    blue_bgr = np.zeros((4, 6, 3), dtype=np.uint8)
    blue_bgr[..., 0] = 240
    assert processing.accept_worker_result(
        presentation_id,
        CVApplyWorkerResult(request=request, frame=CVFrame(image=blue_bgr)),
    )


def _fixture():
    canonical = _Canonical()
    workspace = _Workspace()
    presentations = CanvasPresentationController(
        canvas_controller=canonical,
        workspace=workspace,
    )
    processing = PresentationProcessingController(
        canvas_controller=canonical,
        presentation_controller=presentations,
    )
    working = processing.create_working_copy(pane_id="view_b", label="Blue working")
    _publish_blue_processing_result(processing, working.presentation_id)
    selection = _Selection()
    main_window = SimpleNamespace(
        canvas_controller=canonical,
        selection_manager=selection,
    )
    jobs = _Jobs()
    button = _Button()
    panel = SimpleNamespace(
        mw=main_window,
        settings_manager=SimpleNamespace(
            get_setting=lambda _key, _default, **_kwargs: "general"
        ),
        context_ports=SimpleNamespace(jobs=jobs),
        roi_source_status_label=_Label(),
        selection_context_status_label=None,
        apply_btn=button,
        apply_now_btn=button,
        point_prompt_policy_refreshes=[],
    )
    panel.refresh_point_prompt_policy = (
        lambda *_args: panel.point_prompt_policy_refreshes.append(True)
    )
    router = CanvasRoiSourceRouter(
        main_window=main_window,
        workspace=workspace,
        presentation_controller=presentations,
    )
    router.bind_panel(panel)
    return (
        canonical,
        workspace,
        presentations,
        processing,
        working.presentation_id,
        panel,
        router,
        jobs,
    )


def test_roi_pixels_follow_active_source_or_processed_material_without_raw_fallback():
    (
        _canonical,
        workspace,
        presentations,
        _processing,
        working_id,
        panel,
        router,
        jobs,
    ) = _fixture()

    source = router.capture_selected_roi(panel)
    policy_refresh_count = len(panel.point_prompt_policy_refreshes)
    assert policy_refresh_count >= 1
    assert source is not None
    assert source.presentation_id == ""
    assert np.all(source.image[..., 2] == 220)
    assert (
        source.roi_input_token["canonical_source_split_group_id"]
        == "capture:ultimate-source"
    )

    workspace.activate("view_b")
    assert len(panel.point_prompt_policy_refreshes) > policy_refresh_count
    processed = router.capture_selected_roi(panel)
    assert processed is not None
    assert processed.presentation_id == working_id
    assert processed.pane_id == "view_b"
    assert np.all(processed.image[..., 0] == 240)
    assert np.all(processed.image[..., 2] == 0)
    assert processed.ancestor_execution_recipe["recipe_hash"] == (
        presentations.frame(working_id).execution_recipe_hash
    )
    assert len(jobs.cancellations) == 1

    display = CanvasPresentationSpec(
        presentation_id="display-only",
        kind="display_transform",
        label="Display only",
        canonical_source_ref="active-roi-fixture",
        source_revision=3,
        context_revision=5,
        display_options={"channel": "gray", "low": 20, "high": 180},
    )
    presentations.register(display)
    presentations.assign("view_b", display.presentation_id)
    assert router.capture_selected_roi(panel) is None
    assert panel.last_roi_error["code"] == "presentation_not_roi_sampleable"


def test_roi_token_carries_exact_capture_placement_from_published_pixels():
    canonical, _workspace, _presentations, _processing, _working_id, panel, router, _jobs = (
        _fixture()
    )
    placement = {
        "timeline_id": "timeline-a",
        "timeline_revision": 4,
        "clip_id": "clip-a",
        "timeline_frame_index": 6,
        "source_frame_ref": {
            "asset_id": "asset-a",
            "asset_revision_id": "revision-a",
            "source_frame_ordinal": 17,
        },
    }
    canonical.image_source = CanvasImageSource.from_qimage(
        canonical.image_source.image,
        context=CanvasImageContext.from_capture_context(
            {"capture_timeline_placement": placement}
        ),
        source_ref="active-roi-fixture",
    )

    snapshot = router.capture_selected_roi(panel)

    assert snapshot is not None
    assert snapshot.roi_input_token["capture_timeline_placement"] == placement


def test_roi_blocks_anonymous_canonical_source_instead_of_sharing_a_fake_identity():
    (
        canonical,
        _workspace,
        presentations,
        _processing,
        _working_id,
        panel,
        router,
        _jobs,
    ) = _fixture()
    anonymous_context = CanvasImageContext.from_image_size(width=6, height=4)
    canonical.image_source = CanvasImageSource.from_qimage(
        canonical.image_source.image,
        context=anonymous_context,
    )
    source_spec = presentations.spec(presentations.SOURCE_PRESENTATION_ID)
    presentations.update(
        CanvasPresentationSpec(
            **{
                **source_spec.to_dict(),
                "canonical_source_ref": "",
            }
        )
    )

    assert router.capture_selected_roi(panel) is None
    assert panel.last_roi_error["code"] == "canonical_source_identity_unavailable"


@pytest.mark.parametrize("geometry_kind", ("ellipse", "polygon"))
def test_non_rectangular_roi_masks_pixels_before_cv_processing(geometry_kind):
    (
        _canonical,
        _workspace,
        _presentations,
        _processing,
        _working_id,
        panel,
        router,
        _jobs,
    ) = _fixture()
    element = panel.mw.selection_manager._element
    element.geometry_type = geometry_kind
    if geometry_kind == "polygon":
        element.geometry_data = ((1.0, 1.0), (5.0, 1.0), (3.0, 4.0))

    snapshot = router.capture_selected_roi(panel)

    assert snapshot is not None
    mask = snapshot.roi_shape_mask
    assert mask.shape == snapshot.image.shape[:2]
    assert set(np.unique(mask)) == {0, 255}
    assert np.all(snapshot.image[mask == 0] == 0)
    assert np.any(snapshot.image[mask > 0] != 0)
    assert snapshot.roi_input_token["selection_geometry"]["type"] == geometry_kind
    assert snapshot.roi_input_token["roi_shape_mask_sha256"].startswith("sha256:")


def test_remembered_roi_does_not_authorize_capture_without_active_subject():
    (
        canonical,
        _workspace,
        _presentations,
        _processing,
        _working_id,
        panel,
        router,
        _jobs,
    ) = _fixture()
    canonical.selection_subject = SelectionSubject.none()
    canonical.last_roi_element_id = "roi"

    snapshot = router.capture_selected_roi(panel)

    assert snapshot is None
    assert router.selection_context_token(panel).element_id == ""
    assert canonical.last_roi_element_id == "roi"


def test_roi_can_be_forced_to_canonical_source_while_selection_is_in_duplicate():
    (
        _canonical,
        workspace,
        _presentations,
        _processing,
        _working_id,
        panel,
        router,
        _jobs,
    ) = _fixture()
    workspace.activate("view_b")
    workspace.crop_source_mode = "canonical_source"

    snapshot = router.capture_selected_roi(panel)

    assert snapshot is not None
    assert snapshot.pane_id == "primary"
    assert snapshot.presentation_id == ""
    assert np.all(snapshot.image[..., 2] == 220)
    assert np.all(snapshot.image[..., 1] == 10)
    assert np.all(snapshot.image[..., 0] == 20)


def test_draft_metadata_does_not_change_pixel_identity_or_cancel_main_job():
    (
        _canonical,
        workspace,
        _presentations,
        processing,
        working_id,
        panel,
        router,
        jobs,
    ) = _fixture()
    workspace.activate("view_b")
    before = router.descriptor.token
    cancellations = len(jobs.cancellations)

    processing.update_draft(
        working_id,
        {"method": "preprocess_gamma", "params": {"gamma": 1.4}},
    )

    assert router.descriptor.token == before
    assert len(jobs.cancellations) == cancellations
    assert router.capture_selected_roi(panel).roi_input_token["material_revision"] == (
        before.material_revision
    )


def test_full_image_main_path_is_restricted_to_single_source_layout():
    (
        _canonical,
        workspace,
        _presentations,
        _processing,
        _working_id,
        panel,
        router,
        _jobs,
    ) = _fixture()

    assert router.capture_full_image(panel) is None
    assert panel.last_roi_error["code"] == "full_image_requires_single_source"
    workspace.set_single_layout()
    snapshot = router.capture_full_image(panel)
    assert snapshot is not None
    assert snapshot.image.shape == (4, 6, 3)


def test_full_material_inspection_keeps_the_active_roi_source_and_execution_policy():
    (_canonical, workspace, _presentations, _processing, working_id,
     panel, router, _jobs) = _fixture()
    workspace.activate("view_b")
    selected = router.capture_selected_roi(panel)
    material = router.capture_full_material(panel)
    assert material is not None and selected is not None
    assert material.image.shape == (4, 6, 3)
    assert material.presentation_id == selected.presentation_id == working_id
    assert material.lineage == selected.lineage
    x, y, width, height = map(int, selected.rect)
    np.testing.assert_array_equal(selected.image, material.image[y:y + height, x:x + width])
    assert router.capture_full_image(panel) is None
    assert panel.last_roi_error["code"] == "full_image_requires_single_source"


def test_selection_context_adds_material_identity_only_for_processed_focus():
    (
        _canonical,
        workspace,
        _presentations,
        _processing,
        working_id,
        panel,
        router,
        _jobs,
    ) = _fixture()
    source_context = router.selection_context_token(panel)
    assert source_context.frame_ref == ""

    workspace.activate("view_b")
    processed_context = router.selection_context_token(panel)
    assert working_id in processed_context.frame_ref
    assert processed_context.stable_key != source_context.stable_key


def test_active_region_draft_is_frozen_as_exact_transient_roi_scope():
    (
        canonical,
        _workspace,
        _presentations,
        _processing,
        _working_id,
        panel,
        router,
        _jobs,
    ) = _fixture()
    canonical.mode_revision = 0
    canonical.magnetic_lasso_options_revision = 0
    canonical.geometry_source_revision_token = lambda: "capture@3"
    owner = RegionDraftOwnerToken(
        pane_id="primary",
        interaction_lease_id=0,
        mode_revision=0,
        source_revision=3,
        context_revision=5,
        material_revision=3,
        tool_options_revision=0,
        coordinate_space_token="capture@3:context:5",
    )
    context = RegionDraftContext.create(
        spec=CreationSpec(CreationIntent.FEATURE_REGION, "rect"),
        owner=owner,
        source_size=(6, 4),
        source_revision_token="capture@3",
    )
    draft = RegionDraft.rect(context, (1, 1), current_point=(5, 3))
    canonical.element_controller = SimpleNamespace(
        canvas_controller=canonical,
        region_draft=draft,
    )

    snapshot = router.capture_active_region_draft(panel)

    assert snapshot is not None
    assert snapshot.rect == (1.0, 1.0, 4.0, 2.0)
    assert snapshot.image.shape == (2, 4, 3)
    assert snapshot.scope_token == {
        "kind": "region_draft",
        "draft_id": draft.draft_id,
        "draft_revision": draft.revision,
        "pane_id": "primary",
        "interaction_lease_id": 0,
        "source_revision_token": "capture@3",
    }
    assert not hasattr(panel, "last_roi")


def test_late_main_result_is_stale_after_active_presentation_focus_changes(
    monkeypatch,
    qtbot,
):
    from screen_selector.cv.async_ops import scheduler as scheduler_module

    (
        _canonical,
        workspace,
        _presentations,
        _processing,
        _working_id,
        panel,
        router,
        _jobs,
    ) = _fixture()
    snapshot = router.capture_selected_roi(panel)
    recipe = DefaultCVPanelRecipePort().capture(
        panel=panel,
        input_snapshot=snapshot,
        mode="_PreprocessGamma",
        ui_mode="single_method",
        params={"gamma": 1.0},
        pipeline_json="",
        method_flow_json="",
        settings_snapshot={},
        recipe_id="main-roi:focus-change",
        presentation=False,
    )
    before = router.selection_context_token(panel).stable_key
    request = CVApplyRequest(
        image=readonly_image_snapshot(snapshot.image),
        mode="_PreprocessGamma",
        ui_mode="single_method",
        pipeline_runtime="",
        params_json=json.dumps({"gamma": 1.0}),
        settings_json="{}",
        owner_id="main-roi",
        execution_recipe_json=json.dumps(recipe.to_dict(), sort_keys=True),
        execution_recipe_hash=recipe.recipe_hash,
        roi_rect=snapshot.rect,
        context_revision=before,
    )
    token = CVExecutionContextToken("main-roi", 3, 5, 1)
    owner = CVExecutionOwnerRequest(
        job_id="main-roi:focus-change",
        owner_id="main-roi",
        resource_class=CVExecutionResourceClass.CPU,
        context_token=token,
    )
    entered = threading.Event()
    release = threading.Event()
    results = []

    def execute(_job_request, _token, _request):
        entered.set()
        release.wait(timeout=2)
        return "late-result"

    monkeypatch.setattr(scheduler_module, "execute_cv_apply_request", execute)
    scheduler = CVExecutionScheduler()
    assert scheduler.submit(
        owner,
        request,
        results.append,
        current_revision=lambda: router.selection_context_token(panel).stable_key,
    )
    assert entered.wait(timeout=2)
    workspace.activate("view_b")
    release.set()
    qtbot.waitUntil(lambda: bool(results), timeout=5000)

    assert results[0].status is JobStatus.STALE
    assert results[0].value is None
    scheduler.shutdown()
