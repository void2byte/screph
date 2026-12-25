"""Portable exact references, source identity, current project and authoring history."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from PySide6.QtGui import QImage, QPixmap

from camera_calibration.application.library import CalibrationLibrary
from camera_calibration.domain import AcquisitionGeometry, ProfileRef, SourceBinding, create_external_profile, revise_profile
from camera_calibration.domain.profile import canonical_bytes
from camera_calibration.persistence.codec import decode_profile, encode_profile
from camera_calibration.persistence.external_formats import DIALECTS, export_optical_profile, import_optical_profile
from camera_calibration.ui.library import CalibrationLibraryWidget
from screen_selector.selector.application.camera_calibration_project_service import install_camera_calibration_project_service
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from schemas.project_validation import validate_canonical_project_schema
from vision.calibration import CalibrationError


def optic(model="pinhole_brown5"):
    return create_external_profile(name="Imported camera", model=model,
        image_size=(640, 480), K=((500., 0., 320.), (0., 500., 240.), (0., 0., 1.)),
        D=(0.,) * (5 if model == "pinhole_brown5" else 4),
        format_name="manual", format_version="manual-v1", source_sha256="a" * 64)


def binding(profile):
    return SourceBinding(source_id="capture:camera-A", source_revision="session:12",
        camera_identity="operator:camera-A", identity_basis="operator_confirmed",
        lens_state="lensA:focus=locked:zoom=1", geometry=AcquisitionGeometry((640, 480), "640x480:raw"),
        profile_ref=ProfileRef.of(profile))


def rehash(value):
    value["digest"] = hashlib.sha256(canonical_bytes({key: item for key, item in value.items() if key != "digest"})).hexdigest()


def test_versions_remain_immutable_and_exact_source_identity_is_required():
    library = CalibrationLibrary()
    first = optic()
    ref = library.add(first)
    assigned = binding(first)
    library.bind(assigned)
    updated = revise_profile(first, name="Renamed camera")
    library.add(updated)
    assert library.resolve(ref) == first
    assert library.binding_for_source(assigned.source_id).profile_ref == ref
    arguments = {key: getattr(assigned, key) for key in ("source_id", "source_revision", "camera_identity", "lens_state", "geometry")}
    assert library.resolve_for_source(ref, **arguments) == first
    for field, wrong in (("camera_identity", "operator:camera-B"), ("lens_state", "lensB"),
                         ("source_revision", "session:13"), ("geometry", replace(assigned.geometry, orientation=90))):
        with pytest.raises(CalibrationError, match="stale"):
            library.resolve_for_source(ref, **{**arguments, field: wrong})
    with pytest.raises(CalibrationError, match="different exact"):
        library.resolve_for_source(ProfileRef.of(updated), **arguments)
    from camera_calibration.domain.profile import profile_digest
    competing_values = {**updated.__dict__, "revision": 1}
    competing = replace(updated, revision=1, digest=profile_digest(SimpleNamespace(**competing_values)))
    with pytest.raises(CalibrationError, match="different content"):
        library.add(competing)


def test_library_reopen_is_portable_missing_corrupt_and_duplicate_versions_block():
    library = CalibrationLibrary()
    profile = optic()
    library.add(profile)
    library.bind(binding(profile))
    portable = json.loads(json.dumps(library.to_dict()))
    reopened = CalibrationLibrary.from_dict(portable)
    assert reopened.resolve(ProfileRef.of(profile)) == profile
    assert reopened.bindings == library.bindings
    corrupt = deepcopy(portable)
    corrupt["profiles"][0]["K"][0][0] += 1
    with pytest.raises(CalibrationError, match="integrity"):
        CalibrationLibrary.from_dict(corrupt)
    rehash(corrupt)
    with pytest.raises(CalibrationError, match="integrity"):
        CalibrationLibrary.from_dict(corrupt)
    missing = deepcopy(portable)
    missing["profiles"].clear()
    rehash(missing)
    with pytest.raises(CalibrationError, match="missing"):
        CalibrationLibrary.from_dict(missing)
    duplicated = deepcopy(portable)
    duplicated["profiles"].append(duplicated["profiles"][0])
    rehash(duplicated)
    with pytest.raises(CalibrationError, match="Duplicate"):
        CalibrationLibrary.from_dict(duplicated)


@pytest.mark.parametrize("format_name", list(DIALECTS))
def test_external_optical_roundtrip_never_claims_solved_validation(format_name):
    profile = optic()
    arguments = dict(format_name=format_name, format_version=DIALECTS[format_name], camera_key="cam0")
    encoded = export_optical_profile(profile, **arguments)
    imported = import_optical_profile(encoded, name="Roundtrip", model=profile.model, **arguments)
    assert imported.model == profile.model and imported.K == profile.K and imported.D == profile.D
    assert imported.origin == "external" and imported.report is None and imported.target is None
    assert imported.external_sha256 == hashlib.sha256(encoded).hexdigest()
    assert decode_profile(encode_profile(imported)) == imported


@pytest.mark.parametrize("format_name", ["opencv_yaml", "opencv_xml", "ros", "kalibr"])
def test_fisheye_adapter_preserves_explicit_model(format_name):
    profile = optic("opencv_fisheye4")
    arguments = dict(format_name=format_name, format_version=DIALECTS[format_name], camera_key="cam0")
    encoded = export_optical_profile(profile, **arguments)
    imported = import_optical_profile(encoded, name="Fisheye", model=profile.model, **arguments)
    assert imported.model == "opencv_fisheye4" and imported.D == profile.D
    if format_name.startswith("opencv"):
        with pytest.raises(CalibrationError, match="explicit"):
            import_optical_profile(encoded, name="Unknown", **arguments)


def test_external_unsupported_semantics_and_unsafe_yaml_are_rejected():
    arguments = dict(format_name="ros", format_version=DIALECTS["ros"], name="bad")
    with pytest.raises(CalibrationError):
        import_optical_profile(b"image_width: 640\nimage_width: 800", **arguments)
    with pytest.raises(CalibrationError):
        import_optical_profile(b"x: !!python/object/apply:os.system ['echo unsafe']", **arguments)
    with pytest.raises(CalibrationError):
        import_optical_profile(b"x: &a [1,2]\ny: *a", **arguments)
    with pytest.raises(CalibrationError, match="version"):
        import_optical_profile(b"{}", **{**arguments, "format_version": "unknown"})
    profile = optic()
    from types import SimpleNamespace
    incompatible = SimpleNamespace(**{**profile.__dict__, "D": (0., 0., 0., 0., .1)})
    with pytest.raises(CalibrationError, match="k3"):
        export_optical_profile(incompatible, format_name="kalibr", format_version=DIALECTS["kalibr"])
    with pytest.raises(CalibrationError, match="lens model"):
        import_optical_profile(b"{'lensmodel':'LENSMODEL_SPLINED_STEREOGRAPHIC'}", format_name="mrcal", format_version=DIALECTS["mrcal"], name="unsupported")


def owner(qtbot, allowed=True):
    window = QWidget()
    qtbot.addWidget(window)
    window.project_undo_service = ProjectUndoService(parent=window)
    canvas = SimpleNamespace(main_window_logic=window)
    window.canvas_controller = canvas
    service = install_camera_calibration_project_service(canvas, admission=lambda: allowed)
    return window, canvas, service


def test_project_library_binding_undo_redo_and_mode_denial(qtbot):
    window, canvas, service = owner(qtbot)
    profile = optic()
    service.publish(profile)
    assigned = binding(profile)
    service.bind(assigned)
    assert window.project_undo_service.undo().ok
    assert service.library.bindings == () and service.resolve(ProfileRef.of(profile)) == profile
    assert window.project_undo_service.redo().ok
    assert service.library.bindings == (assigned,)
    saved = service.snapshot()
    service.restore(None)
    service.restore(saved)
    assert service.library.bindings == (assigned,)
    service.admission = lambda: False
    with pytest.raises(CalibrationError, match="unavailable"):
        service.bind(assigned)
    assert service.resolve(ProfileRef.of(profile)) == profile  # historical read-only remains readable
    with pytest.raises(CalibrationError, match="unavailable"):
        service.resolve_for_source(ProfileRef.of(profile))
    assert "camera_calibration_library" in canvas.canvas_project_state_participants.capture_all()


def test_advanced_library_selection_reopens_exact_historical_version(qtbot):
    from camera_calibration.application.advanced import advanced_to_dict
    from vision.calibration.plane import solve_plane
    _, _, service = owner(qtbot)
    result = solve_plane([[10., 10.], [610., 10.], [610., 470.], [10., 470.]],
        [[0., 0.], [600., 0.], [600., 460.], [0., 460.]],
        [[100., 100.], [200., 150.], [400., 300.]], [[90., 90.], [190., 140.], [390., 290.]],
        image_size=(640, 480))
    first = advanced_to_dict(result)
    second = advanced_to_dict(result, artifact_id=first["id"], revision=2)
    service.publish_advanced(first)
    service.publish_advanced(second)
    saved = service.snapshot()
    service.restore(None)
    service.restore(saved)
    service.admission = lambda: False  # Historical read is independent of authoring admission.
    widget = CalibrationLibraryWidget(service)
    qtbot.addWidget(widget)
    assert widget.advanced_artifacts.count() == 2
    with qtbot.waitSignal(widget.advanced_selected) as emitted:
        widget.advanced_artifacts.setCurrentRow(0)
    assert emitted.args == [first]
    assert widget.selected_advanced_ref() == {key: first[key] for key in ("id", "revision", "digest")}
    assert first["digest"] in widget.advanced_summary.text()
    retrieved = widget.selected_advanced_artifact()
    retrieved["result"]["qualified"] = False
    assert widget.selected_advanced_artifact() == first
    widget.refresh()
    assert widget.selected_advanced_artifact() == first
    with pytest.raises(CalibrationError, match="digest mismatch"):
        service.library.resolve_advanced({**widget.selected_advanced_ref(), "digest": "0" * 64})


def test_library_widget_assigns_through_public_controls(qtbot):
    window, _, service = owner(qtbot)
    profile = optic()
    service.publish(profile)
    assigned = binding(profile)
    source = {key: getattr(assigned, key) for key in ("source_id", "source_revision", "camera_identity", "lens_state", "geometry")}
    source["sensor_mode"] = assigned.geometry.sensor_mode
    widget = CalibrationLibraryWidget(service, source_provider=lambda: source)
    qtbot.addWidget(widget)
    widget.show()
    widget.profiles.setCurrentRow(0)
    qtbot.mouseClick(widget.confirm, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(widget.bind_button, Qt.MouseButton.LeftButton)
    assert service.library.bindings == (assigned,)
    assert widget.bind_button.accessibleName()
    source["camera_identity"] = "other camera"
    with pytest.raises(CalibrationError, match="stale"):
        service.resolve_for_source(ProfileRef.of(profile), **{key: value for key, value in source.items() if key != "sensor_mode"})


def test_live_binding_spans_frames_but_not_replaced_acquisition_authority(qtbot):
    import time
    from types import MethodType
    from screen_selector.capture.application.source_controller import SourceController
    from screph_capture.live_protocol import LiveSourceRequest
    from screen_selector.selector.domain.image_coordinates import CanvasImageContext
    from screen_selector.selector.application.camera_calibration_source import current_capture_calibration_source, current_canvas_source_binding
    window, canvas, service = owner(qtbot)
    request = LiveSourceRequest(2, "camera", 0, "auto")
    image = QImage(640, 480, QImage.Format.Format_RGB888)
    image.fill(Qt.GlobalColor.red)
    controller = SimpleNamespace(_calibration_source_authority="first-authority",
        _live_request=request, _stream_state="playing", _live_is_current=lambda value: value == request,
        _last_preview=QPixmap.fromImage(image),
        last_live_frame_metadata={"generation": 2, "source_identity": request.identity,
                                 "acquired_monotonic_ns": time.monotonic_ns()},
        capture_settings=SimpleNamespace(source_settings=SimpleNamespace(source_type="camera", camera_index=0, backend="auto")), tr=lambda value: value)
    controller._calibration_source_descriptor = MethodType(SourceController._calibration_source_descriptor, controller)
    controller.last_live_frame_metadata["calibration_source"] = controller._calibration_source_descriptor(request, 640, 480)
    controller.calibration_source_context = MethodType(SourceController.calibration_source_context, controller)
    window.screen_capture_widget = SimpleNamespace(controller=SimpleNamespace(source_controller=controller))
    source = current_capture_calibration_source(window)
    assert source["camera_identity"] == ""
    profile = optic()
    service.publish(profile)
    assigned = SourceBinding(source_id=source["source_id"], source_revision=source["source_revision"],
        camera_identity="confirmed-A", identity_basis="operator_confirmed", lens_state="locked-lens-A",
        geometry=source["geometry"], profile_ref=ProfileRef.of(profile))
    service.bind(assigned)
    assert current_capture_calibration_source(window)["camera_identity"] == "confirmed-A"
    descriptor = controller.calibration_source_context()
    canvas.image_source = SimpleNamespace(image=image, context=CanvasImageContext(
        source_image_sha256="a" * 64, raw_size_px={"w": 640, "h": 480},
        metadata={"live_source": {"calibration_source": descriptor}}))
    assert current_canvas_source_binding(canvas) == assigned
    # New pixel content from the same acquisition retains the exact lens binding.
    canvas.image_source.context = replace(canvas.image_source.context, source_image_sha256="b" * 64)
    assert current_canvas_source_binding(canvas) == assigned
    controller._calibration_source_authority = "second-authority"
    controller.last_live_frame_metadata["acquired_monotonic_ns"] = time.monotonic_ns()
    controller.last_live_frame_metadata["calibration_source"] = controller._calibration_source_descriptor(request, 640, 480)
    assert current_capture_calibration_source(window)["camera_identity"] == ""
    canvas.image_source.context = replace(canvas.image_source.context,
        metadata={"live_source": {"calibration_source": controller.calibration_source_context()}})
    assert current_canvas_source_binding(canvas) is None
    controller.capture_settings.source_settings.camera_index = 1
    assert current_capture_calibration_source(window) is None


def test_worker_calibration_binding_is_frozen_into_recipe_identity():
    from tests.test_cv_apply_jobs import _request
    request = _request()
    assigned = binding(optic()).to_dict()
    recipe = request.execution_recipe()
    recipe = replace(recipe, execution_settings={**recipe.execution_settings, "calibration_source": assigned})
    frozen = replace(request, calibration_source_json=json.dumps(assigned),
        execution_recipe_json=json.dumps(recipe.to_dict()), execution_recipe_hash=recipe.recipe_hash)
    assert json.loads(frozen.calibration_source_json) == assigned
    with pytest.raises(ValueError, match="differs"):
        replace(frozen, calibration_source_json=json.dumps({**assigned, "camera_identity": "wrong-camera"}))
    with pytest.raises(ValueError, match="missing"):
        replace(frozen, calibration_source_json="")


def test_current_canonical_package_save_reopen_and_corrupt_blocker(tmp_path, qtbot):
    from tests.test_selector_project_geometry_validation import _project_0_3
    from project_core.storage import ArtifactStore
    from screen_selector.cv.result_store.contracts import ResultManifest
    from screen_selector.selector.domain.graph import GraphManager
    from screen_selector.selector.persistence.data_manager import DataManager
    from screen_selector.selector.persistence.project_package_writer import ProjectPackageWriter
    from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
    from tests.selector_project_load_support import ProjectLoadTestHost
    window = QWidget()
    qtbot.addWidget(window)
    window.project_undo_service = ProjectUndoService(parent=window)
    canvas = ProjectLoadTestHost()
    canvas.graph_manager = GraphManager()
    canvas.elements_map = canvas.graph_manager.elements
    canvas.canvas_view = SimpleNamespace(base_pixmap=None)
    canvas.main_window_logic = window
    canvas.initialize_project_load_host()
    service = install_camera_calibration_project_service(canvas, admission=lambda: True)
    data_manager = canvas.data_manager = DataManager(canvas)
    profile = optic()
    service.publish(profile)
    service.bind(binding(profile))
    payload = _project_0_3()
    payload["gui_elements"] = []
    payload["camera_calibration_library"] = service.snapshot()
    assert validate_canonical_project_schema(payload) == ()
    path = tmp_path / "project.json"
    store = ArtifactStore(str(tmp_path / payload["artifact_root"]))
    writer = ProjectPackageWriter(filepath=str(path), project_dir=str(tmp_path), artifact_dir_name=payload["artifact_root"], artifact_store=store)
    result = writer.finalize_and_write(root_dict=payload, manifest=ResultManifest(schema_version=3), regions_dict={}, source_images_write_report={})
    assert result.ok, result.error
    reopened = ProjectPackageReader().read(str(path))
    assert reopened.ok, reopened.error_detail
    service.restore(None)
    published = []
    service.changed.connect(lambda: published.append(service.library.bindings))
    loaded = data_manager.load_annotations(str(path))
    assert loaded.committed, loaded.report
    assert published == [(binding(profile),)]
    assert service.library.bindings == (binding(profile),)
    assert service.resolve(ProfileRef.of(profile)) == profile
    corrupt = json.loads(path.read_text(encoding="utf-8"))
    corrupt["camera_calibration_library"]["profiles"].clear()
    rehash(corrupt["camera_calibration_library"])
    path.write_text(json.dumps(corrupt), encoding="utf-8")
    assert not ProjectPackageReader().read(str(path)).ok
    assert not data_manager.load_annotations(str(path)).committed
    assert service.library.bindings == (binding(profile),)
    assert service.resolve(ProfileRef.of(profile)) == profile
