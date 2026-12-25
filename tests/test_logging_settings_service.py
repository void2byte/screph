import json
import logging

from settings_core.issues import get_settings_issue_reporter
from settings_modules.logging_settings_service import (
    LoggingSettingsPayload,
    LoggingSettingsService,
)
from settings_modules.settings_manager import SettingsManager


def test_logging_settings_service_requires_injected_manager():
    reporter = get_settings_issue_reporter()
    reporter.clear()

    try:
        try:
            LoggingSettingsService(None)
        except ValueError as exc:
            assert "LoggingSettingsService requires an injected settings_manager" in str(
                exc
            )
        else:
            raise AssertionError("LoggingSettingsService accepted missing backend")

        assert any(
            issue.owner == "LoggingSettingsService"
            and issue.reason == "settings_backend_missing"
            for issue in reporter.issues()
        )
    finally:
        reporter.clear()


def test_logging_settings_service_persists_and_applies_runtime(
    monkeypatch,
    tmp_path,
):
    settings_path = tmp_path / "settings.json"
    manager = SettingsManager(settings_file=str(settings_path))
    service = LoggingSettingsService(manager)
    payload = LoggingSettingsPayload(
        root_level="ERROR",
        log_to_file=False,
        console_enabled=True,
        module_flags={
            key: True for key in service.active_module_flag_keys()
        },
        module_levels={"codegen": "WARNING"},
        crash_reports={
            "enabled": False,
            "native_enabled": False,
            "all_threads": True,
            "session_log_enabled": True,
            "keep_reports": 7,
            "offer_send_on_startup": False,
            "last_prompted_session_id": "abc",
        },
    )
    payload.module_flags["CORE_LOGGING"] = False

    captured = {}

    def fake_setup_logging(*, log_level, log_file=None, clear_log=False, show_console=None):
        captured["log_level"] = log_level
        captured["log_file"] = log_file
        captured["clear_log"] = clear_log
        captured["show_console"] = show_console

    monkeypatch.setattr(
        "logging_config.setup_logging",
        fake_setup_logging,
    )

    service.save_payload(payload)
    service.apply_runtime(payload)

    saved = json.loads(settings_path.read_text(encoding="utf-8"))
    assert saved["logging"]["level"] == "ERROR"
    assert saved["logging"]["console_enabled"] is True
    assert saved["logging"]["module_flags"]["CORE_LOGGING"] is False
    assert saved["logging"]["module_levels"]["codegen"] == "WARNING"
    assert saved["logging"]["crash_reports"]["keep_reports"] == 7
    assert captured == {
        "log_level": logging.ERROR,
        "log_file": None,
        "clear_log": False,
        "show_console": None,
    }


def test_logging_module_flags_survive_settings_manager_restart(tmp_path):
    settings_path = tmp_path / "settings.json"
    manager = SettingsManager(settings_file=str(settings_path))
    service = LoggingSettingsService(manager)
    initial = service.load_effective()
    flags = dict(initial.module_flags)
    flags.update(
        {
            "CANVAS_LOGGING": True,
            "SEQUENCE_LOGGING": False,
            "TIMELINE_LOGGING": True,
        }
    )
    service.save_payload(
        LoggingSettingsPayload(
            root_level=initial.root_level,
            log_to_file=initial.log_to_file,
            module_flags=flags,
            module_levels=initial.module_levels,
            crash_reports=initial.crash_reports,
        )
    )

    restarted_service = LoggingSettingsService(
        SettingsManager(settings_file=str(settings_path))
    )
    restarted = restarted_service.load_effective()

    assert restarted.module_flags["CANVAS_LOGGING"] is True
    assert restarted.module_flags["SEQUENCE_LOGGING"] is False
    assert restarted.module_flags["TIMELINE_LOGGING"] is True


def test_logging_settings_service_loads_effective_defaults(tmp_path):
    manager = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    service = LoggingSettingsService(
        manager,
        codegen_enabled=False,
        log_to_file_default=True,
    )

    payload = service.load_effective(root_level_default="WARNING")

    assert payload.root_level == "INFO"
    assert payload.log_to_file is False
    assert payload.console_enabled is False
    assert "CODEGEN_LOGGING" not in payload.module_flags
    assert payload.module_flags["CANVAS_LOGGING"] is False
    assert payload.module_flags["SEQUENCE_LOGGING"] is True


def test_logging_settings_service_does_not_reset_hidden_crash_state(tmp_path):
    settings_path = tmp_path / "settings.json"
    manager = SettingsManager(settings_file=str(settings_path))
    manager.set_setting(
        "logging.crash_reports.last_prompted_session_id",
        "keep-me",
    )
    service = LoggingSettingsService(manager)

    service.save_payload(
        LoggingSettingsPayload(
            root_level="INFO",
            log_to_file=False,
            module_flags={},
            crash_reports={"enabled": True},
        )
    )

    saved = json.loads(settings_path.read_text(encoding="utf-8"))
    assert (
        saved["logging"]["crash_reports"]["last_prompted_session_id"]
        == "keep-me"
    )


