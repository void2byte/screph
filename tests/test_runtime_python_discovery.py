"""Finite registered-source discovery and selected Python probe regressions."""
import json
import ntpath
import posixpath
from pathlib import Path
import subprocess
import sys

import pytest

from runtime.dependencies import probes


def configure_discovery(monkeypatch, *, platform="linux", current="/current/bin/python", which=None,
                        existing=(), responses=None):
    windows = platform == "windows"
    paths = ntpath if windows else posixpath

    def key(value):
        value = str(value) if windows else str(value).replace("\\", "/")
        return paths.normcase(paths.normpath(value))

    existing = {key(path) for path in existing}
    which_calls = []
    commands = []

    def lookup(name):
        which_calls.append(name)
        value = (which or {}).get(name)
        if isinstance(value, Exception):
            raise value
        return value

    def enumeration(command):
        commands.append(tuple(command))
        return (responses or {}).get(tuple(command))

    monkeypatch.setattr(probes.platform_support, "current_platform", lambda: platform)
    monkeypatch.setattr(probes.sys, "executable", current)
    monkeypatch.setattr(probes.shutil, "which", lookup)
    monkeypatch.setattr(probes.Path, "is_file", lambda path: key(path) in existing)
    monkeypatch.setattr(probes, "_run_python_enumerator", enumeration)
    return which_calls, commands


def test_linux_current_path_and_conda_candidates_keep_stable_source_order(monkeypatch):
    current = "/current/bin/python"
    python3, python, conda = "/usr/bin/python3", "/usr/bin/python", "/opt/conda/bin/conda"
    envs = ["/opt/conda", "/home/user/vision", "/current", "relative", None]
    which_calls, commands = configure_discovery(
        monkeypatch, current=current, which={"python3": python3, "python": python, "conda": conda},
        existing=(current, python3, python, conda, "/opt/conda/bin/python", "/home/user/vision/bin/python"),
        responses={(conda, "env", "list", "--json"): (json.dumps({"envs": envs}).encode(), b"warning")},
    )
    assert probes.detect_global_python_candidates() == [
        (current,), (python3,), (python,), ("/opt/conda/bin/python",), ("/home/user/vision/bin/python",)]
    assert which_calls == ["python3", "python", "conda"]
    assert commands == [(conda, "env", "list", "--json")]


def test_windows_launcher_paths_include_versions_spaces_and_case_dedup(monkeypatch):
    current, python = r"C:\Python312\python.exe", r"C:\Python311\python.exe"
    launcher, conda = r"C:\Windows\py.exe", r"C:\Conda\Scripts\conda.exe"
    old, pypy, conda_python, env_python = (r"C:\Old Python\python.exe", r"C:\PyPy\pypy.exe",
                                           r"C:\Conda\python.exe", r"C:\envs\vision\python.exe")
    listing = (f"Installed Pythons found by py Launcher for Windows\n"
               f" -V:3.12 * c:/PYTHON312/python.exe\n"
               f" -3.10-64 {old} *\n -V:PyPy/pypy3.10 \"{pypy}\"\n").encode()
    _, commands = configure_discovery(
        monkeypatch, platform="windows", current=current,
        which={"python3": "c:/PYTHON312/python.exe", "python": python, "py": launcher, "conda": conda},
        existing=(current, python, launcher, conda, old, pypy, conda_python, env_python),
        responses={(launcher, "-0p"): (b"", listing),
                   (conda, "env", "list", "--json"): (
                       json.dumps({"envs": [r"C:\Conda", r"C:\envs\vision", r"C:\Old Python"]}).encode(), b"")},
    )
    assert probes.detect_global_python_candidates() == [
        (current,), (python,), (old,), (pypy,), (conda_python,), (env_python,)]
    assert commands == [(launcher, "-0p"), (conda, "env", "list", "--json")]
    assert all("-3" not in command for command in commands)


