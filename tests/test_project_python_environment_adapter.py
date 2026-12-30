from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import jsonschema
import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from screen_selector.selector.persistence.project_python_environment_adapter import (
    PROJECT_ENVIRONMENT_CONTRACT_RELATIVE_PATH,
    ProjectPythonEnvironmentError,
    load_project_python_environment,
    prepare_project_python_environment,
    project_python_command_for_path,
)
from screen_selector.selector.persistence import (
    project_python_environment_adapter as environment_adapter,
)
from screen_selector.selector.application.save_profile_service import (
    iter_project_runtime_dependency_version_options,
    normalize_project_python_environment_profile,
)


def _profile(**overrides) -> dict[str, object]:
    result: dict[str, object] = {
        "enabled": True,
        "manager": "venv",
        "create_pyproject": True,
        "create_requirements": True,
        "sync_dependencies": False,
        "allow_network": False,
        "include_target_dependencies": False,
        "include_ml_dependencies": False,
        "setup_timeout_seconds": 120,
    }
    result.update(overrides)
    return result


def _roots(tmp_path: Path) -> tuple[Path, Path]:
    workspace = tmp_path / "projects"
    project = workspace / "demo"
    project.mkdir(parents=True)
    return workspace, project


def _seed_requirements(path: Path) -> tuple[str, ...]:
    return tuple(
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    )


def _requirement_versions(requirements) -> dict[str, str]:
    return {
        canonicalize_name(parsed.name): str(parsed.specifier)
        for parsed in (Requirement(item) for item in requirements)
    }


@pytest.mark.build_tooling
def test_project_baselines_match_runtime_dependency_seed_pins():
    root = Path(__file__).resolve().parents[1]
    source = root / "requirements" / "runtime" / "dependencies" / "source"

    assert _requirement_versions(
        environment_adapter._CV_REQUIREMENTS
    ) == _requirement_versions(_seed_requirements(source / "cv.runtime.in"))
    assert _requirement_versions(
        environment_adapter._SCRIPT_REQUIREMENTS
    ) == _requirement_versions(_seed_requirements(source / "script.runtime.in"))
    assert _requirement_versions(
        environment_adapter._ML_REQUIREMENTS
    ) == _requirement_versions(_seed_requirements(source / "ml.runtime.in"))


def test_save_profile_exposes_every_versioned_project_dependency():
    options = iter_project_runtime_dependency_version_options()
    assert all(label for _, label, _ in options)
    assert {name: version for name, _, version in options} == (
        environment_adapter.PROJECT_RUNTIME_DEPENDENCY_DEFAULT_VERSIONS
    )


def test_project_runtime_does_not_install_host_gui_dependency():
    assert (
        "PySide6" not in environment_adapter.PROJECT_RUNTIME_DEPENDENCY_DEFAULT_VERSIONS
    )
    assert all(
        not Requirement(item).name.lower().startswith("pyside6")
        for item in environment_adapter._SCREPH_AUTOMATION_RUNTIME_REQUIREMENTS
    )


def _prepare(
    workspace: Path,
    project: Path,
    *,
    profile: dict[str, object] | None = None,
    uv_executable: str | Path | None = None,
    language_code: str = "en_US",
):
    return prepare_project_python_environment(
        project_dir=project,
        workspace_root=workspace,
        project_name="Demo project",
        project_target="internal",
        profile=profile or _profile(),
        bootstrap_python=sys.executable,
        uv_executable=uv_executable,
        language_code=language_code,
    )


def test_disabled_profile_does_not_create_environment_files(tmp_path):
    workspace, project = _roots(tmp_path)

    result = _prepare(workspace, project, profile=_profile(enabled=False))

    assert result.status == "disabled"
    assert not (project / ".venv").exists()
    assert not (project / PROJECT_ENVIRONMENT_CONTRACT_RELATIVE_PATH).exists()


def test_disabling_profile_invalidates_an_existing_owned_contract(tmp_path):
    workspace, project = _roots(tmp_path)
    ready = _prepare(workspace, project, profile=_profile(sync_dependencies=True))
    assert ready.status == "ready", ready.message

    disabled = _prepare(
        workspace,
        project,
        profile=_profile(enabled=False),
    )
    assert disabled.status == "disabled"
    loaded = load_project_python_environment(project)
    assert loaded is not None
    assert loaded.payload["status"] == "disabled"
    with pytest.raises(ProjectPythonEnvironmentError, match="not ready"):
        project_python_command_for_path(project / "main.py")


