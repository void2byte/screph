"""Session-scoped Code/Selector navigation over the existing action broker.

The two small control files are leases, not command mailboxes; they also tell
what the agents do on each side, for the button and the list «Агенты». Navigation
commands and acknowledgements remain ``AgentIdeActionRequestStore`` records in
the exact Codegen session selected by the caller.
"""
from __future__ import annotations

import ctypes
import json
import os
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from PySide6.QtCore import QObject, QTimer, Signal

from ui_common.agents_button import AgentsSummary, CodeAgent, agents_port

from ..agent_ide import (
    AgentIdeActionRecord,
    AgentIdeActionRequest,
    AgentIdeActionRequestStore,
)
from ..agent_ide.contracts import AgentIdeActionResolution, validate_bounded_id
from ..session_runtime import build_codegen_session_paths
from .contracts import NavigationOutcome, ObjectRef


NAVIGATION_COMMAND_SCHEMA = "screph.codegen.navigation_command.v1"
SELECTOR_CONTROL_SCHEMA = "screph.codegen.selector_navigation_control.v1"
CODE_CONTROL_SCHEMA = "screph.codegen.code_navigation_control.v1"
NAVIGATION_REVEAL_ACTION = "navigation.reveal"
NAVIGATION_OPEN_OBJECT_ACTION = "navigation.open_object"
# The person's click on one side brings a window of the other side forward.
NAVIGATION_OPEN_AGENTS_ACTION = "navigation.open_agents"
NAVIGATION_SHOW_CODE_ACTION = "navigation.show_code"
POLL_INTERVAL_MS = 400
LEASE_TTL_SECONDS = 2.0
REQUEST_TTL_SECONDS = 15.0
MAX_CONTROL_BYTES = 16 * 1024
MAX_REQUESTS_PER_POLL = 16
MAX_RECORDS_SCANNED_PER_POLL = 32
LEASE_REFRESH_SECONDS = 0.8


class NavigationBindingError(RuntimeError):
    """The requested session has no exact, live navigation peer."""


@dataclass(frozen=True)
class NavigationCompletion:
    request_id: str
    outcome: NavigationOutcome


def _path_key(value: Path | str) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(value)))


def _selector_control_path(session_id: str) -> Path:
    return build_codegen_session_paths(session_id).session_dir / "navigation_selector_control.json"