def test_linux_path_case_is_significant_and_lexical_aliases_are_deduped(monkeypatch):
    configure_discovery(monkeypatch, current="/opt/python/bin/python",
                        which={"python3": "/opt/python/bin/../bin/python", "python": "/opt/Python/bin/python"},
                        existing=("/opt/python/bin/python", "/opt/Python/bin/python"))
    assert probes.detect_global_python_candidates() == [("/opt/python/bin/python",), ("/opt/Python/bin/python",)]


def test_packaged_executable_and_stale_or_directory_candidates_are_skipped(monkeypatch):
    configure_discovery(monkeypatch, current="/app/Screph",
                        which={"python3": "/stale/python3", "python": "/directory/python"},
                        existing=("/app/Screph",))
    assert probes.detect_global_python_candidates() == []


def test_windows_store_execution_aliases_are_skipped_but_installed_subdirectory_is_kept(monkeypatch):
    local_app_data = r"C:\Users\Test\AppData\Local"
    alias = ntpath.join(local_app_data, "Microsoft", "WindowsApps", "PYTHON.exe")
    alias3 = ntpath.join(local_app_data, "Microsoft", "WindowsApps", "python3.exe")
    installed = ntpath.join(local_app_data, "Microsoft", "WindowsApps", "PythonSoftwareFoundation.Python.3.12",
                            "python.exe")
    current = r"C:\Python\python.exe"
    monkeypatch.setenv("LOCALAPPDATA", local_app_data)
    configure_discovery(monkeypatch, platform="windows", current=current,
                        which={"python3": alias3, "python": alias}, existing=(current, alias, alias3, installed))
    assert probes.detect_global_python_candidates() == [(current,)]
    monkeypatch.setattr(probes.shutil, "which", lambda name: installed if name == "python3" else None)
    assert probes.detect_global_python_candidates() == [(current,), (installed,)]


@pytest.mark.parametrize("broken", ("launcher", "conda"))
def test_broken_enumerator_does_not_hide_independent_sources(monkeypatch, broken):
    current, launcher, conda = r"C:\Python\python.exe", r"C:\Windows\py.exe", r"C:\Conda\conda.exe"
    other, env = r"C:\Other\python.exe", r"C:\Conda\envs\test\python.exe"
    configure_discovery(monkeypatch, platform="windows", current=current,
                        which={"py": launcher, "conda": conda}, existing=(current, launcher, conda, other, env),
                        responses={(launcher, "-0p"): None if broken == "launcher" else
                                   (f"-V:3.11 {other}".encode(), b""),
                                   (conda, "env", "list", "--json"): None if broken == "conda" else
                                   (json.dumps({"envs": [r"C:\Conda\envs\test"]}).encode(), b"")})
    expected = [(current,), (env if broken == "launcher" else other,)]
    assert probes.detect_global_python_candidates() == expected


@pytest.mark.parametrize("response", (b"not JSON", b"[]", b'{"envs":null}', b'{"envs":"/env"}', b"\xff"))
def test_malformed_conda_response_preserves_current_and_path_candidates(monkeypatch, response):
    conda = "/opt/conda/bin/conda"
    configure_discovery(monkeypatch, which={"python3": "/usr/bin/python3", "conda": conda},
                        existing=("/current/bin/python", "/usr/bin/python3", conda),
                        responses={(conda, "env", "list", "--json"): (response, b"")})
    assert probes.detect_global_python_candidates() == [("/current/bin/python",), ("/usr/bin/python3",)]


def test_path_lookup_failure_preserves_other_sources(monkeypatch):
    configure_discovery(monkeypatch, which={"python3": OSError("PATH unavailable"), "python": "/usr/bin/python"},
                        existing=("/current/bin/python", "/usr/bin/python"))
    assert probes.detect_global_python_candidates() == [("/current/bin/python",), ("/usr/bin/python",)]


