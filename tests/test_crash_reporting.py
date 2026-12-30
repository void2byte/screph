import json
import logging
import os
import sys
import zipfile
from pathlib import Path

import pytest

import utils.crash_reporting as crash_reporting
import settings_modules.settings_manager as settings_manager_module
from settings_modules.settings_manager import SettingsManager
from utils.crash_reporting import (
    CrashReportManager,
    CrashReportSettings,
    SavedCrashReport,
    build_diagnostics_bundle_for_report,
    get_diagnostics_manifest,
    get_latest_saved_crash_report,
    is_actionable_saved_crash_report,
    register_exception_logger,
    remember_prompted_saved_crash_report,
    shutdown_crash_reporting,
    startup_crash_report_action,
)


@pytest.fixture(autouse=True)
def _isolate_settings_manager(monkeypatch, tmp_path):
    """Keep singleton-backed settings writes inside this test's temp directory."""

    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(
        settings_manager_module,
        "DEFAULT_SETTINGS_PATH",
        os.fspath(tmp_path / "settings.json"),
    )
    monkeypatch.setattr(SettingsManager, "_instance", None)
    monkeypatch.delenv(crash_reporting.DETAILED_DIAGNOSTICS_ENV, raising=False)


class _SettingsStub:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value


def _build_saved_report(
    tmp_path: Path,
    *,
    state: str,
    has_exception_details: bool,
    has_faulthandler_log: bool,
) -> SavedCrashReport:
    return SavedCrashReport(
        report_dir=tmp_path / "report",
        session_id="session-1",
        state=state,
        updated_at="2026-04-09T00:00:00Z",
        exception_type="RuntimeError" if has_exception_details else "",
        exception_message="boom" if has_exception_details else "",
        has_exception_details=has_exception_details,
        has_faulthandler_log=has_faulthandler_log,
        is_current_session=False,
    )


