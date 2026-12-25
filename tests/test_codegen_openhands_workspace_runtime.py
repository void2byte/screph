from pathlib import Path
from types import SimpleNamespace

import pytest

from ide_interaction.codegen.agent_core.openhands_workspace_runtime import (
    OpenHandsWorkspaceConfiguration,
    create_remote_shared_workspace,
    load_openhands_workspace_configuration,
    verify_remote_shared_workspace,
)
from ide_interaction.codegen.agent_core.contracts import CodegenChatRequest
from ide_interaction.codegen.agent_core.openhands_backend import (
    OpenHandsCodegenChatBackend,
)


class _SettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and type(value) is not expected_type:
            raise TypeError(key)
        return value


def test_local_workspace_configuration_is_the_strict_default():
    configuration = load_openhands_workspace_configuration(
        settings_manager=_SettingsManager()
    )

    assert configuration.mode == "local"
    assert configuration.remote_host == ""
    assert configuration.remote_working_dir == "/workspace"
    assert configuration.remote_read_timeout_s == 600


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"mode": "auto"}, "workspace mode"),
        (
            {"mode": "remote_shared", "remote_host": "localhost:3000"},
            "HTTP",
        ),
        (
            {
                "mode": "remote_shared",
                "remote_host": "http://localhost:3000",
                "remote_working_dir": "workspace",
            },
            "absolute POSIX",
        ),
        (
            {
                "mode": "remote_shared",
                "remote_host": "https://user:secret@example.test/path?debug=1",
            },
            "without credentials",
        ),
        ({"remote_read_timeout_s": 10}, "remote_read_timeout_s"),
    ],
)
def test_workspace_configuration_rejects_ambiguous_remote_values(kwargs, message):
    with pytest.raises(ValueError, match=message):
        OpenHandsWorkspaceConfiguration(**kwargs)


def test_remote_workspace_uses_only_secret_reader_for_api_key():
    captured = {}

    class _RemoteWorkspace:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    configuration = OpenHandsWorkspaceConfiguration(
        mode="remote_shared",
        remote_host="https://agent.example.test",
        remote_working_dir="/workspace",
        remote_api_key_secret_id="secret.remote",
        remote_read_timeout_s=120,
    )
    secret_reads = []

    create_remote_shared_workspace(
        primitives={"RemoteWorkspace": _RemoteWorkspace},
        configuration=configuration,
        secret_reader=lambda key, default: (
            secret_reads.append((key, default)) or "remote-secret"
        ),
    )

    assert secret_reads == [("secret.remote", "")]
    assert captured == {
        "host": "https://agent.example.test",
        "api_key": "remote-secret",
        "working_dir": "/workspace",
        "read_timeout": 120.0,
    }


def test_remote_shared_preflight_proves_mount_and_screph_import(tmp_path):
    commands = []

    class _Workspace:
        alive = True
        host = "http://127.0.0.1:3000"
        working_dir = "/workspace"

        def get_server_info(self):
            return {"sdk_version": "1.18.0"}

        def execute_command(self, command, cwd, timeout):
            commands.append((command, cwd, timeout))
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
            return SimpleNamespace(
                exit_code=0,
                stdout=token,
                stderr="",
            )

    diagnostics = verify_remote_shared_workspace(
        workspace=_Workspace(),
        local_workspace_root=tmp_path,
    )

    assert diagnostics.shared_mount_verified is True
    assert diagnostics.local_to_remote_verified is True
    assert diagnostics.remote_to_local_verified is True
    assert diagnostics.screph_tools_importable is True
    assert diagnostics.server_info["sdk_version"] == "1.18.0"
    assert "openhands_screph_native_tools" in commands[0][0]
    assert "write_text" in commands[0][0]
    assert commands[0][1] == "/workspace"
    assert commands[0][2] == 30.0
    assert not list(
        (tmp_path / ".screph_openhands" / "remote_probe").glob("*.txt")
    )


def test_remote_shared_preflight_fails_closed_on_mount_mismatch(tmp_path):
    workspace = SimpleNamespace(
        alive=True,
        host="http://127.0.0.1:3000",
        working_dir="/workspace",
        get_server_info=lambda: {"sdk_version": "1.18.0"},
        execute_command=lambda *args, **kwargs: SimpleNamespace(
            exit_code=0,
            stdout="wrong workspace",
            stderr="",
        ),
    )

    with pytest.raises(RuntimeError, match="cannot read"):
        verify_remote_shared_workspace(
            workspace=workspace,
            local_workspace_root=tmp_path,
        )


def test_remote_shared_preflight_fails_when_remote_edits_are_not_local(tmp_path):
    class _Workspace:
        alive = True
        host = "http://127.0.0.1:3000"
        working_dir = "/workspace"

        def get_server_info(self):
            return {"sdk_version": "1.18.0"}

        def execute_command(self, command, cwd, timeout):
            if "unlink(missing_ok=True)" in command:
                return SimpleNamespace(exit_code=0, stdout="", stderr="")
            probe = next(
                (tmp_path / ".screph_openhands" / "remote_probe").glob("*.local")
            )
            return SimpleNamespace(
                exit_code=0,
                stdout=probe.read_text(encoding="utf-8"),
                stderr="",
            )

    with pytest.raises(RuntimeError, match="changes are not visible"):
        verify_remote_shared_workspace(
            workspace=_Workspace(),
            local_workspace_root=tmp_path,
        )


def test_backend_selects_remote_conversation_without_local_fallback(
    monkeypatch,
    tmp_path,
):
    manager = _SettingsManager(
        {
            "codegen.openhands.workspace_mode": "remote_shared",
            "codegen.openhands.remote_host": "http://127.0.0.1:3000",
            "codegen.openhands.remote_working_dir": "/workspace",
            "codegen.openhands.remote_api_key_secret_id": "secret.remote",
            "codegen.openhands.remote_read_timeout_s": 120,
        }
    )
    backend = OpenHandsCodegenChatBackend(
        project_json=None,
        output_dir=None,
        settings_manager=manager,
    )
    backend._read_secret = lambda key, default="": "secret-value"
    captured = {}

    class _RemoteWorkspace:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    def remote_conversation(**kwargs):
        captured.update(kwargs)
        return "remote-conversation"

    monkeypatch.setattr(
        "ide_interaction.codegen.agent_core.openhands_backend.verify_remote_shared_workspace",
        lambda **kwargs: SimpleNamespace(
            host=kwargs["workspace"].host,
            working_dir=kwargs["workspace"].working_dir,
            server_info={"sdk_version": "1.18.0"},
        ),
    )
    request = CodegenChatRequest(
        system_prompt="sys",
        user_message="user",
        workspace_root=tmp_path,
        conversation_id="conversation-1",
        persistence_dir=tmp_path / "local-persistence",
    )

    result = backend._create_conversation(
        primitives={
            "RemoteWorkspace": _RemoteWorkspace,
            "RemoteConversation": remote_conversation,
            "LocalConversation": lambda **_kwargs: pytest.fail(
                "local fallback must not run"
            ),
        },
        agent=object(),
        request=request,
        runtime_paths=SimpleNamespace(workspace_root=tmp_path),
        callbacks=["event-callback"],
        token_callbacks=["token-callback"],
    )

    assert result == "remote-conversation"
    assert isinstance(captured["workspace"], _RemoteWorkspace)
    assert captured["workspace"].api_key == "secret-value"
    assert captured["callbacks"] == ["event-callback"]
    assert "token_callbacks" not in captured
    assert captured["delete_on_close"] is False
    assert captured["tags"]["workspace"] == "remote_shared"
