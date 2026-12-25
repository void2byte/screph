"""Long assignments stay local. Only names and closed outcomes cross the bounded control link."""

from dataclasses import asdict, replace
import json

import pytest

from runtime.host_execution import protocol as rpc
from runtime.host_execution.application import write_window_plan
from runtime.host_execution.attempts import check_result
from runtime.host_execution.verification_node import approved_plan
from runtime.host_execution.window_identity import read_document
from runtime.host_execution.window_plan import CLICK, PLAN_BYTES, WindowOperation, WindowPlan, plan_admission
from runtime.program.placement import Placement
from tests.test_runtime_window_route import profile


def catalogue(n):
    steps = tuple(WindowOperation(f"step.{i}." + "a" * 122, CLICK, "b" * 96, max_uses=80)
                  for i in range(n))
    return WindowPlan("workcell", "assigned-window", 11, 12, "exercise", 2, 2, "c" * 64, "hid", steps)


class Lane:
    def __init__(self, value):
        self.value = value

    def exchange(self, request, timeout, stop):
        assert len(request) <= rpc.LIMIT
        self.reply = rpc.respond(request, lambda op, fields: self.value)
        return self.reply


def test_window_catalogue_and_closed_journal_fit_without_enlarging_command_requests(tmp_path):
    plan = catalogue(80)
    placement = Placement.from_document(profile("server", plan.node, {"mode": "embedded"}), local_node="computer")
    path = tmp_path / "window-plan.json"
    assert write_window_plan(path, placement, plan)["release"] == plan.release
    assert 16384 < path.stat().st_size <= PLAN_BYTES
    with pytest.raises(rpc.Refused, match="no_plan"):
        read_document(path)
    assert WindowPlan.read(path) == plan == approved_plan(tmp_path, None, plan.release)[0]
    grant = rpc.Grant("4" * 32, plan.release, "5" * 64, plan.resource, "6" * 32, plan.operations, (), 1000)
    channel = Lane(asdict(grant))
    opened = rpc.invoke(channel, "open", run=grant.run, release=plan.release, binding=grant.binding)
    assert tuple(opened["operations"]) == plan.operations and "b" * 96 not in json.dumps(opened)
    assert rpc.LIMIT < len(channel.reply) < rpc.reply_limit("open")
    with pytest.raises(rpc.Refused):
        rpc.read(channel.reply)
    ticket = plan_admission(plan, grant.run)
    commands = [dict(id=f"{i:032x}", step=f"step.{i}", operation=plan.operations[i % 80],
                     outcome="effect_confirmed", frame=f"frame.{i}") for i in range(600)]
    record = dict(status="released", reason="execution.finished", commands=commands,
                  attempt=ticket.reference, grant=grant.identity)
    channel = Lane(record)
    result = rpc.invoke(channel, "attempt.resolve", run=grant.run, release=plan.release, node=plan.node)
    assert rpc.reply_limit("open") < len(channel.reply) < rpc.reply_limit("attempt.resolve")
    assert result == record
    check_result(ticket, result)
    with pytest.raises(rpc.Refused, match="reply_too_large"):
        rpc.invoke(channel, "status", id=commands[0]["id"])
    assert rpc.reply_limit("pulse") == rpc.reply_limit("stop") == rpc.reply_limit("submit") == rpc.LIMIT


def test_oversized_plan_is_rejected_before_publication_and_at_the_owner(tmp_path):
    plan = catalogue(240)
    placement = Placement.from_document(profile("server", plan.node, {"mode": "embedded"}), local_node="computer")
    path = tmp_path / "window-plan.json"
    with pytest.raises(rpc.Refused, match="plan_too_large"):
        write_window_plan(path, placement, plan)
    assert not path.exists()
    path.write_text(json.dumps(asdict(plan), indent=2))
    with pytest.raises(rpc.Refused, match="no_plan"):
        approved_plan(tmp_path, None, plan.release)
    small = replace(plan, capabilities=plan.capabilities[:1])
    path.write_bytes(json.dumps(asdict(small)).encode("ascii") + b" " * PLAN_BYTES)
    with pytest.raises(rpc.Refused, match="no_plan"):
        WindowPlan.read(path)
