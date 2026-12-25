from hashlib import sha256
import os
from threading import Event, get_ident
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QPoint, QSize, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QDockWidget, QMainWindow, QWidget

from application_test_lab.journeys import explorer_demo_fixture as module


def fixture_owned(tmp_path, monkeypatch):
    fixture = module.OwnedExplorerFixture(tmp_path)
    fixture.hwnd = 123
    fixture._identity = (456, "CabinetWClass")
    monkeypatch.setattr(module, "_window_identity", lambda hwnd: (456, "CabinetWClass"))
    monkeypatch.setattr(module, "_window_bounds", lambda hwnd: [10, 20, 640, 480])
    return fixture


def test_window_ownership_requires_exact_hwnd_pid_and_location(tmp_path, monkeypatch):
    fixture = fixture_owned(tmp_path, monkeypatch)
    location = fixture.folder.as_uri()
    window = SimpleNamespace(HWND=123, LocationURL=location)

    monkeypatch.setattr(module, "_shell_call", lambda operation: operation(SimpleNamespace(Windows=lambda: [window])))
    assert fixture.owns_window(123)
    assert not fixture.owns_window(999)
    window.LocationURL = tmp_path.as_uri()
    assert not fixture.owns_window(123)
    window.LocationURL = location
    monkeypatch.setattr(module, "_window_identity", lambda hwnd: (789, "CabinetWClass"))
    assert not fixture.owns_window(123)


def test_capture_publishes_full_window_png_and_integrity(tmp_path, monkeypatch):
    fixture = fixture_owned(tmp_path, monkeypatch)
    monkeypatch.setattr(fixture, "owns_window", lambda hwnd: hwnd == 123)
    image = QImage(640, 480, QImage.Format.Format_RGB32)
    image.fill(0xFF112233)
    captured = []

    def frame(hwnd, predicate):
        assert predicate(hwnd)
        captured.append(hwnd)
        return image, [10, 20, 640, 480]

    monkeypatch.setattr(module, "_native_frame", frame)
    path = tmp_path / "frame.png"
    result = fixture.capture(path)
    assert captured == [123]
    assert result == {"path": str(path.resolve()), "hwnd": 123, "bounds": [10, 20, 640, 480],
                      "sha256": sha256(path.read_bytes()).hexdigest()}
    assert QImage(str(path)).size() == image.size()


def test_lost_ownership_refuses_capture_resize_scroll_and_close(tmp_path, monkeypatch):
    fixture = fixture_owned(tmp_path, monkeypatch)
    monkeypatch.setattr(fixture, "owns_window", lambda hwnd: False)
    touched = []
    import win32gui

    monkeypatch.setattr(win32gui, "PostMessage", lambda *args: touched.append(args))
    for operation in (lambda: fixture.capture(tmp_path / "bad.png"), lambda: fixture.resize(800, 600),
                      lambda: fixture.scroll(1), fixture.selected_names, fixture.visible_item_bounds, fixture.close):
        with pytest.raises(module.ExplorerOwnershipError):
            operation()
    assert not touched
    assert not (tmp_path / "bad.png").exists()


def test_visible_bounds_oracle_is_window_relative_and_rejects_foreign_rows(tmp_path, monkeypatch):
    fixture = fixture_owned(tmp_path, monkeypatch)
    monkeypatch.setattr(fixture, "owns_window", lambda hwnd: True)
    monkeypatch.setattr(module, "_uia_folder_bounds", lambda hwnd, names: [
        ("01 Demo folder", [110, 120, 200, 25]),
        ("foreign", [110, 120, 200, 25]),
        ("02 Demo folder", [0, 0, 200, 25]),
        ("03 Demo folder", [110, 470, 200, 100]),
    ])
    assert fixture.visible_item_bounds() == [{"name": "01 Demo folder", "box": [100, 100, 200, 25]}]

    def unavailable(*args):
        raise OSError("provider unavailable")

    monkeypatch.setattr(module, "_uia_folder_bounds", unavailable)
    assert fixture.visible_item_bounds() == {"status": "not_supported", "reason": "owned_explorer_uia_unavailable", "items": []}


