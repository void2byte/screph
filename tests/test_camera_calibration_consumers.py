"""Exact optical selection crosses the real consumer owners without guessing a camera."""
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QWidget

from camera_calibration.application.binding_sources import uav_input_identity
from camera_calibration.application.recipes import uav_calibration_bundle
from camera_calibration.domain import ProfileRef, SourceBinding, revise_profile
from camera_calibration.persistence.codec import profile_to_dict
from screen_selector.capture.application.temporal_reader import TemporalInputEntry, TemporalInputSnapshot
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.panel.calibration_profiles import (
    VO_PROVIDER, refresh_sequence_calibration_controls, sequence_calibration_source,
    sequence_calibration_sources, set_sequence_camera_profile,
)
from screen_selector.cv.panel.video_workspace import VideoCvWorkspace
from screen_selector.cv.providers import build_temporal_provider_registry
from screen_selector.cv.uav.domain.sources import UavInputBundle
from screen_selector.cv.uav.sources.preflight import preflight_uav_inputs
from screen_selector.selector.application.project_save_flow_service import has_project_content
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.ui.image_inspection.analysis_widget import ImageAnalysisWidget
from tests.test_camera_calibration_library import optic, owner
from tests.test_cv_video_workspace import _Capture, _Settings, _panel


def test_sequence_profile_selection_is_pinned_and_manual_controls_are_disabled(qtbot):
    window, canvas, service = owner(qtbot)
    registry = build_temporal_provider_registry("uav")
    window.temporal_provider_registry = registry
    window.screen_capture_widget = _Capture()
    window.settings_manager = _Settings("uav")
    window.capture_temporal_source_service = SimpleNamespace(revision_snapshot=lambda: {
        "timeline_id": "timeline-a", "timeline_revision": 1, "source_generation": 1})
    window.camera_calibration_workspace = SimpleNamespace(admitted=lambda: True)
    panel = _panel(mw=window)
    host = VideoCvWorkspace(panel)
    qtbot.addWidget(host)
    host.provider_box.setCurrentIndex(host.provider_box.findData(VO_PROVIDER))
    assert host._current_descriptor().provider_id == VO_PROVIDER
    snapshot = TemporalInputSnapshot("test-camera-snapshot", tuple(
        TemporalInputEntry(i, SourceFrameRef("asset-a", "revision-a", source_frame_ordinal=i)) for i in range(3)),
        "timeline-a", 1)
    host._sequence_authoring_handoff = SimpleNamespace(input_snapshot=snapshot)
    host._require_current_selection_context = lambda: None
    host._publish_sequence_authoring_state = lambda: None
    image = QImage(640, 480, QImage.Format.Format_RGB888)
    image.fill(0)
    context = CanvasImageContext(source_image_sha256="a" * 64, raw_size_px={"w": 640, "h": 480})
    canvas.image_source = CanvasImageSource.from_qimage(image, context=context, source_ref="asset-a@revision-a")
    profile = optic()
    service.publish(profile)
    source = sequence_calibration_source(host)
    service.bind(SourceBinding(source["source_id"], source["source_revision"], "operator:camera-A", "operator_confirmed",
        "fixed-lens", source["geometry"], ProfileRef.of(profile)))
    context_key = host._editor_context_key()
    set_sequence_camera_profile(host, profile, expected_context=context_key)
    params = host.effective_params()
    assert params["camera_profile"] == profile_to_dict(profile)
    assert params["calibration_sources"] == [{"asset_id": "asset-a", "asset_revision_id": "revision-a"}]
    assert params["fx"] == profile.K[0][0] and params["calibration_width"] == profile.image_size[0]
    assert registry.normalize_params(VO_PROVIDER, params) == params
    assert not host.sequence_parameter_widget("fx").isEnabled()
    service.publish(revise_profile(profile, name="Later version"))
    assert host.effective_params()["camera_profile"]["revision"] == 1
    with pytest.raises(ValueError, match="context changed"):
        set_sequence_camera_profile(host, profile, expected_context=("stale",))
    canvas.image_source = replace(canvas.image_source, source_ref="same-size-wrong-camera@revision-b")
    with pytest.raises(ValueError, match="exact Sequence"):
        set_sequence_camera_profile(host, profile)
    set_sequence_camera_profile(host, None)
    assert "camera_profile" not in host.effective_params()
    assert host.sequence_parameter_widget("fx").isEnabled()
    refresh_sequence_calibration_controls(host)


def test_uav_preflight_rejects_same_geometry_changed_pixels_and_adapter_tampering():
    profile = optic()
    frames = UavInputBundle.from_frames({"frame:1": np.zeros((480, 640, 3), np.uint8)})
    digest, _size = uav_input_identity(frames)
    bundle = uav_calibration_bundle(profile, source_ref="uav-inputs:" + digest)
    report = preflight_uav_inputs(inputs=frames, calibration=bundle, require_calibration=True)
    assert "camera_calibration_source_mismatch" not in {item.code for item in report.diagnostics}
    changed = UavInputBundle.from_frames({"frame:1": np.ones((480, 640, 3), np.uint8)})
    report = preflight_uav_inputs(inputs=changed, calibration=bundle, require_calibration=True)
    assert "camera_calibration_source_mismatch" in {item.code for item in report.diagnostics}
    tampered = replace(bundle, intrinsics={**bundle.intrinsics, "fx": 600.})
    report = preflight_uav_inputs(inputs=frames, calibration=tampered, require_calibration=True)
    assert "camera_calibration_source_mismatch" in {item.code for item in report.diagnostics}


def test_inspector_optical_entry_requires_actual_source_and_admitted_mode(qtbot):
    widget = ImageAnalysisWidget()
    qtbot.addWidget(widget)
    image = QImage(4, 4, QImage.Format.Format_RGB888)
    image.fill(0)
    source = CanvasImageSource.from_qimage(image,
        context=CanvasImageContext(raw_size_px={"w": 4, "h": 4}, metadata={"capture_source_type": "camera"}))
    widget.set_source(source)
    assert widget.calibration_button.isHidden()
    widget.set_calibration_available(True)
    assert not widget.calibration_button.isHidden()
    widget.set_calibration_available(False)
    assert widget.calibration_button.isHidden()
    widget.set_source(None)
    widget.set_calibration_available(True)
    assert widget.calibration_button.isHidden()


def test_library_alone_is_canonical_save_content(qtbot):
    window, canvas, service = owner(qtbot)
    window.selection_manager = SimpleNamespace(get_all_elements_flat=lambda: [])
    handler = SimpleNamespace(main_window_ref=window)
    assert not has_project_content(handler)
    service.publish(optic())
    assert has_project_content(handler)
