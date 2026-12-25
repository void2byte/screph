"""Real Linux Qt lifecycle boundaries, isolated from pytest's QApplication.

These are offscreen source checks, not desktop, packaged-runtime, or native
file-chooser qualification. No capture backend, provider, or model is faked.
"""

from __future__ import annotations

import os
from pathlib import Path
import signal
import subprocess
import sys
import textwrap

import pytest


pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux Qt lifecycle")
_ROOT = Path(__file__).resolve().parents[1]


def _run_case(tmp_path, source: str, *, session: str = "headless", timeout: int = 35):
    env = dict(os.environ)
    if session != "native_x11":
        for name in ("DISPLAY", "WAYLAND_DISPLAY", "XWAYLAND_DISPLAY", "XDG_SESSION_TYPE"):
            env.pop(name, None)
    env.update(
        QT_QPA_PLATFORM="xcb" if session == "native_x11" else "offscreen",
        SCREPH_CONFIG_DIR=str(tmp_path / "config"),
        PYTHONDONTWRITEBYTECODE="1",
    )
    if session in {"wayland", "xwayland"}:
        env.update(XDG_SESSION_TYPE="wayland", WAYLAND_DISPLAY="wayland-test")
    if session == "xwayland":
        env["DISPLAY"] = ":713"
    prelude = """
        import sys
        import time
        from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QObject, QTimer, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QWidget
        from shiboken6 import isValid
        from ui_common.qt_application import create_application

        exceptions = []
        sys.excepthook = lambda *args: exceptions.append(args)

        def settle_until(predicate, timeout_ms=5000):
            deadline = time.monotonic() + timeout_ms / 1000
            while not predicate() and time.monotonic() < deadline:
                QTest.qWait(10)
            assert predicate(), 'Qt state did not settle before deadline'
            assert not exceptions, exceptions

        def drain_deletions():
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QApplication.processEvents()
    """
    log = tmp_path / "qt-subprocess.log"
    with log.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(
            [sys.executable, "-X", "faulthandler", "-c", textwrap.dedent(prelude) + textwrap.dedent(source)],
            cwd=_ROOT, env=env, stdout=output, stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            returncode = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            # Include QtWebEngine descendants in test-owned timeout cleanup.
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)
            pytest.fail(f"Qt subprocess timed out; output: {log.read_text()}")
    output = log.read_text(encoding="utf-8")
    assert returncode == 0, output
    assert "case-passed" in output, output
    assert "Traceback (most recent call last)" not in output, output
    return output


def test_repeated_webengine_menu_dialog_and_interrupted_close(tmp_path):
    _run_case(tmp_path, """
        from PySide6.QtWidgets import QDialog, QFileDialog, QMenu, QVBoxLayout
        QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        from PySide6.QtWebEngineWidgets import QWebEngineView

        app = create_application([])
        app.setQuitOnLastWindowClosed(False)
        seen = []
        class Observer(QObject):
            def eventFilter(self, watched, event):
                # Native WebEngine non-widget receivers must never be wrapped
                # merely to deliver an application-wide Python event filter.
                assert watched is app or isinstance(watched, QWidget)
                if event.type() in (QEvent.Type.Show, QEvent.Type.Hide):
                    seen.append((watched.objectName(), event.type()))
                return False

        observer = Observer(app)
        app.installEventFilter(observer)
        for cycle in range(4):
            root = QWidget()
            root.setObjectName('owner')
            root.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            layout = QVBoxLayout(root)
            view = QWebEngineView(root)
            layout.addWidget(view)
            finished = []
            view.loadFinished.connect(finished.append)
            root.resize(640, 480)
            root.show()
            view.setHtml('<html><body><input value="local lifecycle"></body></html>')
            settle_until(lambda: bool(finished))
            assert finished == [True], finished

            menu = QMenu(root)
            menu.setObjectName('menu')
            chosen = []
            menu.addAction('Local action', lambda: chosen.append(cycle))
            menu.popup(root.mapToGlobal(root.rect().center()))
            settle_until(menu.isVisible)
            QTest.keyClick(menu, Qt.Key.Key_Down)
            QTest.keyClick(menu, Qt.Key.Key_Return)
            settle_until(lambda: not menu.isVisible())
            assert chosen == [cycle], chosen

            for _ in range(2):
                dialog = QDialog(root)
                dialog.setObjectName('dialog')
                dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
                dialog.open()
                settle_until(dialog.isVisible)
                QTest.keyClick(dialog, Qt.Key.Key_Escape)
                drain_deletions()
                assert not isValid(dialog)

            # Offscreen cannot qualify a GTK chooser, but the real Qt dialog's
            # interrupted lifecycle still exercises style/filter ownership.
            chooser = QFileDialog(root)
            chooser.setObjectName('file-dialog')
            chooser.setOption(QFileDialog.Option.DontUseNativeDialog)
            chooser.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            chooser.open()
            settle_until(chooser.isVisible)
            chooser.reject()
            drain_deletions()
            assert not isValid(chooser)

            # Close with another local navigation pending. No callback can
            # resurrect this view or leave its widget bridges retained.
            view.setHtml('<html><body>interrupted navigation</body></html>')
            root.close()
            drain_deletions()
            assert not isValid(root) and not isValid(view)
            assert not app._bridges, len(app._bridges)

        for name in ('owner', 'menu', 'dialog', 'file-dialog'):
            assert (name, QEvent.Type.Show) in seen, (name, seen)
            assert (name, QEvent.Type.Hide) in seen, (name, seen)
        assert not exceptions, exceptions
        print('case-passed: four WebEngine owners, menus and repeated cancelled dialogs')
    """)


