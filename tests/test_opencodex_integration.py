"""Optional provider routing, credentials, history and lifecycle boundaries."""

from dataclasses import replace
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import httpx
import pytest

from runtime.agent_hosts.codex.errors import CodexError
from runtime.agent_hosts.codex.provider import CodexProvider
from runtime.agent_hosts.codex.service import get_host, host_identity
from runtime.agent_hosts.opencodex.client import OpenCodexConnection, parse_models
from runtime.agent_hosts.opencodex.settings import normalize_url
from test_codex_shared_host import host_factory
from test_codex_windows import Settings


@pytest.mark.parametrize("url", ["http://example.com/v1", "https://user:secret@example.com/v1",
    "https://example.com/v1?api_key=x", "https://example.com/v1#x", "file:///v1", "https://example.com/responses"])
def test_invalid_endpoints_are_rejected_before_credentials(url):
    with pytest.raises(ValueError):
        normalize_url(url)


def test_model_catalog_retains_namespace_and_declared_vision():
    models = parse_models({"data": [
        {"id": "kimi/k2", "capabilities": {"supports_vision": True}},
        {"id": "qwen/qwen3"}, {"id": "gpt-native"},
        {"id": "combo/cost", "is_combo": True}, {"id": "alias/fast", "alias_of": "kimi/k2"}]})
    assert [m.id for m in models] == ["kimi/k2", "qwen/qwen3"]
    assert models[0].modalities == ("text", "image") and models[1].modalities == ("text",)
    with pytest.raises(CodexError):
        parse_models({"data": [{"id": "kimi/k2"}, {"id": "kimi/k2"}]})


def test_proxy_discovery_uses_only_get_and_never_follows_redirects(monkeypatch):
    settings = Settings()
    settings.set_setting("codex_agent.opencodex.mode", "external")
    settings.set_setting("codex_agent.opencodex.base_url", "https://proxy.example/v1")
    storage = SimpleNamespace(get_secret=lambda _: json.dumps({"key": "private-proxy-key", "revision": "r1"}))
    requests = []
    def respond(request):
        requests.append(request)
        if request.url.path == "/healthz":
            assert "x-opencodex-api-key" not in request.headers
            return httpx.Response(200, json={"service": "opencodex", "status": "ok", "version": "2.55.0"})
        assert request.headers["x-opencodex-api-key"] == "private-proxy-key"
        return httpx.Response(302, headers={"Location": "https://another.example/v1/models"})
    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: real_client(transport=httpx.MockTransport(respond), **kwargs))
    with pytest.raises(CodexError) as caught:
        OpenCodexConnection(settings, secret_store=storage).discover()
    assert "private-proxy-key" not in str(caught.value)
    assert [(r.method, r.url.path) for r in requests] == [("GET", "/healthz"), ("GET", "/v1/models")]


def test_connection_captures_endpoint_and_keeps_keys_out_of_settings():
    settings, values = Settings(), {}
    storage = SimpleNamespace(get_secret=lambda key: values.get(key, ""), set_secret=lambda key, value: values.update({key: value}) or True)
    connection = OpenCodexConnection(settings, secret_store=storage)
    connection.save_key("private-key")
    key, revision = connection.credential()
    assert key == "private-key" and revision
    assert "private-key" not in json.dumps(settings.data)
    settings.set_setting("codex_agent.opencodex.base_url", "https://other.example/v1")
    assert connection.base_url == "http://127.0.0.1:10101/v1"
    storage.set_secret(connection.key_ref, json.dumps({"key": "rotated", "revision": "r2"}))
    assert connection.credential() == (key, revision)


def test_provider_configuration_reuses_host_and_never_uses_chatgpt_auth(host_factory, tmp_path, monkeypatch):
    from runtime.agent_hosts.codex.policy import child_environment, launch_command

    acquire, created = host_factory
    account = acquire()
    provider = CodexProvider("http://127.0.0.1:10101/v1", "key-revision", "private-key")
    config = provider.launch_config()
    assert "forced_login_method" not in config
    assert config["model_providers.opencodex.requires_openai_auth"] is False
    assert "private-key" not in repr(provider) + str(launch_command("codex.exe", config))
    monkeypatch.setenv("SCREPH_OPENCODEX_API_KEY", "ambient-key")
    assert "SCREPH_OPENCODEX_API_KEY" not in child_environment(tmp_path)
    assert host_identity(Path(sys.executable), tmp_path, provider) != host_identity(Path(sys.executable), tmp_path)
    # The account home cannot be silently repointed to another provider.
    with pytest.raises(CodexError, match="another runtime"):
        get_host(executable=sys.executable, home=tmp_path / "home", provider=provider)
    assert account.running and len(created) == 1


