"""Resolve roles once, on the program's node. Never infer ownership from a transport."""

from dataclasses import asdict, dataclass
from ipaddress import ip_address
import re


class PlacementError(ValueError):
    """A stable reason for declining a role assignment without disclosing its settings."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _fields(row, *keys):
    if not isinstance(row, dict) or set(row) != set(keys):
        raise PlacementError("placement.invalid_fields")
    return row


def _name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,62}", value):
        raise PlacementError("placement.invalid_name")
    return value


def program_location(document, local_node):
    app = _fields(document, "placement", "node")
    if app["placement"] not in ("server", "client") or _name(app["node"]) != _name(local_node):
        raise PlacementError("placement.wrong_program")
    return app


@dataclass(frozen=True, slots=True)
class Recognition:
    mode: str
    node: str
    service: str | None = None

    @classmethod
    def resolve(cls, row, program):
        if row == {"mode": "embedded"}:
            return cls("embedded", program)
        _fields(row, "mode", "node", "service")
        if row["mode"] != "service":
            raise PlacementError("placement.invalid_recognition")
        return cls("service", _name(row["node"]), _name(row["service"]))


@dataclass(frozen=True, slots=True)
class Placement:
    """Immutable, portable assignments. No paths, addresses or credentials in history."""

    application: str
    node: str
    capture_node: str
    source: str
    recognition: Recognition
    resource: str | None
    client_id: str | None = None

    @classmethod
    def from_document(cls, document, *, local_node):
        keys = ("application", "capture", "recognition")
        if isinstance(document, dict) and "executor" in document:
            keys += ("executor",)
        _fields(document, *keys)
        app = program_location(document["application"], local_node)
        capture = _fields(document["capture"], "node", "source")
        node, source = _name(capture["node"]), _name(capture["source"])
        resource = None
        if "executor" in document:
            owner = _fields(document["executor"], "node", "resource")
            if owner["node"] != node:
                raise PlacementError("placement.unpaired_resource")
            resource = _name(owner["resource"])
        return cls(app["placement"], local_node, node, source,
                   Recognition.resolve(document["recognition"], local_node), resource)

    @property
    def window_on_this_node(self):
        return self.node == self.capture_node

    @property
    def recognition_scope(self):
        if self.recognition.mode == "embedded":
            return "direct"
        return "loopback" if self.recognition.node == self.node else "network"

    def resolve_service(self, services):
        cv = self.recognition
        if cv.mode == "embedded":
            return None
        if not isinstance(services, dict) or not isinstance(services.get(cv.service), dict):
            raise PlacementError("placement.missing_service")
        service = dict(services[cv.service])
        if service.pop("node", None) != cv.node:
            raise PlacementError("placement.wrong_service")
        # A local service never depends on DNS or an external interface.
        if not isinstance(service.get("host"), str):
            raise PlacementError("placement.wrong_address")
        try:
            address = ip_address(service["host"])
        except ValueError:
            raise PlacementError("placement.wrong_address") from None
        if address.is_unspecified or address.is_multicast or address.is_loopback != (self.recognition_scope == "loopback"):
            raise PlacementError("placement.wrong_address")
        return service

    def describe(self):
        return dict(application=dict(node=self.node, placement=self.application),
                    capture=dict(node=self.capture_node, source=self.source, link="zenoh", client_id=self.client_id),
                    recognition=dict(asdict(self.recognition), scope=self.recognition_scope,
                                     link="direct" if self.recognition.mode == "embedded" else "zenoh"),
                    executor=None if self.resource is None else dict(node=self.capture_node,
                                                                    resource=self.resource, link="zenoh"))

    def bind(self, source, *, run_id, recognize, history, context):
        """Check the opened pair before the first frame and give the program only its session."""
        from .session import ProgramSession

        binding = source.binding
        if (binding.node, binding.slot) != (self.capture_node, self.source):
            raise PlacementError("placement.wrong_source")
        options = {}
        context = dict(context, placement=self.describe(), capture=asdict(binding))
        if self.resource is not None:
            grant = source.executor.grant
            if (grant.resource != self.resource or grant.binding != binding.digest
                    or grant.run != run_id or not grant.operations):
                raise PlacementError("placement.wrong_grant")
            options.update(executor=source.executor)
            context.update(grant=grant.identity, release=grant.release)
        elif not source.spec.details.get("observation_only"):
            raise PlacementError("placement.expected_observation")
        return ProgramSession(run_id=run_id, session_id=source.session_id, source=source,
                              history=history, recognize=recognize, context=context, **options)
