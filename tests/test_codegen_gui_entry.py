import io
import logging
import sys
import types

import pytest

from ide_interaction.codegen import gui_entry
from ui_common import qt_application


@pytest.fixture
def injected_settings_manager(monkeypatch):
    from settings_modules.settings_manager import SettingsManager

    manager = object()
    monkeypatch.setattr(SettingsManager, "instance", classmethod(lambda cls: manager))
    return manager


def test_present_codegen_window_requests_foreground():
    calls: list[str] = []

    class DummyWindow:
        def showNormal(self):
            calls.append("showNormal")

        def raise_(self):
            calls.append("raise")

        def activateWindow(self):
            calls.append("activate")

    gui_entry._present_codegen_window(DummyWindow())

    assert calls == ["showNormal", "raise", "activate"]


def test_launch_codegen_gui_registers_instance_after_window_is_shown(monkeypatch, injected_settings_manager):
    calls: list[str] = []

    class DummyApp:
        _instance = None

        def __init__(self, argv):
            DummyApp._instance = self

        @classmethod
        def instance(cls):
            return cls._instance

        def exec(self):
            calls.append("exec")
            return 0

    class DummyWindow:
        def __init__(self, project_json=None, output_dir=None, runtime_instance=None, *, settings_manager):
            assert settings_manager is injected_settings_manager
            calls.append("construct")

        def show(self):
            calls.append("show")

        def showNormal(self):
            calls.append("showNormal")

        def raise_(self):
            calls.append("raise")

        def activateWindow(self):
            calls.append("activate")

    monkeypatch.setattr(qt_application, "create_application", DummyApp)
    qtwidgets = types.ModuleType("PySide6.QtWidgets")
    qtwidgets.QApplication = DummyApp
    monkeypatch.setitem(sys.modules, "PySide6.QtWidgets", qtwidgets)

    codegen_window_module = types.ModuleType("ide_interaction.codegen.gui.codegen_window")
    codegen_window_module.CodegenWindow = DummyWindow
    monkeypatch.setitem(
        sys.modules,
        "ide_interaction.codegen.gui.codegen_window",
        codegen_window_module,
    )

    startup_module = types.ModuleType("ide_interaction.codegen.editor_host.startup")
    startup_module.preload_monaco_qtwebengine_if_requested = lambda logger=None: None
    monkeypatch.setitem(
        sys.modules,
        "ide_interaction.codegen.editor_host.startup",
        startup_module,
    )

    theme_module = types.ModuleType("gui.theme")
    theme_module.configure_platform_darkmode = lambda: None
    theme_module.apply_global_theme = lambda app: None
    theme_module.apply_titlebar_scheme_from_settings = lambda: None
    theme_module.connect_color_scheme_listener = lambda app: None
    monkeypatch.setitem(sys.modules, "gui.theme", theme_module)

    monkeypatch.setattr(
        gui_entry,
        "ensure_current_process_codegen_session",
        lambda: types.SimpleNamespace(
            session_id="session-1",
            context_path="context.json",
            shutdown_request_path="shutdown_request.json",
        ),
    )
    monkeypatch.setattr(gui_entry, "register_codegen_instance", lambda instance: calls.append("register"))
    monkeypatch.setattr(gui_entry, "unregister_codegen_instance", lambda instance: calls.append("unregister"))

    assert gui_entry.launch_codegen_gui() == 0
    assert calls.index("register") > calls.index("show")


