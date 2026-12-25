"""Native Linux source checks; no platform substitution or live providers.

These exercise real files, permissions, subprocesses and the headless entry
point. They do not qualify a compiled package or a graphical desktop session.
"""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import threading
import time

import pytest

from runtime.process_host import (
    PROCESS_PROTOCOL_VERSION,
    ControlledProcessHost,
    ProcessLaunchSpec,
    ProcessProtocolMode,
    ProcessSubjectRef,
    ProcessTerminalState,
)
from settings_core.stores import JsonSettingsStore, SettingsStoreError
from utils import app_paths


pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="native Linux source integration")
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("xdg", ["absolute", "relative", "unset"])
def test_native_xdg_data_path_respects_absolute_only_contract(monkeypatch, tmp_path, xdg):
    home = tmp_path / "Дом пользователя"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("SCREPH_CONFIG_DIR", raising=False)
    # Environment keys and paths remain case-sensitive on the real host.
    monkeypatch.setenv("screph_config_dir", str(tmp_path / "wrong case"))
    if xdg == "unset":
        monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    else:
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "Данные XDG") if xdg == "absolute" else "relative data")
    expected = tmp_path / "Данные XDG" if xdg == "absolute" else home / ".local" / "share"
    assert app_paths.get_runtime_data_dir() == expected / "screph"
    assert not expected.exists(), "resolving a data path must not create it"


@pytest.mark.parametrize("override", ["absolute", "relative", "home"])
def test_native_config_override_preserves_unicode_spaces_and_priority(monkeypatch, tmp_path, override):
    home = tmp_path / "дом"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "unused XDG"))
    suffix = "Данные 应用 with spaces"
    value = {"absolute": str(tmp_path / suffix), "relative": suffix, "home": f"~/{suffix}"}[override]
    monkeypatch.setenv("SCREPH_CONFIG_DIR", value)
    expected = (home if override == "home" else tmp_path) / suffix
    assert app_paths.get_runtime_data_dir() == expected
    assert app_paths.get_runtime_file("settings", "Настройки.json") == expected / "settings" / "Настройки.json"


def test_case_distinct_settings_files_roundtrip_without_aliasing(tmp_path):
    folder = tmp_path / "Настройки 应用 with spaces"
    first, second = folder / "Settings.json", folder / "settings.json"
    upper, lower = JsonSettingsStore(first), JsonSettingsStore(second)
    upper.save({"title": "Верхний", "nested": {"list": ["é", "e\u0301", "🙂"]}})
    lower.save({"title": "нижний", "enabled": False})
    assert not first.samefile(second), "this test requires a case-sensitive filesystem"
    assert upper.load() == {"title": "Верхний", "nested": {"list": ["é", "e\u0301", "🙂"]}}
    assert lower.load() == {"title": "нижний", "enabled": False}
    assert set(folder.iterdir()) == {first, second}


def test_native_unwritable_settings_directory_preserves_last_good_file(tmp_path):
    folder = tmp_path / "read only"
    path = folder / "settings.json"
    store = JsonSettingsStore(path)
    store.save({"generation": 1})
    original = path.read_bytes()
    mode = folder.stat().st_mode
    folder.chmod(0o500)
    try:
        if os.access(folder, os.W_OK):
            pytest.skip("effective user bypasses directory write permissions")
        with pytest.raises(PermissionError):
            store.save({"generation": 2})
        assert path.read_bytes() == original
        assert store.load() == {"generation": 1}
        assert list(folder.iterdir()) == [path]
    finally:
        folder.chmod(mode)


def test_native_unreadable_settings_reports_permission_error(tmp_path):
    path = tmp_path / "settings.json"
    store = JsonSettingsStore(path)
    store.save({"generation": 1})
    mode = path.stat().st_mode
    path.chmod(0o000)
    try:
        if os.access(path, os.R_OK):
            pytest.skip("effective user bypasses file read permissions")
        with pytest.raises(SettingsStoreError) as error:
            store.load()
        assert isinstance(error.value.__cause__, PermissionError)
    finally:
        path.chmod(mode)
    assert store.load() == {"generation": 1}


def test_native_failed_serialization_keeps_previous_config_and_no_staging_file(tmp_path):
    path = tmp_path / "settings.json"
    store = JsonSettingsStore(path)
    store.save({"generation": 1})
    original = path.read_bytes()
    with pytest.raises(TypeError):
        store.save({"partial": "written before failure", "invalid": object()})
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


