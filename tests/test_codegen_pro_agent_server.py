import json
import subprocess
import sys
import pytest
import uuid
from pathlib import Path
from types import SimpleNamespace

from ide_interaction.codegen import pro_agent_server
from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
from ide_interaction.agent_handoff_v2.control_store import ControlStore


def test_pro_agent_initialize_returns_codegen_capability():
    response = pro_agent_server.dispatch_json_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": "init-1",
            "method": "initialize",
            "params": {"client": "pytest"},
        }
    )

    assert response["jsonrpc"] == "2.0"
    assert response["id"] == "init-1"
    assert response["result"]["server"]["name"] == "screph-pro-agent"
    assert response["result"]["server"]["version"]
    assert response["result"]["capabilities"]["codegen"]["enabled"] is True
    assert response["result"]["capabilities"]["codegen"]["transport"] == "stdio"


def test_pro_agent_send_task_v2_validates_and_persists_exact_mailbox(
    monkeypatch,
    tmp_path,
):
    session = SimpleNamespace(
        session_id="ctx-session",
        context_path=tmp_path / "runtime" / "codegen" / "sessions" / "ctx-session" / "context.json",
        shutdown_request_path=tmp_path / "runtime" / "codegen" / "sessions" / "ctx-session" / "shutdown_request.json",
    )
    monkeypatch.setattr(pro_agent_server, "ensure_codegen_session", lambda session_id=None: session)
    context_path = session.context_path
    project = tmp_path / "project.json"
    project.write_text(
        json.dumps(
            {
                "$schema": (
                    "https://screph.local/schemas/"
                    "screph-project-0.3.0.schema.json"
                ),
                "json_role": "canonical_project",
                "schema_version": "0.3.0",
                "project_info": {
                    "project_id": str(uuid.uuid4()),
                    "name": "server-v2",
                    "version": "2.0.0",
                    "annotation_timestamp": "2026-07-25T00:00:00Z",
                },
                "artifact_root": "server-v2_artifacts",
                "coordinate_contract": {
                    "space": "screenshot_raw_px",
                    "units": "px",
                    "origin": "top_left",
                },
                "canvas_object_state": {
                    "hidden_ids": {
                        "element": [],
                        "feature": [],
                        "edge": [],
                    },
                    "locked_objects": [],
                },
                "canvas_layer_state": {
                    "layers": [
                        {"id": name, "visible": True, "opacity": 1.0}
                        for name in (
                            "base",
                            "cv",
                            "annotations",
                            "features",
                            "agent",
                            "measurements",
                        )
                    ]
                },
            }
        ),
        encoding="utf-8",
    )
    control_store = ControlStore(tmp_path / "control.sqlite3")
    preparation = prepare_agent_handoff(
        workspace=tmp_path,
        canonical_project_path=project,
        adapter_profile_id="screph_code",
        objective="Generate.",
        control_store=control_store,
    )
    monkeypatch.setattr(
        "ide_interaction.agent_handoff_v2.control_store.ControlStore",
        lambda: control_store,
    )
    request = {
        "jsonrpc": "2.0",
        "id": "ctx-1",
        "method": "codegen.send_task_v2",
        "params": {
            "contract_version": "2.0.0",
            "auto_generate": False,
            "task": preparation.intent.task.to_dict(),
            "transport_path": str(preparation.bundle.transport_path),
            "session_id": session.session_id,
            "workspace": str(tmp_path),
        },
    }

    response = pro_agent_server.dispatch_json_rpc_request(request)

    assert response["result"]["accepted"] is True
    assert response["result"]["request_path"] == str(context_path)
    assert response["result"]["session_id"] == session.session_id
    payload = json.loads(context_path.read_text(encoding="utf-8"))
    assert payload["$schema"] == "screph.codegen_context.v2"
    assert payload["json_role"] == "codegen_agent_task"
    assert payload["mode"] == "codegen"
    assert payload["auto_generate"] is False
    assert payload["output_dir"] == str(tmp_path)
    assert payload["project_handoff"]["task"]["task_id"] == (
        preparation.intent.task.task_id
    )
    assert payload["project_handoff"]["transport"] == (
        preparation.bundle.transport
    )


