from pathlib import Path
from types import SimpleNamespace
import importlib

from ide_interaction.codegen.agent_core.runtime_paths import (
    apply_openhands_runtime_environment,
    build_openhands_runtime_paths,
)


def test_build_openhands_runtime_paths_creates_profile_root(monkeypatch, tmp_path):
    temp_root = tmp_path / "runtime_paths_build"
    workspace_root = temp_root / "workspace"
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.runtime_paths.codegen_temp_root",
        lambda: temp_root,
    )

    paths = build_openhands_runtime_paths(
        workspace_root=workspace_root,
        runtime_tag="backend",
    )

    assert paths.workspace_root == workspace_root
    assert paths.runtime_root == temp_root / "openhands_runtime_backend"
    assert paths.profile_root == temp_root / "openhands_runtime_backend" / "profiles"
    assert paths.staging_root == workspace_root / ".screph_openhands" / "staged"
    assert paths.profile_root.is_dir()
    assert paths.staging_root.is_dir()


def test_apply_openhands_runtime_environment_repoints_profile_store(monkeypatch, tmp_path):
    fake_module = SimpleNamespace(_DEFAULT_PROFILE_DIR=Path("C:/old/profiles"))
    real_import_module = importlib.import_module

    def _import_module(name: str):
        if name == "openhands.sdk.llm.llm_profile_store":
            return fake_module
        return real_import_module(name)

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.runtime_paths.importlib.import_module",
        _import_module,
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.runtime_paths.codegen_temp_root",
        lambda: tmp_path / "runtime_paths_env",
    )

    paths = build_openhands_runtime_paths(
        workspace_root=Path("C:/workspace/example"),
        runtime_tag="testenv",
    )

    with apply_openhands_runtime_environment(paths):
        assert fake_module._DEFAULT_PROFILE_DIR == paths.profile_root

    assert fake_module._DEFAULT_PROFILE_DIR == Path("C:/old/profiles")
