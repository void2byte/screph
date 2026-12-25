"""Repeated full-image Apply keeps pixels, recipe, receipt and saved ROI aligned."""

import hashlib
import json
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from PySide6.QtGui import QImage

from runtime.qt_jobs import CancellationToken, JobRequest, JobResult, JobStatus
from screen_selector.cv.async_ops.processing import execute_cv_apply_request
from screen_selector.cv.image_artifacts.reader import ImageArtifactReader
from screen_selector.cv.panel import apply_handler
from screen_selector.cv.panel.context_adapters import (
    DefaultCVPanelRecipePort,
    MainPanelInputPort,
)
from screen_selector.cv.panel.context_ports import (
    CallbackResultPort,
    CVPanelContextPorts,
    DisabledHistoryPort,
    DisabledOverlayPort,
    LocalCVPanelSettingsPort,
    LocalCVPanelStatePort,
)
from screen_selector.cv.panel.execution_context import (
    CVExecutionContextToken,
    CVPanelExecutionContext,
)
from screen_selector.cv.panel.overlay import init_full_image_processor
from screen_selector.cv.panel.result_observation import current_result_receipt
from screen_selector.cv.pipeline.result_identity import displayed_publication
from screen_selector.cv.results import cv_saver
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject

# Reuse the existing real presentation/router composition fixture.
from test_selector_active_presentation_roi import _fixture
from test_selector_cv_metadata_persistence import _DummyModeBox


class _QueuedJobs:
    is_running = False

    def __init__(self):
        self.pending = []
        self.publications = []

    def submit(self, request, callback):
        self.pending.append((request, callback))
        return True

    def complete(self):
        request, callback = self.pending.pop(0)
        job = JobRequest(
            job_id=f"full-image-job-{len(self.publications)}",
            operation="cv_apply",
            generation=1,
            context_revision=request.context_revision,
            created_monotonic=time.monotonic(),
            deadline_monotonic=None,
        )
        value = execute_cv_apply_request(job, CancellationToken(job), request)
        publication = callback(JobResult(job, JobStatus.SUCCEEDED, value=value))
        self.publications.append(publication)
        return request


@pytest.fixture
def apply_panel(tmp_path, monkeypatch, qt_application):
    canonical, workspace, _, _, _, panel, router, _ = _fixture()
    pixels = np.zeros((48, 64, 3), dtype=np.uint8)
    pixels[6:35, 9:44] = (30, 170, 220)
    pixels[15:25, 20:30] = (230, 90, 20)
    rgb = cv2.cvtColor(pixels, cv2.COLOR_BGR2RGB)
    image = QImage(rgb.data, 64, 48, rgb.strides[0], QImage.Format.Format_RGB888).copy()
    canonical.image_source = CanvasImageSource.from_qimage(image, source_ref="full-image-fixture")
    canonical.data_manager = SimpleNamespace(current_project_id="provenance-project")
    canonical._project_generation = 1
    canonical.source_image_changed.emit(canonical.image_source)
    panel.mw.selection_manager._element = ScreenElement(3, 4, 23, 20, id="roi")
    panel.mw.screenshot_manager = SimpleNamespace(session_data_path=str(tmp_path / "session"))
    workspace.set_single_layout()

    jobs = _QueuedJobs()
    context = CVPanelExecutionContext.main_roi(
        owner_id="main-roi",
        context_token=CVExecutionContextToken("main-roi", 3, 5, 0),
    )
    panel.execution_context = context
    panel.context_ports = CVPanelContextPorts(
        input=MainPanelInputPort(panel.mw, context),
        settings=LocalCVPanelSettingsPort(),
        state=LocalCVPanelStatePort(),
        result=CallbackResultPort(),
        history=DisabledHistoryPort(),
        overlay=DisabledOverlayPort(),
        recipe=DefaultCVPanelRecipePort(),
        jobs=jobs,
    )
    panel.settings_manager = panel.context_ports.settings.parameter_store
    panel.roi_source_router = router
    panel.current_selection_context_token = lambda: router.selection_context_token(panel)
    panel.apply_to_full_image_chk = SimpleNamespace(
        isChecked=lambda: panel.apply_full,
        setEnabled=lambda _value: None,
    )
    panel.apply_full = True
    panel.pipeline_editor = None
    panel.mode_box = _DummyModeBox("single_method")
    panel.single_method_box = _DummyModeBox("Edges")
    panel.method_params_editor = SimpleNamespace(
        set_mode=lambda _mode: None,
        get_params=lambda: {
            "threshold1": 25, "threshold2": 80, "blur": 0,
            "output_mode": ["binary"],
        },
    )
    panel.preview = SimpleNamespace(setPixmap=lambda _pixmap: None, setToolTip=lambda _text: None)
    panel.metrics_label = SimpleNamespace(setText=lambda _text: None)
    panel.result_ready = SimpleNamespace(emit=lambda _payload: None)
    panel._format_metrics_label = lambda _mode: "Edges"
    panel._update_overlay_for_roi = lambda: None
    panel._auto_save_on_apply = True
    panel._params_dirty = True
    init_full_image_processor(panel)
    panel._full_image_processor.clear_data()

    monkeypatch.setattr(apply_handler, "_scale_preview_pixmap", lambda *_args: None)
    monkeypatch.setattr(apply_handler, "_refresh_outputs_bar_safely", lambda *_args, **_kwargs: None)

    saved = []

    def save_result(owner, *_args, result_frame=None, **_kwargs):
        metadata = cv_saver._persist_cv_bundle_for_panel(
            owner, series_kind="cv_mask", primary_output_kind="mask", result_frame=result_frame,
        )
        saved.append(metadata)
        return metadata

    monkeypatch.setattr(cv_saver, "save_mask_to_results", save_result)
    monkeypatch.setattr(cv_saver, "save_preview_to_results", save_result)
    monkeypatch.setattr("screen_selector.cv.results.save_mask_to_results", save_result)
    return panel, canonical, jobs, saved, pixels


