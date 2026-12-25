"""Bounded feedback actions on the existing Code/Selector session broker."""

import hashlib
import json
import re
import time
from dataclasses import replace
from datetime import datetime

from PySide6.QtCore import QObject, QTimer, Signal

from feedback.code_policy import validate_code_metadata
from feedback.ui_selection import available_fields
from ui_common.context_picker.contracts import MAX_OBSERVATIONS, Observation, canonical_bytes
from ..agent_ide import AgentIdeActionRequest, AgentIdeActionResolution
from ..agent_ide.contracts import AgentIdeActionRecord
from ..navigation.session_transport import (
    _NavigationRecordScanner, NavigationBindingError, POLL_INTERVAL_MS,
)


SCHEMA = "screph.codegen.feedback_attach.v1"
UI_SCHEMA = "screph.codegen.feedback_ui_attach.v1"
OPEN_SCHEMA = "screph.codegen.feedback_open_chat.v1"
REQUEST_TIMEOUT_SECONDS = 5
LEASE_FIELDS = ("session_id", "project_id", "workspace", "selector_window_id",
                "selector_lease_token", "code_endpoint_id", "code_endpoint_token")
UI_LABELS = {"choice": "Choice", "button": "Button", "combo": "Combo box",
             "field": "Text field", "tabs": "Tabs", "menu": "Menu",
             "widget": "Interface element", "menu_action": "Menu item", "tab": "Tab"}


def lease_identity(selector, code):
    return {"session_id": selector["session_id"], "project_id": selector["project_id"],
            "workspace": selector["workspace"], "selector_window_id": selector["window_id"],
            "selector_lease_token": selector["lease_token"],
            "code_endpoint_id": code["endpoint_id"], "code_endpoint_token": code["endpoint_token"]}


def validate_payload(request, selector, code):
    payload = request.payload
    action = request.action_kind
    schema = {"feedback.attach_code": SCHEMA, "feedback.attach_ui": UI_SCHEMA,
              "feedback.open_chat": OPEN_SCHEMA}.get(action)
    fields = {*LEASE_FIELDS, "$schema", "expires_at", "feedback_context"}
    if action == "feedback.attach_code":
        fields.add("observation")
    elif action == "feedback.attach_ui":
        fields.add("observations")
    if (request.target != "feedback" or request.kind != "action"
            or schema is None or set(payload) != fields
            or payload["$schema"] != schema
            or request.session_id != selector["session_id"]
            or any(payload[field] != value for field, value in lease_identity(selector, code).items())
            or type(payload["expires_at"]) not in (int, float)
            or not time.time() < payload["expires_at"] <= time.time() + REQUEST_TIMEOUT_SECONDS + 1):
        raise ValueError("Feedback session lease changed or expired")
    validate_draft_context(payload["feedback_context"])
    if action == "feedback.open_chat":
        return ()
    if action == "feedback.attach_ui":
        raw = payload["observations"]
        if type(raw) is not list or not 1 <= len(raw) <= MAX_OBSERVATIONS:
            raise ValueError("Invalid UI feedback batch")
        observations = tuple(Observation.from_dict(item) for item in raw)
        if len({item.id for item in observations}) != len(observations):
            raise ValueError("Duplicate UI feedback observation")
        for observation in observations:
            validate_ui_observation(observation, code)
        return observations
    observation = Observation.from_dict(payload["observation"])
    validate_code_metadata(observation.to_dict(), json.loads(observation.properties_json))
    if observation.target.project_id != selector["project_id"]:
        raise ValueError("Feedback belongs to another project")
    return (observation,)


def canonical_ui_observation(observation):
    """Use stable, non-content labels across processes and runtime locales."""
    available_fields(observation)
    kind = json.loads(observation.properties_json)["kind"]
    return replace(observation, label=UI_LABELS[kind])


