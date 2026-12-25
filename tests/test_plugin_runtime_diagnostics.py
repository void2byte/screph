"""Diagnostics observe live hosts without retaining Qt or disclosing payloads."""
from concurrent.futures import ThreadPoolExecutor
import gc
import json
from weakref import ref, WeakKeyDictionary

from PySide6.QtCore import QObject
import pytest
from shiboken6 import delete, isValid

from application_plugins import diagnostics


@pytest.fixture(autouse=True)
def isolated_registry(qapp, monkeypatch):
    monkeypatch.setattr(diagnostics, "_hosts", WeakKeyDictionary())


def register(host, issues, *, instance_id="instance-1", kind="code"):
    diagnostics.register_host(host, host_kind=kind, workspace_kind=kind,
                              instance_id=instance_id, issues=issues)


def test_deleted_cpp_object_is_absent_while_python_wrapper_remains():
    host, issues = QObject(), {}
    register(host, issues)
    diagnostics.record_error(issues, "example", "install", ValueError("bad install"))
    assert len(diagnostics.runtime_diagnostics()) == 1
    delete(host)
    assert not isValid(host)
    assert diagnostics.runtime_diagnostics() == []


def test_registry_does_not_retain_host_and_omits_drained_hosts():
    host, issues = QObject(), {}
    register(host, issues)
    diagnostics.record_error(issues, "example", "shutdown", RuntimeError("busy"))
    host._drained = True
    assert diagnostics.runtime_diagnostics() == []
    host._drained = False
    assert len(diagnostics.runtime_diagnostics()) == 1
    pointer = ref(host)
    del host
    gc.collect()
    assert pointer() is None
    assert diagnostics.runtime_diagnostics() == []


def test_rows_are_detached_json_and_replace_one_issue_per_plugin():
    host, issues = QObject(), {}
    register(host, issues)
    diagnostics.record_error(issues, "example", "install", ValueError("bad"))
    diagnostics.record_error(issues, "example", "refresh", RuntimeError("bad"))
    rows = diagnostics.runtime_diagnostics()
    assert json.loads(json.dumps(rows)) == [{
        "plugin_id": "example", "host_kind": "code", "workspace_kind": "code",
        "instance_id": "instance-1", "stage": "refresh", "error_type": "RuntimeError",
        "error_code": "plugin_refresh_failed",
    }]
    rows[0]["error_code"] = "changed"
    rows.clear()
    assert issues["example"]["error_code"] == "plugin_refresh_failed"
    assert len(diagnostics.runtime_diagnostics()) == 1
    delete(host)


def test_exception_messages_suffixes_and_custom_str_are_never_disclosed():
    class SensitiveError(Exception):
        def __str__(self):
            pytest.fail("Exception text must not be rendered")

    host, issues = QObject(), {}
    register(host, issues)
    secret = "C:/private/document.txt: secret document text"
    diagnostics.record_error(issues, "custom", "install", SensitiveError(secret))
    diagnostics.record_error(issues, "known", "revoke", ValueError("plugin_service_unavailable:" + secret))
    diagnostics.record_error(issues, "unknown", "cleanup", ValueError("plugin_secret_code:" + secret))
    rows = {row["plugin_id"]: row for row in diagnostics.runtime_diagnostics()}
    assert rows["custom"]["error_type"] == "SensitiveError"
    assert rows["custom"]["error_code"] == "plugin_install_failed"
    assert rows["known"]["error_code"] == "plugin_service_unavailable"
    assert rows["unknown"]["error_code"] == "plugin_cleanup_failed"
    assert secret not in json.dumps(rows)
    delete(host)


@pytest.mark.parametrize("code", [
    "extension_context_inactive", "extension_requires_gui_thread", "extension_widget_slot_invalid",
    "extension_action_slot_invalid", "extension_lifecycle_requires_PluginHandle",
    "extension_install_requires_PluginHandle", "extension_service_unavailable", "extension_drain_unknown",
])
def test_mode_codes_and_drain_stage_preserve_only_safe_metadata(code):
    host, issues = QObject(), {}
    register(host, issues, kind="mode")
    diagnostics.record_error(issues, "example", "drain", RuntimeError(code + ":private content"))
    row, = diagnostics.runtime_diagnostics()
    assert row["host_kind"] == "mode"
    assert row["stage"] == "drain"
    assert row["error_code"] == code
    assert "private content" not in json.dumps(row)
    diagnostics.record_error(issues, "example", "drain", RuntimeError("private content"))
    assert diagnostics.runtime_diagnostics()[0]["error_code"] == "plugin_drain_failed"
    delete(host)


@pytest.mark.parametrize("operation", ["register", "record", "snapshot"])
def test_worker_calls_are_rejected(operation):
    host, issues = QObject(), {}
    register(host, issues)
    def invoke():
        if operation == "register":
            register(host, issues)
        elif operation == "record":
            diagnostics.record_error(issues, "example", "install", ValueError("bad"))
        else:
            diagnostics.runtime_diagnostics()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with pytest.raises(RuntimeError, match="requires_gui_thread"):
            pool.submit(invoke).result(timeout=5)
    assert issues == {}
    delete(host)


def test_output_is_bounded_and_deterministic_across_hosts():
    first, second = QObject(), QObject()
    left, right = {}, {}
    register(first, left, instance_id="second")
    register(second, right, instance_id="first")
    for number in reversed(range(1100)):
        diagnostics.record_error(left if number % 2 else right, f"plugin{number:04}",
                                 "install", ValueError("bad"))
    rows = diagnostics.runtime_diagnostics()
    assert len(rows) == 1024
    assert [row["plugin_id"] for row in rows] == [f"plugin{number:04}" for number in range(1024)]
    delete(first)
    delete(second)
