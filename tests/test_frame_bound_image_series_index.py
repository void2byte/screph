from __future__ import annotations

import json

import pytest

from screen_selector.capture.domain.frame_bound_image_series_index import (
    FrameBoundImageSeriesCapture,
    FrameBoundImageSeriesIndex,
    FrameBoundImageSeriesIndexError,
)
from screen_selector.selector.application.frame_bound_image_series_index_service import (
    FrameBoundImageSeriesIndexService,
    frame_bound_image_series_index_path,
    read_frame_bound_image_series_index,
    write_frame_bound_image_series_index,
)


def test_frame_bound_index_round_trip_duplicate_and_strict_role(tmp_path):
    project_path = tmp_path / "demo.screph.json"
    project_path.write_text("{}", encoding="utf-8")
    capture = FrameBoundImageSeriesCapture(
        capture_id="cap_area_1_000012",
        frame_index=12,
        image_series_entry_id="target_abc",
        annotation_target_id="target_abc",
        bbox=(10, 20, 110, 120),
        image_path="artifacts/elements/area_1/f13.png",
        geometry_revision=4,
    )
    index = FrameBoundImageSeriesIndex().add_capture("area_1", capture)

    path = write_frame_bound_image_series_index(project_path, index)
    restored = read_frame_bound_image_series_index(project_path)

    assert restored is not None
    assert restored.captures_for_area("area_1") == (capture,)
    assert restored.project_ref["path"] == str(project_path.resolve())
    with pytest.raises(FrameBoundImageSeriesIndexError, match="already has"):
        restored.add_capture("area_1", capture)

    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["json_role"] = "wrong_role"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(FrameBoundImageSeriesIndexError, match="Invalid"):
        read_frame_bound_image_series_index(project_path)


def test_frame_bound_index_rejects_invalid_geometry_revision():
    payload = {
        "capture_id": "capture-1",
        "frame_index": 3,
        "image_series_entry_id": "entry-1",
        "bbox": [0, 0, 10, 10],
        "geometry_revision": "not-an-integer",
    }

    with pytest.raises(FrameBoundImageSeriesIndexError, match="geometry_revision"):
        FrameBoundImageSeriesCapture.from_dict(payload)


def test_index_service_removes_entry_binding_and_empty_area():
    service = FrameBoundImageSeriesIndexService()
    service.add_capture(
        "image-1",
        {
            "capture_id": "capture-1",
            "frame_index": 3,
            "image_series_entry_id": "entry-1",
            "annotation_target_id": "entry-1",
            "bbox": [0, 0, 10, 10],
        },
    )

    removed = service.remove_capture_for_entry("image-1", "entry-1")

    assert [capture.capture_id for capture in removed] == ["capture-1"]
    assert service.captures_for_area("image-1") == ()
    assert "image-1" not in service.index.areas


def test_failed_load_retains_old_index_but_cannot_bind_or_save_it(tmp_path):
    service = FrameBoundImageSeriesIndexService()
    source = tmp_path / "a.json"
    target = tmp_path / "b.json"
    capture = FrameBoundImageSeriesCapture(
        capture_id="old-a", frame_index=1, image_series_entry_id="entry-a",
        bbox=(0, 0, 5, 5),
    )
    service.add_capture("area-a", capture)
    service.save(source)
    old_index = service.index
    target_sidecar = frame_bound_image_series_index_path(target)
    target_sidecar.write_bytes(b"malformed B index")

    with pytest.raises(FrameBoundImageSeriesIndexError):
        service.load(target)

    assert service.index is old_index
    service.restore_snapshot(service.snapshot())
    for action in (lambda: service.set_project_file_path(target),
                   lambda: service.set_project_file_path(None), service.save,
                   lambda: service.save(target), lambda: service.add_capture("area-b", capture)):
        with pytest.raises(FrameBoundImageSeriesIndexError, match="unavailable"):
            action()
    assert target_sidecar.read_bytes() == b"malformed B index"
    assert read_frame_bound_image_series_index(source).captures_for_area("area-a") == (capture,)

    target_sidecar.unlink()
    service.load(target)
    assert not service.index.areas
    service.save()
    assert not target_sidecar.exists()


def test_fresh_clear_restores_save_as_after_revocation(tmp_path):
    service = FrameBoundImageSeriesIndexService()
    service.revoke_project_binding()
    service.clear()
    service.set_project_file_path(None)
    service.add_capture("new", {
        "capture_id": "new", "frame_index": 0,
        "image_series_entry_id": "entry-new", "bbox": [0, 0, 2, 2],
    })
    target = tmp_path / "new.json"
    service.save(target)
    assert read_frame_bound_image_series_index(target).captures_for_area("new")


def test_unsaved_path_projection_retains_valid_index_without_implicit_write_target(tmp_path):
    service = FrameBoundImageSeriesIndexService()
    old, new = tmp_path / "old.json", tmp_path / "new.json"
    service.add_capture("area", {"capture_id": "capture", "frame_index": 0,
        "image_series_entry_id": "entry", "bbox": [0, 0, 3, 3]})
    service.save(old)
    old_bytes = frame_bound_image_series_index_path(old).read_bytes()
    # A fresh owner reset discards old records, then its label projects no path.
    service.revoke_project_binding()
    service.clear()
    service.set_project_file_path(None)
    service.require_project_state_available()
    with pytest.raises(FrameBoundImageSeriesIndexError, match="without project file path"):
        service.save()
    service.save(new)
    assert not frame_bound_image_series_index_path(new).exists()
    assert frame_bound_image_series_index_path(old).read_bytes() == old_bytes
