"""External delivery is complete, standalone and keeps credentials outside context."""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tomllib
from types import SimpleNamespace

import pytest

from ai_agent.external.connection import read_connection
from ai_agent.external.handoff import create_handoff_bundle, resolve_external_python, _cli_catalog_command


CONFIG = {"url": "http://127.0.0.1:43210/mcp",
          "http_headers": {"Authorization": "Bearer handoff-private-token"}}


@pytest.fixture(autouse=True)
def isolated_shared_workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))


def test_bundle_has_full_task_and_secret_free_project_mcp_config(tmp_path):
    prompt = "Полная задача\n" + "constraint\n" * 12_000
    bundle = create_handoff_bundle(tmp_path, CONFIG, prompt)
    second = create_handoff_bundle(tmp_path, CONFIG, "next")
    assert second.workspace == bundle.workspace
    assert bundle.workspace.name == "Screph"
    assert second.connection_id != bundle.connection_id
    assert second.prompt_path != bundle.prompt_path
    assert second.connection_path != bundle.connection_path
    assert not (bundle.workspace / "TASK.md").exists()
    assert bundle.connection_id not in (bundle.workspace / "AGENTS.md").read_text(encoding="utf-8")
    assert bundle.prompt_path.read_text(encoding="utf-8") == prompt
    repository = bundle.workspace / ".git"
    assert repository.is_dir() and not repository.is_symlink()
    assert (repository / "HEAD").read_text(encoding="ascii") == "ref: refs/heads/main\n"
    assert (repository / "config").read_text(encoding="ascii") == (
        "[core]\n\trepositoryformatversion = 0\n\tfilemode = false\n\tbare = false\n")
    assert not (repository / "commondir").exists()
    assert not (repository / "gitdir").exists()
    assert not (repository / "worktrees").exists()
    assert not bundle.connection_path.is_relative_to(bundle.workspace)
    assert read_connection(bundle.connection_path).bearer == "handoff-private-token"
    config = tomllib.loads((bundle.workspace / ".codex" / "config.toml").read_text(encoding="utf-8"))
    server = config["mcp_servers"]["screph"]
    assert server["required"] is True
    assert server["startup_timeout_sec"] == 15
    assert server["tool_timeout_sec"] == 45
    assert set(server["tools"]) == {"screph_context", "screph_catalog", "screph_call", "screph_skills",
                                    "screph_status", "screph_finish"}
    assert all(row == {"approval_mode": "approve"} for row in server["tools"].values())
    assert server["command"] == str(Path(sys.executable).resolve())
    assert server["args"] == [str(bundle.client_path.with_name("workspace_router.py")),
                              "--registry", str(bundle.registration_path.parent),
                              "--catalog", str(bundle.client_path.with_name("catalog.json")), "--stdio"]
    assert bundle.connection_id not in json.dumps(config)
    assert str(bundle.connection_path) not in json.dumps(config)
    assert json.loads(bundle.registration_path.read_text())["connection_path"] == str(bundle.connection_path)
    for file in bundle.workspace.rglob("*"):
        if file.is_file():
            assert "handoff-private-token" not in file.read_text(encoding="utf-8")
    bundle.remove_connection()
    assert not bundle.connection_path.exists()
    assert not bundle.registration_path.exists()
    assert bundle.prompt_path.is_file()
    assert second.connection_path.is_file()


