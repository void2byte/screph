"""Bounded, best-effort installation and process activity observations.

Only a transient process/installer session and an optional digest of an
already existing remote support-chat identity are sent. No new persistent
identity, credential, account information, hostname, project data or local path.
The receiving service owns IP based aggregation and its privacy policy.
"""

from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from urllib.parse import urlsplit
import uuid

from screph_process.platform_support import current_platform
from utils.app_paths import get_runtime_data_dir
from utils.app_version import load_version_info
from utils.environment import is_production, is_telemetry_enabled
from utils.runtime_detection import is_packaged_runtime


TELEMETRY_HOST = "screph.com"
TELEMETRY_PATH = "/api/v1/installation-events/"
HTTP_TIMEOUT_SECONDS = 2.0
HEARTBEAT_INTERVAL_MS = 5 * 60 * 1000
INSTALLER_SESSION_ENV = "SCREPH_INSTALLATION_SESSION"
_PROCESS_SESSION_ID = str(uuid.uuid4())
_START_EVENT_ID = str(uuid.uuid4())
_PROCESS_STARTED = time.monotonic()
_FALSE_VALUES = {"false", "0", "no", "off"}
_SUPPORT_IDENTITY_UNSET = object()
_SUPPORT_IDENTITY_TIMEOUT_SECONDS = 0.5
_support_identity = _SUPPORT_IDENTITY_UNSET
_support_identity_lock = threading.Lock()
_http_slot = threading.BoundedSemaphore(1)


def _read_existing_support_identity() -> str | None:
    from auth.chat.guest_identity import GuestIdentityStore
    from auth.chat.server_route import REMOTE_ORIGIN

    return GuestIdentityStore().existing_analytics_identity(REMOTE_ORIGIN)


def _session_support_identity() -> str | None:
    global _support_identity
    with _support_identity_lock:
        if _support_identity is _SUPPORT_IDENTITY_UNSET:
            result = []

            def read_existing():
                try:
                    result.append(_read_existing_support_identity())
                except Exception:
                    pass

            try:
                # Native credential providers can stall. This single read
                # never owns Qt state and cannot hold up application exit.
                lookup = threading.Thread(target=read_existing, daemon=True,
                                          name="installation-existing-support-identity")
                lookup.start()
                lookup.join(timeout=_SUPPORT_IDENTITY_TIMEOUT_SECONDS)
                value = result[0] if result else None
                _support_identity = value if (
                    type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value)
                ) else None
            except Exception:
                _support_identity = None
        return _support_identity


def _smoke_invocation() -> bool:
    return any("smoke" in str(value).lower() for value in sys.argv[1:])


def client_telemetry_enabled() -> bool:
    """Source/development and controlled smoke runs never send activity."""
    try:
        return (
            is_packaged_runtime(module_globals=globals())
            and is_production()
            and is_telemetry_enabled()
            and current_platform() in {"windows", "linux"}
            and not _smoke_invocation()
        )
    except Exception:
        return False


def is_official_release_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return (
            parsed.scheme == "https"
            and parsed.hostname == TELEMETRY_HOST
            and parsed.port in {None, 443}
            and parsed.username is None
            and parsed.password is None
        )
    except (TypeError, ValueError):
        return False


def _post_payload(body: bytes) -> None:
    connection = None
    try:
        connection = http.client.HTTPSConnection(
            TELEMETRY_HOST, timeout=HTTP_TIMEOUT_SECONDS,
        )
        connection.request("POST", TELEMETRY_PATH, body=body, headers={
            "Content-Type": "application/json",
            "User-Agent": "Screph installation observations/1",
        })
        connection.getresponse()
    except Exception:
        pass
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass
        _http_slot.release()


def _send_payload(payload: dict) -> None:
    """One fixed-origin request; no redirects, retries, logs or pending queue.

    Socket timeouts alone do not bound DNS or a trickling response. A single
    daemon owns the native request; the caller waits at most two seconds. If
    native networking outlives that budget, later observations are dropped
    until it ends, without retaining a Qt job or spawning additional requests.
    """
    acquired = False
    try:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        acquired = _http_slot.acquire(blocking=False)
        if not acquired:
            return
        worker = threading.Thread(target=_post_payload, args=(body,), daemon=True,
                                  name="installation-observation-http")
        worker.start()
    except Exception:
        if acquired:
            _http_slot.release()
        return
    worker.join(timeout=HTTP_TIMEOUT_SECONDS)


