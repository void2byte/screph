"""Offline readiness waits. No sockets, assigned windows or native input."""

from hashlib import sha256
import json
import sys

import pytest

from runtime.host_execution.application import WindowRun
from runtime.host_execution.recovery import ApplicationIssue
from runtime.process_host import ProcessLaunchSpec, ProcessSubjectRef
from runtime.program import readiness
from runtime.program.placement import Placement
from runtime.program.readiness import Readiness, ReadinessWait


def _run(tmp_path):
    placement = Placement.from_document(dict(application=dict(placement="server", node="host"),
        capture=dict(node="client", source="assigned-window"), recognition=dict(mode="embedded"),
        executor=dict(node="client", resource="desktop.pointer")), local_node="host")
    run = WindowRun(tmp_path, placement, scenario="sample", scope="once")
    run.state.update(grant="grant", cleanup_complete=True, revoked=True,
                     stop_report=dict(reason="execution.finished", cancellation="returned",
                                      command_id=None, release=None))
    return run


def _interrupt(run, watch):
    run.fail(ValueError("do not publish"), reason="pause", issues={"pause": ApplicationIssue.SERVICE_PAUSE},
             readiness=watch)
    data = json.loads(run.status.read_bytes())
    assert data["ok"] is False and data["recovery"]["retry_permitted"] is False
    return data


@pytest.mark.parametrize("event", ["pending", "cleanup", "operator", "stopped"])
def test_cannot_watch_after_an_unsettled_effect_incomplete_cleanup_or_stop(tmp_path, event):
    run = _run(tmp_path)
    if event == "pending":
        run.state["stop_report"].update(command_id="c", release="confirmed")
    if event == "cleanup":
        run.state["cleanup_complete"] = False
    if event == "operator":
        run.state["stop_report"]["reason"] = "window.operator_active"
    if event == "stopped":
        run.stop.touch()
    data = _interrupt(run, ReadinessWait(10, 1, lambda _: pytest.fail("No probe allowed")))
    assert data["status"] in ("blocked", "stopped") and "readiness" not in data


@pytest.mark.parametrize("event", ["ready", "waiting", "stopped", "late", "failed"])
def test_one_budget_and_one_stop_cover_idle_periods_and_late_results(tmp_path, monkeypatch, event):
    run = _run(tmp_path)
    clock = [0.]
    monkeypatch.setattr(readiness, "monotonic", lambda: clock[0])

    def sleep(delay):
        clock[0] += delay
        if event == "stopped":
            run.stop.touch()
    monkeypatch.setattr(readiness, "sleep", sleep)

    def sample(budget):
        current = json.loads(run.status.read_bytes())
        assert current["status"] == "waiting" and current["revoked"] and current["cleanup_complete"]
        if event == "late":
            clock[0] = 4
            return Readiness("ready", "service.ready")
        if event == "failed":
            raise ValueError("private connection details")
        if event == "ready" and current["readiness"]["attempts"] == 2:
            return Readiness("ready", "service.ready")
        return Readiness("waiting", "service.wait")

    data = _interrupt(run, ReadinessWait(1.5, 1, sample))
    assert data["status"] == ("stopped" if event == "stopped" else "blocked")
    result = data["readiness"]
    assert result["status"] == {"waiting": "timed_out", "late": "timed_out"}.get(event, event)
    expected = {"ready": "verify_client_state", "stopped": "await_operator"}
    assert data["recovery"]["next"] == expected.get(event, "check_service_readiness")
    assert result["attempts"] == (2 if event in ("waiting", "ready") else 1)
    assert result["cleanup_complete"] and "private" not in str(data) and "do not publish" not in str(data)
    assert not run.receipt.exists()


def test_stop_interrupts_an_owned_blocking_probe_and_drains_its_process(tmp_path):
    run = _run(tmp_path)
    script = run.directory / "probe.py"
    script.write_text("from pathlib import Path\nimport time\nPath('STOP').touch()\ntime.sleep(10)\n", encoding="utf-8")
    digest = "sha256:" + sha256(script.read_bytes()).hexdigest()
    spec = ProcessLaunchSpec(launch_id=run.run_id, executable=sys.executable,
                             argv=("-I", "-B", "-S", str(script)), cwd=str(run.directory),
                             subject=ProcessSubjectRef("local.probe", "v1", str(script), digest),
                             inherited_environment=("SystemRoot",) if sys.platform == "win32" else (),
                             linux_session_containment=sys.platform == "linux",
                             timeout_seconds=10, stop_grace_seconds=.1)

    def sample(budget):
        budget.read_process(spec)
        pytest.fail("An interrupted probe cannot return a result")

    data = _interrupt(run, ReadinessWait(6, 1, sample))
    assert data["status"] == data["readiness"]["status"] == "stopped"
    assert data["reason"] == "execution.stopped" and data["recovery"]["code"] == "pause"
    assert data["readiness"]["cleanup_complete"] and data["readiness"]["attempts"] == 1


def test_incomplete_probe_cleanup_stays_visible_and_blocks_next_poll(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from runtime import process_host

    run = _run(tmp_path)
    spec = SimpleNamespace(timeout_seconds=2, protocol_mode=process_host.ProcessProtocolMode.RAW)
    receipt = SimpleNamespace(process_tree_cleanup_error="private error", process_tree_cleanup="unconfirmed")
    retries = []

    def retry(timeout):
        retries.append(json.loads(run.status.read_bytes())["readiness"])
        return receipt

    child = SimpleNamespace(wait=lambda timeout: receipt, retry_cleanup=retry)
    monkeypatch.setattr(process_host.ControlledProcessHost, "start", lambda self, request: child)
    data = _interrupt(run, ReadinessWait(10, 1, lambda budget: budget.read_process(spec)))
    assert len(retries) == 1 and retries[0]["status"] == "draining" and not retries[0]["cleanup_complete"]
    assert data["readiness"]["code"] == "readiness.cleanup_unconfirmed"
    assert data["recovery"]["next"] == "verify_probe_stop" and "private error" not in str(data)
