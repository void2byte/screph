"""A markup snapshot on the timeline previews: painting, settings and refresh."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QRect, QSize
from PySide6.QtGui import QColor, QImage

from screen_selector.cv.timeline import settings as owner
from screen_selector.cv.timeline.presentation_toolbar import TimelinePresentationToolbar
from screen_selector.cv.timeline.stored_thumbnail_loader import read_thumbnail
from screen_selector.cv.timeline.thumbnail_markup import (
    MAX_BOXES, normalize_thumbnail_markup, paint_thumbnail_markup,
)
from screen_selector.selector.application.timeline_markup_snapshot import markup_boxes_by_frame_ref

ELEMENT = QColor(0, 190, 255)


def _grey(width=400, height=200):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#808080"))
    return image


def _is_element_line(image, x, y):
    color = image.pixelColor(x, y)
    return color.blue() > 200 and color.red() < 90


def test_boxes_are_painted_where_the_markup_is_and_the_input_stays_untouched():
    source = _grey(400, 200)
    box = (("element", 100.0, 50.0, 300.0, 150.0),)
    # The preview shows the whole frame at half size.
    small = source.scaled(200, 100)
    painted = paint_thumbnail_markup(small, box, QSize(400, 200))
    assert painted is not small and small.pixelColor(50, 50) == QColor("#808080")
    assert _is_element_line(painted, 50, 50)  # left edge of the box at x = 100 / 2
    assert _is_element_line(painted, 150, 50)  # right edge at x = 300 / 2
    assert painted.pixelColor(100, 50) == QColor("#808080")  # inside stays the image
    # The preview shows only a region: the box maps through it.
    region = QRect(100, 50, 200, 100)
    cropped = paint_thumbnail_markup(source.copy(region), box, QSize(400, 200), region)
    assert _is_element_line(cropped, 0, 50) or _is_element_line(cropped, 1, 50)
    # Markup outside the shown part, or none, draws nothing.
    outside = paint_thumbnail_markup(source.copy(region), (("element", 0, 0, 20, 20),), QSize(400, 200), region)
    assert outside.pixelColor(10, 10) == QColor("#808080")
    assert paint_thumbnail_markup(small, (), QSize(400, 200)) is small


def test_provider_answers_are_validated_and_bounded():
    good = ("feature", 1, 2, 3, 4)
    assert normalize_thumbnail_markup([good, ("bogus", 0, 0, 1, 1), ("element", 5, 5, 1, 1),
                                       ("element", float("nan"), 0, 1, 1), "x", None]) == (
        ("feature", 1.0, 2.0, 3.0, 4.0),)
    assert len(normalize_thumbnail_markup([good] * (MAX_BOXES + 10))) == MAX_BOXES
    assert normalize_thumbnail_markup(None) == ()


@pytest.mark.parametrize("from_file", [False, True])
def test_the_decode_worker_paints_the_snapshot_through_scaling_and_region(tmp_path, from_file):
    source = _grey(800, 400)
    if from_file:
        path = tmp_path / "frame.png"
        assert source.save(str(path))
        source = path
    box = (("element", 200.0, 100.0, 600.0, 300.0),)
    whole = read_thumbnail(source, QSize(200, 100), markup=box)
    assert whole.size() == QSize(200, 100) and _is_element_line(whole, 50, 50)
    region = read_thumbnail(source, QSize(200, 100), QRect(200, 100, 400, 200), markup=box)
    assert region.size() == QSize(200, 100)
    assert _is_element_line(region, 0, 50) or _is_element_line(region, 1, 50)
    plain = read_thumbnail(source, QSize(200, 100))
    assert plain.pixelColor(50, 50) == QColor("#808080")


def test_the_snapshot_lists_boxes_of_the_image_each_subject_was_drawn_on():
    from screen_selector.selector.domain.models import ScreenElement
    elements = {
        "a": ScreenElement(10, 20, 30, 40, id="a", properties={"geometry_source_frame_ref": "asset@rev:3"}),
        "b": ScreenElement(0, 0, 5, 5, id="b", properties={}),
    }
    boxes = markup_boxes_by_frame_ref(elements, {})
    assert list(boxes) == ["asset@rev:3"]
    (kind, left, top, right, bottom), = boxes["asset@rev:3"]
    assert kind == "element" and (left, top, right, bottom) == (10.0, 20.0, 30.0, 40.0)


@pytest.fixture
def local_store(tmp_path, monkeypatch):
    path = tmp_path / "timeline_settings.json"
    monkeypatch.setattr(owner, "timeline_settings_path", lambda: path)
    return path


def test_the_preference_is_a_validated_owner_field_saved_by_the_settings_page(local_store):
    assert owner.TimelineModuleSettings().thumbnail_markup is True
    assert "thumbnail_markup" in owner.PRESENTATION_FIELDS
    with pytest.raises(owner.TimelineSettingsError):
        owner.validate_timeline_settings({"thumbnail_markup": "no"})
    baseline = owner.load_timeline_settings_strict()
    saved = owner.save_timeline_settings_draft("advanced", baseline, thumbnail_markup=False)
    assert saved.thumbnail_markup is False and owner.load_timeline_settings(local_store).thumbnail_markup is False
    # Changed elsewhere after the page read it: a conflict, not an overwrite.
    owner.update_timeline_settings(lambda values: {**values, "thumbnail_markup": True})
    with pytest.raises(owner.TimelineSettingsError, match="draft_conflict"):
        owner.save_timeline_settings_draft("advanced", saved, thumbnail_markup=True)
    # Unchanged on the page: the external value stays.
    assert owner.save_timeline_settings_draft("advanced", saved, thumbnail_markup=False).thumbnail_markup is True


def test_capture_settings_page_offers_and_saves_the_switch(local_store, qtbot, monkeypatch):
    from screen_selector.capture.domain.capture_settings import CaptureSettings
    from screen_selector.capture.settings.capture_settings_editor import CaptureSettingsEditorWidget
    from tests.test_capture_windows_ui_settings import _MemorySettingsManager
    editor = CaptureSettingsEditorWidget(capture_settings=CaptureSettings(settings_manager=_MemorySettingsManager()))
    qtbot.addWidget(editor)
    monkeypatch.setattr(editor, "_refresh_runtime_timeline_implementation", lambda: None)
    assert editor.timeline_thumbnail_markup_chk.isChecked()
    assert editor.timeline_section.isAncestorOf(editor.timeline_thumbnail_markup_chk)
    editor.timeline_thumbnail_markup_chk.setChecked(False)
    editor.apply_settings()
    assert owner.load_timeline_settings_strict().thumbnail_markup is False
    editor.reset_to_defaults()
    assert editor.timeline_thumbnail_markup_chk.isChecked()


def test_the_menu_switch_appears_only_when_a_host_offers_markup(qtbot):
    toolbar = TimelinePresentationToolbar()
    qtbot.addWidget(toolbar)
    action = toolbar.thumbnail_markup_action
    assert action in toolbar.view_menu.actions() and not action.isVisible()
    toolbar.sync("on_hover", "selection", False, False, thumbnail_markup=False, thumbnail_markup_available=True)
    assert action.isVisible() and not action.isChecked()
    emitted = []
    toolbar.thumbnail_markup_toggled.connect(emitted.append)
    action.trigger()
    assert emitted == [True]


# -- the real Selector window -------------------------------------------------------------------

@pytest.fixture
def window(qtbot, monkeypatch, tmp_path):
    from tests.test_image_edit_agent import _window
    item = _window(qtbot, monkeypatch, tmp_path)
    yield item
    item._closing_for_update = True
    item.close()


def test_the_snapshot_refreshes_only_when_the_frame_leaves_canvas(window, qtbot):
    from tests.test_markup_crop_view import _element, _frame, _go

    snapshot = window.timeline_markup_snapshot
    host = window.screen_capture_widget.get_timeline_presentation_host()
    assert host.has_thumbnail_markup_source() and host.thumbnail_markup_enabled()
    first = _frame(window, qtbot, "#aa0000")
    second = _frame(window, qtbot, "#00aa00")
    _go(window, qtbot, first)
    qtbot.wait(snapshot.STRUCTURE_INTERVAL_MS + 60)
    builds = snapshot.rebuild_count
    invalidated = []
    original = host.invalidate_thumbnail_markup
    host.invalidate_thumbnail_markup = lambda frames=None: (invalidated.append(frames), original(frames))

    # Drawing on the frame on Canvas changes nothing in the previews yet.
    _element(window, (100, 50, 200, 110), "box")
    _element(window, (20, 20, 60, 60), "small")
    qtbot.wait(100)
    assert snapshot.stale and snapshot.rebuild_count == builds
    assert snapshot.thumbnail_markup(first["frame_index"]) is None and invalidated == []

    # Leaving the frame takes the snapshot once and re-renders only that frame.
    _go(window, qtbot, second)
    qtbot.waitUntil(lambda: not snapshot.stale, timeout=3000)
    assert snapshot.rebuild_count == builds + 1
    boxes = snapshot.thumbnail_markup(first["frame_index"])
    assert sorted(box[1:] for box in boxes) == [(20.0, 20.0, 60.0, 60.0), (100.0, 50.0, 200.0, 110.0)]
    assert invalidated == [[first["frame_index"]]]
    assert host._thumbnail_markup(first["frame_index"]) == boxes
    assert host._thumbnail_markup(second["frame_index"]) is None
    # The rebuilt preview of the 400 x 200 frame carries the box at half scale.
    preview = host.get_timeline_thumbnail(first["frame_index"], 200, 100)
    assert preview is not None and any(_is_element_line(preview, x, 40) for x in range(47, 54))
    plain = host.get_timeline_thumbnail(second["frame_index"], 200, 100)
    assert not any(_is_element_line(plain, x, 40) for x in range(0, 200))

    # Browsing frames without edits computes nothing.
    _go(window, qtbot, first)
    _go(window, qtbot, second)
    qtbot.wait(60)
    assert snapshot.rebuild_count == builds + 1

    # The menu switch turns the markup off on every preview and is saved.
    toolbar = host.header_bar.presentation_toolbar
    assert toolbar.thumbnail_markup_action.isVisible() and toolbar.thumbnail_markup_action.isChecked()
    toolbar.thumbnail_markup_action.trigger()
    assert not host.thumbnail_markup_enabled() and host._thumbnail_markup(first["frame_index"]) is None
    assert owner.load_timeline_settings_strict().thumbnail_markup is False
    toolbar.thumbnail_markup_action.trigger()
    assert host._thumbnail_markup(first["frame_index"]) == boxes