def test_pro_agent_open_uses_workspace_and_configured_command(monkeypatch, tmp_path):
    captured: dict[str, object] = {}
    session = SimpleNamespace(
        session_id="open-session",
        context_path=tmp_path / "runtime" / "codegen" / "sessions" / "open-session" / "context.json",
        shutdown_request_path=tmp_path / "runtime" / "codegen" / "sessions" / "open-session" / "shutdown_request.json",
    )
    registered_instance = SimpleNamespace(pid=4343, session_id=session.session_id)

    class DummyProcess:
        pid = 4242

        def poll(self):
            return None

    def fake_popen(command, **kwargs):
        captured["command"] = list(command)
        captured["kwargs"] = dict(kwargs)
        return DummyProcess()

    monkeypatch.setenv(
        "SCREPH_PRO_AGENT_CODEGEN_OPEN_COMMAND",
        json.dumps([sys.executable, "-m", "fake.codegen"]),
    )
    monkeypatch.setattr(pro_agent_server.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(pro_agent_server, "ensure_codegen_session", lambda session_id=None: session)
    monkeypatch.setattr(
        pro_agent_server,
        "_wait_for_codegen_session_registration",
        lambda session_id, process, command, **kwargs: registered_instance,
    )

    response = pro_agent_server.dispatch_json_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": "open-1",
            "method": "codegen.open",
            "params": {
                "workspace": str(tmp_path),
                pro_agent_server.CODEGEN_OPEN_WAIT_FOR_SESSION_REGISTRATION_PARAM: True,
            },
        }
    )

    assert response["result"]["accepted"] is True
    assert response["result"]["pid"] == 4343
    assert response["result"]["launcher_pid"] == 4242
    assert response["result"]["session_registered"] is True
    assert captured["command"] == [sys.executable, "-m", "fake.codegen"]
    assert captured["kwargs"]["cwd"] == str(tmp_path)
    assert response["result"]["session_id"]
    assert captured["kwargs"]["env"]["SCREPH_CODEGEN_SESSION_ID"] == response["result"]["session_id"]
    assert captured["kwargs"]["env"]["SCREPH_CODEGEN_CONTEXT_PATH"] == response["result"]["context_path"]
    assert (
        captured["kwargs"]["env"]["SCREPH_CODEGEN_SHUTDOWN_REQUEST_PATH"]
        == response["result"]["shutdown_request_path"]
    )
    assert captured["kwargs"]["env"]["SCREPH_CODEGEN_ATTACH_PARENT_CONSOLE"] == "1"
    assert captured["kwargs"]["env"]["SCREPH_CODEGEN_TRUSTED_WORKSPACE"] == str(
        tmp_path.resolve()
    )
    assert captured["kwargs"]["stdin"] is subprocess.DEVNULL
    assert captured["kwargs"]["stdout"] is subprocess.DEVNULL
    assert captured["kwargs"]["stderr"] is subprocess.DEVNULL
    assert str(Path(__file__).resolve().parents[1]) in captured["kwargs"]["env"]["PYTHONPATH"]


def test_pro_agent_open_uses_hidden_codegen_console(monkeypatch, tmp_path):
    captured: dict[str, object] = {}
    session = SimpleNamespace(
        session_id="hidden-console-session",
        context_path=tmp_path / "runtime" / "codegen" / "sessions" / "hidden-console-session" / "context.json",
        shutdown_request_path=tmp_path / "runtime" / "codegen" / "sessions" / "hidden-console-session" / "shutdown_request.json",
    )

    class DummyProcess:
        pid = 4242

        def poll(self):
            return None

    def fake_popen(command, **kwargs):
        captured["command"] = list(command)
        captured["kwargs"] = dict(kwargs)
        return DummyProcess()

    monkeypatch.setenv(
        "SCREPH_PRO_AGENT_CODEGEN_OPEN_COMMAND",
        json.dumps([sys.executable, "-m", "fake.codegen"]),
    )
    monkeypatch.setattr(pro_agent_server.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(
        pro_agent_server.subprocess,
        "CREATE_NO_WINDOW",
        0x08000000,
        raising=False,
    )
    monkeypatch.setattr(pro_agent_server, "ensure_codegen_session", lambda session_id=None: session)
    monkeypatch.setattr(
        pro_agent_server,
        "_wait_for_codegen_session_registration",
        lambda session_id, process, command, **kwargs: None,
    )

    response = pro_agent_server.dispatch_json_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": "open-hidden-console",
            "method": "codegen.open",
            "params": {
                "workspace": str(tmp_path),
                pro_agent_server.CODEGEN_OPEN_WAIT_FOR_SESSION_REGISTRATION_PARAM: True,
            },
        }
    )

    assert response["result"]["accepted"] is True
    assert captured["kwargs"]["creationflags"] == 0x08000000


