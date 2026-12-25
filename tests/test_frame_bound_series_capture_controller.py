from pathlib import Path
from types import SimpleNamespace

import pytest

from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QApplication, QMessageBox

from screen_selector.selector.application import (
    frame_bound_series_capture_controller as capture_module,
)
from screen_selector.selector.application.capture_bridge import CaptureBridge
from screen_selector.selector.application.frame_bound_series_capture_controller import (
    FrameBoundSeriesCaptureController,
)
from screen_selector.selector.application.frame_bound_image_series_index_service import (
    FrameBoundImageSeriesIndexService,
    frame_bound_image_series_index_path,
)
from screen_selector.capture.domain.frame_bound_image_series_index import FrameBoundImageSeriesIndexError
from screen_selector.selector.domain.models import (
    ElementType,
    ImageAnnotationEntry,
    ScreenElement,
)
from screen_selector.selector.domain.image_capture_frame import is_image_capture_frame
from screen_selector.selector.ui.info_panel.controllers.info_panel_controller import (
    InfoPanelController,
)

_APP = QApplication.instance() or QApplication([])


def test_runtime_index_rejects_duplicate_area_frame():
    index = FrameBoundImageSeriesIndexService()
    index.add_capture(
        "area-1",
        {
            "frame_index": 2,
            "capture_id": "first",
            "image_series_entry_id": "entry-1",
            "bbox": [0, 0, 1, 1],
        },
    )

    try:
        index.add_capture(
            "area-1",
            {
                "frame_index": 2,
                "capture_id": "second",
                "image_series_entry_id": "entry-2",
                "bbox": [0, 0, 1, 1],
            },
        )
    except ValueError as exc:
        assert "already has" in str(exc)
    else:
        raise AssertionError("Duplicate area/frame capture must fail")


class _IndexService:
    def __init__(self, *, fail_add: bool = False):
        self.fail_add = fail_add
        self.captures = {}
        self.project_file_path = ""

    def add_capture(self, area_id, capture):
        if self.fail_add:
            raise RuntimeError("index write failed")
        self.captures.setdefault(area_id, []).append(capture)

    def captures_for_area(self, area_id):
        return tuple(self.captures.get(area_id, ()))

    def remove_area(self, area_id):
        return tuple(self.captures.pop(area_id, ()))

    def remove_capture_for_entry(self, area_id, annotation_target_id):
        captures = list(self.captures.get(area_id, ()))
        removed = [
            capture
            for capture in captures
            if annotation_target_id
            in {
                str(capture.get("image_series_entry_id") or ""),
                str(capture.get("annotation_target_id") or ""),
            }
        ]
        self.captures[area_id] = [
            capture for capture in captures if capture not in removed
        ]
        if not self.captures[area_id]:
            self.captures.pop(area_id, None)
        return tuple(removed)

    def clear(self):
        self.captures.clear()

    def set_project_file_path(self, project_file_path):
        self.project_file_path = str(project_file_path or "")

    def revoke_project_binding(self):
        self.project_file_path = ""

    def require_project_state_available(self):
        pass


class _CaptureWidget:
    def __init__(self, frame, current_frame=0):
        self.frame = frame
        self.current_frame = current_frame

    def get_frame_count(self):
        return 4

    def get_frame(self, frame_index):
        return self.frame if 0 <= frame_index < 4 else None

    def get_current_frame_number(self):
        return self.current_frame


class _ScreenshotManager:
    def __init__(self, directory):
        self.directory = Path(directory)

    def capture_element_view(self, element, filename_prefix, source_pixmap):
        crop = source_pixmap.copy(element.x1, element.y1, element.width, element.height)
        path = self.directory / f"{filename_prefix}.png"
        assert crop.save(str(path), "PNG")
        return str(path)


