import io
import sys

import pytest

from utils import environment, runtime_mode


def test_environment_report_works_with_redirected_windows_output(monkeypatch):
    output = io.BytesIO()
    stream = io.TextIOWrapper(output, encoding="cp1251", write_through=True)
    monkeypatch.setattr(sys, "stdout", stream)
    monkeypatch.setenv("SCREPH_CONFIG_DIR", r"C:\Данные")
    monkeypatch.setenv("SCREPH_USE_HTTPS", "true")
    monkeypatch.setenv("SCREPH_TELEMETRY", "false")
    monkeypatch.setenv("SCREPH_SENTRY_DSN", "example-private-value")
    environment.print_environment_info()
    report = output.getvalue().decode("cp1251")
    assert "HTTPS: True" in report
    assert "Telemetry: False" in report
    assert r"C:\Данные" in report
    assert "Sentry: Configured" in report
    assert "example-private-value" not in report


@pytest.mark.parametrize("mode", ["dev", "prod"])
def test_environment_accessors_match_startup_defaults(monkeypatch, mode):
    defaults = runtime_mode.get_environment_defaults(mode)
    for name in defaults:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SCREPH_MODE", defaults["SCREPH_MODE"])
    assert environment.get_api_base_url() == defaults["SCREPH_API_BASE_URL"]
    assert environment.get_auth_callback_port() == int(defaults["SCREPH_AUTH_CALLBACK_PORT"])
    assert environment.use_https() is True
    assert environment.is_auto_update_enabled() == (defaults["SCREPH_AUTO_UPDATE"] == "true")
    assert environment.is_debug_enabled() == (defaults["SCREPH_DEBUG"] == "true")
    assert environment.is_cache_enabled() == (defaults["SCREPH_CACHE_ENABLED"] == "true")
    monkeypatch.setenv("SCREPH_API_BASE_URL", "https://custom.test/")
    assert environment.get_api_base_url() == "https://custom.test"


def test_environment_defaults_respect_packaged_runtime_without_bootstrap(monkeypatch):
    monkeypatch.delenv("SCREPH_MODE", raising=False)
    monkeypatch.delenv("SCREPH_API_BASE_URL", raising=False)
    monkeypatch.setattr(runtime_mode, "__compiled__", True, raising=False)
    assert environment.is_production()
    assert environment.get_api_base_url() == "https://screph.com"
