from __future__ import annotations

from types import SimpleNamespace

import pytest

from ide_interaction.codegen.agent_core.openhands_remote_smoke import (
    run_configured_remote_workspace_smoke,
)


class _SettingsManager:
    def __init__(self, mode="remote_shared") -> None:
        self.values = {
            "codegen.openhands.workspace_mode": mode,
            "codegen.openhands.remote_host": "https://agent.example.test",
            "codegen.openhands.remote_working_dir": "/workspace",
            "codegen.openhands.remote_api_key_secret_id": "secret.remote",
            "codegen.openhands.remote_read_timeout_s": 120,
        }

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and type(value) is not expected_type:
            raise TypeError(key)
        return value


def test_configured_remote_workspace_smoke_uses_production_config_and_secret(
    monkeypatch,
    tmp_path,
):
    captured = {"secret_reads": []}

    class _RemoteWorkspace:
        alive = True

        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)
            self.reset = False

        def get_server_info(self):
            return {"sdk_version": "1.18.0"}

        def execute_command(self, command, cwd, timeout):
            if "unlink(missing_ok=True)" in command:
                return SimpleNamespace(exit_code=0, stdout="", stderr="")
            probe = next(
                (tmp_path / ".screph_openhands" / "remote_probe").glob("*.local")
            )
            token = probe.read_text(encoding="utf-8")
            probe.with_suffix(".remote").write_text(
                f"remote:{token}",
                encoding="utf-8",
            )
            return SimpleNamespace(exit_code=0, stdout=token, stderr="")

        def reset_client(self):
            self.reset = True
            captured["workspace"] = self

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_remote_smoke.load_openhands_runtime_primitives",
        lambda: {"RemoteWorkspace": _RemoteWorkspace},
    )

    result = run_configured_remote_workspace_smoke(
        local_workspace_root=tmp_path,
        settings_manager=_SettingsManager(),
        secret_reader=lambda key, default: (
            captured["secret_reads"].append((key, default)) or "api-secret"
        ),
    )

    assert result["smoke"] == "codegen-openhands-remote-shared"
    assert result["remote_ready"] is True
    assert result["local_to_remote_verified"] is True
    assert result["remote_to_local_verified"] is True
    assert result["screph_tools_importable"] is True
    assert captured["secret_reads"] == [("secret.remote", "")]
    assert captured["workspace"].api_key == "api-secret"
    assert captured["workspace"].reset is True


def test_configured_remote_workspace_smoke_rejects_local_mode(tmp_path):
    with pytest.raises(RuntimeError, match="not remote_shared"):
        run_configured_remote_workspace_smoke(
            local_workspace_root=tmp_path,
            settings_manager=_SettingsManager(mode="local"),
            secret_reader=lambda _key, _default: pytest.fail(
                "local mode must not read a remote secret"
            ),
        )
