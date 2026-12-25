import json
import sys
import threading
from pathlib import Path

import pytest

from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.codex_session import CodexSession
from runtime.agent_hosts.codex.rpc import CodexRpcClient
from tests.test_agent_handoff_v2 import _write_project


class Settings:
    def __init__(self, mode):
        self.mode = mode

    def get_setting(self, key, default=None, **_):
        return self.mode if key == "codex_agent.permission_mode" else default


def _approval_session():
    from queue import Queue
    from types import SimpleNamespace
    session = object.__new__(CodexSession)
    session._lock = threading.RLock()
    session._response = Queue(maxsize=1)
    session._approval_answered = False
    session._stop = threading.Event()
    session._thread = None
    session._cancelled = session._ticket = session._approve = None
    session._execution = SimpleNamespace(paused_seconds=0)
    session.state = {"thread_id": "thread", "turn_id": "turn", "approval": None, "status": "running"}
    return session


def _approval_message(request_id="approval"):
    return {"method": "item/commandExecution/requestApproval", "request_id": request_id,
            "params": {"threadId": "thread", "turnId": "turn", "command": "echo fixture"}}


@pytest.mark.parametrize("stop", [False, True])
def test_native_approval_binds_user_answer_to_exact_request_thread_and_turn(stop):
    import time
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    from llm.core.errors import LLMCancelledError
    session = _approval_session()
    waiting = threading.Event()
    checkpoint = session._checkpoint
    session._checkpoint = lambda deadline: (checkpoint(deadline), waiting.set())
    responses = []
    client = SimpleNamespace(respond=lambda *args: responses.append(args))
    # A response left by a previous callback/request must be discarded.
    session._response.put(("previous", "thread", "turn", True))
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(session._permission, client, _approval_message(), time.monotonic() + 3)
        assert waiting.wait(2)
        for identity in [("previous", "thread", "turn"), ("approval", "other", "turn"),
                         ("approval", "thread", "previous-turn")]:
            assert session.answer_approval(True, request_id=identity[0], thread_id=identity[1], turn_id=identity[2]) is False
        assert not responses
        if stop:
            session.stop()
            assert session.answer_approval(True, request_id="approval", thread_id="thread", turn_id="turn") is False
            with pytest.raises(LLMCancelledError):
                pending.result(timeout=2)
            assert not responses
        else:
            assert session.answer_approval(True, request_id="approval", thread_id="thread", turn_id="turn") is True
            assert session.answer_approval(True, request_id="approval", thread_id="thread", turn_id="turn") is False
            pending.result(timeout=2)
            assert responses == [("approval", {"decision": "accept"})]


def test_native_stop_after_approval_callback_sends_no_accept():
    import time
    from types import SimpleNamespace
    from llm.core.errors import LLMCancelledError
    session = _approval_session()
    responses = []
    session._approve = lambda approval: (session.stop() or True)
    with pytest.raises(LLMCancelledError):
        session._permission(SimpleNamespace(respond=lambda *args: responses.append(args)),
                            _approval_message(), time.monotonic() + 3)
    assert not responses


@pytest.fixture(autouse=True)
def isolated_host(tmp_path, monkeypatch):
    from runtime.dependencies import codex
    from runtime.agent_hosts.codex.service import shutdown_all
    (tmp_path / "codex.exe").touch()
    monkeypatch.setenv("SCREPH_CHATGPT_ACCOUNT_HOME", str(tmp_path / "codex-home"))
    yield
    shutdown_all()


def coding_factory(tmp_path, mode="complete"):
    log = tmp_path / "rpc.jsonl"
    def factory(_command, *, cwd, env, server_requests):
        return CodexRpcClient([sys.executable, str(Path(__file__).parent / "fixtures/codex_coding_server.py")],
                              cwd=cwd, env={**env, "SCREPH_CODING_FIXTURE_MODE": mode, "SCREPH_CODING_FIXTURE_LOG": str(log)},
                              server_requests=server_requests)
    return factory, log