@pytest.mark.parametrize("full_image,selected", [(True, True), (True, False), (False, True)])
def test_repeated_apply_saves_coherent_full_image_or_selected_roi(apply_panel, full_image, selected):
    panel, canonical, jobs, saved, pixels = apply_panel
    panel.apply_full = full_image
    if not selected:
        canonical.selection_subject = SelectionSubject.none()
        panel.mw.selection_manager.selected_element_id = ""

    expected_window = (
        {"x": 0, "y": 0, "w": 64, "h": 48}
        if full_image else {"x": 3, "y": 4, "w": 20, "h": 16}
    )
    x, y, width, height = (expected_window[key] for key in ("x", "y", "w", "h"))
    expected_roi = pixels[y:y + height, x:x + width]
    expected_mask = cv2.Canny(cv2.cvtColor(expected_roi, cv2.COLOR_BGR2GRAY), 25, 80)

    for force_save in (False, True, False, True):
        before_saves = len(saved)
        apply_handler.execute_apply(panel, force_save=force_save, show_warning_dialogs=False)
        assert len(jobs.pending) == 1, "Apply must dispatch through the immutable job owner"
        request = jobs.complete()
        assert jobs.publications[-1].accepted
        assert panel._selection_context_status == "current"
        assert request.is_full_image is full_image
        assert panel._last_roi_input_token["roi_window_px"] == expected_window
        assert request.execution_recipe().inputs[0].shape == expected_roi.shape
        np.testing.assert_array_equal(panel.last_roi, expected_roi)
        np.testing.assert_array_equal(panel.last_mask, expected_mask)
        receipt = current_result_receipt(panel)
        assert receipt is not None
        assert receipt.pixels == width * height
        assert receipt.mask_digest == hashlib.sha256(expected_mask.tobytes()).hexdigest()
        assert json.loads(receipt.input_json)["roi_window_px"] == expected_window
        assert displayed_publication(panel).run_id == receipt.job_id
        assert len(saved) == before_saves + int(force_save)
        if force_save:
            metadata = saved[-1]
            assert metadata is not None
            source = ImageArtifactReader().rgba(metadata["source_image_path"], verify=True)
            np.testing.assert_array_equal(source[:, :, :3], cv2.cvtColor(expected_roi, cv2.COLOR_BGR2RGB))
            assert metadata["config_snapshot"]["metadata"]["roi_input_provenance"]["roi_window_px"] == expected_window

    assert len({publication.execution_recipe_hash for publication in jobs.publications}) == 4
    assert saved[0]["source_image_ref"] == saved[1]["source_image_ref"]


def test_late_full_image_completion_cannot_relabel_stale_pixels(apply_panel):
    panel, canonical, jobs, saved, _ = apply_panel
    apply_handler.execute_apply(panel, force_save=False, show_warning_dialogs=False)
    jobs.complete()
    accepted_token = dict(panel._last_roi_input_token)
    accepted_roi = panel.last_roi.copy()
    accepted_mask = panel.last_mask.copy()

    apply_handler.execute_apply(panel, force_save=True, show_warning_dialogs=False)
    assert len(jobs.pending) == 1
    canonical.source_revision += 1
    canonical.image_source = CanvasImageSource.from_qimage(
        canonical.image_source.image, source_ref="replacement-source",
    )
    canonical.source_image_changed.emit(canonical.image_source)
    jobs.complete()

    assert not jobs.publications[-1].accepted
    assert jobs.publications[-1].reason == "input_material_changed"
    assert panel._last_roi_input_token == accepted_token
    np.testing.assert_array_equal(panel.last_roi, accepted_roi)
    np.testing.assert_array_equal(panel.last_mask, accepted_mask)
    assert current_result_receipt(panel) is None
    assert saved == []
