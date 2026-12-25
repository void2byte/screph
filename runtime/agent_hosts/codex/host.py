"""One physical Codex connection, with separately owned conversation leases."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import queue
import math
import threading
import time
import uuid

from .errors import CodexError
from .policy import thread_policy


ACCOUNT_METHODS = frozenset({"account/read", "account/login/start", "account/login/cancel",
                             "account/logout", "account/rateLimits/read", "model/list"})
THREAD_METHODS = frozenset({"thread/read", "thread/resume", "thread/name/set", "thread/archive",
                           "thread/unarchive", "thread/compact/start", "thread/unsubscribe",
                           "turn/start", "turn/steer", "turn/interrupt",
                           "thread/backgroundTerminals/list", "thread/backgroundTerminals/clean",
                           "thread/backgroundTerminals/terminate"})
TERMINAL = frozenset({"completed", "failed", "interrupted"})


def _not_started(packet) -> bool:
    """Only a local no-dispatch result or protocol-level rejection is definite."""
    if packet is None:
        return True
    error = packet.get("error")
    return isinstance(error, dict) and error.get("code") in {-32600, -32601, -32602}


@dataclass
class _Lease:
    role: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    thread_id: str = ""
    events: queue.Queue = field(default_factory=lambda: queue.Queue(maxsize=2048))
    turns: dict[str, str] = field(default_factory=dict)
    approvals: dict = field(default_factory=dict)
    starting_turn: bool = False
    closing: bool = False
    finished: bool = False
    pending_thread: bool = False
    failure: str = ""
    workspace_lock: object = None
    workspace: str = ""
    starting_realtime: bool = False
    dispatching: int = 0
    commands: set[str] = field(default_factory=set)
    mcp_servers: frozenset[str] = frozenset()
    skill_paths: frozenset[str] = frozenset()
    cleanup_lock: object = field(default_factory=threading.Lock)


class CodexHost:
    """Own process lifetime; consumers may only release their own lease.

    Application policy belongs to consumers. This boundary enforces physical
    routing and a finite RPC surface, independently of model-supplied content.
    """

    def __init__(self, rpc, *, identity: str, on_idle=None, inherit_user_config=False,
                 start_maintenance=True):
        self.rpc = None
        self.identity = identity
        self.inherit_user_config = inherit_user_config
        self.epoch = uuid.uuid4().hex
        self._lock = threading.RLock()
        self._admission = threading.Lock()
        self._leases: dict[str, _Lease] = {}
        self._owners: dict[str, str] = {}
        self._starting: _Lease | None = None
        self._early: list[tuple[str, dict]] = []
        self._closed = threading.Event()
        self._shutdown_lock = threading.Lock()
        self._maintenance_stop = threading.Event()
        self._closing = False
        self._on_idle = on_idle
        self._account_control = ""
        self._login_id = ""
        self._early_login_ids: set[str] = set()
        self._maintenance = threading.Thread(target=self._maintain, name="screph-codex-cleanup", daemon=True)
        if rpc is not None:
            self.attach_rpc(rpc)
        if start_maintenance:
            self.start_maintenance()

    def attach_rpc(self, rpc) -> None:
        with self._lock:
            if self.rpc is not None or self._closing:
                raise CodexError("Codex host cannot attach another transport", code="runtime_incompatible")
            # Assign before observer registration: its failure must not orphan
            # a client that has already spawned an OS process.
            self.rpc = rpc
            rpc.observe(self._notification)

    def start_maintenance(self) -> None:
        # Service startup first records this owner, initializes the transport
        # and publishes its endpoint. Maintenance must not close a transport
        # whose initialization is still in flight.
        with self._lock:
            if self._closing or self.rpc is None:
                raise CodexError("Codex host is unavailable", code="runtime_disconnected")
            if self._maintenance.ident is None:
                self._maintenance.start()

    @property
    def running(self):
        return not self._closing and self.rpc is not None and self.rpc.running

    @property
    def in_use(self):
        with self._lock:
            return bool(self._leases)

    def acquire(self, role: str) -> str:
        if role not in {"account", "skills", "inference", "agent", "coding", "codegen", "voice"}:
            raise CodexError("Unknown Codex consumer role", code="invalid_role")
        with self._lock:
            if not self.running:
                raise CodexError("Codex host is unavailable", code="runtime_disconnected")
            lease = _Lease(role)
            self._leases[lease.id] = lease
            return lease.id

    def _lease(self, lease_id: str, *, closing=False) -> _Lease:
        with self._lock:
            lease = self._leases.get(lease_id)
            if lease is None or (lease.closing and not closing):
                raise CodexError("Codex conversation lease is closed", code="lease_closed")
            if not closing and not self.running:
                raise CodexError("Codex host is unavailable", code="runtime_disconnected")
            if lease.failure and not closing:
                raise CodexError("Codex conversation requires recovery", code=lease.failure)
            return lease

    def info(self) -> dict:
        with self._lock:
            return {"identity": self.identity, "epoch": self.epoch, "pid": self.rpc.pid,
                    "running": self.running, "leases": len(self._leases)}

    def claim_workspace(self, lease_id: str, workspace: str) -> None:
        from project_core.locking import AdvisoryFileLock

        path = Path(workspace).resolve(strict=True)
        with self._lock:
            lease = self._lease(lease_id)
            if lease.role not in {"coding", "codegen"} or lease.thread_id or not path.is_dir() or not self.running:
                raise CodexError("This lease cannot claim a code workspace", code="scope_mismatch")
            if lease.workspace_lock is not None:
                raise CodexError("A workspace is already claimed", code="workspace_busy")
            lock = AdvisoryFileLock(path / ".screph-codex-session.lock", timeout_seconds=0)
            lock.acquire()
            lease.workspace, lease.workspace_lock = str(path), lock

    def poll(self, lease_id: str, *, timeout=0.2, limit=128) -> list:
        lease = self._lease(lease_id, closing=True)
        try:
            first = lease.events.get(timeout=min(max(float(timeout), 0), 2))
        except queue.Empty:
            return []
        rows = [first]
        while len(rows) < min(max(int(limit), 1), 128):
            try:
                rows.append(lease.events.get_nowait())
            except queue.Empty:
                break
        return rows

    def barrier(self, lease_id: str, token: str):
        with self._lock:
            self._emit(self._lease(lease_id, closing=True), "screph/barrier", {"id": token})

    def request(self, lease_id: str, method: str, params: dict | None = None, **kwargs) -> dict:
        if method == "thread/unsubscribe":
            lease = self._lease(lease_id)
            if not lease.thread_id or (params or {}).get("threadId") != lease.thread_id:
                raise CodexError("Codex request is outside this conversation", code="scope_mismatch")
            # Unsubscribe is cleanup, not an additional dispatch. It cannot
            # bypass pending callers or background writers on this lease.
            if not self.finish(lease.id):
                raise CodexError("Codex cleanup is still pending", code="stop_unconfirmed")
            return {"status": "unsubscribed"}
        # Reserve before validation, admission waits or dispatch. Closing cannot
        # release this owner while an admitted caller can still submit work.
        # Native start/command markers additionally survive a cancelled waiter.
        with self._lock:
            lease = self._lease(lease_id)
            lease.dispatching += 1
        try:
            return self._request(lease, method, params, **kwargs)
        finally:
            with self._lock:
                lease.dispatching -= 1

    def _request(self, lease: _Lease, method: str, params: dict | None, **kwargs) -> dict:
        if not isinstance(method, str):
            raise CodexError("Invalid Codex method", code="invalid_request")
        if lease.role == "skills" or method.startswith("skills/"):
            return self._skill_request(lease, method, params, **kwargs)
        params = dict(params or {})
        if method in ACCOUNT_METHODS:
            if lease.role != "account":
                raise CodexError("Account control belongs to the account owner", code="scope_mismatch")
            if method in {"account/logout", "account/login/start"}:
                with self._lock:
                    if self._account_control or any((other.thread_id or other.pending_thread) and not other.finished
                                                    for other in self._leases.values()):
                        raise CodexError("Finish active Codex conversations before changing account", code="account_busy")
                    self._account_control = lease.id
            if method == "account/login/cancel" and (self._account_control not in {"", lease.id}
                                                       or self._login_id and params.get("loginId") != self._login_id):
                raise CodexError("Login belongs to another account operation", code="scope_mismatch")
            def identify_account(packet):
                with self._lock:
                    if _not_started(packet):
                        if self._account_control == lease.id:
                            self._account_control, self._login_id = "", ""
                            self._early_login_ids.clear()
                    elif "result" in packet:
                        if method == "account/login/start":
                            self._login_id = str(packet["result"].get("loginId") or "")
                            if self._login_id not in self._early_login_ids:
                                self._early_login_ids.clear()
                                return
                        self._account_control, self._login_id = "", ""
                        self._early_login_ids.clear()

            if method in {"account/login/start", "account/login/cancel", "account/logout"}:
                return self.rpc.request(method, params, on_response=identify_account, **kwargs)
            return self.rpc.request(method, params, **kwargs)
        if method == "thread/start" or method == "thread/resume" and not lease.thread_id:
            return self._start(lease, method, params, **kwargs)
        if method == "thread/list":
            # A consumer's durable index owns the list of conversation IDs. A
            # global native history listing would include other application roles.
            raise CodexError("Use the owning conversation index", code="scope_mismatch")
        if method == "command/exec" and lease.role == "coding":
            if not lease.workspace or str(Path(params.get("cwd", "")).resolve()) != lease.workspace:
                raise CodexError("Coding check has a different workspace", code="scope_mismatch")
            command_id = uuid.uuid4().hex
            with self._lock:
                self._lease(lease.id)
                lease.commands.add(command_id)

            def command_completed(packet):
                if _not_started(packet) or "result" in packet:
                    with self._lock:
                        lease.commands.discard(command_id)

            # Direct exec has no threadId and is absent from backgroundTerminals.
            # A timeout only stops waiting; its late response must end custody.
            return self.rpc.request(method, params, on_response=command_completed, **kwargs)
        if method in {"thread/realtime/start", "thread/realtime/stop"}:
            if lease.role != "voice" or not lease.thread_id or params.get("threadId") != lease.thread_id:
                raise CodexError("Realtime belongs to its voice conversation", code="scope_mismatch")
            if method == "thread/realtime/start":
                if self.inherit_user_config:
                    from .shared_profile_tools import verify_shared_mcp
                    verify_shared_mcp(self.rpc, lease.thread_id, lease.mcp_servers, **kwargs)
                with self._lock:
                    self._lease(lease.id)
                    if lease.starting_realtime:
                        raise CodexError("Realtime is already starting", code="turn_active")
                    lease.starting_realtime = True
                def identify_realtime(packet):
                    if _not_started(packet) or "result" in packet:
                        with self._lock:
                            lease.starting_realtime = False
                return self.rpc.request(method, params, on_response=identify_realtime, **kwargs)
            return self.rpc.request(method, params, **kwargs)
        if method not in THREAD_METHODS or not lease.thread_id or params.get("threadId") != lease.thread_id:
            raise CodexError("Codex request is outside this conversation", code="scope_mismatch")
        if self.inherit_user_config and method in {"turn/start", "turn/steer"}:
            from .shared_profile_tools import verify_shared_mcp
            verify_shared_mcp(self.rpc, lease.thread_id, lease.mcp_servers, **kwargs)
        if method == "turn/start":
            if lease.role != "coding":
                if any(key in params for key in ("permissions", "runtimeWorkspaceRoots")):
                    raise CodexError("Permission overrides are outside this role", code="scope_mismatch")
                params.update(approvalPolicy="never", approvalsReviewer="user", environments=[],
                              sandboxPolicy={"type": "readOnly", "networkAccess": False})
            with self._lock:
                self._lease(lease.id)
                if lease.starting_turn or any(status not in TERMINAL for status in lease.turns.values()):
                    raise CodexError("This conversation already has an active turn", code="turn_active")
                lease.starting_turn = True
            try:
                def identify_turn(packet):
                    if _not_started(packet):
                        with self._lock:
                            lease.starting_turn = False
                        return
                    if "result" not in packet:
                        return
                    turn = packet["result"]["turn"]
                    with self._lock:
                        lease.turns.setdefault(turn["id"], turn.get("status", "inProgress"))
                        lease.starting_turn = False

                result = self.rpc.request(method, params, on_response=identify_turn, **kwargs)
                return result
            except BaseException:
                # A late started event may still identify the submitted turn.
                # Keep the lease until finish() reconciles it; never resubmit.
                raise
        if method in {"turn/interrupt", "turn/steer"}:
            turn_id = params.get("turnId") or params.get("expectedTurnId")
            if turn_id not in lease.turns:
                raise CodexError("Unknown turn for this lease", code="scope_mismatch")
        return self.rpc.request(method, params, **kwargs)

    def _skill_request(self, lease: _Lease, method: str, params, **kwargs):
        """UI-owned preferences; no thread, account or arbitrary RPC authority."""
        if lease.role != "skills" or not isinstance(params, dict):
            raise CodexError("Skill management belongs to the skills owner", code="scope_mismatch")
        if method == "skills/list":
            if (set(params) - {"cwds", "forceReload"}
                    or not isinstance(params.get("cwds"), list)
                    or not 1 <= len(params["cwds"]) <= 8
                    or type(params.get("forceReload", False)) is not bool
                    or any(not isinstance(p, str) or not 0 < len(p) <= 4096
                           or "\x00" in p or not Path(p).is_absolute() for p in params["cwds"])):
                raise CodexError("Invalid skills discovery parameters", code="invalid_request")
            lease.skill_paths = frozenset()
            result = self.rpc.request(method, params, **kwargs)
            paths = set()
            entries = result.get("data")
            if not isinstance(entries, list) or len(entries) > 8:
                raise CodexError("Invalid skills inventory", code="protocol_error")
            for entry in entries:
                skills = entry.get("skills") if isinstance(entry, dict) else None
                if not isinstance(skills, list) or len(skills) > 512:
                    raise CodexError("Invalid skills inventory", code="protocol_error")
                for skill in skills:
                    path = skill.get("path") if isinstance(skill, dict) else None
                    if (not isinstance(path, str) or not 0 < len(path) <= 4096
                            or "\x00" in path or not Path(path).is_absolute()
                            or Path(path).name.lower() != "skill.md"):
                        raise CodexError("Invalid skill path", code="protocol_error")
                    paths.add(str(Path(path).resolve()))
            lease.skill_paths = frozenset(paths)
            return result
        if method == "skills/config/write":
            path = params.get("path")
            if (set(params) != {"path", "enabled"} or type(params.get("enabled")) is not bool
                    or not isinstance(path, str) or not 0 < len(path) <= 4096 or "\x00" in path
                    or not Path(path).is_absolute() or Path(path).name.lower() != "skill.md"
                    or str(Path(path).resolve()) not in lease.skill_paths or not Path(path).is_file()):
                raise CodexError("Select a skill from this inventory before changing it", code="scope_mismatch")
            return self.rpc.request(method, params, **kwargs)
        raise CodexError("This method is outside skill management", code="scope_mismatch")

    def _start(self, lease: _Lease, method: str, params: dict, **kwargs):
        if lease.role in {"account", "skills"} or lease.thread_id:
            raise CodexError("A new conversation lease is required", code="scope_mismatch")
        if lease.role in {"coding", "codegen"} and params.get("cwd") != lease.workspace:
            raise CodexError("Claim the coding workspace before starting", code="scope_mismatch")
        if lease.role != "coding" and any(key in params for key in ("permissions", "runtimeWorkspaceRoots")):
            raise CodexError("Permission overrides are outside this role", code="scope_mismatch")
        params["config"] = {**dict(params.get("config") or {}), **thread_policy(lease.role)}
        if lease.role in {"inference", "voice"}:
            params["config"]["mcp_servers"] = {}
            if method == "thread/start":
                params["dynamicTools"] = []
        if lease.role != "coding":
            params.update(sandbox="read-only", approvalPolicy="never", approvalsReviewer="user")
            if method == "thread/start":
                params["environments"] = []
        if self.inherit_user_config:
            from .shared_profile_tools import restrict_shared_mcp
            lease.mcp_servers = restrict_shared_mcp(self.rpc, params, **kwargs)
        with self._admission:
            with self._lock:
                self._lease(lease.id)
                if lease.thread_id or lease.pending_thread:
                    raise CodexError("This lease already owns a conversation start", code="conversation_busy")
                if self._account_control:
                    raise CodexError("Codex account authorization is changing", code="account_busy")
                requested_id = params.get("threadId", "")
                if requested_id and requested_id in self._owners:
                    raise CodexError("This conversation already has an owner", code="conversation_busy")
                self._starting, self._early = lease, []
                lease.pending_thread = True
            try:
                def identify_thread(packet):
                    if _not_started(packet):
                        with self._lock:
                            if not any(event == "thread/started" for event, _ in self._early):
                                lease.pending_thread = False
                        return
                    if "result" not in packet:
                        return
                    thread_id = packet["result"]["thread"]["id"]
                    if not isinstance(thread_id, str) or not thread_id or requested_id and requested_id != thread_id:
                        raise CodexError("Invalid Codex conversation identity", code="protocol_error")
                    with self._lock:
                        if thread_id in self._owners and self._owners[thread_id] != lease.id:
                            raise CodexError("Codex returned another conversation's identity", code="protocol_error")
                        lease.thread_id = thread_id
                        lease.pending_thread = False
                        self._owners[thread_id] = lease.id
                        early = []
                        if self._starting is lease:
                            early, self._early = self._early, []
                            self._starting = None
                    for event, payload in early:
                        self._notification(event, payload)

                result = self.rpc.request(method, params, on_response=identify_thread, **kwargs)
                if self.inherit_user_config:
                    from .shared_profile_tools import verify_shared_mcp
                    verify_shared_mcp(self.rpc, lease.thread_id, lease.mcp_servers, **kwargs)
                return result
            finally:
                with self._lock:
                    self._starting = None
                    early, self._early = self._early, []
                for event, payload in early:
                    if event == "screph/serverRequest":
                        self.rpc.reject(payload["request_id"])

    def respond(self, lease_id: str, request_id, result: dict) -> None:
        lease = self._lease(lease_id)
        with self._lock:
            if request_id not in lease.approvals:
                raise CodexError("Unknown or already answered Codex request", code="scope_mismatch")
            lease.approvals.pop(request_id)
        self.rpc.respond(request_id, result)

    def _notification(self, method: str, payload: dict):
        raw = payload.get("params", {}) if method == "screph/serverRequest" else payload
        thread_id = raw.get("threadId")
        if method == "thread/started":
            thread_id = (raw.get("thread") or {}).get("id")
        with self._lock:
            if method == "account/login/completed" and self._account_control:
                login_id = str(payload.get("loginId") or "")
                if login_id and login_id == self._login_id:
                    self._account_control, self._login_id = "", ""
                elif login_id and not self._login_id and len(self._early_login_ids) < 8:
                    self._early_login_ids.add(login_id)
            lease = self._leases.get(self._owners.get(thread_id, ""))
            if thread_id and lease is None and self._starting:
                if len(self._early) >= 2048:
                    self._starting.failure = "subscriber_overflow"
                    if method == "screph/serverRequest":
                        self.rpc.reject(payload["request_id"])
                else:
                    self._early.append((method, payload))
                return
            if method == "screph/serverRequest":
                if lease is None or lease.closing or lease.role in {"inference", "voice"}:
                    self.rpc.reject(payload["request_id"])
                    if lease is not None:
                        self._emit(lease, "screph/toolRejected", raw)
                    return
                lease.approvals[payload["request_id"]] = raw
            if lease:
                turn = raw.get("turn") or {}
                if method in {"turn/started", "turn/completed"} and isinstance(turn.get("id"), str):
                    lease.turns[turn["id"]] = turn.get("status", "inProgress")
                self._emit(lease, method, payload)
            elif method.startswith("account/") or method == "screph/disconnected":
                for target in tuple(self._leases.values()):
                    self._emit(target, method, payload)

    def _emit(self, lease: _Lease, method: str, payload: dict):
        try:
            lease.events.put_nowait((method, payload))
        except queue.Full:
            lease.failure = "subscriber_overflow"
            # The lease stays owned/fenced. Its caller sees the failure on the
            # next request, and other conversations keep running.
            while True:
                try:
                    lease.events.get_nowait()
                except queue.Empty:
                    break
            lease.events.put_nowait(("screph/overflow", {"code": lease.failure}))

    def finish(self, lease_id: str, *, timeout=8) -> bool:
        """Stop exactly this conversation and prove its background writers ended."""
        deadline = self._cleanup_deadline(timeout)
        lease = self._lease(lease_id, closing=True)
        if not self._acquire_cleanup(lease, deadline):
            return False
        try:
            return self._finish(lease, deadline=deadline)
        finally:
            lease.cleanup_lock.release()

    @staticmethod
    def _cleanup_deadline(timeout):
        if (type(timeout) not in {int, float} or not math.isfinite(timeout)
                or timeout < 0):
            raise ValueError("Cleanup timeout must be finite and non-negative")
        return time.monotonic() + timeout

    def _acquire_cleanup(self, lease, deadline):
        with self._lock:
            # Fence admission even while another owner drains this lease.
            lease.closing = True
        if lease.cleanup_lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
            return True
        with self._lock:
            lease.failure = "stop_unconfirmed"
        return False

    def _finish(self, lease: _Lease, *, deadline: float) -> bool:
        with self._lock:
            lease.closing = True
            host_closing = self._closing
            if lease.finished and not host_closing:
                return True
        if time.monotonic() >= deadline:
            lease.failure = "stop_unconfirmed"
            return False
        if host_closing or not self.rpc.running:
            lease.finished = self.shutdown()
            if not lease.finished:
                lease.failure = "stop_unconfirmed"
            return lease.finished
        if not lease.thread_id:
            with self._lock:
                close_account_host = self._account_control == lease.id
                if close_account_host:
                    self._closing = True
            if close_account_host:
                # No conversation can start while an auth transition is in
                # flight. Stop this otherwise idle host if the login identity
                # was lost, rather than orphan an OAuth callback.
                lease.finished = self.shutdown()
                if not lease.finished:
                    lease.failure = "stop_unconfirmed"
                return lease.finished
            with self._lock:
                lease.finished = self._closed.is_set() or (not lease.dispatching and not lease.commands
                    and not lease.starting_turn and not lease.pending_thread)
            return lease.finished
        def request(method, params):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CodexError("Codex cleanup deadline reached", code="stop_unconfirmed")
            return self.rpc.request(method, params, timeout=min(2.0, remaining))

        try:
            with self._lock:
                approvals, lease.approvals = tuple(lease.approvals), {}
            for request_id in approvals:
                self.rpc.reject(request_id)
            while self.rpc.running and time.monotonic() < deadline:
                if lease.role == "voice":
                    request("thread/realtime/stop", {"threadId": lease.thread_id})
                with self._lock:
                    active = [turn for turn, status in lease.turns.items() if status not in TERMINAL]
                for turn_id in active:
                    request("turn/interrupt", {"threadId": lease.thread_id, "turnId": turn_id})
                request("thread/backgroundTerminals/clean", {"threadId": lease.thread_id})
                processes = request("thread/backgroundTerminals/list", {"threadId": lease.thread_id, "limit": 100})
                with self._lock:
                    quiet = (not lease.dispatching and not lease.commands and not lease.starting_turn
                             and not lease.starting_realtime and not lease.pending_thread
                             and all(status in TERMINAL for status in lease.turns.values()))
                if (quiet and isinstance(processes.get("data"), list) and not processes["data"]
                        and not processes.get("nextCursor")):
                    request("thread/unsubscribe", {"threadId": lease.thread_id})
                    if time.monotonic() >= deadline:
                        break
                    lease.finished = True
                    return True
                time.sleep(min(.05, max(0.0, deadline - time.monotonic())))
            if not self.rpc.running:
                self.shutdown()
                return self._closed.is_set()
        except CodexError:
            pass
        lease.failure = "stop_unconfirmed"
        return False

    def release(self, lease_id: str, *, timeout=8) -> bool:
        deadline = self._cleanup_deadline(timeout)
        lease = self._lease(lease_id, closing=True)
        if not self._acquire_cleanup(lease, deadline):
            return False
        try:
            if not self._finish(lease, deadline=deadline):
                return False
            with self._lock:
                if self._leases.get(lease.id) is not lease:
                    return True
                if self._closing and not self._closed.is_set():
                    # A global shutdown may start after per-lease cleanup.
                    # Retain custody until that process cleanup is confirmed.
                    lease.failure = "stop_unconfirmed"
                    return False
                self._owners.pop(lease.thread_id, None)
                self._leases.pop(lease.id, None)
                if lease.workspace_lock is not None:
                    lease.workspace_lock.release()
                    lease.workspace_lock = None
                idle = not self._leases
        finally:
            lease.cleanup_lock.release()
        if idle and self._on_idle:
            self._on_idle(self)
        return True

    def _maintain(self):
        while not self._maintenance_stop.wait(1):
            if not self.rpc.running:
                self.shutdown()
                return
            with self._lock:
                closing = [lease.id for lease in self._leases.values() if lease.closing]
            for lease_id in closing:
                try:
                    self.release(lease_id)
                except CodexError:
                    pass

    def shutdown_if_idle(self) -> bool:
        # Commit the shutdown decision under the same lock as acquire(). An
        # IPC borrower can never be admitted between an idle check and closing.
        with self._lock:
            if self._leases:
                return False
            self._closing = True
        return self.shutdown()

    def shutdown(self) -> bool:
        with self._shutdown_lock:
            if self._closed.is_set():
                return True
            with self._lock:
                self._closing = True
            self._maintenance_stop.set()
            try:
                if self.rpc is not None and self.rpc.close() is not True:
                    return False
                with self._lock:
                    for lease in self._leases.values():
                        if lease.workspace_lock is not None:
                            lease.workspace_lock.release()
                            lease.workspace_lock = None
                    self._closed.set()
            except Exception:
                # A failed close keeps the same owner and OS-held workspace
                # locks. A later retry may complete, but admission stays shut.
                return False
            return True