def test_codegen_open_env_drops_inherited_workspace_authority_without_explicit_root(
    monkeypatch,
    tmp_path,
):
    session = SimpleNamespace(
        session_id="no-workspace-authority",
        context_path=tmp_path / "context.json",
        shutdown_request_path=tmp_path / "shutdown.json",
    )
    monkeypatch.setenv(
        "SCREPH_CODEGEN_TRUSTED_WORKSPACE",
        str(tmp_path / "stale"),
    )

    env = pro_agent_server._build_codegen_open_env(session)

    assert "SCREPH_CODEGEN_TRUSTED_WORKSPACE" not in env


def test_pro_agent_open_defaults_to_codegen_gui_entry_module_in_source_mode(monkeypatch):
    monkeypatch.delenv("SCREPH_PRO_AGENT_CODEGEN_OPEN_COMMAND", raising=False)
    monkeypatch.delattr(pro_agent_server.sys, "frozen", raising=False)
    monkeypatch.setattr(pro_agent_server.sys, "executable", sys.executable)

    command = pro_agent_server.resolve_codegen_open_command()

    assert command == (
        sys.executable,
        "-P",
        "-m",
        "ide_interaction.codegen.gui_entry",
    )


def test_code_window_process_imports_nothing_from_the_opened_folder(monkeypatch, tmp_path):
    monkeypatch.delenv("SCREPH_PRO_AGENT_CODEGEN_OPEN_COMMAND", raising=False)
    marker = tmp_path / "executed.txt"
    package = tmp_path / "ide_interaction" / "codegen"
    package.mkdir(parents=True)
    for path in (tmp_path / "logging.py", package.parent / "__init__.py"):
        path.write_text(f"open({str(marker)!r}, 'a').close()\n", encoding="utf-8")
    environment = pro_agent_server._build_codegen_open_env(
        SimpleNamespace(session_id="s", context_path=tmp_path / "context.json",
                        shutdown_request_path=tmp_path / "shutdown.json"),
        trusted_workspace=tmp_path,
    )
    executable, *options, _module = pro_agent_server.resolve_codegen_open_command()
    assert options == ["-P", "-m"]

    # The same launch options and environment, without starting a window.
    result = subprocess.run(
        [executable, "-P", "-c", "import logging, ide_interaction.codegen as c; print(c.__file__)"],
        cwd=tmp_path, env=environment, capture_output=True, text=True, timeout=60,
    )

    assert Path(result.stdout.strip()).is_relative_to(Path(pro_agent_server.__file__).parent), result.stderr
    assert not marker.exists()


def test_pro_agent_open_reports_early_codegen_process_exit(monkeypatch, tmp_path):
    session = SimpleNamespace(
        session_id="crash-session",
        context_path=tmp_path / "runtime" / "codegen" / "sessions" / "crash-session" / "context.json",
        shutdown_request_path=tmp_path / "runtime" / "codegen" / "sessions" / "crash-session" / "shutdown_request.json",
    )

    class DummyProcess:
        pid = 9191

        def poll(self):
            return 1

    monkeypatch.setenv(
        "SCREPH_PRO_AGENT_CODEGEN_OPEN_COMMAND",
        json.dumps([sys.executable, "-m", "fake.codegen"]),
    )
    monkeypatch.setattr(pro_agent_server.subprocess, "Popen", lambda command, **kwargs: DummyProcess())
    monkeypatch.setattr(pro_agent_server, "ensure_codegen_session", lambda session_id=None: session)

    response = pro_agent_server.dispatch_json_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": "open-crash",
            "method": "codegen.open",
            "params": {"workspace": str(tmp_path)},
        }
    )

    assert response["error"]["code"] == 5000
    assert "exited during startup" in response["error"]["message"]


