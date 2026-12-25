"""Explicit, private Zenoh endpoints for one client-owned application. No discovery or fallback."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from ipaddress import IPv4Address
import json
from pathlib import Path

from runtime.transport import zenoh_link as link
from runtime.host_capture.protocol import number

from .process_contract import ProcessPlan
from .assigned_channel import AssignedChannel
from .protocol import Refused, digest, require


LANES = ("commands", "control")
OWNER = "screph.process.owner.2"
ACCESS = "screph.process.access.2"


@dataclass(frozen=True, slots=True, repr=False)
class Endpoint:
    host: str
    caller: str
    commands: int
    control: int
    identity: dict = field(repr=False)
    trust: str = field(repr=False)

    def __post_init__(self):
        require(isinstance(self.host, str) and isinstance(self.caller, str)
                and number(self.commands, 1024, 65535) and number(self.control, 1024, 65535)
                and self.commands != self.control, "process.invalid_endpoint")
        addresses = [IPv4Address(s) for s in (self.host, self.caller)]
        require(all(a.is_private and not a.is_multicast and not a.is_unspecified for a in addresses)
                and ((self.host == self.caller == link.LOOPBACK) or (
                    self.host != self.caller and not any(a.is_loopback for a in addresses))),
                "process.invalid_endpoint")
        require(isinstance(self.identity, dict) and set(self.identity) == {"certificate_base64", "private_key_base64"}
                and all(isinstance(s, str) and 0 < len(s) <= 4096 for s in (*self.identity.values(), self.trust)),
                "process.invalid_endpoint")

    def lane(self, plan, name):
        require(name in LANES, "process.invalid_lane")
        ticket = digest(dict(lane=name, release=plan.release))[:32]
        return self.host, getattr(self, name), ticket, self.identity, self.trust


@dataclass(frozen=True, slots=True)
class ProcessAccess:
    plan: ProcessPlan
    endpoint: Endpoint = field(repr=False)

    def document(self):
        return dict(schema=ACCESS, plan=asdict(self.plan), endpoint=asdict(self.endpoint))

    @classmethod
    def load(cls, path, *, owner=False):
        try:
            path = Path(path)
            require(path.is_absolute() and path.is_file() and path.resolve() == path
                    and path.stat().st_size <= 32768, "process.invalid_access")
            data = json.loads(path.read_bytes())
            require(isinstance(data, dict) and data.pop("schema", None) == (OWNER if owner else ACCESS),
                    "process.invalid_access")
            private = data.pop("application") if owner else None
            require(set(data) == {"plan", "endpoint"}, "process.invalid_access")
            result = cls(ProcessPlan.read(data["plan"]), Endpoint(**data["endpoint"]))
            result.plan.check()
            return (result, private) if owner else result
        except (OSError, KeyError, TypeError, ValueError):
            raise Refused("process.invalid_access") from None


class ProcessChannel(AssignedChannel):
    """The client already owns this one-use process assignment."""

    def __init__(self, access, lane):
        access.plan.check()
        super().__init__(access.endpoint.lane(access.plan, lane))