def test_nested_bundle_is_an_actual_independent_git_repository(tmp_path, monkeypatch):
    executable = shutil.which("git")
    if executable is None:
        pytest.skip("Installed Git is required only to verify the stdlib repository format")
    # Verification reads no personal/system Git config and never runs hooks or
    # inherited fsmonitor commands. Production initialization needs no Git CLI.
    environment = {key: value for key, value in os.environ.items()
                   if not key.upper().startswith("GIT_")}
    environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                       GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")

    def git(directory, *arguments):
        result = subprocess.run([executable, "-C", str(directory), *arguments],
            env=environment, capture_output=True, text=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    parent = tmp_path / "private-source"
    parent.mkdir()
    git(parent, "init", "--quiet", "--template=", "--initial-branch=main")
    (parent / "AGENTS.md").write_text("PRIVATE_ANCESTOR_INSTRUCTIONS", encoding="utf-8")
    (parent / ".codex").mkdir()
    (parent / ".codex" / "config.toml").write_text(
        'developer_instructions="PRIVATE_ANCESTOR_CONFIG"\n', encoding="utf-8")
    original_head = (parent / ".git" / "HEAD").read_bytes()
    task = "Application-only task with exact full text.\n"
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(parent / "ScrephData"))
    bundle = create_handoff_bundle(parent / "ScrephData" / "session" / "external", CONFIG, task)
    assert Path(git(bundle.workspace, "rev-parse", "--show-toplevel")).resolve() == bundle.workspace.resolve()
    assert Path(git(bundle.workspace, "rev-parse", "--absolute-git-dir")).resolve() == (bundle.workspace / ".git").resolve()
    assert git(bundle.workspace, "rev-parse", "--is-inside-work-tree") == "true"
    assert git(bundle.workspace, "rev-parse", "--is-bare-repository") == "false"
    assert git(bundle.workspace, "rev-parse", "--show-superproject-working-tree") == ""
    assert git(bundle.workspace, "symbolic-ref", "HEAD") == "refs/heads/main"
    assert set(git(bundle.workspace, "status", "--porcelain=v1", "--untracked-files=normal").splitlines()) == {
        "?? .codex/", "?? .screph/", "?? AGENTS.md"}
    assert (parent / ".git" / "HEAD").read_bytes() == original_head
    assert bundle.prompt_path.read_text(encoding="utf-8") == task
    assert "PRIVATE_ANCESTOR" not in (bundle.workspace / "AGENTS.md").read_text(encoding="utf-8")
    assert "PRIVATE_ANCESTOR" not in (bundle.workspace / ".codex" / "config.toml").read_text(encoding="utf-8")
    bundle.remove_connection()
    assert not bundle.connection_path.exists()
    assert not bundle.registration_path.exists()
    assert bundle.workspace.is_dir()  # Existing session owner retains the files.


def test_copied_client_runs_in_isolated_python_without_project_imports(tmp_path):
    bundle = create_handoff_bundle(tmp_path, CONFIG, "Use the application tools.")
    client = bundle.client_path
    completed = subprocess.run([sys.executable, str(client), "--help"], cwd=tmp_path,
                               capture_output=True, timeout=15)
    assert completed.returncode == 0
    assert b"--connection" in completed.stdout
    assert b"handoff-private-token" not in completed.stdout + completed.stderr


def test_catalog_examples_use_platform_shell_quoting_and_preserve_literal_paths():
    executable = "C:\\owner's tools\\python.exe"
    connection = "C:\\owner's work\\connection.json"
    assert _cli_catalog_command(executable, connection, ".screph/client.py", windows=True) == (
        "& 'C:\\owner''s tools\\python.exe' '.screph/client.py' --connection "
        "'C:\\owner''s work\\connection.json' catalog")
    executable = "/opt/owner's tools/python"
    connection = "/tmp/owner's work/connection.json"
    assert shlex.split(_cli_catalog_command(executable, connection, ".screph/client.py", windows=False)) == [
        executable, ".screph/client.py", "--connection", connection, "catalog"]