def test_info_panel_repeated_resize_and_destruction_under_linux_observers(tmp_path):
    _run_case(tmp_path, """
        from PySide6.QtWidgets import QScrollArea
        from gui.theme import _ControlWidthGuard
        from screen_selector.selector.ui.image_inspection.panel import ImageInspectionPanel
        from screen_selector.selector.ui.info_panel.views.main_info_panel_view import MainInfoPanelView

        app = create_application([])
        app.setQuitOnLastWindowClosed(False)
        guard = _ControlWidthGuard(app)
        app.installEventFilter(guard)
        for cycle in range(3):
            scroll = QScrollArea()
            scroll.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            view = MainInfoPanelView(controller=None)
            view.add_image_inspection_tab(ImageInspectionPanel())
            scroll.setWidget(view)
            scroll.show()

            class ResizeTrace(QObject):
                def __init__(self):
                    super().__init__(view)
                    self.resizes = []
                def eventFilter(self, watched, event):
                    if event.type() == QEvent.Type.Resize:
                        self.resizes.append(event.size())
                    return False
            trace = ResizeTrace()
            view.installEventFilter(trace)

            for width, height in ((439, 461), (650, 900), (439, 300), (650, 760)):
                scroll.resize(width, height)
                QTest.qWait(60)
                trace.resizes.clear()
                QTest.qWait(100)
                assert trace.resizes == [], trace.resizes
                assert view.height() >= view.minimumHeight()
                assert view.minimumHeight() >= view.main_layout.minimumSize().height()
                assert bool(scroll.verticalScrollBar().maximum()) == (
                    scroll.viewport().height() < view.minimumHeight()
                )

            view.show_subject_details('element')
            view._set_section_heights(tree=280, properties=400, image_series=420)
            QTest.qWait(60)
            assert scroll.verticalScrollBar().maximum() > 0
            view.clear_details_panel()
            scroll.close()
            drain_deletions()
            assert not isValid(view) and not isValid(scroll)
            assert not app._bridges, len(app._bridges)
        assert not exceptions, exceptions
        print('case-passed: three InfoPanel owners and twelve settled resizes')
    """)


