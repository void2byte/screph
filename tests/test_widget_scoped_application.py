"""Linux observer-boundary regressions run in isolated Qt processes."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest


_ROOT = Path(__file__).resolve().parents[1]


def _run_qt_case(tmp_path, source: str, *, timeout: int = 25) -> None:
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["SCREPH_CONFIG_DIR"] = str(tmp_path / "config")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    prefix = """
        from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer, Qt
        from PySide6.QtWidgets import QApplication, QWidget
        from shiboken6 import delete, isValid
        from ui_common.qt_application import (
            WidgetScopedApplication, create_application,
        )
        event_type = QEvent.Type(QEvent.registerEventType())
    """
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(prefix) + textwrap.dedent(source)],
        cwd=_ROOT,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
        check=False,
    )
    assert result.returncode == 0, result.stdout
    assert "case-passed" in result.stdout, result.stdout


@pytest.mark.skipif(sys.platform != "linux", reason="Linux Qt observer boundary")
def test_widget_observer_order_consumption_and_local_filters(tmp_path):
    _run_qt_case(tmp_path, """
        app = create_application([])
        assert isinstance(app, WidgetScopedApplication)
        events = []
        class Observer(QObject):
            def __init__(self, name, consume=False):
                super().__init__()
                self.name, self.consume = name, consume
            def eventFilter(self, watched, event):
                if event.type() == event_type:
                    events.append(self.name)
                    return self.consume
                return False
        first, second = Observer('first'), Observer('second')
        early, late = Observer('early-local'), Observer('late-local')
        app.installEventFilter(first)
        app.installEventFilter(second)
        widget = QWidget()
        widget.installEventFilter(early)
        widget.ensurePolished()
        widget.installEventFilter(late)
        QApplication.sendEvent(widget, QEvent(event_type))
        assert events == ['late-local', 'second', 'first', 'early-local'], events
        events.clear()
        second.consume = True
        QApplication.sendEvent(widget, QEvent(event_type))
        assert events == ['late-local', 'second'], events
        events.clear()
        second.consume = False
        app.installEventFilter(first)
        QApplication.sendEvent(widget, QEvent(event_type))
        assert events == ['late-local', 'first', 'second', 'early-local'], events
        events.clear()
        app.removeEventFilter(first)
        QApplication.sendEvent(widget, QEvent(event_type))
        assert events == ['late-local', 'second', 'early-local'], events
        delete(widget)
        print('case-passed')
    """)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux Qt observer boundary")
def test_dynamic_widgets_and_bridge_destruction(tmp_path):
    _run_qt_case(tmp_path, """
        app = create_application([])
        seen = []
        class Observer(QObject):
            def eventFilter(self, watched, event):
                if event.type() == event_type:
                    seen.append(watched.objectName())
                return False
        observer = Observer()
        app.installEventFilter(observer)
        root = QWidget()
        root.setObjectName('first-top')
        root.ensurePolished()
        child = QWidget(root)
        child.setObjectName('late-child')
        child.ensurePolished()
        second = QWidget()
        second.setObjectName('late-top')
        second.ensurePolished()
        name = '_screph_widget_application_observers'
        bridges = [w.findChild(QObject, name,
            Qt.FindChildOption.FindDirectChildrenOnly) for w in (root, child, second)]
        assert all(bridge is not None for bridge in bridges)
        root.ensurePolished()
        assert len(root.findChildren(QObject, name,
            Qt.FindChildOption.FindDirectChildrenOnly)) == 1
        for widget in (root, child, second):
            QApplication.sendEvent(widget, QEvent(event_type))
        assert seen == ['first-top', 'late-child', 'late-top'], seen
        root_bridge_ids = {id(bridges[0]), id(bridges[1])}
        assert root_bridge_ids.issubset(app._bridges)
        delete(root)
        assert not isValid(bridges[0]) and not isValid(bridges[1])
        assert not root_bridge_ids.intersection(app._bridges)
        delete(second)
        assert id(bridges[2]) not in app._bridges
        print('case-passed')
    """)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux Qt observer boundary")
def test_observer_lifecycle_and_application_owned_events(tmp_path):
    _run_qt_case(tmp_path, """
        app = create_application([])
        seen = []
        class Observer(QObject):
            def __init__(self, name):
                super().__init__()
                self.name = name
            def eventFilter(self, watched, event):
                if event.type() in (event_type, QEvent.Type.ApplicationDeactivate):
                    seen.append((self.name, watched is app))
                return False
        first, second = Observer('first'), Observer('second')
        app.installEventFilter(first)
        app.installEventFilter(second)
        QApplication.sendEvent(app, QEvent(QEvent.Type.ApplicationDeactivate))
        assert seen == [('second', True), ('first', True)], seen
        seen.clear()
        timer = QTimer(app)
        QApplication.sendEvent(timer, QEvent(event_type))
        assert seen == [], seen
        delete(second)
        QApplication.sendEvent(app, QEvent(event_type))
        assert seen == [('first', True)], seen
        seen.clear()
        class RemovingObserver(QObject):
            def eventFilter(self, watched, event):
                if event.type() == event_type:
                    app.removeEventFilter(first)
                return False
        removing = RemovingObserver()
        app.installEventFilter(removing)
        QApplication.sendEvent(app, QEvent(event_type))
        assert seen == [], seen
        print('case-passed')
    """)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux Qt observer boundary")
def test_style_polish_preserves_width_rules_and_standard_icons(tmp_path):
    _run_qt_case(tmp_path, """
        from PySide6.QtWidgets import QComboBox, QStyle
        from gui.theme import _ControlWidthGuard
        from ui_common.icons import ScrephIconStyle, install_icon_style
        app = create_application([])
        guard = _ControlWidthGuard(app)
        app.installEventFilter(guard)
        combo = QComboBox()
        combo.addItem('ready')
        combo.ensurePolished()
        assert combo.maximumWidth() <= 300
        assert combo.view().maximumWidth() <= 300
        style = app._screph_icon_style
        assert isinstance(style, ScrephIconStyle)
        assert style.pixelMetric(QStyle.PixelMetric.PM_MessageBoxIconSize) == 32
        assert not style.standardIcon(QStyle.StandardPixmap.SP_MessageBoxInformation).isNull()
        install_icon_style(app)
        assert app._screph_icon_style is style
        delete(combo)
        print('case-passed')
    """)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux QtWebEngine regression")
def test_webengine_native_nonwidget_events_do_not_cross_python_global_filter(tmp_path):
    _run_qt_case(tmp_path, """
        QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        from PySide6.QtWebEngineWidgets import QWebEngineView
        app = create_application([])
        class NoopObserver(QObject):
            def eventFilter(self, watched, event):
                assert isinstance(watched, QWidget) or watched is app
                return False
        observer = NoopObserver(app)
        app.installEventFilter(observer)
        view = QWebEngineView()
        finished = []
        def loaded(ok):
            finished.append(ok)
            QTimer.singleShot(200, app.quit)
        view.loadFinished.connect(loaded)
        view.setHtml('<html><body>Widget observer regression</body></html>')
        view.resize(320, 200)
        view.show()
        QTimer.singleShot(12000, app.quit)
        assert app.exec() == 0
        assert finished == [True], finished
        view.close()
        delete(view)
        print('case-passed')
    """, timeout=20)