def test_stdlib_backend_creates_ready_isolated_environment_and_contract(tmp_path):
    workspace, project = _roots(tmp_path)

    result = _prepare(
        workspace,
        project,
        profile=_profile(sync_dependencies=True),
    )

    assert result.status == "ready", result.message
    assert result.manager == "venv"
    assert (project / ".venv").is_dir()
    assert (project / "pyproject.toml").is_file()
    assert (project / "requirements.txt").is_file()
    loaded = load_project_python_environment(project)
    assert loaded is not None
    assert loaded.ready
    assert loaded.payload["environment"]["managed_by_screph"] is True
    assert loaded.payload["shared_store"]["mutable_by_agent"] is False
    assert project_python_command_for_path(project / "main.py") == [
        str(result.local_environment_path / "Scripts" / "python.exe")
    ]


def test_existing_external_environment_is_preserved_on_repeated_saves(tmp_path):
    workspace, project = _roots(tmp_path)
    external_marker = project / ".venv" / "owned-by-user.txt"
    external_marker.parent.mkdir()
    external_marker.write_text("keep", encoding="utf-8")

    first = _prepare(workspace, project)
    second = _prepare(workspace, project)

    assert first.status == second.status == "preserved"
    assert external_marker.read_text(encoding="utf-8") == "keep"
    loaded = load_project_python_environment(project)
    assert loaded is not None
    assert loaded.payload["environment"]["managed_by_screph"] is False
    with pytest.raises(ProjectPythonEnvironmentError, match="status=preserved"):
        project_python_command_for_path(project / "main.py")


@pytest.mark.parametrize(
    "contents",
    [
        "[]",
        "{",
        '{"schema_version":"1.0.0","operation_id":"test","status":[]}',
        '{"schema_version":"9.0.0","operation_id":"test","status":"ready"}',
    ],
)
def test_invalid_environment_operation_is_reported_and_keeps_user_environment(
    tmp_path, contents
):
    workspace, project = _roots(tmp_path)
    marker = project / ".venv" / "owned-by-user.txt"
    marker.parent.mkdir()
    marker.write_text("keep", encoding="utf-8")
    assert _prepare(workspace, project).status == "preserved"
    operation = project / ".screph/environment-operation.json"
    operation.write_text(contents, encoding="utf-8")
    with pytest.raises(ProjectPythonEnvironmentError, match="operation journal"):
        load_project_python_environment(project)
    result = _prepare(workspace, project)
    assert result.status == "failed"
    assert "operation journal" in result.message
    assert marker.read_text(encoding="utf-8") == "keep"
    assert json.loads(operation.read_text(encoding="utf-8"))["status"] == "failed"


@pytest.mark.parametrize(
    (
        "language_code",
        "expected_message",
        "expected_diagnostic",
        "expected_requirements_comment",
    ),
    (
        (
            "ru_RU",
            "Существующая .venv сохранена",
            "не принадлежит Screph",
            "Общая runtime-база",
        ),
        (
            "en_US",
            "The existing .venv was preserved",
            "not managed by Screph",
            "Shared runtime baseline",
        ),
        (
            "zh_CN",
            "现有 .venv 已保留",
            "不由 Screph 管理",
            "共享运行时基线",
        ),
    ),
)
def test_environment_contract_diagnostics_use_the_selected_language(
    tmp_path,
    language_code,
    expected_message,
    expected_diagnostic,
    expected_requirements_comment,
):
    workspace, project = _roots(tmp_path)
    (project / ".venv").mkdir()

    result = _prepare(
        workspace,
        project,
        language_code=language_code,
    )
    payload = json.loads(result.contract_path.read_text(encoding="utf-8"))

    assert result.status == "preserved"
    assert expected_message in result.message
    assert expected_diagnostic in payload["diagnostics"][0]["message"]
    assert expected_requirements_comment in (project / "requirements.txt").read_text(
        encoding="utf-8"
    )


def test_existing_dependency_files_are_not_overwritten(tmp_path):
    workspace, project = _roots(tmp_path)
    pyproject = project / "pyproject.toml"
    requirements = project / "requirements.txt"
    pyproject_text = (
        "[project]\nname='owned-by-user'\nversion='1.0.0'\n"
        "dependencies=['rich==13.7.0']\n"
    )
    pyproject.write_text(pyproject_text, encoding="utf-8")
    requirements.write_text("rich==13.7.0\n", encoding="utf-8")

    result = _prepare(workspace, project)

    assert result.status == "prepared", result.message
    assert pyproject.read_text(encoding="utf-8") == pyproject_text
    assert requirements.read_text(encoding="utf-8") == "rich==13.7.0\n"