@pytest.mark.parametrize("mode, cancellation_source", [
    ("complete", "stop"), ("wait", "stop"), ("wait", "event"),
    ("approval", "stop"), ("readonly", "stop"), ("workspace_denied", "stop"),
])
def test_native_turn_identity_result_usage_and_precise_stop(tmp_path, monkeypatch, mode, cancellation_source):
    from runtime.dependencies import codex
    from contextlib import nullcontext
    monkeypatch.setattr(codex, "selected_executable", lambda _: tmp_path / "codex.exe")
    monkeypatch.setattr(codex, "probe", lambda _: "0.159.2")
    monkeypatch.setattr(codex, "runtime_lock", nullcontext)
    store = ControlStore(tmp_path / "control.sqlite3")
    prep = prepare_agent_handoff(workspace=tmp_path, canonical_project_path=_write_project(tmp_path),
        adapter_profile_id="codex_cli_managed", objective="Fixture", control_store=store)
    delivery = prep.intent.delivery.delivery_id
    claimed = store.claim_delivery(delivery, lease_owner="fixture")
    factory, log = coding_factory(tmp_path, mode)
    cancellation = threading.Event()
    session = CodexSession(workspace=tmp_path, settings=Settings("confirm"), model="gpt-5.6-terra",
        preparation=prep, claimed=claimed, prompt="fixture", client_factory=factory, approve=lambda _: False,
        cancelled=cancellation.is_set)
    if mode in {"readonly", "workspace_denied"}:
        with pytest.raises(Exception, match="did not grant|cannot read and write"):
            session.start()
    else:
        session.start()
    if mode == "wait":
        assert not session.done
        cancellation.set() if cancellation_source == "event" else session.stop()
    session.join(8)
    assert session.done
    state = session.snapshot()
    assert state["thread_id"] == "coding-thread"
    assert state["turn_id"] == ("" if mode in {"readonly", "workspace_denied"} else "coding-turn")
    assert state["status"] == {"wait": "cancelled", "complete": "completed", "approval": "failed", "readonly": "failed", "workspace_denied": "failed"}[mode]
    messages = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    if mode in {"wait", "approval"}:
        assert next(row for row in messages if row.get("method") == "turn/interrupt")["params"] == {"threadId": "coding-thread", "turnId": "coding-turn"}
        assert state["usage"] is None
    elif mode == "complete":
        assert state["usage"]["totalTokens"] == 30
        assert state["changes"] == ["main.py"] and state["result"] == "Done"
    else:
        assert not any(row.get("method") == "turn/start" for row in messages)
        assert state["error_code"] == "coding_workspace_unavailable"
    receipt = store.delivery_snapshot(delivery)
    assert receipt["delivery"]["state"] == "terminal"
    assert (receipt["attempts"][0]["transport_request_id"] or "") == state["turn_id"]
    assert not list(tmp_path.glob(".screph-codex-probe-*"))
    if state["turn_id"]:
        assert state["workspace_check"]["passed"] is True


def test_cancelling_before_thread_acknowledgement_sends_no_model_turn(tmp_path, monkeypatch, qtbot):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import nullcontext
    from runtime.dependencies import codex
    from llm.core.errors import LLMCancelledError

    monkeypatch.setattr(codex, "selected_executable", lambda _: tmp_path / "codex.exe")
    monkeypatch.setattr(codex, "probe", lambda _: "0.159.2")
    monkeypatch.setattr(codex, "runtime_lock", nullcontext)
    store = ControlStore(tmp_path / "control.sqlite3")
    prep = prepare_agent_handoff(workspace=tmp_path, canonical_project_path=_write_project(tmp_path),
        adapter_profile_id="codex_cli_managed", objective="Cancel before dispatch", control_store=store)
    claimed = store.claim_delivery(prep.intent.delivery.delivery_id, lease_owner="cancel-fixture")
    factory, log = coding_factory(tmp_path, "starting_wait")
    session = CodexSession(workspace=tmp_path, settings=Settings("confirm"), model="gpt-5.6-terra",
        preparation=prep, claimed=claimed, prompt="fixture", client_factory=factory)
    with ThreadPoolExecutor(max_workers=1) as pool:
        start = pool.submit(session.start)
        try:
            qtbot.waitUntil(lambda: log.is_file() and '"thread/start"' in log.read_text(encoding="utf-8"), timeout=5000)
        finally:
            session.stop()
        with pytest.raises(LLMCancelledError):
            start.result(timeout=3)
    session.join(3)
    assert session.done and session.snapshot()["turn_id"] == ""
    assert '"turn/start"' not in log.read_text(encoding="utf-8")
    assert store.delivery_snapshot(prep.intent.delivery.delivery_id)["delivery"]["state"] == "terminal"