def test_crash_report_manager_removes_clean_session(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    manager = CrashReportManager(
        CrashReportSettings(
            native_enabled=False,
            session_log_enabled=False,
            keep_reports=3,
        ),
        app_version="test",
    )

    assert manager.start() is True
    report_dir = manager.report_dir

    manager.shutdown(exit_code=0)

    assert not report_dir.exists()


def test_crash_report_manager_persists_nonzero_exit(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    manager = CrashReportManager(
        CrashReportSettings(native_enabled=False, session_log_enabled=False),
        app_version="test",
    )

    assert manager.start() is True
    manager.shutdown(exit_code=1)

    assert manager.report_dir.exists()
    payload = json.loads(manager.session_json_path.read_text(encoding="utf-8"))
    assert payload["state"] == "failed_exit"
    assert payload["exit_code"] == 1


def test_crash_report_uses_diagnostics_safe_platform_description(monkeypatch, tmp_path):
    monkeypatch.setattr(crash_reporting, "platform_description", lambda: "Windows-10.0.26200-SP0")
    manager = CrashReportManager(CrashReportSettings(native_enabled=False, session_log_enabled=False))

    assert manager.start() is True
    payload = json.loads(manager.session_json_path.read_text(encoding="utf-8"))
    manager.shutdown()

    assert payload["platform"] == "Windows-10.0.26200-SP0"


def test_crash_report_manager_persists_exception_and_bundle(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    manager = CrashReportManager(
        CrashReportSettings(
            native_enabled=False,
            session_log_enabled=False,
            keep_reports=3,
        ),
        app_version="test",
    )

    assert manager.start() is True

    try:
        raise RuntimeError("boom")
    except RuntimeError:
        exc_type, exc_value, exc_traceback = sys.exc_info()
        manager.record_unhandled_exception(
            "sys.excepthook",
            exc_type,
            exc_value,
            exc_traceback,
            thread_name="main",
        )

    bundle_path = manager.build_diagnostics_bundle()
    session_payload = json.loads(manager.session_json_path.read_text(encoding="utf-8"))

    assert bundle_path.exists()
    with zipfile.ZipFile(bundle_path) as archive:
        report_payload = json.loads(
            archive.read("diagnostics_report.json").decode("utf-8")
        )
    assert report_payload["json_role"] == "diagnostics_report"
    assert report_payload["schema_version_semver"] == "0.1.0"
    assert report_payload["diagnostics_kind"] == "current_crash_session"
    assert any(
        item["ref"] == "current_session/session.json"
        for item in report_payload["files"]
    )
    assert manager.exception_json_path.exists()
    assert session_payload["state"] == "python_exception"
    assert session_payload["started_at"]

    manager.shutdown(exit_code=1)

    assert manager.report_dir.exists()


def test_diagnostics_manifest_lists_session_and_log_files(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    manager = CrashReportManager(
        CrashReportSettings(
            native_enabled=False,
            session_log_enabled=False,
            keep_reports=3,
        ),
        app_version="test",
    )

    assert manager.start() is True

    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    app_log = logs_dir / "app.log"
    app_log.write_text("hello", encoding="utf-8")

    manifest = manager.get_diagnostics_manifest()

    assert any(entry.archive_path == "current_session/session.json" for entry in manifest)
    assert any(entry.archive_path == "logs/app.log" for entry in manifest)

    manager.shutdown(exit_code=0)

    assert get_diagnostics_manifest() == []


def test_latest_saved_crash_report_skips_current_session(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    shutdown_crash_reporting(exit_code=0)
    crash_dir = tmp_path / "logs" / "crash_reports" / "old_session"
    crash_dir.mkdir(parents=True, exist_ok=True)
    (crash_dir / "session.json").write_text(
        json.dumps(
            {
                "session_id": "old_session",
                "state": "python_exception",
                "updated_at": "2026-04-01T01:02:03Z",
                "last_exception": {
                    "exception_type": "RuntimeError",
                    "message": "boom",
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    manager = CrashReportManager(
        CrashReportSettings(
            native_enabled=False,
            session_log_enabled=False,
            keep_reports=3,
        ),
        app_version="test",
    )

    assert manager.start() is True
    crash_reporting._CONTROLLER.install_manager(manager)

    saved_report = get_latest_saved_crash_report()

    assert saved_report is not None
    assert saved_report.session_id == "old_session"
    assert saved_report.exception_message == "boom"
    assert saved_report.is_current_session is False

    bundle_path = build_diagnostics_bundle_for_report(saved_report.report_dir)

    assert bundle_path is not None
    assert bundle_path.exists()
    with zipfile.ZipFile(bundle_path) as archive:
        report_payload = json.loads(
            archive.read("diagnostics_report.json").decode("utf-8")
        )
    assert report_payload["json_role"] == "diagnostics_report"
    assert report_payload["diagnostics_kind"] == "saved_crash_report"

    shutdown_crash_reporting(exit_code=0)


def test_saved_crash_report_prompt_can_be_remembered(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    SettingsManager._instance = None
    settings_manager = SettingsManager.instance()
    settings_manager.set_setting("logging.crash_reports.enabled", True)
    settings_manager.set_setting("logging.crash_reports.offer_send_on_startup", True)
    settings_manager.set_setting("logging.crash_reports.last_prompted_session_id", "")

    class _Report:
        session_id = "session-42"
        has_exception_details = True
        has_faulthandler_log = False
        state = "python_exception"

    assert startup_crash_report_action(settings_manager, _Report()) == "offer_detailed"

    remember_prompted_saved_crash_report(settings_manager, _Report())
    settings_manager.flush_pending_save()

    assert startup_crash_report_action(settings_manager, _Report()) == "none"


def test_register_exception_logger_installs_shared_hook_and_restores():
    import utils.crash_reporting as crash_reporting

    shutdown_crash_reporting(exit_code=0)
    original_hook = sys.excepthook

    register_exception_logger("tests.crash_reporting")

    try:
        assert sys.excepthook == crash_reporting._CONTROLLER._handle_sys_exception
    finally:
        shutdown_crash_reporting(exit_code=0)

    assert sys.excepthook is original_hook


def test_crash_hooks_keep_one_observer_and_log_once(caplog):
    controller = crash_reporting._CrashHooksController()
    primary = logging.getLogger("tests.crash.primary")
    secondary = logging.getLogger("tests.crash.secondary")

    with caplog.at_level(logging.CRITICAL):
        controller.register_logger(primary)
        controller.register_logger(secondary)
        try:
            raise RuntimeError("single crash")
        except RuntimeError:
            exc_type, exc_value, exc_traceback = sys.exc_info()
            controller._log_to_observer(
                "test",
                exc_type,
                exc_value,
                exc_traceback,
            )
    controller.shutdown()

    matching = [record for record in caplog.records if "single crash" in record.getMessage()]
    assert len(matching) == 1
    assert controller._observer is None


def test_should_not_offer_startup_prompt_for_ambiguous_running_report(tmp_path):
    settings = _SettingsStub(
        {
            "logging.crash_reports.enabled": True,
            "logging.crash_reports.offer_send_on_startup": True,
            "logging.crash_reports.last_prompted_session_id": "",
        }
    )
    report = _build_saved_report(
        tmp_path,
        state="running",
        has_exception_details=False,
        has_faulthandler_log=False,
    )

    assert is_actionable_saved_crash_report(report) is False
    assert startup_crash_report_action(settings, report) == "none"


def test_should_offer_startup_prompt_for_actionable_python_exception_report(tmp_path):
    settings = _SettingsStub(
        {
            "logging.crash_reports.enabled": True,
            "logging.crash_reports.offer_send_on_startup": True,
            "logging.crash_reports.last_prompted_session_id": "",
        }
    )
    report = _build_saved_report(
        tmp_path,
        state="python_exception",
        has_exception_details=True,
        has_faulthandler_log=False,
    )

    assert is_actionable_saved_crash_report(report) is True
    assert startup_crash_report_action(settings, report) == "offer_detailed"


@pytest.mark.parametrize(
    ("values", "detailed_active", "expected"),
    [
        # First crash with the detailed level off: one combined offer.
        ({}, False, "offer_detailed"),
        # The user already records details and wants to be asked.
        ({}, True, "ask_send"),
        # A standing choice to send needs no question, whatever the level.
        ({"logging.crash_reports.auto_send": True}, False, "auto_send"),
        ({"logging.crash_reports.auto_send": True,
          "logging.crash_reports.offer_send_on_startup": False}, True, "auto_send"),
        ({"logging.crash_reports.offer_send_on_startup": False}, False, "none"),
        ({"logging.crash_reports.enabled": False,
          "logging.crash_reports.auto_send": True}, True, "none"),
        # The same report is never offered twice.
        ({"logging.crash_reports.last_prompted_session_id": "session-1",
          "logging.crash_reports.auto_send": True}, False, "none"),
    ],
)
def test_startup_action_combines_detailed_offer_and_send_question(
    tmp_path, values, detailed_active, expected
):
    report = _build_saved_report(
        tmp_path, state="python_exception", has_exception_details=True,
        has_faulthandler_log=False,
    )
    detailed = crash_reporting.DetailedDiagnosticsState(detailed_active, "setting")

    action = startup_crash_report_action(_SettingsStub(values), report, detailed=detailed)

    assert action == expected


@pytest.mark.parametrize(
    ("env", "preference", "debug_run", "expected"),
    [
        (None, False, False, (False, "setting")),
        (None, True, False, (True, "setting")),
        (None, False, True, (True, "debug_run")),
        ("1", False, False, (True, "environment")),
        ("off", True, True, (False, "environment")),
        ("unexpected", True, False, (True, "setting")),
    ],
)
def test_detailed_level_resolution_order(env, preference, debug_run, expected):
    environ = {} if env is None else {crash_reporting.DETAILED_DIAGNOSTICS_ENV: env}

    state = crash_reporting.resolve_detailed_diagnostics(
        preference, debug_run=debug_run, environ=environ
    )

    assert (state.active, state.source) == expected
    assert state.user_controllable is (expected[1] == "setting")


def test_minimal_level_detects_a_crash_without_per_event_writes(monkeypatch, tmp_path):
    monkeypatch.delenv(crash_reporting.DETAILED_DIAGNOSTICS_ENV, raising=False)
    manager = CrashReportManager(
        CrashReportSettings(native_enabled=False, session_log_enabled=False)
    )
    assert manager.start() is True
    try:
        assert manager.detailed_diagnostics == crash_reporting.DetailedDiagnosticsState(False)
        assert not (manager.report_dir / "breadcrumbs.jsonl").exists()
        assert not (manager.report_dir / "runtime_state.json").exists()
        session = json.loads(manager.session_json_path.read_text("utf-8"))
        # A crash now leaves this marker: the next start finds no clean exit.
        assert session["state"] == "running"
        assert session["detailed_diagnostics"] == {"active": False, "source": "setting"}

        state = manager.set_detailed_preference(True)

        assert state.active and state.source == "setting"
        session = json.loads(manager.session_json_path.read_text("utf-8"))
        assert session["state"] == "running"
        assert session["detailed_diagnostics"]["active"] is True
        # An exception is evidence at either level.
        manager.record_handled_exception("test.minimal", RuntimeError("probe"))
        assert (manager.report_dir / "handled_exceptions.jsonl").exists()
    finally:
        manager.shutdown(exit_code=0)


def test_environment_override_wins_over_runtime_preference(monkeypatch, tmp_path):
    monkeypatch.setenv(crash_reporting.DETAILED_DIAGNOSTICS_ENV, "1")
    manager = CrashReportManager(
        CrashReportSettings(native_enabled=False, session_log_enabled=False)
    )
    assert manager.start() is True
    try:
        assert (manager.report_dir / "breadcrumbs.jsonl").exists()
        assert manager.set_detailed_preference(False) == (
            crash_reporting.DetailedDiagnosticsState(True, "environment")
        )
    finally:
        manager.shutdown(exit_code=0)


@pytest.mark.parametrize(
    ("choice", "detailed", "auto_send"),
    [
        ("enable_auto_send", True, True),
        ("enable_ask", True, False),
        ("decline", False, False),
    ],
)
def test_detailed_offer_choice_is_one_settings_commit(monkeypatch, tmp_path, choice, detailed, auto_send):
    monkeypatch.delenv(crash_reporting.DETAILED_DIAGNOSTICS_ENV, raising=False)
    manager = SettingsManager(str(tmp_path / "settings.json"))
    saves = []
    original_save = manager._settings_service.store.save
    monkeypatch.setattr(
        manager._settings_service.store, "save",
        lambda *args, **kwargs: saves.append(1) or original_save(*args, **kwargs),
    )

    state = crash_reporting.remember_detailed_diagnostics_choice(manager, choice)

    assert state.active is detailed
    assert manager.get_setting("logging.crash_reports.detailed_enabled") is detailed
    assert manager.get_setting("logging.crash_reports.auto_send") is auto_send
    assert len(saves) == (1 if detailed else 0)
    reread = SettingsManager(str(tmp_path / "settings.json"))
    assert reread.get_setting("logging.crash_reports.detailed_enabled") is detailed


def test_record_handled_exception_persists_into_crash_report(tmp_path, monkeypatch):
    reports_dir = tmp_path / "crash_reports"
    monkeypatch.setattr("utils.crash_reporting.get_crash_reports_dir", lambda: reports_dir)

    manager = CrashReportManager(CrashReportSettings(enabled=True, native_enabled=False))
    assert manager.start() is True

    manager.record_handled_exception(
        "startup.callback",
        RuntimeError("boom"),
        context={"callback": "startup_crash_report_prompt"},
    )
    manager.shutdown(exit_code=0)

    handled_path = manager.handled_exceptions_path
    assert handled_path.exists() is True
    text = handled_path.read_text(encoding="utf-8")
    assert "startup.callback" in text
    assert "boom" in text
    assert "startup_crash_report_prompt" in text

    saved_report = crash_reporting._build_saved_crash_report(manager.report_dir)
    assert saved_report.state == "handled_exception"
    assert saved_report.exception_type == "RuntimeError"
    assert saved_report.exception_message == "boom"
    assert is_actionable_saved_crash_report(saved_report) is True


def test_screen_selector_import_failure_is_reraised_for_crash_reporting():
    source = Path("screen_selector/selector/app.py").read_text(encoding="utf-8")
    import_handler = source.split("except ImportError as e:", 1)[1].split(
        "_main_window_instance", 1
    )[0]

    assert "raise" in import_handler
    assert "sys.exit" not in import_handler
    assert "register_exception_logger" not in source


def test_crash_session_identity_start_and_shutdown_are_owned(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    settings = CrashReportSettings(native_enabled=False)
    first, second = CrashReportManager(settings), CrashReportManager(settings)
    assert first.session_id != second.session_id
    assert first.start()
    handler = first._session_handler
    assert first.start() and first._session_handler is handler
    first.shutdown()
    assert handler not in logging.getLogger().handlers
    first.record_handled_exception("late", RuntimeError("after shutdown"))
    first.shutdown()
    assert not first.report_dir.exists()
    with pytest.raises(RuntimeError, match="closed"):
        first.start()


def test_replaced_native_logger_is_not_disabled_by_previous_session(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    files, disabled = [], []
    monkeypatch.setattr(crash_reporting.faulthandler, "enable", lambda **kwargs: files.append(kwargs["file"]))
    monkeypatch.setattr(crash_reporting.faulthandler, "disable", lambda: disabled.append(True))
    first, second = [CrashReportManager(CrashReportSettings(session_log_enabled=False)) for _ in range(2)]
    try:
        first.start()
        second.start()
        assert files[0].closed and not files[1].closed
        first.shutdown()
        assert disabled == [] and not files[1].closed
        second.shutdown()
        assert disabled == [True] and files[1].closed
    finally:
        first.shutdown()
        second.shutdown()


def test_crash_json_failure_keeps_previous_report_and_concurrent_appends(monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    manager = CrashReportManager(CrashReportSettings(native_enabled=False, session_log_enabled=False))
    manager.start()
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda index: manager.record_handled_exception("worker", RuntimeError(str(index))), range(12)))
        lines = manager.handled_exceptions_path.read_text("utf-8").splitlines()
        assert sorted(int(json.loads(line)["message"]) for line in lines) == list(range(12))
        previous = manager.session_json_path.read_bytes()
        with monkeypatch.context() as patch:
            def fail(*_args, **_kwargs):
                raise OSError("replace failed")
            patch.setattr("utils.file_publication.os.replace", fail)
            with pytest.raises(OSError, match="replace failed"):
                manager._write_session_payload("python_exception")
        assert manager.session_json_path.read_bytes() == previous
        assert not list(manager.report_dir.glob("*.tmp"))
    finally:
        manager.shutdown()


def test_bundle_failure_preserves_old_zip_and_snapshot_size_is_accurate(monkeypatch, tmp_path):
    source = tmp_path / "session.log"
    source.write_bytes(b"prefix")
    target = tmp_path / "report.zip"
    target.write_bytes(b"previous report")
    entry = crash_reporting.DiagnosticsBundleEntry(str(source), "session.log", 1)
    with monkeypatch.context() as patch:
        def fail(*_args, **_kwargs):
            raise OSError("write failed")
        patch.setattr(crash_reporting, "_write_manifest_to_archive", fail)
        with pytest.raises(OSError, match="write failed"):
            crash_reporting._publish_diagnostics_bundle([entry], target, diagnostics_kind="test")
    assert target.read_bytes() == b"previous report" and not list(tmp_path.glob("*.tmp"))
    crash_reporting._publish_diagnostics_bundle([entry], target, diagnostics_kind="test")
    with zipfile.ZipFile(target) as archive:
        assert archive.read("session.log") == b"prefix"
        assert json.loads(archive.read("diagnostics_report.json"))["files"][0]["size_bytes"] == 6
    with pytest.raises(ValueError, match="source file"):
        crash_reporting._publish_diagnostics_bundle([entry], source, diagnostics_kind="test")


def test_crash_hooks_do_not_replace_hooks_installed_by_another_owner(monkeypatch):
    controller = crash_reporting._CrashHooksController()
    controller.install_hooks()
    replacement = lambda *_args: None
    try:
        with monkeypatch.context() as patch:
            patch.setattr(sys, "excepthook", replacement)
            controller.shutdown()
            assert sys.excepthook is replacement
    finally:
        sys.excepthook = controller._previous_sys_hook


_HARMLESS_ENTRY = "Windows fatal exception: code 0x8001010d\n\nStack (most recent call first):\n"


@pytest.mark.parametrize(
    ("log_text", "native_crash"),
    [(_HARMLESS_ENTRY, False), (_HARMLESS_ENTRY + "Windows fatal exception: access violation\n", True), ("", False)],
)
def test_saved_report_ignores_harmless_faulthandler_entries(tmp_path, log_text, native_crash):
    (tmp_path / "faulthandler.log").write_text(log_text, encoding="utf-8")

    report = crash_reporting._build_saved_crash_report(tmp_path, current_dir=None)

    assert report.has_faulthandler_log is native_crash