def report_client_event(event: str, *, version: str | None = None) -> None:
    """Call from a bounded background job, never a GUI event handler."""
    try:
        if event not in {"client_started", "client_heartbeat", "update_check"}:
            return
        if not client_telemetry_enabled():
            return
        payload = {
            "schema": 1,
            "event_id": _START_EVENT_ID if event == "client_started" else str(uuid.uuid4()),
            "session_id": _PROCESS_SESSION_ID,
            "event": event,
            "version": str(version if version is not None else load_version_info().version)[:64],
            "platform": current_platform(),
        }
        if event == "client_started":
            payload["uptime_seconds"] = 0
        elif event == "client_heartbeat":
            payload["uptime_seconds"] = max(0, int(time.monotonic() - _PROCESS_STARTED))
        support_identity = _session_support_identity()
        if support_identity is not None:
            payload["support_identity"] = support_identity
        _send_payload(payload)
    except Exception:
        pass


def _installer_session(config_dir: str = "") -> dict | None:
    """An explicit, fresh IFW handoff authorizes only this installer CLI."""
    try:
        raw_path = os.environ.get(INSTALLER_SESSION_ENV, "").strip()
        if not raw_path or _smoke_invocation():
            return None
        if os.environ.get("SCREPH_TELEMETRY", "").strip().lower() in _FALSE_VALUES:
            return None
        if os.environ.get("SCREPH_MODE", "").strip().lower() == "development":
            return None
        path = Path(raw_path)
        expected = (Path(config_dir) if config_dir else get_runtime_data_dir()) / "installation-session.json"
        if not path.is_absolute() or path.resolve() != expected.resolve():
            return None
        stat = path.stat()
        age = time.time() - stat.st_mtime
        if not -300 <= age <= 24 * 60 * 60 or stat.st_size > 4096:
            return None
        with path.open("r", encoding="utf-8-sig") as stream:
            session = json.loads(stream.read(4097))
        if session.get("schema") != 1 or session.get("platform") != "windows":
            return None
        if current_platform() != "windows":
            return None
        session_id = str(uuid.UUID(session["session_id"]))
        version = session["version"]
        if type(version) is not str or not version or len(version) > 64:
            return None
        return {"session_id": session_id, "version": version, "platform": "windows"}
    except Exception:
        return None


class PackageDownloadTelemetry:
    """One transfer; callbacks only enqueue, with at most two pending events.

    Sidecars never enter this observer. A completed transfer is published only
    after the signed downloader has returned its verified archive. A daemon
    worker and bounded final join cannot hold up a failed download or CLI exit.
    """

    def __init__(self, session: dict, package_id: str) -> None:
        self._base = {"schema": 1, "event": "package_progress", **session,
                      "transfer_id": str(uuid.uuid4()), "package_id": package_id,
                      "purpose": "dependency"}
        self._condition = threading.Condition()
        self._pending: list[dict] = []
        self._closed = False
        self._thread = None
        self._size = 0
        self._received = 0
        self._last_time = 0.0
        self._last_percent = 0

    @classmethod
    def for_installer(cls, *, config_dir: str, package_id: str, archive_url: str):
        if not re.fullmatch(r"[A-Za-z0-9._:-]{1,200}", package_id):
            return None
        if not is_official_release_url(archive_url):
            return None
        session = _installer_session(config_dir)
        return cls(session, package_id) if session is not None else None

    def _enqueue(self, status: str) -> None:
        payload = {**self._base, "event_id": str(uuid.uuid4()),
                   "file_size": self._size, "bytes_received": self._received,
                   "status": status}
        with self._condition:
            # Keep a waiting started event plus the newest observation. No
            # unbounded queue even if the network is unavailable throughout.
            if len(self._pending) >= 2:
                self._pending[-1] = payload
            else:
                self._pending.append(payload)
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True,
                                                name="installation-observation")
                self._thread.start()
            self._condition.notify()

    def _run(self) -> None:
        while True:
            with self._condition:
                while not self._pending and not self._closed:
                    self._condition.wait()
                if not self._pending:
                    return
                payload = self._pending.pop(0)
            _send_payload(payload)

    def progress(self, label: str, received: int, total: int) -> None:
        try:
            if self._closed or label != "archive":
                return
            if type(total) is not int or type(received) is not int:
                return
            if not 0 < total <= 2 ** 50 or not 0 <= received <= total:
                return
            if self._size and total != self._size:
                return
            if received < self._received:
                return
            first = self._size == 0
            self._size, self._received = total, received
            now = time.monotonic()
            percent = received * 100 // total
            if first or now - self._last_time >= 30 or percent - self._last_percent >= 5:
                self._enqueue("started")
                self._last_time, self._last_percent = now, percent
        except Exception:
            pass

    def finish(self, *, verified: bool) -> None:
        try:
            if self._closed:
                return
            if self._size:
                # A successful return is required, even after 100% of bytes.
                self._enqueue("completed" if verified else "aborted")
            with self._condition:
                self._closed = True
                self._condition.notify()
            if self._thread is not None:
                self._thread.join(timeout=HTTP_TIMEOUT_SECONDS + 0.1)
        except Exception:
            pass
