"""OS-held single ownership and secret-free discovery of a Screph Codex host."""

from __future__ import annotations

import json
from pathlib import Path
import secrets

from project_core.locking import AdvisoryFileLock, LockUnavailableError
from utils.secure_storage import SecureStorage

from .errors import CodexError
from .ipc import HostEndpoint, PROTOCOL, RemoteHost


class HostPublication:
    def __init__(self, home: Path, identity: str, *, secrets_store=None):
        self.home, self.identity = home, identity
        self.store = secrets_store or SecureStorage(namespace="codex_host")
        self.lock = AdvisoryFileLock(home / "screph-host.lock", timeout_seconds=0)
        self.registry = home / "screph-host.json"
        self.endpoint = None
        self.secret_ref = ""
        self.owned = False

    def existing_or_claim(self):
        try:
            self.lock.acquire()
            self.owned = True
            # The OS lock, not a PID or a stale JSON file, grants ownership.
            if self.registry.is_file():
                try:
                    old = self._read()
                    self.store.delete_secret(old["secret_ref"])
                except (CodexError, KeyError):
                    pass
            return None
        except LockUnavailableError:
            registry = self._read()
            if registry.get("identity") != self.identity:
                raise CodexError("The shared Codex service uses another runtime; finish its tasks first",
                                 code="runtime_incompatible")
            try:
                token = self.store.get_secret(registry["secret_ref"])
            except Exception as exc:
                raise CodexError("Cannot read the shared Codex connection credential", code="host_credentials_unavailable") from exc
            if not token:
                raise CodexError("The shared Codex connection credential is unavailable", code="host_credentials_unavailable")
            remote = RemoteHost(port=registry["port"], token=token, epoch=registry["epoch"], identity=self.identity)
            info = remote.info()
            if info.get("identity") != self.identity or info.get("protocol") != PROTOCOL or not info.get("running"):
                raise CodexError("The shared Codex host cannot be attached", code="host_changed")
            return remote

    def _read(self):
        try:
            if self.registry.stat().st_size > 8192:
                raise ValueError()
            row = json.loads(self.registry.read_text(encoding="utf-8"))
            if (row["protocol"] != PROTOCOL or not isinstance(row["port"], int)
                    or not 0 < row["port"] < 65536
                    or not all(isinstance(row[k], str) and 0 < len(row[k]) <= 128
                               for k in ("epoch", "identity", "secret_ref"))):
                raise ValueError()
            return row
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise CodexError("The shared Codex host is starting or requires recovery", code="host_unavailable") from exc

    def publish(self, host):
        self.secret_ref = "host_" + host.epoch
        token = secrets.token_urlsafe(32)
        if not self.store.set_secret(self.secret_ref, token):
            raise CodexError("Cannot store the shared Codex connection credential", code="host_credentials_unavailable")
        self.endpoint = HostEndpoint(host, token)
        self.endpoint.start()
        row = {"protocol": PROTOCOL, "port": self.endpoint.port, "epoch": host.epoch,
               "identity": self.identity, "secret_ref": self.secret_ref}
        temporary = self.registry.with_suffix(".tmp")
        temporary.write_text(json.dumps(row), encoding="utf-8")
        temporary.replace(self.registry)

    def close(self):
        if self.endpoint is not None:
            self.endpoint.close()
            self.endpoint = None
        if self.owned:
            self.registry.unlink(missing_ok=True)
            if self.secret_ref:
                self.store.delete_secret(self.secret_ref)
            self.lock.release()
            self.owned = False