def test_backend_uses_same_native_loop_and_isolates_provider_history(host_factory, tmp_path, monkeypatch):
    from ai_agent.backends.codex.backend import CodexBackend
    import ai_agent.backends.codex.backend as backend
    from ai_agent.chat.request_builder import build_workspace_chat_request
    from ai_agent.chat.workspace_store import AgentWorkspaceStore
    from ai_agent.conversations.store import ConversationStore
    from llm.core.codex_routes import CodexRoute
    import llm.core.codex_routes as routes
    from runtime.agent_hosts.codex.client import CodexClient

    host = host_factory[0]()
    model = parse_models({"data": [{"id": "kimi/fixture"}]})[0]
    route = CodexRoute("opencodex", Path(sys.executable), tmp_path, model, "proxy:kimi", CodexProvider("http://127.0.0.1:10101/v1", "r1"))
    monkeypatch.setattr(routes, "resolve_route", lambda *_, **__: route)
    monkeypatch.setattr(backend, "connect", lambda **kwargs: CodexClient(host, kwargs["role"]))
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False)
    binding = ConversationStore(store)
    binding.select("codex", model.id, profile_id="opencodex")
    request = build_workspace_chat_request(store, text="Inspect", invocation_context={}, context_snapshot={})
    runtime = SimpleNamespace(settings_manager=Settings())
    first = CodexBackend().run(request, runtime=runtime)
    assert first.status == "completed", first
    assert first.metadata["connection"] == "opencodex"
    second = CodexBackend().run(request, runtime=runtime)
    assert second.status == "completed" and first.metadata["native_thread_id"] == second.metadata["native_thread_id"]
    calls = host.rpc.request("fixture/inspect")["requests"]
    native = [r for r in calls if r["method"] in {"thread/start", "thread/resume"}]
    assert all(r["params"]["modelProvider"] == "opencodex" for r in native)
    assert all(r["params"]["config"]["features.shell_tool"] is False for r in native)
    with pytest.raises(ValueError, match="provider"):
        binding.select("codex", "qwen/other", profile_id="opencodex")
    route = replace(route, identity="other-proxy:kimi")
    blocked = CodexBackend().run(request, runtime=runtime)
    assert blocked.diagnostics["code"] == "conversation_scope_changed"


def test_managed_environment_has_no_ambient_accounts_or_personal_homes(tmp_path, monkeypatch):
    from runtime.agent_hosts.opencodex.service import isolated_environment, initial_config, validate_config
    monkeypatch.setenv("OPENAI_API_KEY", "do-not-copy")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "do-not-copy")
    env = isolated_environment(tmp_path, tmp_path / "runtime")
    assert "OPENAI_API_KEY" not in env and "ANTHROPIC_API_KEY" not in env
    assert Path(env["CODEX_HOME"]).is_dir() and Path(env["USERPROFILE"]).is_relative_to(tmp_path)
    config = tmp_path / "proxy/config.json"
    config.parent.mkdir()
    config.write_text(json.dumps(initial_config()))
    validate_config(tmp_path)
    config.write_text('{"hostname":"0.0.0.0"}')
    with pytest.raises(CodexError) as caught:
        validate_config(tmp_path)
    assert caught.value.code == "opencodex_config_invalid"


def test_installer_rejects_modified_bootstrap_before_executing(tmp_path):
    from runtime.dependencies.opencodex import extract_bun
    archive = tmp_path / "bun.tgz"
    archive.write_bytes(b"untrusted executable archive")
    with pytest.raises(CodexError) as caught:
        extract_bun(archive, tmp_path / "bun.exe")
    assert caught.value.code == "integrity_error" and not (tmp_path / "bun.exe").exists()


@pytest.mark.parametrize("fail_publication", [False, True])
def test_optional_install_is_atomic_and_uses_only_frozen_packages(tmp_path, monkeypatch, fail_publication):
    from runtime.dependencies import opencodex as installer
    import utils.server_client

    started = []
    monkeypatch.setattr(utils.server_client, "download_url_to_file", lambda **kwargs: Path(kwargs["destination"]).write_bytes(b"fixture"))
    monkeypatch.setattr(installer, "extract_bun", lambda archive, target: target.write_bytes(b"fixture executable"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ambient-secret")

    def start(exe, args, cwd, env, **kwargs):
        assert args == ("install", "--frozen-lockfile", "--ignore-scripts")
        assert "ANTHROPIC_API_KEY" not in env
        assert (cwd / "bun.lock").is_file() and Path(env["USERPROFILE"]).is_relative_to(cwd)
        started.append(exe)
        package = cwd / "node_modules/@bitkyc08/opencodex"
        (package / "src/cli").mkdir(parents=True)
        (package / "src/cli/index.ts").write_text("// fixture")
        (package / "src/config.ts").write_text("// fixture")
        (package / "LICENSE").write_text("MIT")
        (package / "package.json").write_text(json.dumps({"name": "@bitkyc08/opencodex", "version": installer.VERSION}))
        return SimpleNamespace(wait=lambda _: SimpleNamespace(exit_code=0), close=lambda: None)

    monkeypatch.setattr(installer, "start_process", start)
    if fail_publication:
        def fail(*args, **kwargs):
            raise OSError("publication failed")
        monkeypatch.setattr(installer, "write_text_atomic", fail)
        with pytest.raises(OSError):
            installer.install(root=tmp_path)
        assert not (tmp_path / "active.json").exists()
        assert not any(path.is_dir() for path in tmp_path.iterdir())
    else:
        installed = installer.install(root=tmp_path)
        assert Path(installed) == installer.installation(tmp_path)
        assert installer.install(root=tmp_path) == installed and len(started) == 1
    assert not tuple(tmp_path.glob(".staging-*"))