def _code_control_path(session_id: str) -> Path:
    return build_codegen_session_paths(session_id).session_dir / "navigation_code_control.json"


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_text = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temporary = Path(temporary_text)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(dict(payload), stream, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            stream.write("\n")
            stream.flush()
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _read_control(path: Path, *, schema: str) -> dict[str, Any]:
    if not path.is_file() or path.stat().st_size > MAX_CONTROL_BYTES:
        raise NavigationBindingError("navigation peer is unavailable")
    with path.open("rb") as stream:
        data = stream.read(MAX_CONTROL_BYTES + 1)
    if len(data) > MAX_CONTROL_BYTES:
        raise NavigationBindingError("navigation control exceeds its size limit")
    try:
        payload = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise NavigationBindingError("navigation control is malformed") from exc
    if not isinstance(payload, dict) or payload.get("$schema") != schema:
        raise NavigationBindingError("navigation control schema is unsupported")
    expires_at = payload.get("expires_at")
    if not isinstance(expires_at, (int, float)) or float(expires_at) <= time.time():
        raise NavigationBindingError("navigation peer lease is stale")
    return payload


def _remove_owned_control(path: Path, *, token_field: str, token: str) -> None:
    try:
        payload = _read_control(
            path,
            schema=(SELECTOR_CONTROL_SCHEMA if token_field == "lease_token" else CODE_CONTROL_SCHEMA),
        )
    except (OSError, NavigationBindingError):
        return
    if payload.get(token_field) == token:
        path.unlink(missing_ok=True)


def _project_id_from_file(path: Path) -> str:
    if not path.is_file() or path.stat().st_size > 32 * 1024 * 1024:
        raise NavigationBindingError("canonical project is unavailable or exceeds its read limit")
    try:
        payload = json.loads(path.read_bytes())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise NavigationBindingError("canonical project cannot be read") from exc
    if not isinstance(payload, dict):
        raise NavigationBindingError("canonical project must be an object")
    project_info = payload.get("project_info")
    project_id = str(
        (project_info.get("project_id") if isinstance(project_info, dict) else "")
        or payload.get("project_id")
        or ""
    ).strip()
    if not project_id:
        raise NavigationBindingError("canonical project has no project_id")
    if len(project_id) > 2048:
        raise NavigationBindingError("canonical project_id exceeds navigation limits")
    return project_id


def _outcome(value: object, *, default_status: str = "failed") -> NavigationOutcome:
    if isinstance(value, NavigationOutcome):
        return value
    if isinstance(value, Mapping):
        status = str(value.get("status") or default_status).strip()
        message = str(value.get("message") or "").strip()
        if not status or len(status) > 64 or len(message) > 8_000:
            raise ValueError("invalid navigation outcome")
        return NavigationOutcome(status, message)
    if value is False:
        return NavigationOutcome("not_found", "Object was not revealed.")
    return NavigationOutcome(default_status, "")


def _handler_outcome(value: object) -> NavigationOutcome:
    if not isinstance(value, (NavigationOutcome, Mapping)):
        return NavigationOutcome(
            "unsupported",
            "Code navigation handler must return a NavigationOutcome.",
        )
    return _outcome(value)


class _NavigationRecordScanner:
    """Incrementally scan a bounded number of broker records per GUI tick."""

    def __init__(self, store: AgentIdeActionRequestStore, session_id: str, *, target="navigation") -> None:
        self._store = store
        self._session_id = session_id
        self._target = target
        self._iterator: os.ScandirIterator[str] | None = None

    def _next_entry(self):
        records_dir = self._store.records_dir
        if self._iterator is None:
            if not records_dir.is_dir():
                return None
            self._iterator = os.scandir(records_dir)
        try:
            return next(self._iterator)
        except StopIteration:
            self._iterator.close()
            self._iterator = None
            return None

    def pending(self) -> tuple[AgentIdeActionRecord, ...]:
        found: list[AgentIdeActionRecord] = []
        scanned = 0
        while scanned < MAX_RECORDS_SCANNED_PER_POLL and len(found) < MAX_REQUESTS_PER_POLL:
            entry = self._next_entry()
            if entry is None:
                break
            scanned += 1
            if not entry.name.endswith(".json") or not entry.is_file(follow_symlinks=False):
                continue
            try:
                with open(entry.path, "rb") as stream:
                    data = stream.read(64 * 1024 + 1)
                if len(data) > 64 * 1024:
                    continue
                record = AgentIdeActionRecord.from_dict(json.loads(data))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
                continue
            if (
                record.status == "pending"
                and record.request.target == self._target
                and record.request.session_id == self._session_id
            ):
                found.append(record)
        return tuple(found)

    def close(self) -> None:
        if self._iterator is not None:
            self._iterator.close()
            self._iterator = None


def _outcome_payload(outcome: NavigationOutcome) -> dict[str, str]:
    normalized = _outcome(outcome)
    return {"status": normalized.status, "message": normalized.message}


def _let_come_forward(pid: object) -> None:
    """Windows lets a program take the front only with leave of the one that has it."""
    if os.name == "nt" and isinstance(pid, int):
        ctypes.windll.user32.AllowSetForegroundWindow(ctypes.c_ulong(pid))


def _told_agent() -> dict[str, str] | None:
    """The chat of this Screph Code that needs the person most."""
    order = ("question", "working", "free")
    agent = min(agents_port().code.values(), key=lambda item: order.index(item.state), default=None)
    return None if agent is None else {"state": agent.state, "detail": agent.detail[:200]}


def _request_payload(
    *,
    command: str,
    ref: ObjectRef | None = None,
    selector: Mapping[str, Any],
    code: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "$schema": NAVIGATION_COMMAND_SCHEMA,
        "command": command,
        "project_id": str(selector["project_id"]),
        "workspace": str(selector["workspace"]),
        "selector_window_id": str(selector["window_id"]),
        "selector_lease_token": str(selector["lease_token"]),
        "code_endpoint_id": str(code["endpoint_id"]),
        "code_endpoint_token": str(code["endpoint_token"]),
        "expires_at": time.time() + REQUEST_TTL_SECONDS,
        "ref": ref.to_dict() if ref is not None else None,
    }


def _validate_command(
    request: AgentIdeActionRequest,
    *,
    expected_action: str,
    selector: Mapping[str, Any],
    code: Mapping[str, Any],
) -> ObjectRef | None:
    payload = request.payload
    if payload.get("$schema") != NAVIGATION_COMMAND_SCHEMA:
        raise ValueError("unsupported navigation command schema")
    if request.target != "navigation" or request.kind != "action":
        raise ValueError("navigation command uses the wrong broker target")
    if request.action_kind != expected_action or payload.get("command") != expected_action.removeprefix("navigation."):
        raise ValueError("navigation command kind mismatch")
    expected = {
        "project_id": selector["project_id"],
        "workspace": selector["workspace"],
        "selector_window_id": selector["window_id"],
        "selector_lease_token": selector["lease_token"],
        "code_endpoint_id": code["endpoint_id"],
        "code_endpoint_token": code["endpoint_token"],
    }
    if any(payload.get(name) != value for name, value in expected.items()):
        raise ValueError("navigation command does not match the bound session lease")
    expires_at = payload.get("expires_at")
    if not isinstance(expires_at, (int, float)) or float(expires_at) <= time.time():
        raise ValueError("navigation command expired")
    if expected_action in (NAVIGATION_OPEN_AGENTS_ACTION, NAVIGATION_SHOW_CODE_ACTION):
        return None
    ref = ObjectRef.from_dict(payload.get("ref"))
    if ref.project_id != selector["project_id"]:
        raise ValueError("navigation object belongs to another project")
    return ref


class SelectorNavigationBinding(QObject):
    """Live Selector owner for one explicit Codegen session."""

    outcome_received = Signal(str, object)

    def __init__(
        self,
        *,
        main_window: QObject,
        session_id: str,
        workspace: Path,
        canonical_project_path: Path,
        project_id: str,
        adapter: object,
    ) -> None:
        super().__init__(main_window)
        self.session_id = validate_bounded_id(session_id, field_name="session_id")
        self.workspace = Path(workspace).resolve()
        self.canonical_project_path = Path(canonical_project_path).resolve()
        self.project_id = str(project_id)
        self.adapter = adapter
        self.window_id = uuid.uuid4().hex
        self.lease_token = uuid.uuid4().hex
        self._closed = False
        self._pending_open: dict[str, float] = {}
        self._last_publish_at = 0.0
        self._last_control: dict[str, Any] | None = None
        paths = build_codegen_session_paths(self.session_id)
        paths.session_dir.mkdir(parents=True, exist_ok=True)
        self._store = AgentIdeActionRequestStore(paths.action_requests_dir)
        self._scanner = _NavigationRecordScanner(self._store, self.session_id)
        self._selector_path = _selector_control_path(self.session_id)
        self._code_path = _code_control_path(self.session_id)
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self.poll)
        self._claim_control()
        self._publish(force=True)
        self._timer.start()

    def _claim_control(self) -> None:
        if not self._selector_path.exists():
            return
        try:
            current = _read_control(self._selector_path, schema=SELECTOR_CONTROL_SCHEMA)
        except NavigationBindingError as exc:
            if "stale" in str(exc) or "unavailable" in str(exc):
                return
            raise
        if current.get("lease_token") != self.lease_token:
            raise NavigationBindingError(
                "another live Selector window already owns this Codegen session"
            )

    def _control(self) -> dict[str, Any]:
        now = time.time()
        control = {
            "$schema": SELECTOR_CONTROL_SCHEMA,
            "session_id": self.session_id,
            "project_id": self.project_id,
            "workspace": _path_key(self.workspace),
            "canonical_project_path": _path_key(self.canonical_project_path),
            "window_id": self.window_id,
            "lease_token": self.lease_token,
            "pid": os.getpid(),
            "issued_at": now,
            "expires_at": now + LEASE_TTL_SECONDS,
        }
        from ui_common.editor_documents import editor_action_display_mode
        control['editor_action_display_mode'] = editor_action_display_mode(getattr(self.parent(), 'settings_manager', None))
        feedback_context = getattr(self, "_feedback_context", None)
        if callable(feedback_context):
            control["feedback_context"] = feedback_context()
        summary = agents_port().summary
        if summary is not None:
            control["agents"] = {"caption": summary.caption, "hint": summary.hint[:1500],
                                 "attention": summary.attention}
        return control

    def _publish(self, *, force: bool = False) -> dict[str, Any]:
        if self._closed:
            raise NavigationBindingError("Selector navigation binding is closed")
        now = time.monotonic()
        if (
            not force
            and self._last_control is not None
            and now - self._last_publish_at < LEASE_REFRESH_SECONDS
        ):
            return dict(self._last_control)
        control = self._control()
        _write_json_atomic(self._selector_path, control)
        self._last_publish_at = now
        self._last_control = control
        return control

    def _code_control(self, selector: Mapping[str, Any]) -> dict[str, Any]:
        code = _read_control(self._code_path, schema=CODE_CONTROL_SCHEMA)
        expected = {
            "session_id": self.session_id,
            "project_id": self.project_id,
            "workspace": _path_key(self.workspace),
            "selector_window_id": self.window_id,
            "selector_lease_token": self.lease_token,
        }
        if any(code.get(name) != value for name, value in expected.items()):
            raise NavigationBindingError("Code navigation endpoint belongs to another binding")
        return code

    def request_open_object(self, ref: ObjectRef) -> str:
        selector = self._publish()
        if ref.project_id != self.project_id:
            raise NavigationBindingError("navigation object belongs to another project")
        code = self._code_control(selector)
        request = AgentIdeActionRequest.create(
            session_id=self.session_id,
            conversation_id=f"navigation_{self.window_id}",
            target="navigation",
            kind="action",
            title="Open project object in Screph Code",
            prompt="Open the bound project object in the Code navigation surface.",
            action_kind=NAVIGATION_OPEN_OBJECT_ACTION,
            payload=_request_payload(command="open_object", ref=ref, selector=selector, code=code),
            requires_confirmation=False,
        )
        self._store.submit(request)
        self._pending_open[request.request_id] = float(request.payload["expires_at"])
        return request.request_id

    def request_show_code(self) -> str | None:
        """Bring the bound Screph Code window forward; None when it is gone."""
        try:
            selector = self._publish()
            code = self._code_control(selector)
        except (OSError, NavigationBindingError):
            return None
        _let_come_forward(code.get("pid"))
        request = AgentIdeActionRequest.create(
            session_id=self.session_id,
            conversation_id=f"navigation_{self.window_id}",
            target="navigation",
            kind="action",
            title="Show the Screph Code window",
            prompt="Bring the bound Code window forward.",
            action_kind=NAVIGATION_SHOW_CODE_ACTION,
            payload=_request_payload(command="show_code", selector=selector, code=code),
            requires_confirmation=False,
        )
        self._store.submit(request)
        self._pending_open[request.request_id] = float(request.payload["expires_at"])
        return request.request_id

    def _tell_agent(self, code: Mapping[str, Any] | None) -> None:
        """The chat of the bound Code window in the list of agents, while that window is there."""
        told = (code or {}).get("agent")
        agents_port().tell_code(self.session_id, CodeAgent(
            str(told.get("state")), str(told.get("detail") or "")[:200], self.request_show_code,
        ) if isinstance(told, Mapping) else None)

    def _open_agents(self) -> NavigationOutcome:
        opener = agents_port().opener
        shown = opener(self.parent()) if opener is not None else None
        return NavigationOutcome("unavailable" if shown is None else "revealed", "")

    def poll(self) -> tuple[NavigationCompletion, ...]:
        if self._closed:
            return ()
        try:
            selector = self._publish()
        except (OSError, NavigationBindingError):
            return ()
        try:
            code = self._code_control(selector)
        except (OSError, NavigationBindingError):
            code = None
        self._tell_agent(code)
        completions: list[NavigationCompletion] = []
        now = time.time()
        for request_id, deadline in tuple(self._pending_open.items()):
            try:
                record = self._store.get(request_id)
            except (OSError, ValueError):
                if now >= deadline:
                    outcome = NavigationOutcome("timeout", "Code navigation request timed out.")
                    self._pending_open.pop(request_id, None)
                    completions.append(NavigationCompletion(request_id, outcome))
                    self.outcome_received.emit(request_id, outcome)
                continue
            if record.status == "pending":
                if code is not None and now < deadline:
                    continue
                try:
                    message = (
                        "Code navigation request timed out."
                        if now >= deadline
                        else "Code navigation endpoint disconnected."
                    )
                    record = self._store.resolve(AgentIdeActionResolution.create(
                        request_id=request_id,
                        status="cancelled",
                        responder="screph",
                        message=message,
                        payload={"outcome": _outcome_payload(NavigationOutcome(
                            "timeout" if now >= deadline else "unavailable", message
                        ))},
                    ))
                except (FileNotFoundError, RuntimeError, ValueError):
                    continue
            raw = record.resolution.payload.get("outcome", {}) if record.resolution else {}
            outcome = _outcome(raw, default_status="failed")
            completion = NavigationCompletion(request_id, outcome)
            completions.append(completion)
            self._pending_open.pop(request_id, None)
            self.outcome_received.emit(request_id, outcome)
        if code is None:
            return tuple(completions)
        records = self._scanner.pending()
        for record in records:
            request = record.request
            if request.action_kind not in (NAVIGATION_REVEAL_ACTION, NAVIGATION_OPEN_AGENTS_ACTION):
                continue
            try:
                ref = _validate_command(
                    request, expected_action=request.action_kind, selector=selector, code=code
                )
                outcome = _handler_outcome(self.adapter.reveal(ref)) if ref is not None else self._open_agents()
                status = "resolved"
            except Exception as exc:
                outcome = NavigationOutcome("rejected", str(exc)[:8_000])
                status = "rejected"
            try:
                self._store.resolve(AgentIdeActionResolution.create(
                    request_id=request.request_id,
                    status=status,
                    responder="screph",
                    message=outcome.message,
                    payload={"outcome": _outcome_payload(outcome)},
                ))
            except (FileNotFoundError, RuntimeError, ValueError):
                continue
        return tuple(completions)

    def close(self) -> None:
        if self._closed:
            return
        editor_documents = getattr(self, 'editor_documents', None)
        if editor_documents is not None:
            editor_documents.close()
        self._closed = True
        self._timer.stop()
        self._scanner.close()
        agents_port().tell_code(self.session_id, None)
        _remove_owned_control(self._selector_path, token_field="lease_token", token=self.lease_token)