def test_pro_agent_open_waits_for_registered_session_and_returns_actual_pid(monkeypatch, tmp_path):
    session = SimpleNamespace(
        session_id="registered-session",
        context_path=tmp_path / "runtime" / "codegen" / "sessions" / "registered-session" / "context.json",
        shutdown_request_path=tmp_path / "runtime" / "codegen" / "sessions" / "registered-session" / "shutdown_request.json",
    )
    list_calls = {"count": 0}
    launch = {}

    class DummyProcess:
        pid = 5251

        def poll(self):
            return None

    class RegisteredInstance:
        pid = 7777
        session_id = "registered-session"
        instance_id = "a" * 32

    monkeypatch.setenv(
        "SCREPH_PRO_AGENT_CODEGEN_OPEN_COMMAND",
        json.dumps([sys.executable, "-m", "fake.codegen"]),
    )
    monkeypatch.setattr(pro_agent_server.subprocess, "Popen", lambda command, **kwargs: launch.update(instance_id=kwargs["env"][pro_agent_server.CODEGEN_LAUNCH_ID_ENV_NAME]) or DummyProcess())
    monkeypatch.setattr(pro_agent_server, "ensure_codegen_session", lambda session_id=None: session)
    monkeypatch.setattr(pro_agent_server.time, "sleep", lambda seconds: None)

    def fake_list_codegen_instances(clean_stale=True):
        list_calls["count"] += 1
        if list_calls["count"] < 3:
            return [RegisteredInstance()]  # An old window in the same session is not ready evidence.
        instance = RegisteredInstance()
        instance.instance_id = launch["instance_id"]
        return [instance]

    monkeypatch.setattr(pro_agent_server, "list_codegen_instances", fake_list_codegen_instances)

    response = pro_agent_server.dispatch_json_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": "open-wait",
            "method": "codegen.open",
            "params": {
                "workspace": str(tmp_path),
                pro_agent_server.CODEGEN_OPEN_WAIT_FOR_SESSION_REGISTRATION_PARAM: True,
            },
        }
    )

    assert response["result"]["accepted"] is True
    assert response["result"]["pid"] == 7777
    assert response["result"]["launcher_pid"] == 5251
    assert response["result"]["session_registered"] is True
    assert list_calls["count"] >= 3


def test_pro_agent_open_returns_without_waiting_for_session_registration_by_default(
    monkeypatch, tmp_path
):
    session = SimpleNamespace(
        session_id="pending-session",
        context_path=tmp_path / "runtime" / "codegen" / "sessions" / "pending-session" / "context.json",
        shutdown_request_path=tmp_path / "runtime" / "codegen" / "sessions" / "pending-session" / "shutdown_request.json",
    )

    class DummyProcess:
        pid = 9090

        def poll(self):
            return None

    monkeypatch.setenv(
        "SCREPH_PRO_AGENT_CODEGEN_OPEN_COMMAND",
        json.dumps([sys.executable, "-m", "fake.codegen"]),
    )
    monkeypatch.setattr(pro_agent_server.subprocess, "Popen", lambda command, **kwargs: DummyProcess())
    monkeypatch.setattr(pro_agent_server, "ensure_codegen_session", lambda session_id=None: session)
    monkeypatch.setattr(
        pro_agent_server,
        "_wait_for_codegen_session_registration",
        lambda session_id, process, command, **kwargs: (_ for _ in ()).throw(
            AssertionError("wait helper should not be used by default")
        ),
    )
    monkeypatch.setattr(pro_agent_server, "list_codegen_instances", lambda clean_stale=True: [])

    response = pro_agent_server.dispatch_json_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": "open-pending",
            "method": "codegen.open",
            "params": {"workspace": str(tmp_path)},
        }
    )

    assert response["result"]["accepted"] is True
    assert response["result"]["pid"] == 9090
    assert response["result"]["launcher_pid"] == 9090
    assert response["result"]["session_registered"] is False