def validate_ui_observation(observation, code):
    """Accept only picker-produced, closed UI metadata from the leased Code host."""
    if (type(observation) is not Observation
            or not re.fullmatch(r"codegen-ui:[0-9a-f]{32}", observation.surface_id)
            or observation.target.project_id != ""
            or observation.target.revision != ""
            or not re.fullmatch(r"[0-9a-f]{32}", observation.id)
            or not re.fullmatch(r"session:[0-9a-f]{32}:[1-9][0-9]*", observation.target.key)):
        raise ValueError("Unsupported Code UI feedback identity")
    available_fields(observation)
    kind = json.loads(observation.properties_json)["kind"]
    if observation.label != UI_LABELS[kind]:
        raise ValueError("Unsupported Code UI feedback label")
    try:
        captured = datetime.fromisoformat(observation.captured_at)
    except ValueError as exc:
        raise ValueError("Invalid Code UI capture time") from exc
    if captured.tzinfo is None:
        raise ValueError("Code UI capture time requires a timezone")


def validate_draft_context(context):
    import re
    if (type(context) is not dict or set(context) != {"draft_id", "revision"}
            or type(context["draft_id"]) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", context["draft_id"])
            or type(context["revision"]) is not int or not 0 <= context["revision"] <= 2**53 - 1):
        raise ValueError("The main feedback draft is unavailable")
    return context


class FeedbackReceiver(QObject):
    def __init__(self, binding, accept, *, accept_ui=None, open_chat=None):
        super().__init__(binding)
        self.binding, self.accept = binding, accept
        self.accept_ui, self.open_chat = accept_ui, open_chat
        self.scanner = _NavigationRecordScanner(binding._store, binding.session_id, target="feedback")
        self.timer = QTimer(self)
        self.timer.setInterval(POLL_INTERVAL_MS)
        self.timer.timeout.connect(self.poll)
        self.timer.start()
        binding.destroyed.connect(self.close)

    def close(self, *_):
        self.timer.stop()
        self.scanner.close()

    def poll(self):
        if self.binding._closed:
            self.close()
            return
        try:
            selector = self.binding._publish()
            code = self.binding._code_control(selector)
        except (ValueError, OSError, NavigationBindingError):
            return
        for record in self.scanner.pending():
            try:
                self._consume(record.request.request_id, selector, code)
            except (OSError, ValueError, RuntimeError):
                # Re-reading the same observation must be idempotent at the sink.
                continue

    def _consume(self, request_id, selector, code):
        store = self.binding._store
        # Serialize main-draft acceptance with Code cancellation. A scanner may
        # hold a pending snapshot after its record has already been cancelled.
        with store._exclusive_record(request_id):
            record = store.get(request_id)
            if record.status != "pending":
                return
            try:
                selector = self.binding._publish()
                code = self.binding._code_control(selector)
                observations = validate_payload(record.request, selector, code)
                context = record.request.payload["feedback_context"]
                action = record.request.action_kind
                if action == "feedback.attach_code":
                    outcome = self.accept(observations[0], context)
                elif action == "feedback.attach_ui" and callable(self.accept_ui):
                    outcome = self.accept_ui(observations, context)
                elif action == "feedback.open_chat" and callable(self.open_chat):
                    outcome = self.open_chat(context)
                else:
                    raise ValueError("Unsupported feedback action")
                if (action == "feedback.open_chat" and outcome != "opened"
                        or action != "feedback.open_chat" and outcome not in {"accepted", "already_accepted"}):
                    raise ValueError("The feedback draft rejected this capture")
                status, result = "resolved", {"status": outcome,
                    "sha256": hashlib.sha256(canonical_bytes([item.to_dict() for item in observations])).hexdigest()}
            except (ValueError, TypeError, KeyError, RuntimeError):
                status, result = "rejected", {"status": "unavailable"}
            resolution = AgentIdeActionResolution.create(request_id=request_id,
                status=status, responder="screph", payload={"feedback_receipt": result})
            resolved = AgentIdeActionRecord(record.request, status, resolution)
            store._write_json_atomic(store._record_path(request_id), resolved.as_dict())


