"""Environment identities follow the target host without losing validation."""

from __future__ import annotations

import hashlib
import json
import sys
from types import SimpleNamespace

import pytest

from runtime.process_host import (
    ControlledProcessHost, ProcessHostContractError, ProcessLaunchError, ProcessLaunchSpec,
    ProcessSubjectRef, ProcessTerminalState,
)
from runtime.process_host import contracts, host


def spec(tmp_path, **options):
    script = tmp_path / "environment_child.py"
    payload = script.read_bytes() if script.exists() else b""
    return ProcessLaunchSpec(
        launch_id="environment-test", executable=sys.executable,
        argv=("-I", "-u", str(script)), cwd=str(tmp_path),
        subject=ProcessSubjectRef("environment-child", "1", str(script),
                                 "sha256:" + hashlib.sha256(payload).hexdigest()),
        **options,
    )


@pytest.mark.parametrize("platform", ["linux", "win32"])
@pytest.mark.parametrize("field", ["inherited_environment", "environment"])
def test_case_aliases_are_distinct_on_linux_and_rejected_on_windows(monkeypatch, tmp_path, platform, field):
    monkeypatch.setattr(contracts, "sys", SimpleNamespace(platform=platform))
    value = ("PATH", "Path") if field == "inherited_environment" else {"PATH": "upper", "Path": "mixed"}
    if platform == "win32":
        with pytest.raises(ProcessHostContractError, match="duplicate names"):
            spec(tmp_path, **{field: value})
    else:
        request = spec(tmp_path, **{field: value})
        assert getattr(request, field) == value


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_exact_inherited_duplicates_remain_invalid(monkeypatch, tmp_path, platform):
    monkeypatch.setattr(contracts, "sys", SimpleNamespace(platform=platform))
    with pytest.raises(ProcessHostContractError, match="duplicate names"):
        spec(tmp_path, inherited_environment=("PATH", " PATH "))
    with pytest.raises(ProcessHostContractError, match="duplicate names"):
        spec(tmp_path, environment={"PATH": "first", " PATH ": "second"})


@pytest.mark.parametrize("field", ["inherited_environment", "environment"])
@pytest.mark.parametrize("name", ["invalid=name", "invalid\0name", "invalid\nname"])
def test_invalid_environment_names_remain_rejected(tmp_path, field, name):
    value = (name,) if field == "inherited_environment" else {name: "value"}
    with pytest.raises(ProcessHostContractError):
        spec(tmp_path, **{field: value})


@pytest.mark.parametrize("value", [None, "invalid\0value", "x" * (contracts.MAX_PROCESS_ENVIRONMENT_VALUE_CHARS + 1)],
                         ids=["not-text", "nul", "too-long"])
def test_invalid_environment_values_remain_rejected(tmp_path, value):
    with pytest.raises(ProcessHostContractError):
        spec(tmp_path, environment={"VARIABLE": value})


def test_inherited_and_explicit_entries_share_the_same_bound(tmp_path):
    names = tuple(f"VAR_{index}" for index in range(contracts.MAX_PROCESS_ENVIRONMENT_ENTRIES))
    assert spec(tmp_path, inherited_environment=names).inherited_environment == names
    with pytest.raises(ProcessHostContractError, match="entry limit"):
        spec(tmp_path, inherited_environment=names, environment={"EXTRA": "value"})


def test_windows_allowlist_and_explicit_override_use_the_same_case_identity(monkeypatch, tmp_path):
    monkeypatch.setattr(contracts, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(host, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(host, "os", SimpleNamespace(environ={"Path": "inherited", "SECRET": "hidden"}))
    request = spec(tmp_path, inherited_environment=("PATH",), environment={"path": "explicit"})
    assert host._build_environment(request) == {"path": "explicit"}


@pytest.mark.parametrize("platform", ["linux", "win32"])
@pytest.mark.parametrize("explicit", [False, True])
def test_missing_allowlisted_environment_is_a_launch_error_without_fallback(monkeypatch, tmp_path, platform, explicit):
    monkeypatch.setattr(contracts, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(host, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(host, "os", SimpleNamespace(environ={"Present": "inherited"}))
    inherited = ("PRESENT" if platform == "win32" else "Present", "MISSING", "OTHER_MISSING")
    request = spec(tmp_path, inherited_environment=inherited,
                   environment={"MISSING": "explicit"} if explicit else {})
    with pytest.raises(ProcessLaunchError) as error:
        host._build_environment(request)
    assert str(error.value) == "allowlisted environment variables are unavailable: MISSING, OTHER_MISSING"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux owns the case-sensitive process environment")
def test_linux_child_receives_both_cases_and_only_the_exact_case_is_overridden(monkeypatch, tmp_path):
    script = tmp_path / "environment_child.py"
    script.write_text(
        "import json, os\n"
        "print(json.dumps([os.environ['SCREPH_ENV_CASE'], os.environ['screph_env_case'], "
        "os.environ.get('SCREPH_ENV_SECRET')]))\n", encoding="utf-8",
    )
    monkeypatch.setenv("SCREPH_ENV_CASE", "upper-inherited")
    monkeypatch.setenv("screph_env_case", "lower-inherited")
    monkeypatch.setenv("SCREPH_ENV_SECRET", "must-not-leak")
    request = spec(tmp_path, inherited_environment=("SCREPH_ENV_CASE", "screph_env_case"),
                   environment={"screph_env_case": "lower-explicit"})
    receipt = ControlledProcessHost().start(request).wait(timeout=10)
    assert receipt.state is ProcessTerminalState.COMPLETED and receipt.exit_code == 0
    assert json.loads(receipt.stdout_tail) == ["upper-inherited", "lower-explicit", None]
    assert receipt.process_tree_cleanup_error == ""