def test_unowned_pyproject_is_not_automatically_executed(tmp_path):
    workspace, project = _roots(tmp_path)
    pyproject = project / "pyproject.toml"
    pyproject.write_text(
        "[project]\nname='owned-by-user'\nversion='1.0.0'\n"
        "dependencies=['definitely-not-a-real-package==1']\n",
        encoding="utf-8",
    )

    result = _prepare(
        workspace,
        project,
        profile=_profile(sync_dependencies=True, allow_network=True),
    )

    assert result.status == "prepared"
    assert any(
        item["code"] == "unowned_dependency_configuration_not_executed"
        for item in result.diagnostics
    )


def test_missing_ml_profile_requests_an_explicit_install_action(tmp_path):
    workspace, project = _roots(tmp_path)

    result = _prepare(
        workspace,
        project,
        profile=_profile(
            include_ml_dependencies=True,
            sync_dependencies=True,
            missing_component_action="ask",
        ),
    )

    assert result.status == "action_required"
    assert any(item["id"] == "torch" for item in result.missing_components)
    assert not (project / PROJECT_ENVIRONMENT_CONTRACT_RELATIVE_PATH).exists()


def test_contract_matches_published_json_schema(tmp_path):
    workspace, project = _roots(tmp_path)
    _prepare(workspace, project)
    repository_root = Path(__file__).resolve().parents[1]
    schema = json.loads(
        (
            repository_root
            / "schemas"
            / "screph-project-python-environment-1.0.0.schema.json"
        ).read_text(encoding="utf-8")
    )
    payload = json.loads(
        (project / PROJECT_ENVIRONMENT_CONTRACT_RELATIVE_PATH).read_text(
            encoding="utf-8"
        )
    )

    jsonschema.Draft202012Validator(schema).validate(payload)


def test_uv_uses_central_store_outside_project_when_available(tmp_path):
    uv = shutil.which("uv")
    if not uv:
        pytest.skip("uv is not installed")
    workspace, project = _roots(tmp_path)

    result = _prepare(
        workspace,
        project,
        profile=_profile(manager="uv", sync_dependencies=True),
        uv_executable=uv,
    )

    assert result.status == "ready"
    assert result.manager == "uv"
    assert result.shared_cache_path == tmp_path / ".screph" / "python" / "uv-cache"
    assert result.shared_cache_path.is_dir()
    assert (project / "uv.lock").is_file()
    assert (project / ".venv").exists()
    assert not (project / ".venv").is_symlink()
    assert not (project / ".venv").is_junction()
    loaded = load_project_python_environment(project)
    assert loaded is not None
    assert (
        loaded.payload["environment"]["storage_mode"]
        == "shared_runtime_profile_with_project_overlay"
    )
    assert loaded.payload["shared_store"]["kind"] == "runtime_profile"
    assert result.shared_profile_path is not None
    assert result.shared_profile_path.is_relative_to(tmp_path / ".screph" / "python")


def test_selected_versions_are_reported_before_shared_profile_install(tmp_path):
    workspace, project = _roots(tmp_path)
    profile = _profile(
        sync_dependencies=True,
        include_target_dependencies=True,
        missing_component_action="ask",
        dependency_versions={"PyAutoGUI": "0.9.55"},
    )

    result = prepare_project_python_environment(
        project_dir=project,
        workspace_root=workspace,
        project_name="Demo project",
        project_target="screph_automate",
        profile=profile,
        bootstrap_python=sys.executable,
        language_code="en_US",
    )

    assert result.status == "action_required"
    pyautogui = next(
        item for item in result.missing_components if item["id"] == "pyautogui"
    )
    assert pyautogui["requested_version"] == "0.9.55"
    assert not (project / "pyproject.toml").exists()


def test_explicit_python_version_mismatch_fails_without_autodiscovery(tmp_path):
    workspace, project = _roots(tmp_path)
    result = _prepare(
        workspace,
        project,
        profile=_profile(python_version="3.11.9", missing_component_action="ask"),
    )
    assert result.status == "failed"
    assert not (project / ".venv").exists()
    assert "Selected Python" in result.message


def test_missing_explicit_uv_is_reported_as_an_action_request(tmp_path, monkeypatch):
    workspace, project = _roots(tmp_path)

    monkeypatch.setattr(
        environment_adapter,
        "_resolve_uv",
        lambda **_kwargs: (None, ""),
    )
    result = _prepare(
        workspace,
        project,
        profile=_profile(manager="uv", missing_component_action="ask"),
    )

    assert result.status == "action_required"
    assert result.missing_components == (
        {
            "id": "uv",
            "title": "uv",
            "kind": "tool",
            "requested_version": "",
            "installable": False,
            "network_allowed": False,
        },
    )
    assert not (project / "pyproject.toml").exists()


