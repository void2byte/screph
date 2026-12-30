import logging
from types import SimpleNamespace

from runtime.startup import diagnostics
from settings_modules.logging_settings_service import StartupLoggingResult


def test_configure_startup_logging_uses_logging_settings_service(
    monkeypatch,
):
    manager = object()
    captured = {}

    class FakeSettingsManager:
        @staticmethod
        def instance():
            return manager

    class FakeLoggingSettingsService:
        def __init__(self, settings_manager):
            captured["manager"] = settings_manager

        def configure_startup(self, *, mode, verbose, explicit_log_file):
            captured["mode"] = mode
            captured["verbose"] = verbose
            captured["explicit_log_file"] = explicit_log_file
            return StartupLoggingResult(
                settings_manager=manager,
                payload=None,
                log_file="app.log",
                clear_log=False,
            )

    monkeypatch.setattr(
        "settings_modules.settings_manager.SettingsManager",
        FakeSettingsManager,
    )
    monkeypatch.setattr(
        "settings_modules.logging_settings_service.LoggingSettingsService",
        FakeLoggingSettingsService,
    )

    settings_manager, log_file = diagnostics.configure_startup_logging(
        SimpleNamespace(mode="prod", verbose=True, log_file="app.log")
    )

    assert settings_manager is manager
    assert log_file == "app.log"
    assert captured == {
        "manager": manager,
        "mode": "prod",
        "verbose": True,
        "explicit_log_file": "app.log",
    }


def test_configure_startup_logging_fallback_reports_issue(monkeypatch):
    captured_report = []
    captured_setup = {}

    class BrokenSettingsManager:
        @staticmethod
        def instance():
            raise RuntimeError("settings unavailable")

    def fake_setup_logging(*, log_level, log_file=None, clear_log=False):
        captured_setup["log_level"] = log_level
        captured_setup["log_file"] = log_file
        captured_setup["clear_log"] = clear_log

    monkeypatch.setattr(
        "settings_modules.settings_manager.SettingsManager",
        BrokenSettingsManager,
    )
    monkeypatch.setattr(
        diagnostics,
        "report_settings_default_fallback",
        lambda **kwargs: captured_report.append(kwargs),
    )
    monkeypatch.setattr("logging_config.setup_logging", fake_setup_logging)

    settings_manager, log_file = diagnostics.configure_startup_logging(
        SimpleNamespace(mode="prod", verbose=False, log_file=None)
    )

    assert settings_manager is None
    assert log_file is None
    assert captured_report[0]["key"] == "logging.startup_settings"
    assert captured_setup == {
        "log_level": logging.WARNING,
        "log_file": None,
        "clear_log": False,
    }


def test_record_critical_startup_exception_reports_handled_exception(monkeypatch):
    captured = {}
    exc = RuntimeError("startup failed")

    def fake_report_handled_exception(kind, error, *, context=None):
        captured["kind"] = kind
        captured["error"] = error
        captured["context"] = dict(context or {})

    monkeypatch.setattr(diagnostics, "report_handled_exception", fake_report_handled_exception)

    diagnostics.record_critical_startup_exception("main.critical_exception", exc)

    assert captured["kind"] == "main.critical_exception"
    assert captured["error"] is exc
    assert captured["context"]["phase"] == "main"
    assert captured["context"]["executable"]