def test_preview_captures_off_gui_thread_and_stops_on_close(qtbot, monkeypatch):
    calls = []

    def frame(hwnd, predicate):
        calls.append((hwnd, get_ident()))
        assert predicate(hwnd)
        image = QImage(640, 480, QImage.Format.Format_RGB32)
        image.fill(0xFF112233)
        return image, [10, 20, 640, 480]

    monkeypatch.setattr(module, "_native_frame", frame)
    preview = module.NativeWindowPreview(interval_ms=100)
    qtbot.addWidget(preview)
    preview.show()
    with qtbot.waitSignal(preview.frame_ready) as signal:
        preview.set_source(123, lambda hwnd: hwnd == 123)
    assert signal.args == [{"hwnd": 123, "bounds": [10, 20, 640, 480]}]
    assert calls[0] == (123, calls[0][1]) and calls[0][1] != get_ident()
    assert not preview.image_label.pixmap().isNull()
    preview.close()
    assert not preview.timer.isActive()


def test_preview_late_frame_after_source_switch_and_parent_destruction(qtbot, monkeypatch):
    started, release, finished = Event(), Event(), Event()

    def frame(hwnd, predicate):
        if hwnd == 123:
            started.set()
            assert release.wait(5)
            finished.set()
        image = QImage(400, 300, QImage.Format.Format_RGB32)
        image.fill(0xFF112233)
        return image, [0, 0, 400, 300]

    monkeypatch.setattr(module, "_native_frame", frame)
    parent = QWidget()
    preview = module.NativeWindowPreview(parent, interval_ms=1000)
    preview.set_source(123, lambda hwnd: True)
    qtbot.waitUntil(started.is_set)
    with qtbot.waitSignal(preview.frame_ready) as signal:
        preview.set_source(789, lambda hwnd: True)
    assert signal.args[0]["hwnd"] == 789
    with qtbot.assertNotEmitted(preview.frame_ready):
        release.set()
        qtbot.waitUntil(finished.is_set)
        drained = []
        QTimer.singleShot(0, lambda: drained.append(True))
        qtbot.waitUntil(lambda: bool(drained))
    destroyed = []
    preview.destroyed.connect(lambda: destroyed.append(True))
    parent.deleteLater()
    qtbot.waitUntil(lambda: bool(destroyed))


def test_image_point_projects_centered_letterbox_and_rejects_stale_dimensions(qtbot):
    preview = module.NativeWindowPreview()
    qtbot.addWidget(preview)
    preview._image = QImage(400, 200, QImage.Format.Format_RGB32)
    preview.image_label.resize(600, 400)
    preview._display()
    assert preview.image_point(QPoint(0, 0), QSize(400, 200)) == QPoint(0, 50)
    assert preview.image_point(QPoint(200, 100), QSize(400, 200)) == QPoint(300, 200)
    with pytest.raises(ValueError, match="dimensions"):
        preview.image_point(QPoint(0, 0), QSize(800, 400))
    with pytest.raises(ValueError, match="outside"):
        preview.image_point(QPoint(400, 0), QSize(400, 200))


def test_parent_destruction_cancels_pending_native_capture(qtbot, monkeypatch):
    started, release, finished = Event(), Event(), Event()

    def frame(hwnd, predicate):
        started.set()
        assert release.wait(5)
        finished.set()
        return QImage(400, 300, QImage.Format.Format_RGB32), [0, 0, 400, 300]

    monkeypatch.setattr(module, "_native_frame", frame)
    parent = QWidget()
    preview = module.NativeWindowPreview(parent)
    preview.set_source(123, lambda hwnd: True)
    qtbot.waitUntil(started.is_set)
    job = preview._job
    parent.deleteLater()
    qtbot.waitUntil(job.cancelled.is_set)
    release.set()
    qtbot.waitUntil(finished.is_set)


@pytest.mark.parametrize("fails", [False, True])
def test_shell_proxies_are_released_before_com_uninitialization(monkeypatch, fails):
    import pythoncom
    import win32com.client

    events = []

    class Proxy:
        def __init__(self, name):
            self.name = name

        def __del__(self):
            events.append("release:" + self.name)

    monkeypatch.setattr(pythoncom, "CoInitialize", lambda: events.append("initialize"))
    monkeypatch.setattr(pythoncom, "CoUninitialize", lambda: events.append("uninitialize"))
    monkeypatch.setattr(win32com.client, "Dispatch", lambda _: Proxy("shell"))

    def operation(shell):
        window = Proxy("window")
        if fails:
            raise RuntimeError("unavailable window")
        return {"name": window.name}

    if fails:
        with pytest.raises(RuntimeError, match="unavailable"):
            module._shell_call(operation)
    else:
        assert module._shell_call(operation) == {"name": "window"}
    assert events == ["initialize", "release:window", "release:shell", "uninitialize"]