@pytest.mark.parametrize("value", ("relative/python", "/bad\x00/python", "/bad\n/python", 42,
                                   "C:relative\\python.exe", "\\rootrelative\\python.exe"))
def test_untrusted_enumerator_paths_are_not_executable_candidates(value):
    assert probes._python_discovery_path(value, windows=True) is None


def test_discovery_does_not_walk_or_resolve_the_disk(monkeypatch):
    configure_discovery(monkeypatch, existing=("/current/bin/python",))

    def forbidden(*_args, **_kwargs):
        raise AssertionError("discovery must only check listed files")

    for method in ("resolve", "glob", "rglob", "iterdir"):
        monkeypatch.setattr(Path, method, forbidden)
    assert probes.detect_global_python_candidates() == [("/current/bin/python",)]


@pytest.mark.parametrize("encoding", ("utf-8", "utf-16"))
def test_launcher_listing_handles_modern_and_legacy_formats(encoding):
    listing = (' -V:3.12 * "C:\\Program Files\\Python\\python.exe"\n'
               ' -3.11-64 C:\\Python311\\python.exe *\n'
               'Header and unrecognized text\n')
    assert probes._windows_launcher_python_paths(listing.encode(encoding)) == [
        r"C:\Program Files\Python\python.exe", r"C:\Python311\python.exe"]


def test_launcher_uses_locale_fallback_for_legacy_output(monkeypatch):
    monkeypatch.setattr(probes.locale, "getpreferredencoding", lambda _setlocale: "cp1251")
    listing = "-3.12 C:\\Пользователь\\Python\\python.exe\n"
    assert probes._windows_launcher_python_paths(listing.encode("cp1251")) == [
        r"C:\Пользователь\Python\python.exe"]


def test_enumerator_list_and_final_candidate_budgets_are_finite(monkeypatch):
    monkeypatch.setattr(probes, "_PYTHON_DISCOVERY_MAX_ROWS", 2)
    monkeypatch.setattr(probes, "_PYTHON_DISCOVERY_MAX_CANDIDATES", 3)
    conda = "/opt/conda/bin/conda"
    configure_discovery(monkeypatch, which={"conda": conda},
                        existing=("/current/bin/python", conda, "/a/bin/python", "/b/bin/python", "/c/bin/python"),
                        responses={(conda, "env", "list", "--json"):
                                   (json.dumps({"envs": ["/a", "/b", "/c"]}).encode(), b"")})
    assert probes.detect_global_python_candidates() == [("/current/bin/python",), ("/a/bin/python",), ("/b/bin/python",)]
    assert len(probes._windows_launcher_python_paths(b"-3.12 C:\\a\\python.exe\n" * 4)) == 2
    monkeypatch.setattr(probes, "_PYTHON_DISCOVERY_MAX_CANDIDATES", 2)
    assert len(probes.detect_global_python_candidates()) == 2


@pytest.mark.parametrize("output,errors,returncode,accepted", ((b"a" * 8, b"b" * 8, 0, True),
                                                            (b"a" * 9, b"b" * 8, 0, False),
                                                            (b"a" * 17, b"", 0, False),
                                                            (b"ok", b"", 1, False)))
def test_known_enumerator_uses_file_capture_and_bounded_aggregate_read(monkeypatch, output, errors,
                                                                     returncode, accepted):
    monkeypatch.setattr(probes, "_PYTHON_DISCOVERY_MAX_OUTPUT_BYTES", 16)
    streams = []

    def run(command, **kwargs):
        assert command == [sys.executable, "--list-fixture"]
        assert kwargs["stdin"] == subprocess.DEVNULL
        assert 0 < kwargs["timeout"] <= 3
        assert kwargs["stdout"] != subprocess.PIPE and kwargs["stderr"] != subprocess.PIPE
        streams.extend((kwargs["stdout"], kwargs["stderr"]))
        kwargs["stdout"].write(output)
        kwargs["stderr"].write(errors)
        return subprocess.CompletedProcess(command, returncode)

    monkeypatch.setattr(probes.subprocess, "run", run)
    result = probes._run_python_enumerator((sys.executable, "--list-fixture"))
    assert result == ((output, errors) if accepted else None)
    assert all(stream.closed for stream in streams)