def test_shared_profile_identity_changes_with_dependency_version():
    baseline = _profile(
        include_target_dependencies=True,
        dependency_versions={"PyAutoGUI": "0.9.54"},
    )
    changed = _profile(
        include_target_dependencies=True,
        dependency_versions={"PyAutoGUI": "0.9.55"},
    )
    baseline_profile = environment_adapter._normalize_profile(baseline)
    changed_profile = environment_adapter._normalize_profile(changed)
    baseline_requirements = environment_adapter._requirements_for_target(
        "screph_automate", baseline_profile
    )
    changed_requirements = environment_adapter._requirements_for_target(
        "screph_automate", changed_profile
    )

    assert environment_adapter._shared_profile_id(
        python_version="3.12.10", dependencies=baseline_requirements
    ) != environment_adapter._shared_profile_id(
        python_version="3.12.10", dependencies=changed_requirements
    )


def test_projects_with_same_profile_share_baseline_but_keep_distinct_overlays(tmp_path):
    workspace = tmp_path / "projects"
    first = workspace / "one"
    second = workspace / "two"
    first.mkdir(parents=True)
    second.mkdir(parents=True)
    profile = _profile(sync_dependencies=True)

    first_result = _prepare(workspace, first, profile=profile)
    second_result = _prepare(workspace, second, profile=profile)

    assert first_result.status == second_result.status == "ready", (
        first_result.message,
        second_result.message,
    )
    assert first_result.shared_profile_path == second_result.shared_profile_path
    assert first_result.local_environment_path != second_result.local_environment_path
    first_pth = next(
        (first / ".venv" / "Lib" / "site-packages").glob("screph_shared_*.pth")
    )
    second_pth = next(
        (second / ".venv" / "Lib" / "site-packages").glob("screph_shared_*.pth")
    )
    first_ref = first_pth.read_text(encoding="utf-8").strip()
    second_ref = second_pth.read_text(encoding="utf-8").strip()
    assert (
        first_pth.parent / first_ref
    ).resolve() == first_result.shared_profile_path / "Lib" / "site-packages"
    assert (
        second_pth.parent / second_ref
    ).resolve() == second_result.shared_profile_path / "Lib" / "site-packages"


def test_existing_python_can_be_reused_as_read_only_runtime_profile(tmp_path):
    workspace, project = _roots(tmp_path)
    result = prepare_project_python_environment(
        project_dir=project,
        workspace_root=workspace,
        project_name="Demo project",
        project_target="internal",
        profile=_profile(sync_dependencies=True),
        bootstrap_python=sys.executable,
        existing_runtime_python=sys.executable,
        language_code="en_US",
    )

    assert result.status == "ready"
    assert result.shared_profile_path is not None
    manifest = json.loads(
        (result.shared_profile_path / ".screph-runtime-profile.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["external"] is True
    assert manifest["python_source"] == "existing_runtime"

    # The selection is persisted in the profile descriptor.  A later save
    # without an explicit picker must keep using the same read-only runtime
    # instead of silently switching back to the application interpreter.
    repeated = prepare_project_python_environment(
        project_dir=project,
        workspace_root=workspace,
        project_name="Demo project",
        project_target="internal",
        profile=_profile(sync_dependencies=True),
        language_code="en_US",
    )
    assert repeated.status == "ready"
    assert repeated.shared_profile_path == result.shared_profile_path
    manifest_path = result.shared_profile_path / ".screph-runtime-profile.json"
    manifest_path.write_text("{}", encoding="utf-8")
    failed = _prepare(workspace, project, profile=_profile(sync_dependencies=True))
    assert failed.status == "failed"
    assert "external runtime" in failed.message
    assert not load_project_python_environment(project).ready
    assert result.local_environment_path.is_dir()


@pytest.mark.parametrize("version", ["3.12", ">=3.12", "latest", ""])
def test_python_profile_requires_an_exact_patch_version(version):
    with pytest.raises(ValueError, match="python_version"):
        normalize_project_python_environment_profile({"python_version": version})


def test_dependency_profile_rejects_unknown_packages_and_specifiers():
    with pytest.raises(ValueError, match="unknown packages"):
        normalize_project_python_environment_profile(
            {"dependency_versions": {"unknown-package": "1.0.0"}}
        )
    with pytest.raises(ValueError, match="PEP 440"):
        normalize_project_python_environment_profile(
            {"dependency_versions": {"PyAutoGUI": ">=0.9"}}
        )


@pytest.mark.parametrize("value", [1, "true", None])
def test_profile_boolean_fields_are_strict(tmp_path, value):
    workspace, project = _roots(tmp_path)

    with pytest.raises(ProjectPythonEnvironmentError, match="enabled"):
        _prepare(workspace, project, profile=_profile(enabled=value))
