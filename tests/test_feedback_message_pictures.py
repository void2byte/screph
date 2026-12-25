"""Pictures of a message to an agent: what is drawn, in what size and which of them fit."""

import os

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QImage

from feedback.media_store import MediaBlobStore
from gui.feedback.message_pictures import MAX_BYTES, PictureSource, message_pictures
from ui_common.context_picker.objects import ObjectPicture

GREY = QColor("#808080")


def image(width, height, *objects):
    result = QImage(width, height, QImage.Format.Format_RGB32)
    result.fill(GREY)
    for bounds in objects:
        for x in range(bounds[0], bounds[0] + bounds[2]):
            for y in range(bounds[1], bounds[1] + bounds[3]):
                result.setPixelColor(x, y, Qt.GlobalColor.blue)
    return result


def noise(side):
    return QImage(os.urandom(side * side * 4), side, side, side * 4, QImage.Format.Format_RGB32).copy()


def source(number, picture, *bounds, frame="a", is_set=False):
    return PictureSource(number, is_set, tuple(ObjectPicture(picture, item, {"frame_ref": frame}) for item in bounds))


def opened(picture):
    result = QImage.fromData(picture.data)
    assert (result.width(), result.height()) == (picture.width, picture.height)
    return result


def test_a_crop_keeps_a_margin_and_an_overview_shows_the_numbers_on_the_frame(app):
    frame = image(2000, 1000, (100, 100, 200, 100))
    before = frame.copy()
    result = message_pictures([source(1, frame, (100, 100, 200, 100)), source(2, frame, (0, 0, 10, 12)),
                               source(3, frame, (300, 50, 1500, 900))])
    overview, first, corner, large = result.pictures
    assert (overview.kind, overview.objects, overview.frame) == ("overview", (1, 2, 3), {"frame_ref": "a"})
    assert (overview.width, overview.height, overview.mime_type) == (1280, 640, "image/jpeg")
    drawn = opened(overview)
    assert drawn.pixelColor(64 + 60, 64).name() != GREY.name()  # the contour of the first object
    assert abs(drawn.pixelColor(1270, 620).red() - GREY.red()) < 3
    assert (first.kind, first.objects, first.width, first.height, first.mime_type) == ("object", (1,), 240, 120, "image/png")
    crop = opened(first)
    assert crop.pixelColor(19, 9) == GREY and crop.pixelColor(20, 10) == QColor(Qt.GlobalColor.blue)
    assert (corner.width, corner.height) == (18, 20)  # 8 points at least, but not beyond the frame
    assert max(large.width, large.height) == 768 and large.mime_type == "image/jpeg"
    assert not (result.left or result.failed) and frame == before
    assert max(first.thumbnail.width(), first.thumbnail.height()) <= 160


def test_a_set_has_its_number_on_every_frame_and_no_crops(app):
    first, second = image(400, 300), image(400, 300)
    items = (*source(1, first, (10, 40, 50, 50), (200, 40, 50, 50)).pictures,
             *source(1, second, (100, 100, 50, 50), frame="b").pictures)
    result = message_pictures([PictureSource(1, True, items)])
    assert [(item.kind, item.objects, item.frame["frame_ref"]) for item in result.pictures] == [
        ("overview", (1,), "a"), ("overview", (1,), "b")]
    drawn = opened(result.pictures[0])
    for left in (10, 200):
        above = [drawn.pixelColor(left + 1, y) for y in range(31, 38)]  # the number stands above the contour
        assert all(color.red() - color.green() > 60 for color in above)


def test_a_point_is_shown_with_what_is_around_it(app):
    result = message_pictures([source(1, image(400, 300), (200, 40, 1, 1))])
    overview, around = result.pictures
    assert (overview.kind, around.kind) == ("overview", "object")
    assert (around.width, around.height) == (201, 141)  # not beyond the frame