@pytest.mark.parametrize("error", (OSError("not found"), subprocess.TimeoutExpired("fixture", 3)))
def test_expected_enumerator_failures_close_resources_and_return_none(monkeypatch, error):
    streams = []

    def run(_command, **kwargs):
        streams.extend((kwargs["stdout"], kwargs["stderr"]))
        raise error

    monkeypatch.setattr(probes.subprocess, "run", run)
    assert probes._run_python_enumerator((sys.executable, "--list-fixture")) is None
    assert all(stream.closed for stream in streams)


def test_unexpected_enumerator_lifecycle_failure_is_not_swallowed(monkeypatch):
    def run(*_args, **_kwargs):
        raise RuntimeError("unexpected lifecycle failure")

    monkeypatch.setattr(probes.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="unexpected lifecycle failure"):
        probes._run_python_enumerator((sys.executable, "--list-fixture"))


def test_native_file_capture_round_trip_with_selected_project_python():
    result = probes._run_python_enumerator((sys.executable, "-I", "-B", "-S", "-c",
                                           "import sys; print('known registry fixture'); sys.stderr.write('warning')"))
    assert result is not None
    assert result[0].strip() == b"known registry fixture"
    assert result[1] == b"warning"


@pytest.mark.parametrize("response", ("", "not JSON", "null", "[]", "{}",
                                    '{"executable":"python","version":"3.12"}',
                                    '{"executable":"","version":"3.12","missing":[]}',
                                    '{"executable":"python","version":" ","missing":[]}',
                                    '{"executable":"python","version":"3.12","missing":null}'))
def test_zero_exit_without_complete_python_probe_protocol_is_broken(monkeypatch, response):
    monkeypatch.setattr(probes.subprocess, "run", lambda command, **_kwargs:
                        subprocess.CompletedProcess(command, 0, response, ""))
    result = probes.probe_python_environment((sys.executable,))
    assert result.status == "broken"
    assert result.error == "Invalid Python probe response"


def test_python_probe_preserves_actual_identity_and_disables_bytecode(monkeypatch):
    def run(command, **_kwargs):
        assert command[:4] == [sys.executable, "-I", "-B", "-c"]
        return subprocess.CompletedProcess(command, 0,
                                           json.dumps({"executable": "/actual/bin/python", "version": "3.12.10",
                                                       "missing": []}), "")

    monkeypatch.setattr(probes.subprocess, "run", run)
    result = probes.probe_python_environment((sys.executable,))
    assert result.is_valid and result.path == "/actual/bin/python" and result.version == "3.12.10"


def test_missing_imports_are_broken_even_with_inconsistent_zero_exit(monkeypatch):
    monkeypatch.setattr(probes.subprocess, "run", lambda command, **_kwargs:
                        subprocess.CompletedProcess(command, 0,
                                                    json.dumps({"executable": "/actual/bin/python", "version": "3.12.10",
                                                                "missing": [{"name": "worker", "error": "missing"}]}), ""))
    result = probes.probe_python_environment((sys.executable,), required_imports=("worker",))
    assert result.status == "broken" and "worker" in result.error


def test_missing_python_has_an_error_reason(monkeypatch):
    def run(*_args, **_kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(probes.subprocess, "run", run)
    result = probes.probe_python_environment(("missing-python",))
    assert result.status == "missing" and result.error == "Python executable was not found"


def test_nuitka_binary_named_python_is_not_a_global_interpreter(monkeypatch):
    configure_discovery(monkeypatch, current="/bundle/python", existing=("/bundle/python",))
    monkeypatch.setattr(probes, "__compiled__", object(), raising=False)
    assert probes.detect_global_python_candidates() == []
