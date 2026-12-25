"""Optimizations must preserve pixel identity and independent UI selection."""

import random
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtGui import QImage, QColor, QColorSpace

from screen_selector.selector.domain.geometry import GeometryBounds, GeometryV1
from screen_selector.selector.persistence.source_material_identity import image_identity


def test_rect_rasterization_matches_point_predicate_at_fractional_and_clipped_boundaries():
    rng = random.Random(914)
    boxes = [GeometryBounds(.4999999, -.5000001, 8.5000001, 5.4999999),
             GeometryBounds(0.0000001, 0.0000001, 0.0000002, 0.0000002)]
    for _ in range(120):
        x, y = rng.uniform(-8, 8), rng.uniform(-8, 8)
        boxes.append(GeometryBounds(x, y, x+rng.uniform(0, 20), y+rng.uniform(0, 20)))
    for box in boxes:
        geometry = GeometryV1.rect(box)
        for offset in ((0, 0), (-3.1234567, 2.7777777), (box.left, box.top)):
            ox, oy = (round(value, 6) for value in offset)
            expected = tuple(bytes(geometry.contains_point((ox+x+.5, oy+y+.5)) for x in range(24))
                             for y in range(16))
            assert geometry.rasterize(24, 16, offset=offset) == expected
    assert GeometryV1.rect(box).rasterize(0, 2) == (b"", b"")
    assert GeometryV1.rect(box).rasterize(2, 0) == ()


def test_image_identity_follows_raw_buffer_writes_and_ignores_png_metadata(monkeypatch):
    from screen_selector.selector.persistence import project_cv_store

    encoded = []
    monkeypatch.setattr(project_cv_store, "qimage_to_png_bytes",
                        lambda image, *args, **kwargs: encoded.append(image) or b"")
    image = QImage(12, 8, QImage.Format.Format_RGBA8888)
    image.fill(QColor("red"))
    buffer = image.bits()  # Retained writes do not necessarily change cacheKey.
    original = image_identity(image)
    assert image_identity(image.copy()) == original
    buffer[0] = 11
    changed = image_identity(image)
    assert changed != original
    for mutate in (lambda: image.setText("probe", "new"), lambda: image.setDotsPerMeterX(7000),
                   lambda: image.setColorSpace(QColorSpace(QColorSpace.NamedColorSpace.SRgb))):
        mutate()
        assert image_identity(image) == changed  # ADR-050: metadata is not identity
    assert not encoded


def test_canvas_selection_is_reflected_without_reemitting_a_tree_user_action():
    from screen_selector.selector.ui.info_panel.controllers.inspector_actions.selection import update_for_new_selection
    view = Mock()
    owner = SimpleNamespace(view=view, main_window=SimpleNamespace(canvas_controller=None),
                            _update_view_for_selected_element=Mock())
    update_for_new_selection(owner, "region")
    view.select_element_in_tree_display.assert_called_once_with("region", emit_signal=False)
    owner._update_view_for_selected_element.assert_called_once_with("region")


def test_remembered_focus_autosave_coalesces_latest_state_and_cancels_on_close(qtbot, tmp_path, monkeypatch):
    from screen_selector.selector.persistence.data_manager import DataManager
    from PySide6.QtCore import QThreadPool
    state, captured = ["old"], []
    manager = DataManager(SimpleNamespace(elements_map={}, graph_manager=None), auto_save_base_dir=str(tmp_path))
    monkeypatch.setattr(manager, "capture_auto_save_snapshot", lambda: captured.append(state[0]) or state[0])
    monkeypatch.setattr(manager, "save_annotations_from_snapshot", lambda *_a, **_kw: True)
    try:
        for value in ("first", "second", "latest"):
            state[0] = value
            manager.schedule_focus_auto_save()
        assert captured == []
        manager._focus_autosave_schedule.timer.start(1)
        qtbot.waitUntil(lambda: captured == ["latest"] and not manager._autosave_running)
        manager.schedule_focus_auto_save()
        manager.stop_auto_save()
        assert not manager._focus_autosave_schedule.timer.isActive()
        qtbot.wait(15)
        assert captured == ["latest"]
    finally:
        manager.stop_auto_save()
        QThreadPool.globalInstance().waitForDone(2000)
        if manager._focus_autosave_schedule is not None:
            manager._focus_autosave_schedule.deleteLater()


def test_focus_autosave_has_a_maximum_wait_under_continuous_selection(qtbot, monkeypatch):
    from screen_selector.selector.persistence.autosave_schedule import FocusAutosaveSchedule
    now = [1.0]
    monkeypatch.setattr("screen_selector.selector.persistence.autosave_schedule.monotonic", lambda: now[0])
    called = []
    schedule = FocusAutosaveSchedule(lambda: called.append(True))
    try:
        schedule.request()
        now[0] += 2.9
        schedule.request()
        assert 99 <= schedule.timer.interval() <= 101
        now[0] += 1
        schedule.request()
        qtbot.waitUntil(lambda: bool(called))
        assert not schedule.timer.isActive()
    finally:
        schedule.cancel()
        schedule.deleteLater()


@pytest.mark.parametrize("shape", ["rect", "ellipse", "polygon"])
def test_saved_mask_pixels_stay_opaque_and_match_canonical_geometry(shape):
    from screen_selector.selector.domain.geometry import GeometryKind
    from screen_selector.selector.persistence.feature_artifact_writer import build_feature_mask_image
    bounds = GeometryBounds(1.25, -.5, 8.25, 4.5)
    geometry = (GeometryV1(GeometryKind.POLYGON, points=((1.25, -.5), (8.25, -.5), (3.5, 4.5)))
                if shape == "polygon" else getattr(GeometryV1, shape)(bounds))
    # Odd stride and out-of-shape pixels exercise both buffer ownership and padding.
    image = build_feature_mask_image(SimpleNamespace(geometry_v1=geometry), 9, 7)
    assert image.format() == QImage.Format.Format_ARGB32
    for y in range(7):
        for x in range(9):
            selected = geometry.contains_point((geometry.bounds.left+x+.5, geometry.bounds.top+y+.5))
            value = 255 if selected else 0
            assert image.pixelColor(x, y).getRgb() == (value, value, value, 255)


def test_focus_autosave_inside_rolled_back_transaction_does_not_escape(qtbot, tmp_path, monkeypatch):
    from screen_selector.selector.persistence.data_manager import DataManager
    manager = DataManager(SimpleNamespace(elements_map={}, graph_manager=None), auto_save_base_dir=str(tmp_path))
    capture = Mock()
    monkeypatch.setattr(manager, "capture_auto_save_snapshot", capture)
    try:
        with pytest.raises(RuntimeError, match="rollback"):
            with manager.auto_save_transaction():
                manager.schedule_focus_auto_save()
                raise RuntimeError("rollback")
        assert not manager._autosave_transaction_pending
        assert manager._focus_autosave_schedule is None
        capture.assert_not_called()
        manager.schedule_focus_auto_save()
        manager.reset_for_new_project()
        assert not manager._focus_autosave_schedule.timer.isActive()
        qtbot.wait(15)
        capture.assert_not_called()
    finally:
        manager.stop_auto_save()