class FeedbackPublisher(QObject):
    completed = Signal(str)

    def __init__(self, client, parent):
        super().__init__(parent)
        self.client = client
        self.pending = None
        self.timer = QTimer(self)
        self.timer.setInterval(POLL_INTERVAL_MS)
        self.timer.timeout.connect(self.poll)

    def publish(self, observation, feedback_context, *, expected_lease=None):
        return self._publish("feedback.attach_code", (observation,), feedback_context,
                             expected_lease=expected_lease)

    def publish_ui(self, observations, feedback_context, *, expected_lease=None):
        return self._publish("feedback.attach_ui", tuple(observations), feedback_context,
                             expected_lease=expected_lease)

    def open_chat(self, feedback_context, *, expected_lease=None):
        return self._publish("feedback.open_chat", (), feedback_context,
                             expected_lease=expected_lease)

    def _publish(self, action, observations, feedback_context, *, expected_lease=None):
        if self.pending is not None:
            raise ValueError("A feedback capture is awaiting its receipt")
        selector, code = self.client._live_controls()
        if expected_lease is not None and expected_lease != lease_identity(selector, code):
            raise ValueError("The feedback session changed during capture")
        payload = {"$schema": {"feedback.attach_code": SCHEMA, "feedback.attach_ui": UI_SCHEMA,
                                "feedback.open_chat": OPEN_SCHEMA}[action], **lease_identity(selector, code),
                   "expires_at": time.time() + REQUEST_TIMEOUT_SECONDS,
                   "feedback_context": validate_draft_context(feedback_context)}
        if action == "feedback.attach_code":
            payload["observation"] = observations[0].to_dict()
        elif action == "feedback.attach_ui":
            payload["observations"] = [item.to_dict() for item in observations]
        request = AgentIdeActionRequest.create(session_id=self.client.session_id,
            conversation_id="feedback_" + code["endpoint_id"], target="feedback", kind="action",
            action_kind=action, title="Bound Code feedback",
            prompt="Apply this user-selected feedback action to the bound feedback draft.",
            payload=payload, requires_confirmation=False)
        validate_payload(request, selector, code)
        self.client._store.submit(request)
        self.pending = request
        self.timer.start()

    def cancel(self):
        request, self.pending = self.pending, None
        self.timer.stop()
        if request is not None:
            self._cancel_request(request)

    def _cancel_request(self, request):
        try:
            record = self.client._store.get(request.request_id)
            if record.request == request and record.status == "pending":
                self.client._store.resolve(AgentIdeActionResolution.create(
                    request_id=request.request_id, status="cancelled", responder="screph",
                    payload={"feedback_receipt": {"status": "unavailable"}}))
        except (OSError, ValueError, RuntimeError):
            # A concurrent receiver may already hold the record lock or have
            # persisted its receipt. The deadline and exact leases still apply.
            pass

    def poll(self):
        request = self.pending
        if request is None:
            return
        outcome = "unavailable"
        try:
            selector, code = self.client._live_controls()
            observations = validate_payload(request, selector, code)
            record = self.client._store.get(request.request_id)
            if record.status == "pending":
                return
            receipt = record.resolution.payload.get("feedback_receipt", {}) if record.resolution else {}
            if (record.request != request or record.status != "resolved"
                    or set(receipt) != {"status", "sha256"}
                    or receipt["status"] not in {"accepted", "already_accepted", "opened"}
                    or (receipt["status"] == "opened") != (request.action_kind == "feedback.open_chat")
                    or receipt["sha256"] != hashlib.sha256(canonical_bytes(
                        [item.to_dict() for item in observations])).hexdigest()):
                raise ValueError("Feedback receipt mismatch")
            outcome = "accepted"
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            self._cancel_request(request)
        self.timer.stop()
        self.pending = None
        self.completed.emit(outcome)