@pytest.mark.parametrize("session", ["headless", "wayland", "xwayland"])
def test_unsupported_screen_session_fails_before_native_capture_and_keeps_windows(tmp_path, session):
    _run_case(tmp_path, """
        import logging
        from pathlib import Path
        from types import SimpleNamespace
        from screen_selector.capture.domain.capture_settings import CaptureScopeSettings, SourceSettings
        from screen_selector.capture.platform_messages import screen_capture_unavailable_message
        from screen_selector.selector.application.screenshot_service import ScreenshotService

        app = create_application([])
        app.setQuitOnLastWindowClosed(False)
        settings = SimpleNamespace(source_settings=SourceSettings(), fps=30,
            capture_scope_settings=CaptureScopeSettings(mode='selected_monitor', monitor_device_name='unavailable'))
        root = QWidget()
        root.screen_capture_widget = SimpleNamespace(controller=SimpleNamespace(
            model=SimpleNamespace(capture_settings=settings),
            recording_controller=SimpleNamespace(capture_region_snapshot=lambda: None, capture_backend_id='mss')))
        root.show()
        service = ScreenshotService(root, str(Path(__import__('os').environ['SCREPH_CONFIG_DIR']) / 'screenshots'), root)
        errors, statuses, ready, logs = [], [], [], []
        service.screenshot_failed.connect(errors.append)
        service.status_update.connect(statuses.append)
        service.screenshot_ready.connect(ready.append)
        class CaptureLog(logging.Handler):
            def emit(self, record):
                logs.append(record.getMessage())
        logging.getLogger('screen_selector.selector.application.screenshot_service').addHandler(CaptureLog())

        for _ in range(3):
            assert service.request_screenshot() is False
            assert not service.is_screenshot_pending()
            assert service._job is None and not service._timer.isActive()
            assert not service._prepare_timer.isActive()
            assert root.isVisible() and not service._windows
        expected = screen_capture_unavailable_message()
        assert expected
        assert errors == statuses == [expected] * 3, (errors, statuses)
        assert logs == ['selector.screenshot.failed native_code=details_redacted'] * 3, logs
        assert ready == [] and service.get_last_capture_pixmap().isNull()
        assert 'mss' not in sys.modules
        assert not any(name.endswith(('.win32_targets', '.wgc_backend', '.dxcam_backend')) for name in sys.modules)
        assert not exceptions, exceptions
        print('case-passed: unsupported session rejected before native acquisition')
    """, session=session)


@pytest.mark.skipif(
    os.environ.get("SCREPH_TEST_NATIVE_X11") != "1",
    reason="Opt in explicitly on a disposable X11 desktop to read screen pixels",
)
def test_native_x11_selected_monitor_screenshot_restores_window_and_releases_backend(tmp_path):
    _run_case(tmp_path, """
        import os
        from pathlib import Path
        from types import SimpleNamespace
        from screen_selector.capture.application.single_shot_capture import single_shot_availability_error
        from screph_capture.x11_targets import enumerate_monitors
        from screen_selector.capture.domain.capture_settings import CaptureScopeSettings, SourceSettings
        from screen_selector.selector.application.screenshot_service import ScreenshotService
        from screph_process.platform_support import is_linux_x11_session

        assert is_linux_x11_session(), 'A genuine pure X11 session is required'
        app = create_application([])
        app.setQuitOnLastWindowClosed(False)
        monitor = enumerate_monitors()[0]
        settings = SimpleNamespace(source_settings=SourceSettings(), fps=30,
            capture_scope_settings=CaptureScopeSettings(mode='selected_monitor', monitor_device_name=monitor.device_name))
        root = QWidget()
        root.setWindowTitle('Screph native screenshot test owner')
        root.resize(320, 200)
        root.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        root.screen_capture_widget = SimpleNamespace(controller=SimpleNamespace(
            model=SimpleNamespace(capture_settings=settings),
            recording_controller=SimpleNamespace(capture_region_snapshot=lambda: None, capture_backend_id='mss')))
        root.show()
        settle_until(root.isVisible)
        service = ScreenshotService(root, str(Path(os.environ['SCREPH_CONFIG_DIR']) / 'screenshots'), root)
        errors, captured = [], []
        service.screenshot_failed.connect(errors.append)
        service.screenshot_ready.connect(captured.append)

        for cycle in range(2):
            assert service.request_screenshot()
            settle_until(lambda: len(captured) > cycle or bool(errors), timeout_ms=10000)
            assert not errors, errors
            frame = captured[-1]
            assert (frame.width(), frame.height()) == (monitor.rect.width, monitor.rect.height)
            assert root.isVisible(), 'Capture must restore its own visible window'
            assert not service.is_screenshot_pending()
            settle_until(lambda: not single_shot_availability_error())
            context = service.get_last_capture_context_hint()
            assert context['capture_target']['monitor_device_name'] == monitor.device_name, context
            assert frame.save(str(Path(os.environ['SCREPH_CONFIG_DIR']) / ('capture-' + str(cycle) + '.png')))
        root.close()
        drain_deletions()
        assert not isValid(root)
        assert not exceptions, exceptions
        print('case-passed: two actual MSS monitor frames', monitor.rect.width, monitor.rect.height)
    """, session="native_x11")
