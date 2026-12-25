"""Lazy Codex host admission. Importing this module never launches a process."""

from __future__ import annotations

import atexit
import hashlib
import json
import os
from pathlib import Path
import threading

from .client import CodexClient
from .errors import CodexError
from .host import CodexHost
from .policy import account_launch_config, child_environment, launch_command
from .rpc import CodexRpcClient


_lock = threading.RLock()
_hosts: dict[str, CodexHost] = {}
_publications: dict[str, object] = {}


def host_identity(executable: Path, home: Path, provider=None, *, inherit_user_config=False) -> str:
    stat = executable.stat()
    value = [str(executable.resolve()), stat.st_size, stat.st_mtime_ns, str(home.resolve()),
             provider.launch_config() if provider else account_launch_config(inherit_user_config=inherit_user_config),
             provider.identity() if provider else None]
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def get_host(*, executable, home, client_factory=CodexRpcClient, cancelled=None, provider=None,
             inherit_user_config=False) -> CodexHost:
    executable, home = Path(executable).resolve(), Path(home).resolve()
    if not executable.is_file():
        raise CodexError("Select an installed Codex executable", code="runtime_unavailable")
    if inherit_user_config and (provider is not None or not home.is_dir()):
        raise CodexError("Select an existing native Codex account directory", code="account_profile_unavailable")
    identity = host_identity(executable, home, provider, inherit_user_config=inherit_user_config)
    key = os.path.normcase(str(home.resolve()))
    with _lock:
        existing = _hosts.get(key)
        if existing is not None and existing.running:
            if existing.identity != identity:
                raise CodexError("The active Codex host uses another runtime; finish its tasks first",
                                 code="runtime_incompatible")
            return existing
        if existing is not None:
            if existing.shutdown() is not True:
                raise CodexError("Codex process cleanup is still pending", code="stop_unconfirmed")
            _remove_closed_host(key)
        home.mkdir(parents=True, exist_ok=True)
        publication = None
        if client_factory is CodexRpcClient:
            from project_core.locking import AdvisoryFileLock
            from .discovery import HostPublication

            # Serialize both initialization and publication across processes.
            # An occupied ownership lock with an unreachable endpoint never
            # permits a second Codex process.
            admission = AdvisoryFileLock(home / "screph-host-start.lock", timeout_seconds=20)
            admission.acquire()
            startup_owns_publication = False
            try:
                publication = HostPublication(home, identity)
                remote = publication.existing_or_claim()
                if remote:
                    _hosts[key] = remote
                    return remote
                startup_owns_publication = True
                return _start_host(executable, home, key, identity, client_factory, cancelled, publication, provider,
                                   inherit_user_config=inherit_user_config)
            except BaseException:
                if publication and not startup_owns_publication:
                    publication.close()
                raise
            finally:
                admission.release()
        return _start_host(executable, home, key, identity, client_factory, cancelled, provider=provider,
                           inherit_user_config=inherit_user_config)


def _start_host(executable, home, key, identity, client_factory, cancelled, publication=None, provider=None,
                *, inherit_user_config=False):
    host = None
    try:
        from runtime.dependencies.codex import CodexRuntimeError, probe, runtime_lock

        try:
            probe(executable)
            home.mkdir(parents=True, exist_ok=True)
            work = home / "work"
            work.mkdir(exist_ok=True)
            # Construct the inert owner before any process is spawned. Even
            # observer registration/runtime-lock release can then fail without
            # losing custody of an already returned client.
            host = CodexHost(None, identity=identity, inherit_user_config=inherit_user_config,
                             start_maintenance=False)
            _hosts[key] = host
            if publication is not None:
                _publications[key] = publication
            with runtime_lock():
                environment = child_environment(home)
                if provider:
                    environment.update(provider.environment())
                config = provider.launch_config() if provider else account_launch_config(inherit_user_config=inherit_user_config)
                rpc = client_factory(launch_command(str(executable), config),
                                     cwd=str(work), env=environment, server_requests=True)
                host.attach_rpc(rpc)
        except CodexRuntimeError as exc:
            raise CodexError(str(exc), code=exc.code) from exc
        rpc.request("initialize", {"clientInfo": {"name": "screph", "title": "Screph", "version": "1.0.0"},
                                   "capabilities": {"experimentalApi": True}}, cancelled=cancelled)
        rpc.notify("initialized")
        if not host.running:
            raise CodexError("Codex host is unavailable", code="runtime_disconnected")
        if publication is not None:
            publication.publish(host)
        host.start_maintenance()
        return host
    except BaseException:
        try:
            if host is not None:
                if host.shutdown() is True:
                    _remove_closed_host(key)
            elif publication is not None:
                publication.close()
        except Exception:
            # Preserve the startup failure while the existing registry keeps
            # an owner whose process/publication cleanup remains incomplete.
            pass
        raise


def _remove_closed_host(key: str) -> None:
    publication = _publications.get(key)
    if publication is not None:
        publication.close()
        _publications.pop(key, None)
    _hosts.pop(key, None)


def connect(*, executable, home, role: str, client_factory=CodexRpcClient, cancelled=None, provider=None,
            inherit_user_config=False) -> CodexClient:
    with _lock:
        host = get_host(executable=executable, home=home, client_factory=client_factory, cancelled=cancelled, provider=provider,
                        inherit_user_config=inherit_user_config)
        return CodexClient(host, role)


def shutdown_idle() -> None:
    with _lock:
        for key, host in tuple(_hosts.items()):
            if host.shutdown_if_idle() is True:
                _remove_closed_host(key)


def shutdown_all() -> None:
    with _lock:
        for key, host in tuple(_hosts.items()):
            try:
                if host.shutdown() is True:
                    _remove_closed_host(key)
            except Exception:
                # Process/publication cleanup failure retains its registry
                # owner and must not prevent cleanup of independent hosts.
                continue


atexit.register(shutdown_all)