def test_native_atomic_settings_replacement_never_exposes_partial_json(tmp_path):
    path = tmp_path / "settings.json"
    ready, stop = tmp_path / "reader.ready", tmp_path / "reader.stop"
    store = JsonSettingsStore(path)
    store.save({"generation": 0, "payload": "0" * 4096})
    program = textwrap.dedent('''
        import json, pathlib, sys, time
        sys.path.insert(0, sys.argv[1])
        from settings_core.stores import JsonSettingsStore
        store = JsonSettingsStore(sys.argv[2])
        ready, stop = map(pathlib.Path, sys.argv[3:])
        ready.touch()
        deadline, reads = time.monotonic() + 10, 0
        while not stop.exists():
            assert time.monotonic() < deadline, "writer never completed"
            document = store.load()
            assert document["payload"] == str(document["generation"]) * 4096
            reads += 1
        print(json.dumps({"reads": reads}))
    ''')
    reader = subprocess.Popen(
        [sys.executable, "-I", "-c", program, str(ROOT), str(path), str(ready), str(stop)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        deadline = time.monotonic() + 5
        while not ready.exists() and reader.poll() is None and time.monotonic() < deadline:
            time.sleep(.01)
        assert ready.exists(), "settings reader did not become ready"
        for generation in range(1, 41):
            store.save({"generation": generation, "payload": str(generation) * 4096})
        stop.touch()
        stdout, stderr = reader.communicate(timeout=10)
        assert reader.returncode == 0, stdout + stderr
        assert json.loads(stdout)["reads"] > 0
        assert store.load()["generation"] == 40
        assert set(tmp_path.iterdir()) == {path, ready, stop}
    finally:
        if reader.poll() is None:
            reader.kill()
        reader.communicate(timeout=5)


def _process_spec(script, *, launch_id="linux-source", **kwargs):
    digest = "sha256:" + hashlib.sha256(script.read_bytes()).hexdigest()
    return ProcessLaunchSpec(
        launch_id=launch_id,
        executable=sys.executable,
        argv=("-I", "-X", "utf8", "-u", str(script)),
        cwd=str(script.parent),
        subject=ProcessSubjectRef("linux-source-fixture", digest, str(script), digest),
        stop_grace_seconds=.1,
        **kwargs,
    )


def test_native_child_preserves_unicode_cwd_argv_and_case_sensitive_environment(monkeypatch, tmp_path):
    folder = tmp_path / "Процесс 应用 with spaces"
    folder.mkdir()
    script = folder / "worker with spaces.py"
    script.write_text(
        "import json, os, sys\n"
        "print(json.dumps({'cwd':os.getcwd(),'argv':sys.argv[1:],"
        "'env':[os.environ['SCREPH_TEST_VALUE'],os.environ['screph_test_value'],"
        "os.environ.get('SCREPH_TEST_HIDDEN')],'prefix':sys.prefix},ensure_ascii=False))\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("SCREPH_TEST_VALUE", "upper inherited")
    monkeypatch.setenv("screph_test_value", "lower inherited")
    monkeypatch.setenv("SCREPH_TEST_HIDDEN", "not forwarded")
    arguments = ("Привет 世界", "", "$(touch must-not-exist)", "; echo not-a-shell", "quote'\"")
    spec = _process_spec(script, inherited_environment=("SCREPH_TEST_VALUE", "screph_test_value"),
                         environment={"screph_test_value": "нижний explicit"}, timeout_seconds=5)
    spec = replace(spec, argv=(*spec.argv, *arguments))
    session = ControlledProcessHost().start(spec)
    try:
        receipt = session.wait(timeout=10)
        assert receipt.state is ProcessTerminalState.COMPLETED, receipt.stderr_tail
        assert json.loads(receipt.stdout_tail) == {
            "cwd": str(folder), "argv": list(arguments),
            "env": ["upper inherited", "нижний explicit", None], "prefix": sys.prefix,
        }
        assert not (folder / "must-not-exist").exists()
    finally:
        session.close()


@pytest.mark.parametrize("protocol,outcome", [
    (ProcessProtocolMode.RAW, "completed"),
    (ProcessProtocolMode.NDJSON_V1, "completed"),
    (ProcessProtocolMode.RAW, "timed_out"),
    (ProcessProtocolMode.NDJSON_V1, "timed_out"),
    (ProcessProtocolMode.NDJSON_V1, "protocol_error"),
])
def test_native_retained_process_sessions_release_pipes_and_threads(tmp_path, protocol, outcome):
    script = tmp_path / "worker.py"
    emit = (
        "def emit(kind,payload):\n"
        f" print(json.dumps({{'protocol':{PROCESS_PROTOCOL_VERSION!r},'type':kind,'payload':payload}},ensure_ascii=False),flush=True)\n"
    )
    body = "import json, sys, time\n" + emit
    body += "print('stderr завершающий', file=sys.stderr, flush=True)\n"
    if protocol is ProcessProtocolMode.NDJSON_V1:
        body += "emit('ready',{'worker':'native-linux'})\n"
    if outcome == "timed_out":
        body += "time.sleep(30)\n"
    elif outcome == "protocol_error":
        body += "print('invalid protocol', flush=True)\n"
    elif protocol is ProcessProtocolMode.NDJSON_V1:
        body += "emit('terminal',{'status':'succeeded','summary':'готово','result':{'value':7}})\n"
    else:
        body += "print('stdout завершающий', flush=True)\n"
    script.write_text(body, encoding="utf-8")
    baseline_fds = len(os.listdir("/proc/self/fd"))
    sessions = []  # Deliberately retain sessions; GC must not own resource cleanup.
    expected = ProcessTerminalState(outcome)
    try:
        for iteration in range(5):
            session = ControlledProcessHost().start(_process_spec(
                script, launch_id=f"linux-fd-regression-{iteration}", protocol_mode=protocol,
                timeout_seconds=.4 if outcome == "timed_out" else 5,
            ))
            sessions.append(session)
            receipt = session.wait(timeout=10)
            session.close()
            assert receipt.state is expected, receipt.to_document()
            assert "stderr завершающий" in receipt.stderr_tail
            assert receipt.process_tree_cleanup_error == ""
            if outcome == "completed":
                if protocol is ProcessProtocolMode.NDJSON_V1:
                    assert receipt.protocol_result == {"value": 7}
                else:
                    assert receipt.stdout_tail == "stdout завершающий\n"
            assert not session.request_stop("already complete")
        deadline = time.monotonic() + 2
        while any("linux-fd-regression-" in t.name for t in threading.enumerate()) and time.monotonic() < deadline:
            time.sleep(.01)
        assert not any("linux-fd-regression-" in t.name for t in threading.enumerate())
        assert len(os.listdir("/proc/self/fd")) == baseline_fds
    finally:
        for session in sessions:
            session.close()


@pytest.mark.parametrize("arguments,code,expected", [
    (["--help"], 0, "--config-dir"),
    (["--mode", "invalid-mode"], 2, "invalid choice"),
    (["--unknown-linux-argument"], 2, "unrecognized arguments"),
    (["--application-test-session", "orphan"], 2, "must be provided together"),
    (["--application-test-workspace", "workspace only"], 2, "must be provided together"),
])
def test_native_headless_cli_validation_without_desktop_or_network(tmp_path, arguments, code, expected):
    program = textwrap.dedent('''
        import pathlib, runpy, sys
        root = pathlib.Path(sys.argv[1])
        sys.path.insert(0, str(root))
        sys.argv = [str(root / "main.py"), *sys.argv[2:]]
        def audit(event, args):
            if event in {"socket.connect", "socket.bind", "subprocess.Popen"}:
                raise AssertionError("headless CLI performed external work: " + event)
        sys.addaudithook(audit)
        try:
            runpy.run_path(str(root / "main.py"), run_name="__main__")
        finally:
            assert not any(name == "PySide6" or name.startswith("PySide6.") for name in sys.modules)
    ''')
    data = tmp_path / "runtime data"
    result = subprocess.run(
        [sys.executable, "-I", "-X", "utf8", "-c", program, str(ROOT), *arguments],
        cwd=tmp_path, text=True, encoding="utf-8", capture_output=True, timeout=15,
        env={"HOME": str(tmp_path), "PATH": os.defpath, "LANG": "C.UTF-8", "SCREPH_CONFIG_DIR": str(data)},
    )
    assert result.returncode == code, result.stdout + result.stderr
    assert expected in result.stdout + result.stderr
    assert "Traceback" not in result.stderr
    assert not data.exists(), "CLI validation must precede runtime initialization"