def _make_controller(tmp_path, monkeypatch, *, fail_add=False, locked=False):
    area = ScreenElement(
        x1=2,
        y1=3,
        x2=12,
        y2=13,
        id="area-1",
        element_type=ElementType.GENERIC,
    )
    frame = QPixmap(20, 20)
    frame.fill(QColor("red"))
    index = _IndexService(fail_add=fail_add)
    info_refreshes = []
    main_window = SimpleNamespace(
        settings_manager=SimpleNamespace(
            get_setting=lambda key, default=None, expected_type=None: default,
            set_setting=lambda key, value: True,
        ),
        canvas_controller=SimpleNamespace(
            elements_cache={area.id: area},
            is_object_locked=lambda kind, object_id: bool(
                locked and (kind, object_id) == ("element", area.id)
            ),
        ),
        screen_capture_widget=_CaptureWidget(frame),
        screenshot_manager=_ScreenshotManager(tmp_path),
        info_panel_controller=SimpleNamespace(
            refresh_element_tree=lambda area_id=None: info_refreshes.append(area_id)
        ),
        mark_dirty=lambda: None,
    )

    def append_entry(_mw, element, image_path, annotation, kind, **_kwargs):
        assert kind == "frame_bound_series_capture"
        entry = ImageAnnotationEntry(
            image_path=image_path,
            annotation=annotation,
            region_id="region-1",
            annotation_target_id=f"entry-{len(element.image_series) + 1}",
        )
        element.image_series.append(entry)
        return entry

    monkeypatch.setattr(
        capture_module,
        "append_image_to_element_series",
        append_entry,
    )
    return (
        FrameBoundSeriesCaptureController(main_window, index_service=index),
        area,
        index,
        main_window,
        info_refreshes,
    )


def test_capture_current_appends_image_series_and_index(tmp_path, monkeypatch):
    controller, area, index, _main_window, _refreshes = _make_controller(
        tmp_path, monkeypatch
    )

    assert controller.capture_current(area.id)

    assert len(area.image_series) == 1
    capture = index.captures_for_area(area.id)[0]
    assert capture["frame_index"] == 0
    assert capture["bbox"] == [2, 3, 12, 13]
    assert Path(capture["image_path"]).exists()


def test_active_session_captures_changed_frames_and_skips_duplicates(
    tmp_path, monkeypatch
):
    controller, area, index, _main_window, _refreshes = _make_controller(
        tmp_path, monkeypatch
    )

    assert controller.start(area.id)
    controller.on_current_frame_changed(1)
    controller.on_current_frame_changed(1)
    controller.on_current_frame_changed(2)
    assert controller.stop(area.id)

    assert [item["frame_index"] for item in index.captures_for_area(area.id)] == [1, 2]
    assert len(area.image_series) == 2


def test_index_failure_rolls_back_entry_and_png(tmp_path, monkeypatch):
    controller, area, index, _main_window, refreshes = _make_controller(
        tmp_path, monkeypatch, fail_add=True
    )
    errors = []
    controller.error_occurred.connect(errors.append)

    assert not controller.capture_frame(area.id, 3)

    assert not area.image_series
    assert not tuple(index.captures_for_area(area.id))
    assert list(tmp_path.glob("*.png")) == []
    assert refreshes == [area.id]
    assert "индекс" in errors[-1]


def test_capture_rejects_area_outside_frame(tmp_path, monkeypatch):
    controller, area, _index, _main_window, _refreshes = _make_controller(
        tmp_path, monkeypatch
    )
    area.x2 = 25

    assert not controller.capture_frame(area.id, 0)
    assert not area.image_series
    assert list(tmp_path.glob("*.png")) == []


def test_capture_rejects_geometry_only_selection_area(tmp_path, monkeypatch):
    controller, area, _index, _main_window, _refreshes = _make_controller(
        tmp_path, monkeypatch
    )
    area.element_type = ElementType.SELECTION_AREA
    errors = []
    controller.error_occurred.connect(errors.append)

    assert not controller.capture_frame(area.id, 0)
    assert not area.image_series
    assert "geometry-only" in errors[-1]


def test_only_regular_image_elements_are_frame_capture_targets():
    image_frame = ScreenElement(0, 0, 10, 10, element_type=ElementType.GENERIC)
    selection_area = ScreenElement(
        0,
        0,
        10,
        10,
        element_type=ElementType.SELECTION_AREA,
    )

    assert is_image_capture_frame(image_frame)
    assert not is_image_capture_frame(selection_area)
    assert not is_image_capture_frame(None)


