"""Own one optional proxy; its Codex clients use the existing shared Codex host."""

from __future__ import annotations

import atexit
import json
import logging
import threading
import time

import httpx

from project_core.locking import AdvisoryFileLock, LockUnavailableError
from runtime.agent_hosts.codex.errors import CodexError
from runtime.dependencies.opencodex import VERSION, installation, start_process
from utils.app_paths import get_resource_file, get_runtime_file
from utils.file_publication import write_text_atomic

from .environment import isolated_environment
from .lifecycle import ProxyLifecycle

PORT = 10101
logger = logging.getLogger(__name__)
_lock = threading.RLock()
_owner: ProxyLifecycle | None = None


def state_root():
    return get_runtime_file("agents", "opencodex").resolve()


def initial_config():
    # Provider setup happens in the upstream dashboard. No existing personal
    # account, CLI home, dotenv file, or environment credential is imported.
    return {"hostname": "127.0.0.1", "port": PORT, "runtimeRole": "hub",
        "clientIntegrations": {"codex": False, "grok": False, "claude-desktop": False},
        "claudeCode": {"systemEnv": False}, "codexAutoStart": False, "codexShimAutoRestore": False,
        "syncResumeHistory": False, "defaultProvider": "openai", "defaultModelAliases": False,
        "fastRows": False, "providers": {"openai": {"adapter": "openai-responses",
            "baseUrl": "https://api.openai.com/v1", "authMode": "key", "apiKey": "",
            "models": [], "liveModels": False}},
        "subagentModels": [], "subagentModelsVersion": 1, "subagentModelFallback": [],
        "subagentModelFallbackByModel": {}, "multiAgentGuidanceEnabled": False,
        "shadowCallIntercept": {"enabled": False}, "webSearchSidecar": {"enabled": False},
        "visionSidecar": {"enabled": False}, "emptyCompletionRetry": False,
        "catalogAutoRefresh": {"enabled": False}, "websockets": False}


def validate_config(root):
    path = root / "proxy/config.json"
    try:
        if path.stat().st_size > 4 * 1024**2:
            raise ValueError()
        config = json.loads(path.read_text(encoding="utf-8"))
        if (config.get("hostname") != "127.0.0.1" or config.get("port") != PORT
                or config.get("codexAutoStart") is not False or config.get("codexShimAutoRestore") is not False
                or config.get("syncResumeHistory") is not False
                or config.get("clientIntegrations") != initial_config()["clientIntegrations"]):
            raise ValueError()
    except (OSError, ValueError, AttributeError):
        raise CodexError("OpenCodex isolated configuration requires repair", code="opencodex_config_invalid") from None


def _health(path="/healthz"):
    try:
        with httpx.Client(trust_env=False, timeout=1, follow_redirects=False) as client:
            response = client.get(f"http://127.0.0.1:{PORT}{path}")
            if response.status_code != 200 or len(response.content) > 16384:
                return None
            result = response.json()
            return result if isinstance(result, dict) else None
    except (httpx.HTTPError, ValueError):
        return None


def ensure_started(*, cancelled=None):
    global _owner

    root = state_root()
    root.mkdir(parents=True, exist_ok=True)
    with _lock, AdvisoryFileLock(root / "start.lock", timeout_seconds=20):
        if _owner is not None and _owner.ready:
            validate_config(_owner.root)
            return _owner.process.pid
        if _owner is not None and not shutdown():
            raise CodexError("OpenCodex process cleanup is still pending", code="stop_unconfirmed")
        ownership = AdvisoryFileLock(root / "owner.lock", timeout_seconds=0)
        try:
            ownership.acquire()
        except LockUnavailableError:
            try:
                owner = json.loads((root / "owner.json").read_text(encoding="utf-8"))
                health = _health("/readyz")
                if (health and health.get("service") == "opencodex" and health.get("version") == VERSION
                        and health.get("pid") == owner["pid"] and health.get("port") == PORT and health.get("status") == "ready"):
                    validate_config(root)
                    return owner["pid"]
            except (OSError, ValueError, KeyError):
                pass
            raise CodexError("OpenCodex owner is unavailable", code="opencodex_owner_unavailable") from None
        owner = ProxyLifecycle(root, ownership)
        _owner = owner
        try:
            return _start_owned(owner, cancelled=cancelled)
        except BaseException:
            # Preserve the startup failure. An incomplete teardown remains
            # registered and blocks reuse and new process admission.
            shutdown()
            raise


def _start_owned(owner, *, cancelled=None):
    root = owner.root
    runtime = installation()
    if _health() is not None:
        raise CodexError("OpenCodex port is already in use; select the existing server connection", code="opencodex_port_busy")
    env = isolated_environment(root, runtime)
    config = root / "proxy/config.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    if not config.exists():
        write_text_atomic(config, json.dumps(initial_config(), indent=2), overwrite=False)
    validate_config(root)
    work = root / "work"
    work.mkdir(exist_ok=True)
    if cancelled and cancelled():
        raise CodexError("Cancelled", code="cancelled")
    package = runtime / "node_modules/@bitkyc08/opencodex"
    entry = get_resource_file("runtime", "agent_hosts", "opencodex", "resources", "start.ts")
    process = start_process(runtime / "bun.exe", ("--no-env-file", str(entry), str(package), str(PORT)), work, env)
    owner.attach(process)
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline and process.is_running:
        if cancelled and cancelled():
            raise CodexError("Cancelled", code="cancelled")
        ready = _health("/readyz")
        if (ready and ready.get("service") == "opencodex" and ready.get("version") == VERSION
                and ready.get("pid") == process.pid and ready.get("port") == PORT and ready.get("status") == "ready"):
            validate_config(root)
            owner.publish_ready(VERSION)
            return process.pid
        time.sleep(.15)
    if not process.is_running and process.wait(1).exit_code == 78:
        raise CodexError("OpenCodex configuration is invalid", code="opencodex_config_invalid")
    raise CodexError("OpenCodex did not become ready", code="opencodex_start_failed")


def shutdown() -> bool:
    global _owner
    with _lock:
        if _owner is not None:
            if not _owner.close():
                logger.warning("OpenCodex cleanup is still pending; retaining process ownership")
                return False
            _owner = None
        return True


atexit.register(shutdown)