def test_uia_proxies_are_released_before_com_uninitialization(monkeypatch):
    import pythoncom
    import comtypes.client

    events = []

    class Proxy:
        Length = 0

        def __init__(self, name):
            self.name = name

        def __del__(self):
            events.append("release:" + self.name)

        def ElementFromHandle(self, hwnd):
            return Proxy("root")

        def CreatePropertyCondition(self, *_):
            return Proxy("property")

        def CreateOrCondition(self, *_):
            return Proxy("condition")

        def FindAll(self, *_):
            return Proxy("items")

    monkeypatch.setattr(pythoncom, "CoInitialize", lambda: events.append("initialize"))
    monkeypatch.setattr(pythoncom, "CoUninitialize", lambda: events.append("uninitialize"))
    monkeypatch.setattr(comtypes.client, "GetModule", lambda _: SimpleNamespace(IUIAutomation=object))
    monkeypatch.setattr(comtypes.client, "CreateObject", lambda *args, **kwargs: Proxy("automation"))
    assert module._query_uia_folder_bounds(123, ()) == []
    assert events[0] == "initialize" and events[-1] == "uninitialize"
    for name in ("items", "condition", "root", "automation"):
        assert "release:" + name in events[:-1]


def test_preview_reparents_between_runtime_docks_then_closes_pending_capture(qtbot, monkeypatch):
    started, release, finished = Event(), Event(), Event()

    def frame(hwnd, predicate):
        started.set()
        assert release.wait(5)
        finished.set()
        return QImage(400, 300, QImage.Format.Format_RGB32), [0, 0, 400, 300]

    monkeypatch.setattr(module, "_native_frame", frame)
    preview = module.NativeWindowPreview(interval_ms=100)
    qtbot.addWidget(preview)
    host = QMainWindow()
    qtbot.addWidget(host)
    preview.set_source(123, lambda hwnd: True)
    qtbot.waitUntil(started.is_set)
    job = preview._job
    # A cancelled job retained by a daemon must contain no GUI-affine QObject.
    assert not any(isinstance(value, QObject) for value in vars(job).values())
    for _ in range(3):
        dock = QDockWidget(host)
        dock.setWidget(preview)
        assert preview.timer.isActive()
        preview.setParent(None)
        dock.deleteLater()
    assert preview.windowTitle() == "Живое окно"
    assert preview.image_label.accessibleName() == "Снимок выбранного окна"
    with qtbot.assertNotEmitted(preview.frame_ready):
        preview.close()
        assert not preview.timer.isActive() and job.cancelled.is_set()
        release.set()
        qtbot.waitUntil(job.done.is_set)
        assert finished.is_set() and job.result is None


@pytest.mark.skipif(os.environ.get("SCREPH_OWNED_EXPLORER_SMOKE") != "1", reason="Explicit owned native Explorer smoke")
def test_owned_explorer_windows_smoke(tmp_path, qtbot):
    fixture = module.OwnedExplorerFixture(tmp_path)
    try:
        identity = fixture.open()
        assert identity["hwnd"] and fixture.owns_window(identity["hwnd"])
        assert len(list(fixture.folder.iterdir())) == 30
        first = fixture.capture(tmp_path / "first.png")
        assert first["bounds"][2:] == [QImage(first["path"]).width(), QImage(first["path"]).height()]
        resized = fixture.resize(900, 650)
        assert resized["bounds"][2:] == [900, 650]
        oracle = fixture.visible_item_bounds()
        assert isinstance(oracle, list), oracle
        assert oracle, "UIA did not expose any visible fixture row"
        assert fixture.selected_names() == []
        first_visible = oracle[0]["name"]
        fixture.scroll(3)
        def scrolled():
            rows = fixture.visible_item_bounds()
            return isinstance(rows, list) and bool(rows) and rows[0]["name"] != first_visible
        qtbot.waitUntil(scrolled, timeout=5000)
        second = fixture.capture(tmp_path / "second.png")
        assert second["hwnd"] == first["hwnd"]
    finally:
        owned_hwnd = fixture.hwnd
        fixture.close()
        if owned_hwnd:
            import win32gui
            qtbot.waitUntil(lambda: not win32gui.IsWindow(owned_hwnd), timeout=5000)