class NavigationSessionClient(QObject):
    """Code-side endpoint for one exact Selector-owned Codegen session."""

    outcome_received = Signal(str, object)
    open_object_requested = Signal(object)
    binding_changed = Signal(bool, str)

    def __init__(
        self,
        *,
        session_id: str,
        workspace: Path | str,
        project_id: str,
        parent: QObject | None = None,
        # None instead of an object: only show the window.
        open_object_handler: Callable[[ObjectRef | None], object] | None = None,
        instance_reference: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(parent)
        self.session_id = validate_bounded_id(session_id, field_name="session_id")
        self.workspace = Path(workspace).resolve()
        self.project_id = str(project_id or "").strip()
        if not self.project_id:
            raise ValueError("project_id is required")
        self.endpoint_id = uuid.uuid4().hex
        self.endpoint_token = uuid.uuid4().hex
        self._open_object_handler = open_object_handler
        self.instance_reference = dict(instance_reference or {})
        self._closed = False
        self._pending_reveal: dict[str, float] = {}
        self._handled_open: set[str] = set()
        self._last_binding_state: tuple[bool, str] | None = None
        self._last_publish_at = 0.0
        self._last_control: dict[str, Any] | None = None
        paths = build_codegen_session_paths(self.session_id)
        self._store = AgentIdeActionRequestStore(paths.action_requests_dir)
        self._scanner = _NavigationRecordScanner(self._store, self.session_id)
        self._selector_path = _selector_control_path(self.session_id)
        self._code_path = _code_control_path(self.session_id)
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self.poll)
        self._timer.start()
        self.poll()

    def set_open_object_handler(
        self, handler: Callable[[ObjectRef], object] | None
    ) -> None:
        self._open_object_handler = handler

    def _selector_control(self) -> dict[str, Any]:
        selector = _read_control(self._selector_path, schema=SELECTOR_CONTROL_SCHEMA)
        expected = {
            "session_id": self.session_id,
            "project_id": self.project_id,
            "workspace": _path_key(self.workspace),
        }
        if any(selector.get(name) != value for name, value in expected.items()):
            raise NavigationBindingError("Selector navigation binding identity mismatch")
        return selector

    def _publish(self, selector: Mapping[str, Any]) -> dict[str, Any]:
        monotonic_now = time.monotonic()
        if (
            self._last_control is not None
            and monotonic_now - self._last_publish_at < LEASE_REFRESH_SECONDS
            and self._last_control.get("selector_lease_token") == selector.get("lease_token")
        ):
            return dict(self._last_control)
        if self._code_path.exists():
            try:
                current = _read_control(self._code_path, schema=CODE_CONTROL_SCHEMA)
            except NavigationBindingError as exc:
                if "stale" not in str(exc) and "unavailable" not in str(exc):
                    raise
            else:
                if current.get("endpoint_token") != self.endpoint_token:
                    raise NavigationBindingError(
                        "another live Code window already owns this Codegen session"
                    )
        now = time.time()
        code = {
            "$schema": CODE_CONTROL_SCHEMA,
            "session_id": self.session_id,
            "project_id": self.project_id,
            "workspace": _path_key(self.workspace),
            "selector_window_id": selector["window_id"],
            "selector_lease_token": selector["lease_token"],
            "endpoint_id": self.endpoint_id,
            "endpoint_token": self.endpoint_token,
            "pid": os.getpid(),
            "instance_reference": dict(self.instance_reference),
            "agent": _told_agent(),
            "issued_at": now,
            "expires_at": now + LEASE_TTL_SECONDS,
        }
        _write_json_atomic(self._code_path, code)
        self._last_publish_at = monotonic_now
        self._last_control = code
        return code

    def _live_controls(self) -> tuple[dict[str, Any], dict[str, Any]]:
        if self._closed:
            raise NavigationBindingError("Code navigation client is closed")
        selector = self._selector_control()
        return selector, self._publish(selector)

    def request_reveal(self, ref: ObjectRef) -> str:
        selector, code = self._live_controls()
        if ref.project_id != self.project_id:
            raise NavigationBindingError("navigation object belongs to another project")
        request = AgentIdeActionRequest.create(
            session_id=self.session_id,
            conversation_id=f"navigation_{selector['window_id']}",
            target="navigation",
            kind="action",
            title="Reveal project object in Selector",
            prompt="Reveal the bound project object in the live Selector window.",
            action_kind=NAVIGATION_REVEAL_ACTION,
            payload=_request_payload(command="reveal", ref=ref, selector=selector, code=code),
            requires_confirmation=False,
        )
        self._store.submit(request)
        self._pending_reveal[request.request_id] = float(request.payload["expires_at"])
        return request.request_id

    def request_open_agents(self, _window: object = None) -> str | None:
        """Open the window «Агенты» of the bound Selector; None when that is gone."""
        try:
            selector, code = self._live_controls()
        except (OSError, NavigationBindingError):
            return None
        _let_come_forward(selector.get("pid"))
        request = AgentIdeActionRequest.create(
            session_id=self.session_id,
            conversation_id=f"navigation_{selector['window_id']}",
            target="navigation",
            kind="action",
            title="Open the agents window",
            prompt="Show the window with all agents of the bound Selector.",
            action_kind=NAVIGATION_OPEN_AGENTS_ACTION,
            payload=_request_payload(command="open_agents", selector=selector, code=code),
            requires_confirmation=False,
        )
        self._store.submit(request)
        self._pending_reveal[request.request_id] = float(request.payload["expires_at"])
        return request.request_id

    def _show_agents(self, selector: Mapping[str, Any] | None) -> None:
        """What the agents of the bound Selector do, on the button of this window.

        This window may be open inside the program where the agents work: that one speaks for itself.
        """
        port = agents_port()
        if port.opener not in (None, self.request_open_agents):
            return
        told = (selector or {}).get("agents")
        if isinstance(told, Mapping):
            port.publish(AgentsSummary(str(told.get("caption") or ""), str(told.get("hint") or ""),
                                       bool(told.get("attention"))), self.request_open_agents)
        else:
            port.publish(None, None)

    def poll(self) -> tuple[NavigationCompletion, ...]:
        if self._closed:
            return ()
        try:
            selector, code = self._live_controls()
            binding_state = (True, "")
        except (OSError, NavigationBindingError) as exc:
            selector = code = None
            binding_state = (False, str(exc))
        if binding_state != self._last_binding_state:
            self._last_binding_state = binding_state
            self.binding_changed.emit(*binding_state)
        self._show_agents(selector)
        completions: list[NavigationCompletion] = []
        now = time.time()
        for request_id, deadline in tuple(self._pending_reveal.items()):
            try:
                record = self._store.get(request_id)
            except (OSError, ValueError):
                if now >= deadline:
                    outcome = NavigationOutcome("timeout", "Selector navigation request timed out.")
                    self._pending_reveal.pop(request_id, None)
                    completions.append(NavigationCompletion(request_id, outcome))
                    self.outcome_received.emit(request_id, outcome)
                continue
            if record.status == "pending":
                if selector is not None and now < deadline:
                    continue
                try:
                    message = (
                        "Selector navigation request timed out."
                        if now >= deadline
                        else "Selector navigation binding disconnected."
                    )
                    record = self._store.resolve(AgentIdeActionResolution.create(
                        request_id=request_id,
                        status="cancelled",
                        responder="screph",
                        message=message,
                        payload={"outcome": _outcome_payload(NavigationOutcome(
                            "timeout" if now >= deadline else "unavailable", message
                        ))},
                    ))
                except (FileNotFoundError, RuntimeError, ValueError):
                    continue
            raw = record.resolution.payload.get("outcome", {}) if record.resolution else {}
            outcome = _outcome(raw, default_status="failed")
            completion = NavigationCompletion(request_id, outcome)
            completions.append(completion)
            self._pending_reveal.pop(request_id, None)
            self.outcome_received.emit(request_id, outcome)
        if selector is None or code is None:
            return tuple(completions)
        records = self._scanner.pending()
        for record in records:
            request = record.request
            if request.request_id in self._handled_open or request.action_kind not in (
                    NAVIGATION_OPEN_OBJECT_ACTION, NAVIGATION_SHOW_CODE_ACTION):
                continue
            self._handled_open.add(request.request_id)
            try:
                ref = _validate_command(
                    request, expected_action=request.action_kind, selector=selector, code=code
                )
                self.open_object_requested.emit(ref)
                if self._open_object_handler is None:
                    outcome = NavigationOutcome("unsupported", "No Code navigation handler is attached.")
                else:
                    outcome = _handler_outcome(self._open_object_handler(ref))
                status = "resolved" if outcome.succeeded else "rejected"
            except Exception as exc:
                outcome = NavigationOutcome("rejected", str(exc)[:8_000])
                status = "rejected"
            try:
                self._store.resolve(AgentIdeActionResolution.create(
                    request_id=request.request_id,
                    status=status,
                    responder="screph",
                    message=outcome.message,
                    payload={"outcome": _outcome_payload(outcome)},
                ))
            except (FileNotFoundError, RuntimeError, ValueError):
                continue
        return tuple(completions)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._timer.stop()
        self._scanner.close()
        self._show_agents(None)
        _remove_owned_control(self._code_path, token_field="endpoint_token", token=self.endpoint_token)
        editor_documents = getattr(self, 'editor_documents', None)
        if editor_documents is not None:
            editor_documents.close()