def test_launch_codegen_gui_schedules_smoke_autoclose(monkeypatch, injected_settings_manager):
    calls: list[str] = []

    class DummyApp:
        _instance = None

        def __init__(self, argv):
            DummyApp._instance = self

        @classmethod
        def instance(cls):
            return cls._instance

        def exec(self):
            calls.append("exec")
            return 0

    class DummyWindow:
        def __init__(self, project_json=None, output_dir=None, runtime_instance=None, *, settings_manager):
            assert settings_manager is injected_settings_manager
            calls.append("construct")

        def show(self):
            calls.append("show")

        def showNormal(self):
            calls.append("showNormal")

        def raise_(self):
            calls.append("raise")

        def activateWindow(self):
            calls.append("activate")

        def close(self):
            calls.append("close")

    class DummyTimer:
        @staticmethod
        def singleShot(delay_ms, callback):
            calls.append(f"singleShot:{delay_ms}")

    monkeypatch.setattr(qt_application, "create_application", DummyApp)
    qtwidgets = types.ModuleType("PySide6.QtWidgets")
    qtwidgets.QApplication = DummyApp
    monkeypatch.setitem(sys.modules, "PySide6.QtWidgets", qtwidgets)

    qtcore = types.ModuleType("PySide6.QtCore")
    qtcore.QTimer = DummyTimer
    monkeypatch.setitem(sys.modules, "PySide6.QtCore", qtcore)

    codegen_window_module = types.ModuleType("ide_interaction.codegen.gui.codegen_window")
    codegen_window_module.CodegenWindow = DummyWindow
    monkeypatch.setitem(
        sys.modules,
        "ide_interaction.codegen.gui.codegen_window",
        codegen_window_module,
    )

    startup_module = types.ModuleType("ide_interaction.codegen.editor_host.startup")
    startup_module.preload_monaco_qtwebengine_if_requested = lambda logger=None: None
    monkeypatch.setitem(
        sys.modules,
        "ide_interaction.codegen.editor_host.startup",
        startup_module,
    )

    theme_module = types.ModuleType("gui.theme")
    theme_module.configure_platform_darkmode = lambda: None
    theme_module.apply_global_theme = lambda app: None
    theme_module.apply_titlebar_scheme_from_settings = lambda: None
    theme_module.connect_color_scheme_listener = lambda app: None
    monkeypatch.setitem(sys.modules, "gui.theme", theme_module)

    monkeypatch.setattr(
        gui_entry,
        "ensure_current_process_codegen_session",
        lambda: types.SimpleNamespace(
            session_id="session-1",
            context_path="context.json",
            shutdown_request_path="shutdown_request.json",
        ),
    )
    monkeypatch.setattr(gui_entry, "register_codegen_instance", lambda instance: calls.append("register"))
    monkeypatch.setattr(gui_entry, "unregister_codegen_instance", lambda instance: calls.append("unregister"))
    monkeypatch.setenv("SCREPH_CODEGEN_SMOKE_AUTOCLOSE_MS", "250")

    assert gui_entry.launch_codegen_gui() == 0
    assert "singleShot:250" in calls


def test_launch_codegen_gui_preloads_monaco_before_app_and_window(monkeypatch, injected_settings_manager):
    calls: list[str] = []

    class DummyApp:
        _instance = None

        def __init__(self, argv):
            calls.append("app_init")
            DummyApp._instance = self

        @classmethod
        def instance(cls):
            return cls._instance

        def exec(self):
            calls.append("exec")
            return 0

    class DummyWindow:
        def __init__(self, project_json=None, output_dir=None, runtime_instance=None, *, settings_manager):
            assert settings_manager is injected_settings_manager
            calls.append("construct")

        def show(self):
            calls.append("show")

        def showNormal(self):
            calls.append("showNormal")

        def raise_(self):
            calls.append("raise")

        def activateWindow(self):
            calls.append("activate")

    monkeypatch.setattr(qt_application, "create_application", DummyApp)
    qtwidgets = types.ModuleType("PySide6.QtWidgets")
    qtwidgets.QApplication = DummyApp
    monkeypatch.setitem(sys.modules, "PySide6.QtWidgets", qtwidgets)

    codegen_window_module = types.ModuleType("ide_interaction.codegen.gui.codegen_window")
    codegen_window_module.CodegenWindow = DummyWindow
    monkeypatch.setitem(
        sys.modules,
        "ide_interaction.codegen.gui.codegen_window",
        codegen_window_module,
    )

    startup_module = types.ModuleType("ide_interaction.codegen.editor_host.startup")
    startup_module.preload_monaco_qtwebengine_if_requested = lambda logger=None: calls.append("preload")
    monkeypatch.setitem(
        sys.modules,
        "ide_interaction.codegen.editor_host.startup",
        startup_module,
    )

    theme_module = types.ModuleType("gui.theme")
    theme_module.configure_platform_darkmode = lambda: None
    theme_module.apply_global_theme = lambda app: None
    theme_module.apply_titlebar_scheme_from_settings = lambda: None
    theme_module.connect_color_scheme_listener = lambda app: None
    monkeypatch.setitem(sys.modules, "gui.theme", theme_module)

    monkeypatch.setattr(
        gui_entry,
        "ensure_current_process_codegen_session",
        lambda: types.SimpleNamespace(
            session_id="session-1",
            context_path="context.json",
            shutdown_request_path="shutdown_request.json",
        ),
    )
    monkeypatch.setattr(gui_entry, "register_codegen_instance", lambda instance: calls.append("register"))
    monkeypatch.setattr(gui_entry, "unregister_codegen_instance", lambda instance: calls.append("unregister"))

    assert gui_entry.launch_codegen_gui() == 0
    assert calls.index("preload") < calls.index("app_init")
    assert calls.index("preload") < calls.index("construct")


