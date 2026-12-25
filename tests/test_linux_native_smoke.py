"""Finite source/packaged Linux native-extension smoke contracts."""

import json
import os
import sys

import pytest

from runtime import linux_native_smoke


def test_smoke_reports_native_failure_as_nonzero(monkeypatch, capsys):
    def fail():
        raise RuntimeError("fixture unresolved native operator")
    monkeypatch.setattr(linux_native_smoke, "check_native_operations", fail)
    assert linux_native_smoke.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["passed"] is False
    assert result["error_type"] == "RuntimeError"
    assert "unresolved native operator" in result["error"]


def test_smoke_rejects_other_platform_before_dependency_import(monkeypatch):
    monkeypatch.setattr(linux_native_smoke.sys, "platform", "win32")
    with pytest.raises(RuntimeError, match="requires Linux"):
        linux_native_smoke.check_native_operations()


def test_main_cli_dispatches_finite_native_smoke(monkeypatch):
    import main
    from utils import ml_cache_environment
    monkeypatch.setattr(sys, "argv", ["main.py", "--packaged-linux-native-smoke"])
    monkeypatch.setattr(ml_cache_environment, "configure_managed_ml_cache_environment",
                        lambda: pytest.fail("native smoke must not initialize managed model caches"))
    monkeypatch.setattr(linux_native_smoke, "main", lambda: 23)
    args, extra = main.parse_arguments()
    assert args.packaged_linux_native_smoke and not extra
    assert main.main() == 23


@pytest.mark.skipif(
    sys.platform != "linux" or os.environ.get("SCREPH_RUN_LINUX_FULL_RUNTIME_TESTS") != "1",
    reason="requires explicit full native Linux runtime qualification",
)
def test_full_cpu_native_operators_are_real_and_restore_thread_count():
    import torch
    before = torch.get_num_threads()
    result = linux_native_smoke.check_native_operations()
    assert result["device"] == "cpu"
    assert result["cpu_threads_during_check"] == 1
    assert all(result["checks"].values())
    assert torch.get_num_threads() == before
