from __future__ import annotations

import os
import sys
import warnings
from pathlib import Path

import pytest

# A plain run must not open windows on the desktop or take the keyboard focus. Set before any
# test module is imported: Qt reads it once, and module-level skip conditions check it. Tests
# of the native platform run when the caller sets the variable or start their own process.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _preload_qtwebengine() -> None:
    """Load QtWebEngine before any test module creates its QApplication.

    Qt requires QtWebEngine to be initialized before a QCoreApplication
    exists. Several test modules create a module-level QApplication on import;
    when such a module was collected before the first module importing the
    project graph (QtWebEngineWidgets), the combined collection hung inside
    the WebEngine module initialization while each file alone collected.
    """
    try:
        from PySide6.QtCore import QCoreApplication, Qt
    except ModuleNotFoundError:
        return  # The recognizer checks run in an environment without Qt.
    if QCoreApplication.instance() is not None:
        return
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    try:
        import PySide6.QtWebEngineWidgets  # noqa: F401
    except ImportError:
        pass  # Optional runtime component; dependent tests skip themselves.


_preload_qtwebengine()


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    """Test output goes to the machine's temporary folder (``temp_root`` of ``screph_storage``), which is
    cleaned oldest first. The parallel workers inherit the folder of their controller."""
    config.addinivalue_line(
        "markers", "build_tooling: needs the private build files; skipped in the open source copy")
    if hasattr(config, "workerinput"):
        return
    # A copy without the backend runs against the live site by default; tests must not.
    os.environ.setdefault("SCREPH_API_BASE_URL", "https://127.0.0.1:8000")
    from screph_storage import pytest_basetemp, request_cleanup

    config.option.basetemp = pytest_basetemp(Path(__file__).parent, config.option.basetemp)
    request_cleanup()


def pytest_collection_modifyitems(items):
    if (Path(__file__).parent / "scripts" / "build_full.ps1").is_file():
        return
    skip = pytest.mark.skip(reason="the build files are not part of this copy")
    for item in items:
        if item.get_closest_marker("build_tooling"):
            item.add_marker(skip)


@pytest.fixture(scope="session", autouse=True)
def _agents_not_stopped(tmp_path_factory):
    """The person's stop of all agents is a file in the data folder: tests neither obey nor write it."""
    from runtime.agent_hosts import general_stop

    general_stop._shared = general_stop.GeneralStop(tmp_path_factory.mktemp("agents") / "agents_stopped.txt")


@pytest.fixture(autouse=True)
def _interface_language_stays_in_the_test():
    """The first settings page or Selector window of a process creates the shared translation manager and
    with it installs the interface language. The next test must not depend on whether this one ran."""
    def current():
        module = sys.modules.get("i18n.translation_manager")
        return module and module._translation_manager

    before = current()
    yield
    # A manager of a wider fixture is kept: it was here before the test.
    if current() is not before and current() is not None:
        sys.modules["i18n.translation_manager"].cleanup_translation_manager()


@pytest.fixture(scope="session")
def qt_application():
    """Own the single QApplication used by widget-capable regression profiles."""

    from PySide6.QtCore import QCoreApplication
    from PySide6.QtWidgets import QApplication

    existing = QCoreApplication.instance()
    if existing is not None and not isinstance(existing, QApplication):
        pytest.fail("A QCoreApplication was created before the test-owned QApplication")
    application = existing or QApplication([])
    yield application


@pytest.fixture(autouse=True)
def _answer_forgotten_close_question(monkeypatch):
    """Teardown of a failed test closes the window of a running task, and the program asks about
    it. Without an answer the whole run would wait for ever, so the window closes after a while."""
    module = sys.modules.get("ui_common.application_shutdown")
    if module is None:
        return
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox

    ask = module.ApplicationShutdownBarrier._ask_task_confirmation

    def ask_with_limit(self, descriptions, window):
        def close():
            notice = self._confirmation_notice
            for button in notice.buttons() if notice is not None else ():
                if notice.buttonRole(button) == QMessageBox.ButtonRole.AcceptRole:
                    warnings.warn(f"Nobody answered the close question: {descriptions}", stacklevel=1)
                    button.click()

        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(close)
        timer.start(60_000)
        try:
            return ask(self, descriptions, window)
        finally:
            timer.stop()

    monkeypatch.setattr(module.ApplicationShutdownBarrier, "_ask_task_confirmation", ask_with_limit)


@pytest.fixture
def interface_font(qapp):
    """Give the offscreen platform of Windows a real interface font.

    Without one every glyph is a box: text takes twice its width, so a layout is not
    the layout of the program, and a PDF written by the test holds no text.
    """
    from PySide6.QtGui import QFont, QFontDatabase

    if os.name != "nt" or qapp.platformName() != "offscreen":
        yield
        return
    previous, added = qapp.font(), None
    if "Segoe UI" not in QFontDatabase.families():
        path = Path(os.environ["WINDIR"]) / "Fonts" / "segoeui.ttf"
        added = QFontDatabase.addApplicationFont(str(path))
        assert added >= 0
    qapp.setFont(QFont("Segoe UI", 9))
    yield
    qapp.setFont(previous)
    if added is not None:
        # The next test must not depend on whether this one ran before it.
        QFontDatabase.removeApplicationFont(added)
