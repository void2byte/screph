"""Detached launch cleanup preserves foreign processes and fails closed."""

from contextlib import ExitStack
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import psutil
import pytest

from application_test_lab.journeys import owned_code_sessions as cleanup
from ide_interaction.codegen import agent_runtime as runtime
from ide_interaction.codegen.session_runtime import build_codegen_session_paths


@pytest.fixture
def rig(tmp_path, monkeypatch):
    config = (tmp_path / "config").resolve()
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(config))
    monkeypatch.setattr(runtime, "CODEGEN_INSTANCES_DIR", config / "runtime/codegen/instances")
    records, alive, writes, terminations = [], {}, [], []
    clock = [0.0]
    monkeypatch.setattr(cleanup, "monotonic", lambda: clock[0])
    monkeypatch.setattr(cleanup, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    monkeypatch.setattr(runtime, "list_codegen_instances", lambda *, clean_stale: list(records))
    assert_written = runtime.write_codegen_shutdown_request_file
    def write(path, request):
        writes.append(request)
        return assert_written(path, request)
    monkeypatch.setattr(runtime, "write_codegen_shutdown_request_file", write)
    class Process:
        def __init__(self, pid):
            if pid not in alive:
                raise psutil.NoSuchProcess(pid)
            self.pid = pid
        def create_time(self):
            return alive[self.pid]
        def is_running(self):
            return self.pid in alive
    monkeypatch.setattr(cleanup.psutil, "Process", Process)
    def terminate(refs):
        # Production termination requires a still-present exact registry row.
        refs = [ref for ref in refs if any(item.reference() == ref.reference() for item in records)]
        terminations.extend(refs)
        for ref in refs:
            if alive.get(ref.pid) == ref.process_create_time:
                alive.pop(ref.pid)
            records[:] = [item for item in records if item.reference() != ref.reference()]
        return [ref.pid for ref in refs]
    monkeypatch.setattr(runtime, "terminate_codegen_instances", terminate)
    backend = SimpleNamespace(navigation_session_id="")
    evidence = {}
    def instance(session, **changes):
        paths = build_codegen_session_paths(session)
        fields = dict(pid=4000 + len(alive), process_create_time=10.0,
                      instance_id=uuid4().hex, session_id=session,
                      context_path=str(paths.context_path), shutdown_request_path=str(paths.shutdown_request_path))
        fields.update(changes)
        item = runtime.CodegenInstance(**fields)
        alive[item.pid] = item.process_create_time
        records.append(item)
        return item
    def owner(baseline=()):
        return cleanup.OwnedCodeSessions(backend, config_root=config, baseline=baseline,
                                        output=tmp_path / "output", evidence=evidence)
    return SimpleNamespace(**locals())


def test_targeted_graceful_request_preserves_baseline_and_other_sessions(rig, monkeypatch):
    session = uuid4().hex
    baseline = rig.instance(session)
    owner = rig.owner([baseline])
    rig.backend.navigation_session_id = session
    owned = rig.instance(session)
    foreign = rig.instance(uuid4().hex)
    foreign_path = rig.instance(session, context_path=str(rig.tmp_path / "personal/context.json"))
    original = runtime.write_codegen_shutdown_request_file
    def graceful(path, request):
        result = original(path, request)
        rig.alive.pop(owned.pid)
        rig.records.remove(owned)
        return result
    monkeypatch.setattr(runtime, "write_codegen_shutdown_request_file", graceful)
    owner.close()
    assert rig.writes[0].target_instance_ids == (owned.instance_id,)
    assert {baseline.pid, foreign.pid, foreign_path.pid} <= set(rig.alive)
    assert rig.terminations == []
    assert rig.evidence["status"] == "stopped"
    assert {row["reason"] for row in rig.evidence["excluded"]} == {"different_session", "foreign_session_paths"}
    assert json.loads(Path(rig.evidence["receipt_path"]).read_text())["targets"] == [owned.reference()]
    owner.close()
    assert len(rig.writes) == 1


def test_graceful_deadline_falls_back_to_complete_owner_identity(rig):
    owner = rig.owner()
    rig.backend.navigation_session_id = uuid4().hex
    owned = rig.instance(rig.backend.navigation_session_id)
    owner.close()
    assert rig.terminations == [owned]
    assert rig.clock[0] == pytest.approx(2.0)
    assert rig.evidence["termination_pids"] == [owned.pid]
    assert rig.evidence["remaining"] == []


def test_registry_disappearance_does_not_prove_process_exit(rig, monkeypatch):
    owner = rig.owner()
    rig.backend.navigation_session_id = uuid4().hex
    owned = rig.instance(rig.backend.navigation_session_id)
    original = runtime.write_codegen_shutdown_request_file
    def unregister_without_exit(path, request):
        rig.records.remove(owned)
        return original(path, request)
    monkeypatch.setattr(runtime, "write_codegen_shutdown_request_file", unregister_without_exit)
    monkeypatch.setattr(runtime, "terminate_codegen_instances", lambda refs: [])
    with pytest.raises(RuntimeError, match="did not stop"):
        owner.close()
    assert rig.evidence["remaining"] == [owned.reference()]
    assert rig.clock[0] == pytest.approx(2.0 + cleanup.UNREGISTERED_EXIT_WAIT_SECONDS)
    assert rig.evidence["unregistered_exit_wait"]["status"] == "timeout"
    assert rig.evidence["unregistered_exit_wait"]["targets"] == [owned.reference()]
    assert rig.terminations == []
    assert json.loads(Path(rig.evidence["receipt_path"]).read_text())["status"] == "failed"


def test_delayed_process_exit_after_unregister_is_observed_without_signal(rig, monkeypatch):
    owner = rig.owner()
    rig.backend.navigation_session_id = uuid4().hex
    owned = rig.instance(rig.backend.navigation_session_id)
    foreign = rig.instance(uuid4().hex)
    original = runtime.write_codegen_shutdown_request_file

    def unregister_before_teardown(path, request):
        rig.records.remove(owned)
        return original(path, request)

    def finish_late(seconds):
        rig.clock[0] += seconds
        if rig.clock[0] >= 2.4:
            rig.alive.pop(owned.pid, None)

    monkeypatch.setattr(runtime, "write_codegen_shutdown_request_file", unregister_before_teardown)
    monkeypatch.setattr(cleanup, "sleep", finish_late)
    owner.close()
    assert rig.evidence["status"] == "stopped"
    assert rig.evidence["unregistered_exit_wait"]["status"] == "exited"
    assert rig.evidence["unregistered_exit_wait"]["elapsed_seconds"] > 0
    assert rig.evidence["termination_pids"] == [] and rig.terminations == []
    assert foreign.pid in rig.alive
    assert len(rig.writes) == 1


def test_pid_reused_during_unregister_exit_wait_is_never_signalled(rig, monkeypatch):
    owner = rig.owner()
    rig.backend.navigation_session_id = uuid4().hex
    owned = rig.instance(rig.backend.navigation_session_id)
    original = runtime.write_codegen_shutdown_request_file

    def unregister_before_teardown(path, request):
        rig.records.remove(owned)
        return original(path, request)

    def reuse_late(seconds):
        rig.clock[0] += seconds
        if rig.clock[0] >= 2.4:
            rig.alive[owned.pid] = owned.process_create_time + 1

    monkeypatch.setattr(runtime, "write_codegen_shutdown_request_file", unregister_before_teardown)
    monkeypatch.setattr(cleanup, "sleep", reuse_late)
    owner.close()
    assert rig.alive[owned.pid] != owned.process_create_time
    assert rig.evidence["status"] == "stopped"
    assert rig.evidence["unregistered_exit_wait"]["status"] == "exited"
    assert rig.terminations == []


@pytest.mark.parametrize("change", ["session", "session_path"])
def test_unregister_exit_wait_preserves_session_and_path_guards(rig, monkeypatch, change):
    owner = rig.owner()
    rig.backend.navigation_session_id = uuid4().hex
    owned = rig.instance(rig.backend.navigation_session_id)
    original = runtime.write_codegen_shutdown_request_file

    def unregister_before_teardown(path, request):
        rig.records.remove(owned)
        return original(path, request)

    original_path_check = cleanup._exact_owned_path

    def exact_path(raw, expected, config):
        if change == "session_path" and rig.clock[0] >= 2.4:
            return False
        return original_path_check(raw, expected, config)

    def change_during_wait(seconds):
        rig.clock[0] += seconds
        if change == "session" and rig.clock[0] >= 2.4:
            rig.backend.navigation_session_id = uuid4().hex

    monkeypatch.setattr(runtime, "write_codegen_shutdown_request_file", unregister_before_teardown)
    monkeypatch.setattr(cleanup, "_exact_owned_path", exact_path)
    monkeypatch.setattr(cleanup, "sleep", change_during_wait)
    with pytest.raises(RuntimeError, match="session.*changed"):
        owner.close()
    assert owned.pid in rig.alive and rig.terminations == []
    assert rig.evidence["status"] == "failed"


def test_reused_pid_is_not_signalled(rig, monkeypatch):
    owner = rig.owner()
    rig.backend.navigation_session_id = uuid4().hex
    owned = rig.instance(rig.backend.navigation_session_id)
    original = runtime.write_codegen_shutdown_request_file
    def replaced(path, request):
        result = original(path, request)
        rig.records.remove(owned)
        rig.alive[owned.pid] = owned.process_create_time + 1
        return result
    monkeypatch.setattr(runtime, "write_codegen_shutdown_request_file", replaced)
    owner.close()
    assert owned.pid in rig.alive and rig.terminations == []
    assert rig.evidence["status"] == "stopped"


def test_queued_registration_is_captured_without_gui_event_reentry(rig, monkeypatch):
    owner = rig.owner()
    rig.backend.navigation_session_id = uuid4().hex
    def sleep(seconds):
        rig.clock[0] += seconds
        if not rig.records:
            rig.instance(rig.backend.navigation_session_id)
    monkeypatch.setattr(cleanup, "sleep", sleep)
    owner.close()
    assert len(rig.terminations) == 1 and len(rig.writes) == 1


@pytest.mark.parametrize("case", ["environment", "registry", "session", "discovery", "termination"])
def test_cleanup_failure_is_recorded_and_propagates_to_lab_taint(rig, monkeypatch, case):
    owner = rig.owner()
    rig.backend.navigation_session_id = uuid4().hex
    rig.instance(rig.backend.navigation_session_id)
    if case == "environment":
        monkeypatch.setenv("SCREPH_CONFIG_DIR", str(rig.tmp_path / "other"))
    elif case == "registry":
        monkeypatch.setattr(runtime, "CODEGEN_INSTANCES_DIR", rig.tmp_path / "foreign")
    elif case == "session":
        rig.backend.navigation_session_id = "../../personal"
    elif case == "discovery":
        monkeypatch.setattr(runtime, "list_codegen_instances", lambda **_: (_ for _ in ()).throw(runtime.CodegenRegistryError("unreadable")))
    else:
        monkeypatch.setattr(runtime, "terminate_codegen_instances", lambda _: [])
    with pytest.raises(RuntimeError):
        owner.close()
    assert rig.evidence["status"] == "failed"
    assert Path(rig.evidence["receipt_path"]).is_file()
    if case != "termination":
        assert rig.writes == [] and rig.terminations == []


def test_missing_session_does_not_close_new_foreign_instance(rig):
    owner = rig.owner()
    foreign = rig.instance(uuid4().hex)
    owner.close()
    assert foreign.pid in rig.alive and rig.writes == [] and rig.terminations == []
    assert rig.evidence["status"] == "no_owned_session"


@pytest.mark.parametrize("field", ["context_path", "shutdown_request_path"])
def test_same_session_with_foreign_owner_path_is_never_closed(rig, field):
    owner = rig.owner()
    rig.backend.navigation_session_id = uuid4().hex
    foreign = rig.instance(rig.backend.navigation_session_id,
                           **{field: str(rig.tmp_path / "personal" / Path(field).name)})
    owner.close()
    assert foreign.pid in rig.alive and rig.writes == [] and rig.terminations == []
    assert rig.evidence["status"] == "no_owned_instances"


def test_session_directory_symlink_is_not_cleanup_authority(rig, monkeypatch):
    owner = rig.owner()
    rig.backend.navigation_session_id = uuid4().hex
    foreign = rig.instance(rig.backend.navigation_session_id)
    session_dir = build_codegen_session_paths(foreign.session_id).session_dir
    original = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda self: self == session_dir or original(self))
    owner.close()
    assert foreign.pid in rig.alive and rig.writes == [] and rig.terminations == []
    assert rig.evidence["excluded"] == [{"instance_id": foreign.instance_id, "reason": "foreign_session_paths"}]