def test_pro_agent_open_defaults_to_codegen_gui_for_packaged_pro_agent_runtime(monkeypatch, tmp_path):
    captured: dict[str, object] = {}
    session = SimpleNamespace(
        session_id="frozen-session",
        context_path=tmp_path / "runtime" / "codegen" / "sessions" / "frozen-session" / "context.json",
        shutdown_request_path=tmp_path / "runtime" / "codegen" / "sessions" / "frozen-session" / "shutdown_request.json",
    )
    registered_instance = SimpleNamespace(pid=6262, session_id=session.session_id)

    class DummyProcess:
        pid = 5252

        def poll(self):
            return None

    def fake_popen(command, **kwargs):
        captured["command"] = list(command)
        captured["kwargs"] = dict(kwargs)
        return DummyProcess()

    monkeypatch.delenv("SCREPH_PRO_AGENT_CODEGEN_OPEN_COMMAND", raising=False)
    monkeypatch.setattr(pro_agent_server.sys, "frozen", True, raising=False)
    fake_executable = tmp_path / "pro_agent.exe"
    fake_executable.write_text("binary", encoding="utf-8")
    monkeypatch.setattr(pro_agent_server.sys, "executable", str(fake_executable))
    monkeypatch.setattr(pro_agent_server.sys, "argv", [str(fake_executable)])
    monkeypatch.setattr(pro_agent_server.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(pro_agent_server, "ensure_codegen_session", lambda session_id=None: session)
    monkeypatch.setattr(
        pro_agent_server,
        "_wait_for_codegen_session_registration",
        lambda session_id, process, command, **kwargs: registered_instance,
    )

    response = pro_agent_server.dispatch_json_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": "open-frozen",
            "method": "codegen.open",
            "params": {
                "workspace": str(tmp_path),
                pro_agent_server.CODEGEN_OPEN_WAIT_FOR_SESSION_REGISTRATION_PARAM: True,
            },
        }
    )

    assert response["result"]["accepted"] is True
    assert response["result"]["pid"] == 6262
    assert response["result"]["launcher_pid"] == 5252
    assert response["result"]["session_registered"] is True
    assert captured["command"] == [str(fake_executable), "--codegen-gui"]
    assert captured["kwargs"]["cwd"] == str(tmp_path)
    assert captured["kwargs"]["env"]["SCREPH_CODEGEN_SESSION_ID"] == response["result"]["session_id"]


@pytest.mark.parametrize(("platform", "suffix"), [("win32", ".exe"), ("linux", "")])
def test_pro_agent_open_defaults_to_codegen_gui_for_compiled_pro_agent_runtime(
    monkeypatch, tmp_path, platform, suffix,
):
    monkeypatch.setattr(pro_agent_server.sys, "platform", platform)
    monkeypatch.delenv("SCREPH_PRO_AGENT_CODEGEN_OPEN_COMMAND", raising=False)
    monkeypatch.delattr(pro_agent_server.sys, "frozen", raising=False)
    monkeypatch.setattr(pro_agent_server, "__compiled__", True, raising=False)
    fake_executable = tmp_path / f"pro_agent{suffix}"
    fake_executable.write_text("binary", encoding="utf-8")
    monkeypatch.setattr(pro_agent_server.sys, "executable", str(fake_executable))
    monkeypatch.setattr(pro_agent_server.sys, "argv", [str(fake_executable)])

    command = pro_agent_server.resolve_codegen_open_command()

    assert command == (str(fake_executable), "--codegen-gui")


@pytest.mark.parametrize(("platform", "suffix"), [("win32", ".exe"), ("linux", "")])
def test_packaged_pro_agent_open_command_uses_absolute_bundle_executable_when_sys_executable_is_relative(
    monkeypatch, tmp_path, platform, suffix,
):
    monkeypatch.setattr(pro_agent_server.sys, "platform", platform)
    bundle_root = tmp_path / "main.dist" / "pro_agent"
    bundle_root.mkdir(parents=True, exist_ok=True)
    fake_executable = bundle_root / f"pro_agent{suffix}"
    fake_executable.write_text("binary", encoding="utf-8")
    fake_server = bundle_root / "ide_interaction" / "codegen" / "pro_agent_server.py"
    fake_server.parent.mkdir(parents=True, exist_ok=True)
    fake_server.write_text("# test", encoding="utf-8")

    monkeypatch.setattr(pro_agent_server.sys, "frozen", True, raising=False)
    monkeypatch.setattr(pro_agent_server.sys, "executable", f"pro_agent{suffix}")
    monkeypatch.setattr(pro_agent_server.sys, "argv", [f"pro_agent{suffix}"])
    monkeypatch.setattr(pro_agent_server, "__file__", str(fake_server), raising=False)

    command = pro_agent_server.resolve_codegen_open_command()

    assert command == (str(fake_executable.resolve()), "--codegen-gui")