def test_logging_settings_service_configures_startup_from_effective_settings(
    monkeypatch,
    tmp_path,
):
    settings_path = tmp_path / "settings.json"
    manager = SettingsManager(settings_file=str(settings_path))
    manager.set_setting("logging.level", "ERROR")
    manager.set_setting("logging.to_file", True)
    service = LoggingSettingsService(manager)
    log_path = tmp_path / "startup.log"
    captured = {}

    def fake_setup_logging(*, log_level, log_file=None, clear_log=False, show_console=None):
        captured["log_level"] = log_level
        captured["log_file"] = log_file
        captured["clear_log"] = clear_log
        captured["show_console"] = show_console

    monkeypatch.setattr("logging_config.setup_logging", fake_setup_logging)

    result = service.configure_startup(
        mode="dev",
        verbose=False,
        explicit_log_file=str(log_path),
    )

    assert result.settings_manager is manager
    assert result.log_file == str(log_path)
    assert result.clear_log is False
    assert result.payload.root_level == "ERROR"
    assert captured == {
        "log_level": logging.ERROR,
        "log_file": str(log_path),
        "clear_log": False,
        "show_console": None,
    }


def test_logging_settings_service_verbose_overrides_startup_level(
    monkeypatch,
    tmp_path,
):
    manager = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    manager.set_setting("logging.level", "ERROR")
    service = LoggingSettingsService(manager)
    captured = {}

    def fake_setup_logging(*, log_level, log_file=None, clear_log=False, show_console=None):
        captured["log_level"] = log_level
        captured["log_file"] = log_file
        captured["clear_log"] = clear_log
        captured["show_console"] = show_console

    monkeypatch.setattr("logging_config.setup_logging", fake_setup_logging)

    result = service.configure_startup(mode="prod", verbose=True)

    assert result.payload.root_level == "DEBUG"
    assert captured["log_level"] == logging.DEBUG


def test_logging_settings_service_startup_uses_default_log_file(
    monkeypatch,
    tmp_path,
):
    manager = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    manager.set_setting("logging.to_file", True)
    service = LoggingSettingsService(manager)
    log_path = tmp_path / "default.log"
    captured = {}

    def fake_setup_logging(*, log_level, log_file=None, clear_log=False, show_console=None):
        captured["log_level"] = log_level
        captured["log_file"] = log_file
        captured["clear_log"] = clear_log
        captured["show_console"] = show_console

    monkeypatch.setattr(
        "settings_modules.logging_settings_service.get_default_log_file_path",
        lambda: log_path,
    )
    monkeypatch.setattr("logging_config.setup_logging", fake_setup_logging)

    result = service.configure_startup(mode="dev", verbose=False)

    assert result.log_file == str(log_path)
    assert result.clear_log is True
    assert captured["log_file"] == str(log_path)
    assert captured["clear_log"] is True


def test_logging_settings_service_packaged_default_enables_log_file(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setattr(
        "settings_modules.settings_manager.is_packaged_runtime",
        lambda **kwargs: True,
    )
    settings_path = tmp_path / "settings.json"
    manager = SettingsManager(settings_file=str(settings_path))
    service = LoggingSettingsService(manager)
    log_path = tmp_path / "packaged-default.log"
    captured = {}

    def fake_setup_logging(*, log_level, log_file=None, clear_log=False, show_console=None):
        captured["log_level"] = log_level
        captured["log_file"] = log_file
        captured["clear_log"] = clear_log
        captured["show_console"] = show_console

    monkeypatch.setattr(
        "settings_modules.logging_settings_service.get_default_log_file_path",
        lambda: log_path,
    )
    monkeypatch.setattr("logging_config.setup_logging", fake_setup_logging)

    result = service.configure_startup(mode="prod", verbose=False)

    assert result.payload.log_to_file is True
    assert result.log_file == str(log_path)
    assert result.clear_log is True
    assert captured["log_level"] == logging.INFO
    assert captured["log_file"] == str(log_path)
    assert captured["clear_log"] is True


def test_packaged_settings_manager_persists_log_to_file_default(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setattr(
        "settings_modules.settings_manager.is_packaged_runtime",
        lambda **kwargs: True,
    )
    settings_path = tmp_path / "settings.json"

    manager = SettingsManager(settings_file=str(settings_path))

    assert manager.get_setting("logging.to_file", False, expected_type=bool) is True


def test_packaged_console_setting_applies_immediately_and_survives_restart(
    monkeypatch, tmp_path
):
    settings_path = tmp_path / "settings.json"
    manager = SettingsManager(settings_file=str(settings_path))
    service = LoggingSettingsService(manager)
    payload = service.load_effective()
    assert payload.console_enabled is False

    enabled = LoggingSettingsPayload(
        root_level=payload.root_level,
        log_to_file=payload.log_to_file,
        console_enabled=True,
        module_flags=payload.module_flags,
        module_levels=payload.module_levels,
        crash_reports=payload.crash_reports,
    )
    captured = []
    monkeypatch.setattr(
        "settings_modules.logging_settings_service.is_packaged_runtime",
        lambda **_kwargs: True,
    )
    monkeypatch.setattr(
        "logging_config.setup_logging",
        lambda **kwargs: captured.append(kwargs),
    )

    service.save_payload(enabled)
    service.apply_runtime(enabled)
    restarted = LoggingSettingsService(
        SettingsManager(settings_file=str(settings_path))
    ).load_effective()

    assert restarted.console_enabled is True
    assert captured[0]["show_console"] is True
    assert captured[0]["log_file"] is None