def test_handoff_example_executes_in_host_shell_and_explains_image_and_turn_guards(tmp_path):
    from test_agent_external_client import application_endpoint

    with application_endpoint(tmp_path / "service") as (_path, config, requests):
        bundle = create_handoff_bundle(tmp_path / "owner's bundles", config, "inspect")
        instructions = bundle.instructions_path.read_text(encoding="utf-8")
        command = _cli_catalog_command(sys.executable, bundle.connection_path, bundle.client_path, windows=os.name == "nt")
        assert command in instructions
        assert "screph_status.request_id changes" in instructions
        assert "base64 image data alone is not visual inspection" in instructions
        args = (["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command]
                if os.name == "nt" else ["/bin/sh", "-c", command])
        completed = subprocess.run(args, cwd=bundle.workspace, capture_output=True, timeout=30)
        assert completed.returncode == 0, completed.stderr.decode(errors="replace")
        assert completed.stderr == b""
        assert json.loads(completed.stdout)["observed"]["name"] == "screph_catalog"
        assert len(requests) == 1


def test_copied_stdio_client_returns_sanitized_error_after_stop(tmp_path):
    bundle = create_handoff_bundle(tmp_path, CONFIG, "task")
    bundle.remove_connection()
    completed = subprocess.run(
        [sys.executable, str(bundle.client_path),
         "--connection", str(bundle.connection_path), "--stdio"], cwd=tmp_path,
        input=b'{"jsonrpc":"2.0","id":17,"method":"tools/list"}\n',
        capture_output=True, timeout=15)
    assert completed.returncode == 0
    assert completed.stderr == b""
    reply = json.loads(completed.stdout)
    assert reply["id"] == 17 and reply["error"]["code"] == -32000


def test_generated_instructions_keep_review_in_the_current_desktop_turn(tmp_path):
    bundle = create_handoff_bundle(tmp_path, CONFIG, "Move the selected object after my review.")
    instructions = bundle.instructions_path.read_text(encoding="utf-8")
    continuation = instructions.split("## Review and continuation\n\n", 1)[1].split(
        "If MCP is unavailable", 1)[0]
    assert "keep the current Desktop turn active" in continuation
    assert "do not call screph_finish while review or an owner job is pending" in continuation
    assert "Do not repeat the mutation" in continuation
    assert "sequential screph_status calls, never concurrent calls" in continuation
    assert "at most 60 status polls" in continuation and "remaining task deadline/tool budget" in continuation
    assert "Sleep 2-5 seconds between completed polls" in continuation
    assert "ready == true and request_id != proposal_request_id" in continuation
    assert "reread screph_context and screph_catalog" in continuation
    assert "actual approval/job receipt" in continuation and "inspect the owner's current result again" in continuation
    assert "task.phase is cancelled, blocked or failed" in continuation
    assert "waiting budget expires, stop polling" in continuation
    assert "cannot wake an already-ended Desktop turn" in continuation
    assert "requires another user Send in Desktop" in continuation
    bundle.remove_connection()


def test_copied_cli_calls_live_endpoint_with_full_arguments(tmp_path):
    from test_agent_external_client import application_endpoint

    with application_endpoint(tmp_path / "service") as (_path, config, requests):
        bundle = create_handoff_bundle(tmp_path / "bundles", config, "inspect")
        completed = subprocess.run(
            [sys.executable, str(bundle.client_path),
             "--connection", str(bundle.connection_path), "call", "canvas.inspect",
             "--arguments", '{"id":"элемент"}'],
            cwd=tmp_path, capture_output=True, timeout=15)
        assert completed.returncode == 0, completed.stderr.decode()
        assert completed.stderr == b""
        assert json.loads(completed.stdout)["observed"]["name"] == "screph_call"
        assert requests[0]["params"]["arguments"] == {
            "name": "canvas.inspect", "arguments": {"id": "элемент"}}


def test_frozen_executable_does_not_pretend_to_be_python(tmp_path, monkeypatch):
    monkeypatch.setattr("ai_agent.external.handoff.is_packaged_runtime", lambda **kwargs: True)
    monkeypatch.setattr("ai_agent.external.handoff.resolve_external_python",
                        lambda *_args: (_ for _ in ()).throw(RuntimeError("Python interpreter unavailable")))
    with pytest.raises(RuntimeError, match="Python interpreter"):
        create_handoff_bundle(tmp_path, CONFIG, "task")
    assert not list(tmp_path.iterdir())


def test_packaged_bundle_uses_owner_selected_python_and_resource_sidecars(tmp_path, monkeypatch):
    import ai_agent.external.handoff as handoff

    selected_components = []
    service = SimpleNamespace(python_command_for_component=lambda component: (
        selected_components.append(component) or [str(Path(sys.executable).resolve())]))
    monkeypatch.setattr(handoff, "is_packaged_runtime", lambda **kwargs: True)
    assert resolve_external_python(dependency_service=service) == Path(sys.executable).resolve()
    assert selected_components == ["python.automation"]
    resource_lookups = []
    monkeypatch.setattr(handoff, "get_resource_file", lambda *parts: (
        resource_lookups.append(parts) or Path(handoff.__file__).parent))
    monkeypatch.setattr(handoff, "resolve_external_python", lambda _settings: Path(sys.executable).resolve())
    bundle = handoff.create_handoff_bundle(tmp_path, CONFIG, "packaged task")
    assert resource_lookups == [("ai_agent", "external")]
    assert bundle.client_path.with_name("connection.py").is_file()


def test_packaged_python_unavailable_does_not_fall_back_to_application_executable(monkeypatch):
    monkeypatch.setattr("ai_agent.external.handoff.is_packaged_runtime", lambda **kwargs: True)

    def missing(_component):
        raise RuntimeError("selected runtime unavailable")

    with pytest.raises(RuntimeError, match="Configure Python runtime in Dependencies"):
        resolve_external_python(dependency_service=SimpleNamespace(python_command_for_component=missing))


@pytest.mark.build_tooling
def test_finite_packaging_manifest_delivers_standalone_client_sources():
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads((root / "scripts" / "nuitka_build_manifest.json").read_text(encoding="utf-8"))
    rows = manifest["targets"]["main"]["data_files"]
    for name in ("client.py", "connection.py", "workspace_router.py"):
        assert {"source": "ai_agent\\external\\" + name, "target": "ai_agent/external/" + name} in rows
        assert (root / "ai_agent" / "external" / name).is_file()
    # In the root of the bundle, where an agent looks first.
    assert {"source": "ai_agent\\external\\CONNECT.md", "target": "AGENTS.md"} in rows
    assert (root / "ai_agent" / "external" / "CONNECT.md").is_file()


def test_failed_bundle_leaves_no_live_descriptor(tmp_path):
    config = {**CONFIG, "url": "http://192.0.2.1:1/mcp"}
    with pytest.raises(ValueError):
        create_handoff_bundle(tmp_path, config, "task")
    assert not list(tmp_path.iterdir())


def test_concurrent_sessions_publish_one_project_and_independent_handoffs(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from urllib.parse import parse_qs, urlparse
    from runtime.agent_hosts.codex.desktop import new_task_url
    from ai_agent.external.session import external_catalog

    def create(index):
        return create_handoff_bundle(tmp_path / f"session-{index}" / "external", CONFIG, f"Task {index}")

    with ThreadPoolExecutor(max_workers=4) as pool:
        bundles = list(pool.map(create, range(4)))
    assert len({bundle.workspace for bundle in bundles}) == 1
    assert len({bundle.connection_id for bundle in bundles}) == 4
    assert len({bundle.client_path for bundle in bundles}) == 1
    common = bundles[0].workspace
    configuration = (common / ".codex/config.toml").read_bytes()
    instructions = (common / "AGENTS.md").read_bytes()
    generated = json.loads(bundles[0].client_path.with_name("catalog.json").read_text(encoding="utf-8"))
    originals = {tool.name: tool.input_schema for tool in external_catalog()}
    for tool in generated["tools"]:
        schema = tool["inputSchema"]
        assert schema["properties"].pop("connection_id")["pattern"] == "^[0-9a-f]{32}$"
        schema["required"].remove("connection_id")
        if not schema["required"] and "required" not in originals[tool["name"]]:
            del schema["required"]
        assert schema == originals[tool["name"]]
    for index, bundle in enumerate(bundles):
        assert bundle.prompt_path.read_text(encoding="utf-8") == f"Task {index}"
        assert str(bundle.prompt_path) in json.loads(
            bundle.instructions_path.read_text(encoding="utf-8").split("Read the exact task file ", 1)[1].split(" in full.", 1)[0])
        assert bundle.connection_id in bundle.desktop_prompt
        link = parse_qs(urlparse(new_task_url(bundle.workspace, prompt=bundle.desktop_prompt)).query)
        assert Path(link["path"][0]) == common.resolve()
        assert link["prompt"] == [bundle.desktop_prompt]
        assert bundle.connection_id.encode() not in configuration + instructions
    bundles[0].remove_connection()
    assert all(bundle.connection_path.is_file() and bundle.registration_path.is_file() for bundle in bundles[1:])
    assert (common / ".codex/config.toml").read_bytes() == configuration
    assert not list(common.rglob(".publish-*"))
    for bundle in bundles[1:]:
        bundle.remove_connection()


def test_failed_second_publication_preserves_first_connection_and_project(tmp_path, monkeypatch):
    from ai_agent.external import handoff

    first = create_handoff_bundle(tmp_path / "first", CONFIG, "original task")
    original = first.connection_path.read_bytes()
    original_config = (first.workspace / ".codex/config.toml").read_bytes()

    def fail(*args):
        raise OSError("Cannot publish this routing entry")

    monkeypatch.setattr(handoff, "register_connection", fail)
    with pytest.raises(OSError):
        create_handoff_bundle(tmp_path / "second", CONFIG, "second task")
    assert not list((tmp_path / "second").iterdir())
    assert first.connection_path.read_bytes() == original
    assert first.registration_path.is_file()
    assert first.prompt_path.read_text(encoding="utf-8") == "original task"
    assert (first.workspace / ".codex/config.toml").read_bytes() == original_config
    first.remove_connection()