def test_pro_agent_runtime_methods_delegate_to_codegen_runtime(monkeypatch):
    instance = pro_agent_server.CodegenInstance(
        pid=111, process_create_time=1000.0, instance_id="a" * 32,
        session_id="session-111", started_at="2026-04-13T10:00:00Z",
        executable="python", cwd="C:/tmp", context_path="C:/tmp/context.json",
        shutdown_request_path="C:/tmp/shutdown.json",
    )

    captured_shutdowns: list[tuple[str, str]] = []

    monkeypatch.setattr(
        pro_agent_server,
        "list_codegen_instances",
        lambda clean_stale=True: [instance],
    )
    monkeypatch.setattr(
        pro_agent_server,
        "write_codegen_shutdown_request_file",
        lambda path, request: captured_shutdowns.append((str(path), request.request_id)) or path,
    )
    monkeypatch.setattr(
        pro_agent_server,
        "terminate_codegen_instances",
        lambda instances: [item.pid for item in instances],
    )

    list_response = pro_agent_server.dispatch_json_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": "list-1",
            "method": "codegen.instances.list",
            "params": {"clean_stale": True},
        }
    )
    shutdown_response = pro_agent_server.dispatch_json_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": "shutdown-1",
            "method": "codegen.request_shutdown",
            "params": {"reason": "update"},
        }
    )
    terminate_response = pro_agent_server.dispatch_json_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": "term-1",
            "method": "codegen.instances.terminate",
            "params": {"instances": [instance.reference()]},
        }
    )

    assert list_response["result"]["instances"][0]["pid"] == 111
    assert shutdown_response["result"]["request_id"]
    assert shutdown_response["result"]["reason"] == "update"
    assert shutdown_response["result"]["target_count"] == 1
    assert terminate_response["result"]["terminated"] == [111]
    assert captured_shutdowns == [
        (str(Path("C:/tmp/shutdown.json")), shutdown_response["result"]["request_id"])
    ]


def test_pro_agent_server_module_supports_stdio_json_rpc():
    request = {
        "jsonrpc": "2.0",
        "id": "subprocess-init",
        "method": "initialize",
        "params": {"client": "pytest"},
    }

    completed = subprocess.run(
        [sys.executable, "-m", "ide_interaction.codegen.pro_agent_server"],
        input=json.dumps(request, ensure_ascii=False),
        text=True,
        capture_output=True,
        check=True,
    )

    response = json.loads(completed.stdout)
    assert response["id"] == "subprocess-init"
    assert response["result"]["server"]["name"] == "screph-pro-agent"
    assert response["result"]["capabilities"]["codegen"]["enabled"] is True


def test_pro_agent_rejects_pid_only_or_partially_valid_termination(monkeypatch):
    monkeypatch.setattr(pro_agent_server, "terminate_codegen_instances", lambda refs: pytest.fail("No partial termination"))
    valid = {"pid": 42, "process_create_time": 1000.0, "instance_id": "a" * 32, "session_id": "s"}
    for params in ({"pids": [42]}, {"instances": [valid, {"pid": 43}]}):
        response = pro_agent_server.dispatch_json_rpc_request({
            "jsonrpc": "2.0", "id": "reject", "method": "codegen.instances.terminate", "params": params,
        })
        assert "error" in response


def test_session_shutdown_does_not_create_a_nonexistent_session(monkeypatch):
    monkeypatch.setattr(pro_agent_server, "list_codegen_instances", lambda **kwargs: [])
    monkeypatch.setattr(pro_agent_server, "ensure_codegen_session", lambda *args: pytest.fail("No phantom session"))
    result = pro_agent_server.handle_codegen_request_shutdown({"session_id": "missing", "reason": "update"})
    assert result["target_count"] == 0
