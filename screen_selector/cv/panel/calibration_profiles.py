"""Owner adapters for exact optical selection in Sequence and UAV."""
from PySide6.QtCore import QCoreApplication
from copy import deepcopy
import hashlib

from camera_calibration.domain.binding import AcquisitionGeometry, ProfileRef
from camera_calibration.domain.profile import canonical_bytes
from camera_calibration.persistence.codec import profile_from_dict, profile_to_dict
from vision.calibration import CalibrationError

VO_PROVIDER = "uav_calibrated_monocular_visual_odometry_opencv"
OPTICAL_FIELDS = {"calibration_width", "calibration_height", "fx", "fy", "cx", "cy", "k1", "k2", "p1", "p2", "k3"}


def profile_optical_parameters(value):
    """Exact owner projection; numeric widgets may round presentation values."""
    profile = profile_from_dict(value)
    distortion = profile.D if profile.model == "pinhole_brown5" else (0.,) * 5
    return dict(calibration_width=profile.image_size[0], calibration_height=profile.image_size[1],
        fx=profile.K[0][0], fy=profile.K[1][1], cx=profile.K[0][2], cy=profile.K[1][2],
        **dict(zip(("k1", "k2", "p1", "p2", "k3"), distortion)))


def _bound_source(canvas, source_id, revision, geometry):
    service = getattr(canvas, "camera_calibration_project_service", None)
    binding = service.binding_for_source(source_id) if service is not None else None
    if binding is not None and (binding.source_revision != revision or binding.geometry != geometry):
        binding = None
    return dict(source_id=source_id, source_revision=revision, sensor_mode=geometry.sensor_mode,
        geometry=geometry, camera_identity=binding.camera_identity if binding else "",
        lens_state=binding.lens_state if binding else "")


def sequence_calibration_sources(host):
    handoff = getattr(host, "_sequence_authoring_handoff", None)
    if handoff is None:
        raise CalibrationError("Select and freeze the Sequence source before assigning optics")
    pairs = {(entry.source_frame_ref.asset_id, entry.source_frame_ref.asset_revision_id)
             for entry in handoff.input_snapshot.entries}
    if not pairs or len(pairs) > 256:
        raise CalibrationError("Sequence calibration requires 1 to 256 exact source assets")
    return [{"asset_id": source_id, "asset_revision_id": revision} for source_id, revision in sorted(pairs)]


def sequence_calibration_source(host):
    from screen_selector.selector.application.camera_calibration_source import current_canvas_calibration_source
    window = getattr(host._panel, "mw", None)
    canvas = getattr(window, "canvas_controller", None)
    if canvas is None:
        return None
    try:
        sources = sequence_calibration_sources(host)
        actual = current_canvas_calibration_source(canvas)
        image_source = getattr(canvas, "image_source", None)
        source_ref = getattr(image_source, "source_ref", "")
        expected = {f"{value['asset_id']}@{value['asset_revision_id']}" for value in sources}
        if actual is None or source_ref not in expected:
            return None
        geometry = AcquisitionGeometry(actual["geometry"].image_size,
            "sequence-raw:" + actual["geometry"].sensor_mode,
            orientation=actual["geometry"].orientation, crop=actual["geometry"].crop,
            binning=actual["geometry"].binning, processing_chain=actual["geometry"].processing_chain)
        digest = hashlib.sha256(canonical_bytes({"sources": sources})).hexdigest()
        return _bound_source(canvas, "sequence-inputs:" + digest, digest, geometry)
    except (ValueError, AttributeError):
        return None


def set_sequence_camera_profile(host, profile, *, expected_context=None):
    descriptor = host._current_descriptor()
    if descriptor is None or descriptor.provider_id != VO_PROVIDER:
        raise CalibrationError("Select calibrated visual odometry before assigning the profile")
    if host.controller.is_running:
        raise CalibrationError("Stop the Sequence operation before changing optics")
    if expected_context is not None and expected_context != host._editor_context_key():
        raise CalibrationError("Sequence context changed while the calibration library was open")
    host._require_current_selection_context()
    profile = profile_from_dict(profile_to_dict(profile)) if profile is not None else None
    sources = sequence_calibration_sources(host) if profile is not None else []
    canvas = getattr(getattr(host._panel, "mw", None), "canvas_controller", None)
    service = getattr(canvas, "camera_calibration_project_service", None)
    if service is None or not service.admission():
        raise CalibrationError("Calibration authoring is unavailable in this mode")
    if profile is not None:
        source = sequence_calibration_source(host)
        if source is None:
            raise CalibrationError("Show a raw frame from the exact Sequence assets before assigning optics")
        service.resolve_for_source(ProfileRef.of(profile), **{key: value for key, value in source.items() if key != "sensor_mode"})
        host.controller.provider_registry.normalize_params(VO_PROVIDER,
            {**host._authored_params_snapshot(), "camera_profile": profile_to_dict(profile), "calibration_sources": sources})
    before = (getattr(host, "_sequence_camera_profile", None), getattr(host, "_sequence_calibration_sources", []))
    host._sequence_camera_profile = profile_to_dict(profile) if profile is not None else None
    host._sequence_calibration_sources = sources
    try:
        host._parameter_revision += 1
        host._invalidate_editor_result()
        host._publish_sequence_authoring_state()
    except Exception:
        host._sequence_camera_profile, host._sequence_calibration_sources = before
        host._parameter_revision += 1
        host._publish_sequence_authoring_state()
        raise
    refresh_sequence_calibration_controls(host)
    return deepcopy(host._sequence_camera_profile)


