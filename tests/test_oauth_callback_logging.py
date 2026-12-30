from __future__ import annotations

import logging
import sys
from types import ModuleType, SimpleNamespace

import pytest

import main
from runtime.startup import session
from gui.oauth_callback import OAuthCallbackResult, OAuthCallbackStatus


CODE = "synthetic-private-oauth-code"
STATE = "synthetic-private-oauth-state"
PROVIDER_DETAIL = "synthetic-private-provider-description"
CALLBACK_URI = f"screph://oauth/callback?code={CODE}&state={STATE}"
ERROR_URI = (
    f"screph://oauth/callback?error=access_denied&state={STATE}"
    f"&error_description={PROVIDER_DETAIL}"
)


@pytest.mark.parametrize("profile_startup", [False, True], ids=["normal", "profiled"])
@pytest.mark.parametrize(
    ("outcome", "expected_exit"),
    [
        ("success", 0),
        ("rejected", 1),
        ("timed_out", 1),
        ("provider_error", 1),
        ("exception", 1),
        ("invalid_exit_code", 1),
    ],
)
def test_bootstrap_callback_diagnostics_do_not_disclose_payload(
    monkeypatch, caplog, capsys, profile_startup, outcome, expected_exit,
):
    """Exercise both real bootstrap branches without GUI or authorization."""
    callback_uri = ERROR_URI if outcome == "provider_error" else CALLBACK_URI
    args = SimpleNamespace(
        agent_control_dir=None,
        mode="prod", server_only=False, config_dir=None,
        oauth_callback=callback_uri, profile_startup=profile_startup,
    )
    handled = []
    shutdown_codes = []
    crash_reports = []

    class Application:
        def __init__(self, *args, **kwargs):
            pass

        def handle_oauth_callback(self, uri):
            handled.append(uri)
            untrusted_detail = f"{CALLBACK_URI} {ERROR_URI}"
            if outcome == "exception":
                raise RuntimeError(untrusted_detail)
            if outcome == "invalid_exit_code":
                return SimpleNamespace(exit_code=untrusted_detail)
            status = {
                "success": OAuthCallbackStatus.SUCCEEDED,
                "rejected": OAuthCallbackStatus.REJECTED,
                "timed_out": OAuthCallbackStatus.TIMED_OUT,
                "provider_error": OAuthCallbackStatus.FAILED,
            }[outcome]
            return OAuthCallbackResult(status, untrusted_detail)

    app_module = ModuleType("gui.app")
    app_module.Application = Application
    monkeypatch.setitem(sys.modules, "gui.app", app_module)
    monkeypatch.setattr(main, "parse_arguments", lambda: (args, []))
    monkeypatch.setattr(session, "setup_environment_mode", lambda mode: None)
    monkeypatch.setattr(session, "configure_startup_logging", lambda args: (None, None))
    monkeypatch.setattr(session, "register_exception_logger", lambda *args: None)
    monkeypatch.setattr(session, "initialize_crash_reporting", lambda **kwargs: None)
    monkeypatch.setattr(session, "get_app_version", lambda: "test")
    monkeypatch.setattr(
        session, "shutdown_crash_reporting",
        lambda *, exit_code: shutdown_codes.append(exit_code),
    )
    monkeypatch.setattr(
        session, "record_critical_startup_exception",
        lambda *args: crash_reports.append(args),
    )
    monkeypatch.setattr(
        "utils.ml_cache_environment.configure_managed_ml_cache_environment",
        lambda: None,
    )

    with caplog.at_level(logging.INFO, logger=session.__name__):
        assert main.main() == expected_exit

    assert handled == [callback_uri]
    assert shutdown_codes == [expected_exit]
    assert not crash_reports
    assert "OAuth callback received" in caplog.text
    terminal_message = (
        "OAuth callback process completed successfully"
        if expected_exit == 0 else "OAuth callback process failed"
    )
    assert terminal_message in caplog.text
    assert all(record.exc_info is None for record in caplog.records)
    output = capsys.readouterr()
    diagnostics = caplog.text + output.out + output.err
    for secret in (CALLBACK_URI, ERROR_URI, CODE, STATE, PROVIDER_DETAIL):
        assert secret not in diagnostics


@pytest.mark.parametrize("route", ["cli", "custom_uri"])
@pytest.mark.parametrize("outcome", ["success", "rejected", "exception"])
def test_application_callback_logs_no_uri_components_or_untrusted_errors(
    monkeypatch, caplog, qt_application, route, outcome,
):
    from PySide6.QtCore import QUrl
    import gui.app as app_module

    # A malformed URI can place credentials in its path as well as its query.
    uri = f"screph://oauth/{CODE}/{STATE}?code={CODE}&state={STATE}"
    handled = []
    stopped = []

    def handle(*args, **kwargs):
        handled.append(args[-1])
        if outcome == "exception":
            raise RuntimeError(f"{uri} {PROVIDER_DETAIL}")
        if route == "custom_uri":
            return outcome == "success"
        status = (
            OAuthCallbackStatus.SUCCEEDED if outcome == "success"
            else OAuthCallbackStatus.REJECTED
        )
        return OAuthCallbackResult(status, f"{uri} {PROVIDER_DETAIL}")

    auth_manager = SimpleNamespace(
        handle_secure_oauth_callback_async=handle,
        stop=lambda: stopped.append(True),
    )
    application = SimpleNamespace(main_window=SimpleNamespace(
        auth_manager=auth_manager,
        account_widget=SimpleNamespace(auth_manager=auth_manager),
    ))
    monkeypatch.setattr(
        app_module, "OAuthCallbackCoordinator",
        lambda: SimpleNamespace(run=handle),
    )

    with caplog.at_level(logging.INFO, logger=app_module.__name__):
        if route == "cli":
            result = app_module.Application.handle_oauth_callback(application, uri)
            assert result.succeeded is (outcome == "success")
            if outcome == "exception":
                assert CODE not in result.message
                assert STATE not in result.message
        else:
            app_module.Application.handle_custom_uri(application, QUrl(uri))

    assert handled == [uri]
    assert stopped == ([True] if route == "cli" and outcome != "exception" else [])
    assert caplog.records
    assert all(record.exc_info is None for record in caplog.records)
    for secret in (uri, CODE, STATE, PROVIDER_DETAIL):
        assert secret not in caplog.text


def test_coordinator_starter_exception_does_not_expose_callback_secrets(qt_application):
    from gui.oauth_callback import OAuthCallbackCoordinator

    class Signal:
        def __init__(self):
            self.callbacks = []

        def connect(self, callback):
            self.callbacks.append(callback)

        def disconnect(self, callback):
            self.callbacks.remove(callback)

    def fail(*args, **kwargs):
        raise RuntimeError(f"{CALLBACK_URI} {PROVIDER_DETAIL}")

    signal = Signal()
    manager = SimpleNamespace(
        oauth_callback_terminal=signal,
        handle_secure_oauth_callback_async=fail,
    )
    result = OAuthCallbackCoordinator().run(manager, CALLBACK_URI)
    assert result.status is OAuthCallbackStatus.FAILED
    assert result.exit_code == 1
    assert not signal.callbacks
    for secret in (CALLBACK_URI, CODE, STATE, PROVIDER_DETAIL):
        assert secret not in result.message
