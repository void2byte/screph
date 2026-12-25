"""Explicit region selection, irreversible field masks and approved-only storage."""

from types import SimpleNamespace
from threading import Event
from time import monotonic
import json
from zipfile import ZipFile

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit, QMainWindow, QPushButton, QVBoxLayout, QWidget

from gui.feedback.region_capture import capture_region
from ui_common.context_picker.region import RegionPicker


@pytest.fixture
def surface(qtbot):
    window = QMainWindow()
    window.resize(520, 400)
    central = QWidget(window)
    layout = QVBoxLayout(central)
    field = QLineEdit("PRIVATE FIELD VALUE", central)
    field.setEchoMode(QLineEdit.EchoMode.Password)
    button = QPushButton("Public action", central)
    layout.addWidget(field)
    layout.addWidget(button)
    layout.addStretch(1)
    window.setCentralWidget(central)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    return window, field, button


def test_capture_is_opaque_and_irreversibly_masks_fields(surface):
    window, field, _ = surface
    capture = capture_region(window, window.rect(), "settings:test")
    assert capture.mask_count >= 1
    assert not capture.image.hasAlphaChannel()
    center = field.mapTo(window, field.rect().center())
    color = capture.image.pixelColor(round(center.x() * capture.device_pixel_ratio),
                                     round(center.y() * capture.device_pixel_ratio))
    assert color == Qt.GlobalColor.black
    assert field.text() == "PRIVATE FIELD VALUE"
    field.setText("CHANGED AFTER SNAPSHOT")
    assert capture.image.pixelColor(round(center.x() * capture.device_pixel_ratio),
                                    round(center.y() * capture.device_pixel_ratio)) == Qt.GlobalColor.black


def test_native_region_fails_before_rendering_or_file_access(surface, monkeypatch):
    window, field, _ = surface
    monkeypatch.setattr(field, "inherits", lambda name: name == "QWebEngineView")
    monkeypatch.setattr(window, "grab", lambda *_: pytest.fail("Unsafe render happened"))
    with pytest.raises(ValueError, match="native surface"):
        capture_region(window, window.rect(), "settings:test")


def test_field_layout_change_during_render_rejects_the_capture(surface, monkeypatch):
    window, field, _ = surface
    original = window.grab

    def changing_render(bounds):
        field.move(field.pos() + QPoint(0, 50))
        return original(bounds)

    monkeypatch.setattr(window, "grab", changing_render)
    with pytest.raises(ValueError, match="changed"):
        capture_region(window, window.rect(), "settings:test")


def test_region_drag_and_escape_do_not_invoke_underlying_controls(surface, qtbot):
    window, _field, button = surface
    picker = RegionPicker(window)
    clicks, captures = [], []
    button.clicked.connect(lambda: clicks.append(True))
    picker.selected.connect(lambda owner, bounds: captures.append((owner, bounds)))
    assert picker.start(window)
    QTest.mousePress(button, Qt.MouseButton.LeftButton, pos=QPoint(1, 1))
    QTest.mouseMove(button, QPoint(button.width() - 2, button.height() - 2))
    QTest.mouseRelease(button, Qt.MouseButton.LeftButton, pos=QPoint(button.width() - 2, button.height() - 2))
    assert clicks == [] and len(captures) == 1
    assert captures[0][0] is window and captures[0][1].isValid()
    assert not picker.active
    assert picker.start(window)
    QTest.keyClick(button, Qt.Key.Key_Escape)
    assert not picker.active
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert clicks == [True]


def test_review_approval_stores_exact_masked_png_and_export(surface, qtbot, monkeypatch, tmp_path):
    from feedback.media_store import MediaBlobStore
    from gui.feedback.composition import install_feedback
    from gui.feedback.workspace import FeedbackWorkspace

    window, _field, button = surface
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(
        "gui.feedback.composition.get_feedback_workspace",
        lambda settings: FeedbackWorkspace(settings, parent=window),
    )
    workspace = install_feedback(window, SimpleNamespace(get_setting=lambda _key, default=None, **_: default),
                                 surface_id="settings")
    try:
        assert workspace.begin_region(window)
        QTest.mousePress(window, Qt.MouseButton.LeftButton, pos=QPoint(2, 2))
        QTest.mouseRelease(window, Qt.MouseButton.LeftButton, pos=QPoint(450, 300))
        review = workspace.media_capture._review
        assert review is not None and review.isVisible()
        assert workspace.draft.observations == () and workspace.draft.media == ()
        assert not list(tmp_path.rglob("*.png"))
        original_count = review.mask_count
        canvas = review.canvas
        bounds = canvas.image_rect()
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=bounds.center())
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=bounds.bottomRight() - QPoint(1, 1))
        assert review.mask_count == original_count + 1
        QTest.mouseClick(review.approve_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: len(workspace.draft.media) == 1, timeout=5000)
        observation, descriptor = workspace.draft.observations[0], workspace.draft.media[0]
        assert observation.target.kind == "visual"
        assert json.loads(observation.properties_json)["mask_count"] == review.mask_count
        image_bytes = MediaBlobStore().read(descriptor)
        qtbot.waitUntil(
            lambda: workspace._dialog is not None and workspace._dialog.isVisible(),
            timeout=5000,
        )
        preview_menu = workspace._dialog.review.menu_for(observation.id)
        preview = preview_menu.findChild(QAction, "feedbackPreviewImage")
        assert preview is not None and preview.isEnabled()
        preview.trigger()
        qtbot.waitUntil(lambda: workspace.media_capture._preview._canvas is not None, timeout=5000)
        assert workspace.media_capture._preview._canvas.image.size().width() == descriptor.width
        workspace.media_capture._preview.close()
        output = tmp_path / "context.zip"
        monkeypatch.setattr("gui.feedback.review.QFileDialog.getSaveFileName", lambda *_: (str(output), ""))
        export_menu = workspace._dialog.review.menu_for(observation.id)
        export_action = export_menu.findChild(QAction, "feedbackExportContext")
        assert export_action is not None and export_action.isEnabled()
        export_action.trigger()
        qtbot.waitUntil(output.exists, timeout=5000)
        with ZipFile(output) as archive:
            manifest = json.loads(archive.read("context.json"))
            assert manifest["context"] == workspace.draft.delivery_context.to_dict()
            assert manifest["media"] == [descriptor.to_dict()]
            assert archive.read(f"media/{descriptor.sha256}.png") == image_bytes
        workspace.save()
        workspace.cleanup()
        assert workspace.store.load().media == (descriptor,)
    finally:
        workspace.cleanup()