def refresh_sequence_calibration_controls(host):
    descriptor = host._current_descriptor()
    visible = descriptor is not None and descriptor.provider_id == VO_PROVIDER
    workspace = getattr(getattr(host._panel, "mw", None), "camera_calibration_workspace", None)
    admitted = workspace is not None and workspace.admitted()
    for control in (host.camera_calibration_button, host.camera_calibration_label, host.clear_camera_profile_button):
        control.setVisible(visible and admitted)
    profile = getattr(host, "_sequence_camera_profile", None)
    optical = profile_optical_parameters(profile) if visible and profile else {}
    host.clear_camera_profile_button.setEnabled(bool(profile) and not host.controller.is_running)
    for name in OPTICAL_FIELDS:
        control = host._param_widgets.get(name)
        if control is not None:
            if name in optical:
                blocked = control.blockSignals(True)
                try:
                    control.set_value(optical[name])
                finally:
                    control.blockSignals(blocked)
            control.setEnabled(not (visible and profile))
    host.camera_calibration_button.setText(QCoreApplication.translate("VideoCvWorkspace", "Настроить калибровку камеры…"))
    host.camera_calibration_button.setAccessibleName(host.camera_calibration_button.text())
    host.clear_camera_profile_button.setText(QCoreApplication.translate("VideoCvWorkspace", "Вернуться к ручным K/D"))
    host.clear_camera_profile_button.setAccessibleName(host.clear_camera_profile_button.text())
    host.camera_calibration_label.setText(QCoreApplication.translate("VideoCvWorkspace", "Точная версия: {name} r{revision}; {model}; {digest}").format(
        name=profile["name"], revision=profile["revision"], model=profile["model"], digest=profile["digest"][:12]) if profile else QCoreApplication.translate("VideoCvWorkspace", "Профиль камеры не выбран."))


def open_sequence_calibration(host):
    workspace = getattr(getattr(host._panel, "mw", None), "camera_calibration_workspace", None)
    if workspace is not None:
        workspace.open_for_sequence(host)


def uav_calibration_source(panel):
    from camera_calibration.application.binding_sources import uav_input_identity
    from screen_selector.cv.panel.uav_workspace import get_current_uav_inputs
    canvas = getattr(getattr(panel, "mw", None), "canvas_controller", None)
    inputs = get_current_uav_inputs(panel)
    if canvas is None or inputs is None:
        return None
    try:
        digest, size = uav_input_identity(inputs)
        return _bound_source(canvas, "uav-inputs:" + digest, digest,
            AcquisitionGeometry(size, f"uav-raw:{size[0]}x{size[1]}"))
    except ValueError:
        return None


def set_uav_camera_profile(panel, profile, *, expected_source=None):
    from camera_calibration.application.recipes import uav_calibration_bundle
    from .uav_workspace_imports import _clear_uav_preflight, _clear_uav_run, _refresh_uav_workspace
    source = uav_calibration_source(panel)
    if source is None or (expected_source is not None and expected_source != source["source_revision"]):
        raise CalibrationError("UAV source changed or raw source inputs are unavailable")
    canvas = panel.mw.canvas_controller
    service = getattr(canvas, "camera_calibration_project_service", None)
    if service is None:
        raise CalibrationError("Calibration project owner is unavailable")
    service.resolve_for_source(ProfileRef.of(profile), **{key: value for key, value in source.items() if key != "sensor_mode"})
    bundle = uav_calibration_bundle(profile, source_ref=source["source_id"])
    panel.uav_cv_calibration_bundle = bundle
    _clear_uav_preflight(panel)
    _clear_uav_run(panel)
    _refresh_uav_workspace(panel)
    return bundle