def test_capture_bridge_activates_only_image_capture_frames():
    image_frame = ScreenElement(
        0,
        0,
        10,
        10,
        id="image-1",
        element_type=ElementType.GENERIC,
    )
    selection_area = ScreenElement(
        0,
        0,
        10,
        10,
        id="area-1",
        element_type=ElementType.SELECTION_AREA,
    )
    active_ids = []
    main_window = SimpleNamespace(
        frame_bound_series_capture_controller=SimpleNamespace(
            set_active_area=active_ids.append
        ),
        canvas_controller=SimpleNamespace(
            elements_cache={
                image_frame.id: image_frame,
                selection_area.id: selection_area,
            }
        ),
    )
    bridge = CaptureBridge(main_window)

    bridge.on_frame_bound_area_selected(image_frame.id)
    bridge.on_frame_bound_area_selected(selection_area.id)

    assert active_ids == [image_frame.id, None]


def test_project_reset_stops_session_clears_active_frame_and_index(
    tmp_path,
    monkeypatch,
):
    controller, area, index, _main_window, _refreshes = _make_controller(
        tmp_path,
        monkeypatch,
    )
    assert controller.capture_current(area.id)
    assert controller.start(area.id)
    index.set_project_file_path("C:/tmp/project.json")

    assert controller.reset_project_state()

    assert controller.session is None
    assert controller.active_area_id == ""
    assert index.captures == {}
    assert index.project_file_path == ""


def test_failed_project_reset_revokes_retained_index_and_capture(tmp_path, monkeypatch):
    controller, area, _fake_index, main_window, _refreshes = _make_controller(tmp_path, monkeypatch)
    service = FrameBoundImageSeriesIndexService()
    controller.set_index_service(service)
    assert controller.capture_current(area.id)
    assert controller.start(area.id)
    source, target = tmp_path / "a.json", tmp_path / "b.json"
    service.save(source)
    retained = service.index
    sidecar = frame_bound_image_series_index_path(target)
    sidecar.write_bytes(b"foreign B bytes")

    def fail_clear():
        assert controller.session is None
        assert controller.active_area_id == ""
        raise RuntimeError("injected clear failure")

    monkeypatch.setattr(service, "clear", fail_clear)
    assert not controller.reset_project_state()
    assert service.index is retained
    for action in (lambda: service.set_project_file_path(target), service.save,
                   lambda: service.save(source), lambda: service.save(target)):
        with pytest.raises(FrameBoundImageSeriesIndexError, match="unavailable"):
            action()
    assert sidecar.read_bytes() == b"foreign B bytes"
    monkeypatch.setattr(main_window.screenshot_manager, "capture_element_view",
                        lambda *args: pytest.fail("revoked capture must not write a crop"))
    assert not controller.start(area.id)
    assert not controller.capture_frame(area.id, 2)
    assert controller.session is None
    old_capture_path = Path(retained.captures_for_area(area.id)[0].image_path)
    assert old_capture_path.exists()
    assert not controller.release_element(area.id, reason="delete_in_b")
    assert old_capture_path.exists()
    assert service.index is retained

    sidecar.unlink()
    service.load(target)
    service.save()
    assert not service.index.areas
    assert not sidecar.exists()


def test_releasing_element_stops_session_and_removes_index_records(
    tmp_path,
    monkeypatch,
):
    controller, area, index, _main_window, _refreshes = _make_controller(
        tmp_path,
        monkeypatch,
    )
    assert controller.capture_current(area.id)
    image_path = Path(index.captures_for_area(area.id)[0]["image_path"])
    assert image_path.exists()
    assert controller.start(area.id)

    assert controller.release_element(area.id, reason="test_delete")

    assert controller.session is None
    assert controller.active_area_id == ""
    assert index.captures_for_area(area.id) == ()
    assert not image_path.exists()


