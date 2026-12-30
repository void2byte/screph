from __future__ import annotations

import json
from contextlib import nullcontext

import pytest

from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.codex_session import CodexSession
from tests.agents_stop_test_support import stop, written  # noqa: F401
from tests.test_codex_coding_session import Settings, coding_factory
from tests.test_agent_handoff_v2 import _write_project


def make_session(tmp_path, monkeypatch, *, guard=lambda: None, mode="complete"):
    from runtime.dependencies import codex
    from runtime.agent_hosts.codex.service import shutdown_all
    monkeypatch.setenv("SCREPH_CHATGPT_ACCOUNT_HOME", str(tmp_path / "codex-home"))
    executable = tmp_path / "codex.exe"
    executable.touch()
    monkeypatch.setattr(codex, "selected_executable", lambda _: executable)
    monkeypatch.setattr(codex, "probe", lambda _: "0.159.2")
    monkeypatch.setattr(codex, "runtime_lock", nullcontext)
    store = ControlStore(tmp_path / "control.sqlite3")
    prep = prepare_agent_handoff(workspace=tmp_path, canonical_project_path=_write_project(tmp_path),
                                adapter_profile_id="codex_cli_managed", objective="Draft", control_store=store)
    factory, log = coding_factory(tmp_path, mode)
    session = CodexSession(workspace=tmp_path, settings=Settings("confirm"), model="gpt-5.6-terra",
                          preparation=prep, claimed=None, prompt="Draft", client_factory=factory, before_turn=guard)
    return session, store, prep, log


def test_draft_has_no_lease_or_backend_until_one_explicit_start(tmp_path, monkeypatch):
    session, store, prep, log = make_session(tmp_path, monkeypatch)
    try:
        session.stage()
        assert session.snapshot()["status"] == "draft"
        assert not log.exists()
        assert store.delivery_snapshot(prep.intent.delivery.delivery_id)["attempts"] == []
        session.start()
        session.join(8)
        assert session.snapshot()["status"] == "completed"
        rows = [json.loads(line) for line in log.read_text().splitlines()]
        assert sum(row.get("method") == "turn/start" for row in rows) == 1
        assert len(store.delivery_snapshot(prep.intent.delivery.delivery_id)["attempts"]) == 1
        with pytest.raises(RuntimeError, match="once"):
            session.start()
    finally:
        session.stop()
        session.join(8)


def test_the_stop_of_all_agents_ends_the_work_of_codex(tmp_path, monkeypatch, stop):  # noqa: F811
    session, store, prep, log = make_session(tmp_path, monkeypatch, mode="wait")
    try:
        session.stage()
        session.start()
        assert not session.done
        stop.stop()
        session.join(8)
        assert session.done and session.snapshot()["status"] == "cancelled"
        rows = [json.loads(line) for line in log.read_text().splitlines()]
        assert any(row.get("method") == "turn/interrupt" for row in rows)
        assert store.delivery_snapshot(prep.intent.delivery.delivery_id)["delivery"]["state"] == "terminal"
    finally:
        session.stop()
        session.join(8)


def test_a_draft_waits_until_the_agents_may_go_on(tmp_path, monkeypatch, stop):  # noqa: F811
    from runtime.agent_hosts.general_stop import CODE
    from runtime.dependencies import codex
    session, _store, _prep, log = make_session(tmp_path, monkeypatch)
    try:
        session.stage()
        stop.stop()
        with pytest.raises(codex.CodexRuntimeError) as refused:
            session.start()
        assert refused.value.code == CODE and session.snapshot()["status"] == "draft" and not log.exists()
        stop.release()
        session.start()
        session.join(8)
        assert session.snapshot()["status"] == "completed"
    finally:
        session.stop()
        session.join(8)


def test_a_task_for_codex_is_refused_before_anything_is_written(tmp_path, monkeypatch, stop):  # noqa: F811
    from ide_interaction.codex_cli import CodexCLIInteraction
    from runtime.agent_hosts.codex import settings as host_settings
    from runtime.agent_hosts.general_stop import CODE
    from runtime.dependencies import codex
    monkeypatch.setattr(host_settings, "use_desktop_ui", lambda _: False)
    adapter = CodexCLIInteraction(Settings("confirm"))
    monkeypatch.setattr(adapter, "_check_workspace_admission", lambda _: None)
    project = _write_project(tmp_path)
    before = sorted(tmp_path.rglob("*"))
    stop.stop()
    with pytest.raises(codex.CodexRuntimeError) as refused:
        adapter.send_generation_request(tmp_path, project, None)
    assert refused.value.code == CODE
    written()
    assert sorted(path for path in tmp_path.rglob("*") if path != stop.path) == before


def test_closed_draft_cannot_start_and_does_not_claim(tmp_path, monkeypatch):
    session, store, prep, log = make_session(tmp_path, monkeypatch)
    session.stage()
    session.stop()
    with pytest.raises(RuntimeError, match="once"):
        session.start()
    assert not log.exists()
    assert session.snapshot()["status"] == "cancelled"
    assert store.delivery_snapshot(prep.intent.delivery.delivery_id)["attempts"] == []
    with pytest.raises(Exception):
        store.claim_delivery(prep.intent.delivery.delivery_id, lease_owner="late")


def test_changed_draft_rejected_before_backend_or_lease(tmp_path, monkeypatch):
    def stale():
        raise ValueError("source changed")
    session, store, prep, log = make_session(tmp_path, monkeypatch, guard=stale)
    session.stage()
    with pytest.raises(ValueError, match="source changed"):
        session.start()
    session.join(8)
    assert not log.exists()
    assert store.delivery_snapshot(prep.intent.delivery.delivery_id)["attempts"] == []