def test_beside_an_object_goes_what_it_was_found_by_or_made_from(app, tmp_path):
    frame = image(400, 300, (10, 10, 20, 20))
    sample = ObjectPicture(frame, (10, 10, 20, 20), {"frame_ref": "a", "shows": "feature"})
    path = tmp_path / "запись.png"
    assert image(60, 40).save(str(path))
    match = PictureSource(1, False, (ObjectPicture(frame, (200, 100, 50, 50), {"frame_ref": "a"}, sample),))
    entry = PictureSource(2, False, (ObjectPicture(path, None, {"image_ref": "запись.png"}, sample),))
    result = message_pictures([match, entry])
    assert [(item.kind, item.objects, item.width, item.height, item.frame) for item in result.pictures] == [
        ("overview", (1,), 400, 300, {"frame_ref": "a"}), ("object", (2,), 60, 40, {"image_ref": "запись.png"}),
        ("object", (1,), 66, 66, {"frame_ref": "a"}), ("object", (1,), 36, 36, sample.frame),
        ("object", (2,), 36, 36, sample.frame)]
    assert len({item.key for item in result.pictures}) == 5
    assert match.seen != PictureSource(1, False, (ObjectPicture(frame, (200, 100, 50, 50), {"frame_ref": "a"}),)).seen
    path.unlink()
    assert message_pictures([entry]).failed == 1  # the file has gone, the rest goes


def test_an_object_that_is_the_whole_picture_goes_clean(app):
    picture = image(300, 200, (0, 0, 20, 20))
    (whole,) = message_pictures([source(4, picture, None)]).pictures
    assert (whole.kind, whole.objects) == ("object", (4,)) and opened(whole) == picture.convertToFormat(opened(whole).format())
    outside = message_pictures([source(1, picture, (500, 500, 10, 10))])  # moved away from its frame
    assert [item.kind for item in outside.pictures] == ["overview"]


def test_what_does_not_fit_is_counted_and_a_removed_one_gives_its_place(app):
    frames = [image(400, 300), image(400, 300)]
    sources = [source(number, frames[number % 2], (number * 20, 40, 18, 18), frame="ab"[number % 2])
               for number in range(1, 13)]
    result = message_pictures(sources)
    assert [item.objects for item in result.pictures[2:]] == [(1,), (2,), (3,), (4,), (5,), (6,)]
    assert (len(result.pictures), result.left) == (8, 6)
    result = message_pictures(sources, frozenset({result.pictures[0].key, result.pictures[3].key}))
    assert [item.objects for item in result.pictures[1:]] == [(1,), (3,), (4,), (5,), (6,), (7,), (8,)]
    assert (len(result.pictures), result.left) == (8, 4)

    heavy = message_pictures([source(number, noise(1280), None, frame=str(number)) for number in range(1, 5)])
    assert heavy.pictures and heavy.left == 4 - len(heavy.pictures) > 0
    assert sum(len(item.data) for item in heavy.pictures) <= MAX_BYTES


def test_an_approved_region_goes_as_the_person_approved_it(app, tmp_path, monkeypatch):
    monkeypatch.setattr("feedback.media_store.get_feedback_dir", lambda: tmp_path)
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice

    region, encoded = image(300, 200, (0, 0, 20, 20)).convertToFormat(QImage.Format.Format_RGB888), QByteArray()
    buffer = QBuffer(encoded)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    region.save(buffer, "PNG")
    approved = MediaBlobStore().put_png(bytes(encoded), "seen-1")
    lost = MediaBlobStore().put_png(bytes(encoded), "seen-2")
    result = message_pictures([PictureSource(1, False, approved=approved)])
    (picture,) = result.pictures
    assert (picture.kind, picture.objects, picture.frame) == ("object", (1,), {})
    assert opened(picture).convertToFormat(region.format()) == region
    next((tmp_path / "media").glob("*.png")).unlink()
    result = message_pictures([PictureSource(2, False, approved=lost), source(3, image(50, 50), None)])
    assert result.failed == 1 and [item.objects for item in result.pictures] == [(3,)]


@pytest.fixture
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])
