"""Application interface for a client process. No window, OS handles or transport decisions in scenarios."""

from __future__ import annotations

from contextlib import contextmanager, ExitStack
from dataclasses import asdict, dataclass
from uuid import uuid4

from runtime.transport import zenoh_link
from runtime.program.clients import Client
from runtime.program.placement import PlacementError, program_location

from .process_contract import ProcessGrant
from .process_contract import (HEARTBEAT_NS, MAX_AGE_NS, RESOURCE, START, STOP, ProcessBinding,
                               ProcessCommand, ProcessObservation)
from .process_link import ProcessAccess, ProcessChannel
from .protocol import Refused, require
from .session import ExecutionLease, opening_lane


@dataclass(frozen=True, slots=True)
class ProcessPlacement:
    application: str
    node: str
    binding: ProcessBinding

    def describe(self):
        plan = self.binding.plan
        return dict(application=dict(node=self.node, placement=self.application),
                    executor=dict(node=plan.node, resource=RESOURCE, link="zenoh", client_id=plan.client_id,
                                  slot=plan.slot, release=plan.release, operations=list(self.binding.operations)))


def assigned_process(document, deployment, *, operations):
    if not isinstance(deployment, dict) or "node" not in deployment:
        raise PlacementError("placement.missing_node")
    if not isinstance(document, dict) or set(document) != {"application", "executor"}:
        raise PlacementError("placement.invalid_fields")
    app = program_location(document["application"], deployment["node"])
    executor = document["executor"]
    if not isinstance(executor, dict) or set(executor) != {"node", "resource", "release"}:
        raise PlacementError("placement.invalid_fields")
    client = Client.resolve(executor["node"])
    deployments = deployment.get("processes")
    if not isinstance(deployments, dict) or not isinstance(deployments.get(client.node), str):
        raise PlacementError("placement.missing_process")
    client.check_mapping(deployments)
    access = ProcessAccess.load(deployments[client.node])
    plan = access.plan
    require(plan.node == client.node and plan.client_id == client.id and executor["resource"] == RESOURCE
            and executor["release"] == plan.release, "process.assignment_changed")
    require((app["node"] == client.node) == (access.endpoint.host == zenoh_link.LOOPBACK),
            "process.wrong_route")
    return ProcessPlacement(app["placement"], app["node"], ProcessBinding(plan, operations)), access, client


@contextmanager
def process_lease(access, binding, run_id):
    require(access.plan == binding.plan, "process.assignment_changed")
    with ExitStack() as stack:
        def connect(name):
            with opening_lane(name):
                channel = ProcessChannel(access, name)
            stack.callback(channel.close)
            return channel

        lease = ExecutionLease(connect("commands"), connect("control"), run_id=run_id,
                               release=access.plan.release, binding=binding, grant_type=ProcessGrant)
        try:
            grant = lease.grant
            require(grant.resource == RESOURCE and grant.operations == grant.conditions == binding.operations
                    and grant.max_age_ns == MAX_AGE_NS and grant.heartbeat_ns == HEARTBEAT_NS, "process.wrong_grant")
            yield lease
        except BaseException:
            try:
                lease.close()
            except Refused:
                pass
            raise
        else:
            lease.close()


class ProcessSession:
    """Every effect starts with a new read and ends with an independently checked observation."""

    def __init__(self, lease, *, expected, checkpoint, record):
        self._lease, self._record, self._check = lease, record, checkpoint
        self._previous, self._sequence = expected, 0
        self._index = 0

    def request_stop(self, reason):
        self._lease.request_stop()

    def _active(self):
        self._check()
        require(not self._lease.wait_stopped(0), self._lease.link_failure or "execution.stopped")

    def _read(self):
        self._active()
        row = self._lease.command("process.observe", timeout=6)
        self._active()
        observation = ProcessObservation.read(row, self._lease.grant.identity)
        require(observation.sequence == self._sequence + 1, "process.observation_order")
        self._sequence += 1
        return observation

    def observe(self):
        observation = self._read()
        self._record(uuid4().hex, "observation", operation="process.observe", status="observed",
                     observation=asdict(observation))
        return observation

    def start(self):
        return self._apply(START)

    def stop(self):
        return self._apply(STOP)

    def _apply(self, operation):
        lease, step = self._lease, uuid4().hex
        require(lease.grant.operations[self._index:self._index + 1] == (operation,), "process.operation_denied")
        before = self._read()
        require(before.same_instance(self._previous), "process.instance_changed")
        command = ProcessCommand(uuid4().hex, step, lease.grant.run, operation, before)
        fields = dict(operation=operation, command_id=command.id)
        self._record(step, "intent", **fields, status="incomplete", observation=asdict(before))
        try:
            self._active()
        except Exception as error:
            reason = error.code if isinstance(error, Refused) else "process.precondition_failed"
            self._record(step, "receipt", **fields, status="rejected", reason=reason,
                         submitted=False, confirmation_required=False)
            raise
        try:
            receipt = lease.submit_intent(asdict(command), timeout=25)
        except Refused:
            if not lease.link_failure:
                raise
            # One read on the independent control lane. Never submit the intent again.
            receipt = lease.status(command.id)
        self._record(step, "receipt", **fields, status=receipt.status, evidence=asdict(receipt.evidence),
                     confirmation_required=receipt.status != "rejected", reason=receipt.evidence.code)
        require(receipt.status == "completed", receipt.evidence.code)
        self._active()
        after = self._read()
        command.check_result(after, receipt.evidence.boundary_ns)
        self._active()
        require(lease.command("confirm", id=command.id, after=asdict(after), timeout=5) is True,
                "process.not_confirmed")
        self._record(step, "confirmation", **fields, status="confirmed", observation=asdict(after))
        self._previous = after
        self._index += 1
        return after