def test_expired_dispatch_lease_never_contacts_backend(tmp_path, monkeypatch):
    session, store, prep, log = make_session(tmp_path, monkeypatch)
    session.claimed = store.claim_delivery(prep.intent.delivery.delivery_id, lease_owner="expired")
    session._owns_terminal = True
    with store._connect() as connection:
        connection.execute("UPDATE outbox SET lease_expires_at='2000-01-01T00:00:00Z'")
    with pytest.raises(Exception, match="lease expired"):
        session.start()
    session.join(8)
    assert not log.exists()


def test_stage_conflict_cancels_only_new_pending_delivery(tmp_path, monkeypatch):
    session, store, prep, log = make_session(tmp_path, monkeypatch)
    session.stage()
    other_prep = prepare_agent_handoff(workspace=tmp_path, canonical_project_path=tmp_path / "project.json",
                                      adapter_profile_id="codex_cli_managed", objective="Other", control_store=store)
    other = CodexSession(workspace=tmp_path, settings=Settings("confirm"), model="gpt-5.6-terra",
                         preparation=other_prep, claimed=None, prompt="Other")
    try:
        with pytest.raises(Exception, match="already owns"):
            other.stage()
        assert other.done
        assert store.delivery_snapshot(other_prep.intent.delivery.delivery_id)["delivery"]["state"] == "terminal"
        assert store.delivery_snapshot(prep.intent.delivery.delivery_id)["delivery"]["state"] == "ready_for_dispatch"
        assert not log.exists()
    finally:
        session.stop()


@pytest.mark.parametrize("changed", ["canonical", "guide", "ros_binding"])
def test_adapter_draft_rechecks_real_publication_before_any_connection(tmp_path, monkeypatch, changed):
    from types import SimpleNamespace
    from ide_interaction.codex_cli import CodexCLIInteraction
    from ide_interaction import codex_session
    from runtime.agent_hosts.codex import settings as host_settings, service
    from runtime.dependencies import codex
    project = _write_project(tmp_path)
    if changed == "ros_binding":
        from ros_integration.project_input import write_project_input, _project_id
        from ros_integration.node_input import topic_input
        write_project_input(project, topic_input("/draft/images"), expected_project_id=_project_id(project), result_topic="/draft/results")
    guide = tmp_path / "guide.md"
    guide.write_text("original guide")
    store = ControlStore(tmp_path / "control.sqlite3")
    import ide_interaction.agent_handoff_v2.service as handoff_service
    monkeypatch.setattr(handoff_service, "ControlStore", lambda: store)
    monkeypatch.setattr(host_settings, "use_desktop_ui", lambda _: False)
    monkeypatch.setattr(codex, "selected_executable", lambda _: tmp_path / "codex.exe")
    monkeypatch.setattr(codex, "probe", lambda _: "0.159.2")
    monkeypatch.setattr(codex_session, "resolve_coding_route", lambda *_: SimpleNamespace(model=SimpleNamespace(id="fixture")))
    calls = []
    monkeypatch.setattr(service, "connect", lambda **_: calls.append("backend"))
    adapter = CodexCLIInteraction(Settings("confirm"))
    monkeypatch.setattr(adapter, "_check_workspace_admission", lambda _: None)
    adapter.send_generation_request(tmp_path, project, guide, auto_generate=False)
    session = adapter.last_session
    assert session.snapshot()["status"] == "draft"
    assert not calls and session.claimed is None
    if changed == "canonical":
        payload = json.loads(project.read_text())
        payload["project_info"]["name"] = "changed"
        project.write_text(json.dumps(payload))
    elif changed == "guide":
        guide.write_text("changed guide")
    else:
        write_project_input(project, topic_input("/changed/images"), expected_project_id=_project_id(project), domain_id=42,
                            result_topic="/changed/results", output_qos="sensor_data")
    from ide_interaction.agent_handoff_v2.errors import InvalidContractError, ResourceHashMismatchError
    error_type = {"canonical": ResourceHashMismatchError, "guide": InvalidContractError, "ros_binding": ValueError}[changed]
    with pytest.raises(error_type, match="changed|size is invalid"):
        session.start()
    session.join(8)
    assert not calls and session.claimed is None
    assert store.delivery_snapshot(session.preparation.intent.delivery.delivery_id)["attempts"] == []


def test_dispatch_freezes_two_opposite_host_flags(qtbot, tmp_path, monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace
    from tests.test_code_tool_handoff_status import _handler
    from screen_selector.selector.application import code_tool_service as service
    from screen_selector.selector.application.save_profile_service import get_default_save_profile
    handler = _handler(qtbot)
    profile = replace(get_default_save_profile(), code_tool_mode="codex_cli", auto_start_code_agent=False)
    handler.get_save_profile = lambda: profile
    actual, pending = [], []
    backend = SimpleNamespace(mode="codex_cli", display_name="Codex", send_generation_request=lambda **kw: actual.append(kw["auto_generate"]))
    monkeypatch.setattr(service, "_resolve_backend", lambda _, *, selection=None: backend)
    monkeypatch.setattr(service, "_schedule_native_codex_generation", lambda _handler, sender, *args, **kw: pending.append(sender))
    service.send_code_context(handler, str(tmp_path), str(tmp_path / "project.json"), explicit_request=True, project_file_policy={"copy_categories": []})
    profile = replace(profile, auto_start_code_agent=True)
    service.send_code_context(handler, str(tmp_path), str(tmp_path / "project.json"), explicit_request=True, project_file_policy={"copy_categories": []})
    pending[1]()
    pending[0]()
    assert actual == [True, False]