def bind_selector_session(
    main_window: QObject,
    session_id: str,
    workspace: Path | str,
    canonical_project_path: Path | str,
    *,
    adapter: object | None = None,
) -> SelectorNavigationBinding:
    """Bind an explicitly opened Code session to the current Selector window."""

    canonical = Path(canonical_project_path).resolve()
    project_id = _project_id_from_file(canonical)
    if adapter is None:
        adapter = getattr(main_window, "code_navigation_adapter", None)
    if adapter is None:
        from .registry import selector_for_project

        adapter = selector_for_project(project_id)
    if adapter is None:
        raise NavigationBindingError("Selector has no registered navigation adapter for this project")
    catalog = adapter.catalog()
    if str(catalog.project_id) != project_id:
        raise NavigationBindingError("Selector adapter and canonical project identity differ")
    previous = getattr(main_window, "_code_navigation_session_binding", None)
    if previous is not None:
        previous.close()
    binding = SelectorNavigationBinding(
        main_window=main_window,
        session_id=session_id,
        workspace=Path(workspace),
        canonical_project_path=canonical,
        project_id=project_id,
        adapter=adapter,
    )
    setattr(main_window, "_code_navigation_session_binding", binding)
    from ..editor_documents.session_transport import RemoteEditorDocumentPort
    binding.editor_documents = RemoteEditorDocumentPort(binding)
    from ..feedback.integration import bind_feedback_receiver
    bind_feedback_receiver(main_window, binding)
    destroyed = getattr(main_window, "destroyed", None)
    if destroyed is not None:
        destroyed.connect(lambda *_args, owner=binding: owner.close())
    return binding


def request_open_object(main_window: object, ref: ObjectRef) -> str | None:
    """Send Selector→Code navigation only through its current explicit binding."""

    binding = getattr(main_window, "_code_navigation_session_binding", None)
    if not isinstance(binding, SelectorNavigationBinding):
        return None
    return binding.request_open_object(ref)