def test_media_thread_start_failure_releases_busy_state(qtbot, monkeypatch):
    from gui.feedback.media_io import MediaIO

    owner = QWidget()
    qtbot.addWidget(owner)
    io = MediaIO(owner)
    delivered = []
    io.finished.connect(lambda token, result: delivered.append((token, result)))

    def cannot_start(_thread):
        raise RuntimeError("Cannot start test thread")

    monkeypatch.setattr("gui.feedback.media_io.Thread.start", cannot_start)
    io.submit(1, lambda: pytest.fail("An unstarted operation ran"))
    qtbot.waitUntil(lambda: bool(delivered))
    assert delivered == [(1, None)] and not io.busy
    io.close()


def test_discarded_review_never_persists_pixels(surface, monkeypatch, tmp_path):
    from gui.feedback.composition import install_feedback

    window, _, _ = surface
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    workspace = install_feedback(window, None, surface_id="settings")
    try:
        assert workspace.begin_region(window)
        QTest.mousePress(window, Qt.MouseButton.LeftButton, pos=QPoint(1, 1))
        QTest.mouseRelease(window, Qt.MouseButton.LeftButton, pos=QPoint(300, 200))
        review = workspace.media_capture._review
        QTest.mouseClick(review.cancel_button, Qt.MouseButton.LeftButton)
        assert workspace.draft.media == () and workspace.draft.observations == ()
        assert not list(tmp_path.rglob("*.png"))
    finally:
        workspace.cleanup()


def test_clear_during_approved_write_cannot_restore_the_attachment(surface, qtbot, monkeypatch, tmp_path):
    from feedback.media_store import MediaBlobStore
    from gui.feedback.composition import install_feedback

    window, _, _ = surface
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    workspace = install_feedback(window, None, surface_id="settings")
    entered, release = Event(), Event()
    original = MediaBlobStore.put_png

    def delayed_write(store, data, observation_id, *args, **kwargs):
        entered.set()
        if not release.wait(5):
            raise OSError("Test did not release image writer")
        return original(store, data, observation_id, *args, **kwargs)

    monkeypatch.setattr(MediaBlobStore, "put_png", delayed_write)
    try:
        assert workspace.begin_region(window)
        QTest.mousePress(window, Qt.MouseButton.LeftButton, pos=QPoint(1, 1))
        QTest.mouseRelease(window, Qt.MouseButton.LeftButton, pos=QPoint(300, 200))
        review = workspace.media_capture._review
        QTest.mouseClick(review.approve_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(entered.is_set)
        workspace.clear_draft()
        release.set()
        qtbot.waitUntil(lambda: workspace.media_capture._io_job is None)
        assert workspace.draft.observations == () and workspace.draft.media == ()
        assert workspace.media_capture._review is None
    finally:
        release.set()
        workspace.cleanup()


def test_close_with_blocked_media_io_does_not_join_or_deliver_to_destroyed_qt(surface, qtbot, monkeypatch, tmp_path):
    import shiboken6
    from feedback.media_store import MediaBlobStore
    from gui.feedback.composition import install_feedback

    window, _, _ = surface
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    workspace = install_feedback(window, None, surface_id="settings")
    entered, release, completed = Event(), Event(), Event()
    original = MediaBlobStore.put_png

    def delayed_write(store, data, observation_id, *args, **kwargs):
        entered.set()
        try:
            if not release.wait(5):
                raise OSError("Test did not release image writer")
            return original(store, data, observation_id, *args, **kwargs)
        finally:
            completed.set()

    monkeypatch.setattr(MediaBlobStore, "put_png", delayed_write)
    try:
        assert workspace.begin_region(window)
        QTest.mousePress(window, Qt.MouseButton.LeftButton, pos=QPoint(1, 1))
        QTest.mouseRelease(window, Qt.MouseButton.LeftButton, pos=QPoint(300, 200))
        QTest.mouseClick(workspace.media_capture._review.approve_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(entered.is_set)
        started = monotonic()
        workspace.media_capture.cleanup()
        shiboken6.delete(workspace.media_capture)
        assert monotonic() - started < 1
        assert not completed.is_set()
        release.set()
        qtbot.waitUntil(completed.is_set)
        qtbot.wait(50)
        assert workspace.draft.observations == () and workspace.draft.media == ()
    finally:
        release.set()
        # The media child was deliberately destroyed to test queued delivery.
        monkeypatch.setattr(workspace.media_capture, "cleanup", lambda: None)
        workspace.cleanup()