def test_launch_codegen_gui_prints_startup_diagnostics_when_requested(monkeypatch, capsys, injected_settings_manager):
    class DummyApp:
        _instance = None

        def __init__(self, argv):
            DummyApp._instance = self

        @classmethod
        def instance(cls):
            return cls._instance

        def exec(self):
            return 0

    class DummyWindow:
        def __init__(self, project_json=None, output_dir=None, runtime_instance=None, *, settings_manager):
            assert settings_manager is injected_settings_manager

        def show(self):
            pass

        def showNormal(self):
            pass

        def raise_(self):
            pass

        def activateWindow(self):
            pass

        def startup_diagnostics(self):
            return {"editor_type": "MonacoEditorWidget"}

    monkeypatch.setattr(qt_application, "create_application", DummyApp)
    qtwidgets = types.ModuleType("PySide6.QtWidgets")
    qtwidgets.QApplication = DummyApp
    monkeypatch.setitem(sys.modules, "PySide6.QtWidgets", qtwidgets)

    codegen_window_module = types.ModuleType("ide_interaction.codegen.gui.codegen_window")
    codegen_window_module.CodegenWindow = DummyWindow
    monkeypatch.setitem(
        sys.modules,
        "ide_interaction.codegen.gui.codegen_window",
        codegen_window_module,
    )

    startup_module = types.ModuleType("ide_interaction.codegen.editor_host.startup")
    startup_module.preload_monaco_qtwebengine_if_requested = lambda logger=None: None
    monkeypatch.setitem(
        sys.modules,
        "ide_interaction.codegen.editor_host.startup",
        startup_module,
    )

    theme_module = types.ModuleType("gui.theme")
    theme_module.configure_platform_darkmode = lambda: None
    theme_module.apply_global_theme = lambda app: None
    theme_module.apply_titlebar_scheme_from_settings = lambda: None
    theme_module.connect_color_scheme_listener = lambda app: None
    monkeypatch.setitem(sys.modules, "gui.theme", theme_module)

    monkeypatch.setattr(
        gui_entry,
        "ensure_current_process_codegen_session",
        lambda: types.SimpleNamespace(
            session_id="session-1",
            context_path="context.json",
            shutdown_request_path="shutdown_request.json",
        ),
    )
    monkeypatch.setattr(gui_entry, "register_codegen_instance", lambda instance: None)
    monkeypatch.setattr(gui_entry, "unregister_codegen_instance", lambda instance: None)
    monkeypatch.setenv("SCREPH_CODEGEN_STARTUP_DIAGNOSTICS_STDOUT", "1")

    assert gui_entry.launch_codegen_gui() == 0
    captured = capsys.readouterr()
    assert '"editor_type": "MonacoEditorWidget"' in captured.out


