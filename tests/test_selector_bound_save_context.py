"""Bound source reuse must preserve provenance and refuse stale publication."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from threading import Thread

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor, QColorSpace, QImage

from screen_selector.selector.persistence import data_manager as data_manager_module
from screen_selector.selector.persistence.project_package_writer import ProjectPackageWriter
from screen_selector.selector.persistence.source_material_identity import image_identity
from screen_selector.selector.persistence.source_publication import SourcePublication, SourcePublicationError
from test_selector_source_publication import _Canvas


def _bound_canvas(prefix=""):
    canvas = _Canvas()
    image = canvas.image_source.image
    image.setPixelColor(0, 0, QColor(17, 31, 59, 0))  # Hidden RGB is still source data.
    image.setText("capture", "frame A")
    image.setDotsPerMeterX(7000)
    image.setDotsPerMeterY(7100)
    image.setColorSpace(QColorSpace(QColorSpace.NamedColorSpace.SRgb))
    image.setOffset(QPoint(-7, 3))
    digest = prefix + image_identity(image)
    canvas.manager.set_current_capture_context({
        "source_image_ref": "input.png", "source_image_hash": digest,
        "raw_size_px": {"w": 96, "h": 64}, "device_pixel_ratio": 1.75,
        "capture_origin": {"x": -1920, "y": 47},
        "logical_window_rect": {"x": -900, "y": 27, "w": 800, "h": 600},
        "window_client_logical_rect": {"x": -890, "y": 50, "w": 780, "h": 550},
        "capture_provenance": {"kind": "fixture", "nested": {"frame": "A"}},
        "probe": {"nested": {"frame": "A"}}, "timestamp": "2026-01-01T00:00:00+00:00",
    })
    canvas.image_source = replace(canvas.image_source, frame_ref="frame:A")
    return canvas


def _forbid_unbound_work(canvas, monkeypatch):
    calls = []
    def forbidden(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("Bound Save must not encode identity or inspect live Capture")
    monkeypatch.setattr(data_manager_module, "image_identity", forbidden)
    monkeypatch.setattr(canvas.manager, "_capture_context_hint_for_image", forbidden)
    return calls


@pytest.mark.parametrize("prefix", ["", "sha256:"])
def test_actual_first_and_repeated_save_reuse_old_identity_and_exact_context(tmp_path, monkeypatch, prefix):
    canvas = _bound_canvas(prefix)
    element = canvas.element(frame="frame:A")
    foreign = canvas.element("2", frame="frame:B")
    foreign_before = deepcopy(foreign.properties)
    old = deepcopy(canvas.image_source.context.to_capture_context())
    pixels = bytes(canvas.image_source.image.constBits())
    calls = _forbid_unbound_work(canvas, monkeypatch)
    path = tmp_path / "project.json"
    for _ in range(2):
        assert canvas.manager.save_annotations(str(path)), canvas.manager.current_save_diagnostics
        payload = json.loads(path.read_text(encoding="utf-8"))
        context = payload["capture_context"]
        for key in ("device_pixel_ratio", "capture_origin", "logical_window_rect",
                    "window_client_logical_rect", "capture_provenance", "probe"):
            assert context[key] == old[key]
        assert context["timestamp"] != old["timestamp"]
        source = payload["source_images"][0]
        encoded = (tmp_path / source["path"]).read_bytes()
        assert hashlib.sha256(encoded).hexdigest() == source["sha256"]
        decoded = QImage.fromData(encoded).convertToFormat(QImage.Format.Format_RGBA8888)
        assert bytes(decoded.constBits()) == pixels
        assert element.properties["geometry_source_sha256"] == source["sha256"]
        assert foreign.properties == foreign_before
    assert not calls


@pytest.mark.parametrize("change", ["nested_context", "origin", "text", "dpi", "icc", "offset", "dpr", "source_owner"])
def test_context_or_png_metadata_change_refuses_publication(tmp_path, monkeypatch, change):
    canvas = _bound_canvas()
    element = canvas.element(frame="frame:A")
    path = tmp_path / "project.json"
    assert canvas.manager.save_annotations(str(path))
    previous = path.read_bytes()
    context, properties = deepcopy(canvas.manager.current_capture_context), deepcopy(element.properties)
    write = ProjectPackageWriter._write_project_json_tmp
    def mutate(*args, **kwargs):
        source = canvas.image_source
        if change == "nested_context":
            source.context.metadata["probe"]["nested"]["frame"] = "B"
        elif change == "origin":
            source.context.capture_origin["x"] = 0
        elif change == "text":
            source.image.setText("capture", "changed")
        elif change == "dpi":
            source.image.setDotsPerMeterX(8000)
        elif change == "icc":
            source.image.setColorSpace(QColorSpace(QColorSpace.NamedColorSpace.DisplayP3))
        elif change == "offset":
            source.image.setOffset(QPoint(9, 8))
        elif change == "dpr":
            source.image.setDevicePixelRatio(2)
        else:
            canvas.image_source = replace(source)
        return write(*args, **kwargs)
    monkeypatch.setattr(ProjectPackageWriter, "_write_project_json_tmp", mutate)
    assert not canvas.manager.save_annotations(str(path))
    assert path.read_bytes() == previous
    if change == "nested_context":
        # The explicit user mutation shares its map with the current context;
        # refusing Save must retain that edit rather than roll it back.
        context["probe"]["nested"]["frame"] = "B"
    assert canvas.manager.current_capture_context == context
    assert element.properties == properties
    assert not list(tmp_path.glob("*.__staging"))


@pytest.mark.parametrize("digest", ["", "invalid", "a" * 63, "sha256:" + "g" * 64])
def test_missing_or_invalid_bound_identity_uses_ordinary_fallback(monkeypatch, digest):
    canvas = _bound_canvas()
    canvas.image_source = canvas.image_source.with_context(replace(canvas.image_source.context,
                                                                  source_image_sha256=digest))
    proof = SourcePublication.capture(canvas, canvas.image_source.image, image_digest="")
    assert proof.bound_capture_context() is None
    calls = []
    def measured(image):
        calls.append(image)
        return image_identity(image)
    monkeypatch.setattr(data_manager_module, "image_identity", measured)
    context = canvas.manager.build_capture_context(base_image=canvas.image_source.image, source_publication=proof)
    assert len(calls) == 1
    assert context["source_image_hash"] == image_identity(canvas.image_source.image)


@pytest.mark.parametrize("change", ["dimensions", "source_ref"])
def test_incomplete_context_is_not_bound_authority(change):
    canvas = _bound_canvas()
    context = canvas.image_source.context
    context = (replace(context, raw_size_px={"w": 95, "h": 64}) if change == "dimensions"
               else replace(context, source_image_ref="frame:B.png"))
    canvas.image_source = replace(canvas.image_source, context=context)
    proof = SourcePublication.capture(canvas, canvas.image_source.image, image_digest="")
    assert proof.bound_capture_context() is None


def test_old_frame_or_different_hidden_rgb_cannot_borrow_bound_context():
    canvas = _bound_canvas()
    proof = SourcePublication.capture(canvas, canvas.image_source.image, image_digest="")
    other = canvas.image_source.image.copy()
    other.setPixelColor(0, 0, QColor(1, 2, 3, 0))
    with pytest.raises(SourcePublicationError):
        canvas.manager.build_capture_context(base_image=other, source_publication=proof)
    canvas.image_source = replace(canvas.image_source, frame_ref="frame:B")
    with pytest.raises(SourcePublicationError):
        canvas.manager.build_capture_context(base_image=canvas.image_source.image, source_publication=proof)


def test_actual_snapshot_worker_save_keeps_frozen_authority(tmp_path, monkeypatch, qapp):
    canvas = _bound_canvas()
    canvas.element(frame="frame:A")
    old_source = canvas.image_source
    calls = _forbid_unbound_work(canvas, monkeypatch)
    snapshot = canvas.manager.capture_auto_save_snapshot()
    old_source.context.metadata["probe"]["nested"]["frame"] = "later"
    old_source.image.setText("capture", "later")
    canvas.image_source = replace(old_source, frame_ref="frame:B")
    path = tmp_path / "snapshot.json"
    results = []
    errors = []
    def save():
        try:
            results.append(canvas.manager.save_annotations_from_snapshot(snapshot, str(path)))
        except BaseException as exc:
            errors.append(exc)
    worker = Thread(target=save)
    worker.start()
    worker.join(timeout=10)
    assert not worker.is_alive() and not errors
    assert results == [True] and not calls
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["capture_context"]["probe"]["nested"]["frame"] == "A"
    assert payload["capture_context"]["device_pixel_ratio"] == 1.75
    assert snapshot.canvas_controller.image_source.image.text("capture") == "frame A"
    assert canvas.image_source.frame_ref == "frame:B"


def test_published_guard_checks_expected_new_full_context(tmp_path, monkeypatch):
    canvas = _bound_canvas()
    original = canvas.set_image_context_from_capture_context
    def corrupt_published(payload):
        original(payload)
        canvas.image_source.context.metadata["probe"]["nested"]["frame"] = "corrupt"
    monkeypatch.setattr(canvas, "set_image_context_from_capture_context", corrupt_published)
    path = tmp_path / "project.json"
    assert not canvas.manager.save_annotations(str(path))
    assert path.exists()
    assert canvas.manager.current_save_diagnostics["canonical_written"] is True
    assert canvas.manager.current_save_diagnostics["issue_code"] == "saved_source_sync_failed"