def test_releasing_element_blocks_image_path_outside_trusted_roots(
    tmp_path,
    monkeypatch,
):
    trusted = tmp_path / "project"
    trusted.mkdir()
    outside = tmp_path / "must_not_delete.txt"
    outside.write_text("keep", encoding="utf-8")
    controller, area, index, _main_window, _refreshes = _make_controller(
        trusted,
        monkeypatch,
    )
    index.captures[area.id] = [
        {
            "frame_index": 0,
            "capture_id": "external-path",
            "image_series_entry_id": "entry-1",
            "image_path": str(outside),
            "bbox": [0, 0, 1, 1],
        }
    ]
    errors = []
    controller.error_occurred.connect(errors.append)

    released = controller.release_element(area.id, reason="containment_test")

    assert released is False
    assert outside.read_text(encoding="utf-8") == "keep"
    assert errors
    assert "вне каталогов проекта" in errors[-1]


def test_geometry_commit_stops_active_frame_bound_recording(tmp_path, monkeypatch):
    controller, area, _index, _main_window, _refreshes = _make_controller(
        tmp_path,
        monkeypatch,
    )
    assert controller.start(area.id)
    assert controller.session.geometry_revision == 0

    area.geometry_revision = 1
    controller.handle_geometry_changed(area.id, geometry_revision=1)

    assert controller.session is None


def test_geometry_commit_can_restart_frame_bound_recording(tmp_path, monkeypatch):
    controller, area, _index, main_window, _refreshes = _make_controller(
        tmp_path,
        monkeypatch,
    )
    main_window.settings_manager.get_setting = (
        lambda key, default=None, expected_type=None: (
            "restart"
            if key == "capture.frame_bound.geometry_change_policy"
            else default
        )
    )
    assert controller.start(area.id)
    area.geometry_revision = 2

    controller.handle_geometry_changed(area.id, geometry_revision=2)

    assert controller.session is not None
    assert controller.session.area_id == area.id
    assert controller.session.geometry_revision == 2


def test_releasing_image_entry_removes_marker_and_session_frame_guard(
    tmp_path,
    monkeypatch,
):
    controller, area, index, _main_window, _refreshes = _make_controller(
        tmp_path,
        monkeypatch,
    )
    assert controller.start(area.id)
    assert controller.capture_frame(area.id, 1)
    capture = index.captures_for_area(area.id)[0]
    assert 1 in controller.session.captured_frame_indices

    assert controller.release_image_series_entry(
        area.id,
        capture["annotation_target_id"],
    )

    assert index.captures_for_area(area.id) == ()
    assert 1 not in controller.session.captured_frame_indices
    assert controller.session.captured_count == 0


def test_locked_image_frame_cannot_capture_and_stops_active_recording(
    tmp_path,
    monkeypatch,
):
    controller, area, _index, main_window, _refreshes = _make_controller(
        tmp_path,
        monkeypatch,
    )
    assert controller.start(area.id)
    main_window.canvas_controller.is_object_locked = (
        lambda kind, object_id: (kind, object_id) == ("element", area.id)
    )
    errors = []
    controller.error_occurred.connect(errors.append)

    controller.on_current_frame_changed(1)

    assert controller.session is None
    assert "заблокирована" in errors[-1]


def test_deleting_image_entry_releases_frame_binding_first(monkeypatch):
    entry = ImageAnnotationEntry(
        image_path="frame.png",
        annotation_target_id="entry-1",
    )
    element = ScreenElement(
        0,
        0,
        10,
        10,
        id="image-1",
        image_series=[entry],
    )
    released = []
    refreshed = []
    dirty = []
    controller = SimpleNamespace(
        current_selected_element_id=element.id,
        selection_manager=SimpleNamespace(
            get_element_by_id=lambda element_id: (
                element if element_id == element.id else None
            )
        ),
        _find_series_entry=lambda _element, _entry_ref: entry,
        _entry_resolved_path=lambda _entry: "frame.png",
        _update_view_for_selected_element=refreshed.append,
        view=None,
        tr=lambda text: text,
        main_window=SimpleNamespace(
            frame_bound_series_capture_controller=SimpleNamespace(
                release_image_series_entry=lambda element_id, target_id: (
                    released.append((element_id, target_id)) or True
                )
            ),
            mark_dirty=lambda: dirty.append(True),
        ),
    )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )

    InfoPanelController.on_delete_image_entry(controller, {"id": "entry-1"})

    assert released == [(element.id, "entry-1")]
    assert element.image_series == []
    assert refreshed == [element.id]
    assert dirty == [True]