def test_backend_session_change_during_wait_does_not_target_replacement(rig, monkeypatch):
    owner = rig.owner()
    rig.backend.navigation_session_id = uuid4().hex
    old = rig.instance(rig.backend.navigation_session_id)
    replacement = rig.instance(uuid4().hex)
    def change_session(seconds):
        rig.clock[0] += seconds
        rig.backend.navigation_session_id = replacement.session_id
    monkeypatch.setattr(cleanup, "sleep", change_session)
    with pytest.raises(RuntimeError, match="session changed"):
        owner.close()
    assert rig.writes[0].target_instance_ids == (old.instance_id,)
    assert replacement.pid in rig.alive and rig.terminations == []
    assert rig.evidence["status"] == "failed"


def test_cleanup_registration_precedes_agent_close_and_keeps_exact_backend(rig, monkeypatch):
    from screen_selector.selector.application import code_tool_service
    monkeypatch.setattr(cleanup, "require_disposable_settings", lambda ex: None)
    resolver_calls = []
    def resolve(handler):
        resolver_calls.append(handler)
        return rig.backend
    monkeypatch.setattr(code_tool_service, "_resolve_backend", resolve)
    stack = ExitStack()
    ex = SimpleNamespace(selector=SimpleNamespace(action_handler=object()), output=rig.tmp_path / "output",
                         final_evidence={}, defer=stack.callback)
    baseline = rig.instance(uuid4().hex)
    owner = cleanup.register_owned_code_cleanup(ex)
    owned = rig.instance(uuid4().hex)
    def close_agent_first():
        rig.backend.navigation_session_id = owned.session_id
    stack.callback(close_agent_first)
    # A later UI backend replacement cannot widen cleanup authority.
    monkeypatch.setattr(code_tool_service, "_resolve_backend", lambda handler: pytest.fail("backend must be captured"))
    stack.close()
    assert owner.backend is rig.backend and len(resolver_calls) == 1
    assert baseline.pid in rig.alive and rig.terminations == [owned]
    assert ex.final_evidence["owned_code_cleanup"]["status"] == "stopped"


def test_foreign_registry_blocks_registration_before_backend_resolution(rig, monkeypatch):
    monkeypatch.setattr(cleanup, "require_disposable_settings", lambda ex: None)
    monkeypatch.setattr(runtime, "CODEGEN_INSTANCES_DIR", rig.tmp_path / "foreign")
    ex = SimpleNamespace()
    with pytest.raises(RuntimeError, match="outside"):
        cleanup.register_owned_code_cleanup(ex)


def test_explorer_cleanup_and_logging_are_registered_before_model_start():
    import ast
    from application_test_lab.journeys import explorer_items
    source = Path(explorer_items.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "explorer_items")
    calls = list(ast.walk(function))
    cleanup_call = next(node for node in calls if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                        and node.func.id == "register_owned_code_cleanup")
    prepare_call = next(node for node in calls if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                        and node.func.id == "prepare_agent")
    assert cleanup_call.lineno < prepare_call.lineno
    from settings_modules.settings_registry import build_settings_registry
    registry = build_settings_registry()
    for key, value in (("logging.to_file", True), ("logging.module_flags.CODEGEN_LOGGING", True),
                       ("logging.level", "INFO"), ("logging.module_levels.codegen", "INFO")):
        registry.get(key).validate(value)
        assert key in source