def test_missing_editor_build_is_explained_and_ends_the_process(
    monkeypatch, injected_settings_manager, qt_application
):
    from PySide6.QtWidgets import QMessageBox

    from ide_interaction.codegen.editor_host.monaco_widget import MonacoBuildMissingError

    shown = []

    def missing_build(**_kwargs):
        raise MonacoBuildMissingError

    monkeypatch.setattr(QMessageBox, "exec", lambda box: shown.append(box.text()))
    for name, members in {
        "ide_interaction.codegen.gui.codegen_window": {"CodegenWindow": missing_build},
        "ide_interaction.codegen.editor_host.startup": {
            "preload_monaco_qtwebengine_if_requested": lambda logger=None: None},
        "gui.theme": {"configure_platform_darkmode": lambda: None},
    }.items():
        module = types.ModuleType(name)
        vars(module).update(members)
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(
        gui_entry, "ensure_current_process_codegen_session",
        lambda: types.SimpleNamespace(session_id="session-1", context_path="context.json",
                                      shutdown_request_path="shutdown_request.json"),
    )
    monkeypatch.setattr(gui_entry, "register_codegen_instance",
                        lambda instance: pytest.fail("registered a window that does not exist"))

    assert gui_entry.launch_codegen_gui() == 1
    assert len(shown) == 1 and "npm run build" in shown[0]

    # An automatic smoke run has nobody to close the message.
    monkeypatch.setenv("SCREPH_CODEGEN_SMOKE_AUTOCLOSE_MS", "10")
    assert gui_entry.launch_codegen_gui() == 1
    assert len(shown) == 1


def test_install_terminal_log_handler_marks_preserved_handler(monkeypatch):
    root_logger = logging.getLogger()
    original_handlers = list(root_logger.handlers)
    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)

    stream = io.StringIO()
    monkeypatch.setattr(gui_entry, "_resolve_terminal_log_stream", lambda: stream)

    try:
        gui_entry._install_terminal_log_handler()

        assert len(root_logger.handlers) == 1
        handler = root_logger.handlers[0]
        assert getattr(handler, "_screph_preserve_on_setup", False) is True
        assert getattr(handler, gui_entry._TERMINAL_LOG_HANDLER_FLAG, False) is True
    finally:
        for handler in list(root_logger.handlers):
            root_logger.removeHandler(handler)
        for handler in original_handlers:
            root_logger.addHandler(handler)


def test_configure_codegen_startup_logging_uses_settings_service_when_unconfigured(
    monkeypatch,
):
    root_logger = logging.getLogger()
    original_handlers = list(root_logger.handlers)
    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)

    calls: list[tuple[str, object]] = []

    settings_module = types.ModuleType("settings_modules.settings_manager")

    class DummySettingsManager:
        @staticmethod
        def instance():
            calls.append(("settings_manager.instance", None))
            return object()

    settings_module.SettingsManager = DummySettingsManager
    monkeypatch.setitem(
        sys.modules,
        "settings_modules.settings_manager",
        settings_module,
    )

    logging_service_module = types.ModuleType(
        "settings_modules.logging_settings_service"
    )

    class DummyLoggingSettingsService:
        def __init__(self, settings_manager):
            calls.append(("logging_service.init", settings_manager))

        def configure_startup(self, *, mode, verbose, explicit_log_file):
            calls.append(
                (
                    "logging_service.configure_startup",
                    (mode, verbose, explicit_log_file),
                )
            )
            return object()

    logging_service_module.LoggingSettingsService = DummyLoggingSettingsService
    monkeypatch.setitem(
        sys.modules,
        "settings_modules.logging_settings_service",
        logging_service_module,
    )
    monkeypatch.setattr(
        gui_entry,
        "_install_terminal_log_handler",
        lambda: calls.append(("install_terminal_handler", None)),
    )

    try:
        gui_entry._configure_codegen_startup_logging()
    finally:
        for handler in list(root_logger.handlers):
            root_logger.removeHandler(handler)
        for handler in original_handlers:
            root_logger.addHandler(handler)

    assert calls[0][0] == "install_terminal_handler"
    assert ("settings_manager.instance", None) in calls
    assert ("logging_service.configure_startup", ("dev", False, None)) in calls
