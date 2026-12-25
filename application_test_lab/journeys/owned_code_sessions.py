"""Close only detached Code launches acquired by one disposable Lab journey."""

from __future__ import annotations

import json
import os
from pathlib import Path
from time import monotonic, sleep

import psutil

from ide_interaction.codegen import agent_runtime
from ide_interaction.codegen.session_runtime import build_codegen_session_paths, get_codegen_sessions_root

from .explorer_items_runtime import require_disposable_settings


UNREGISTERED_EXIT_WAIT_SECONDS = 8.0


def _same_process(instance):
    """Read OS creation identity; PID existence alone is not launch identity."""
    try:
        process = psutil.Process(instance.pid)
        return process.create_time() == instance.process_create_time and process.is_running()
    except psutil.NoSuchProcess:
        return False


def _exact_owned_path(raw, expected, config):
    path = Path(raw)
    if not path.is_absolute() or path != expected or path.resolve() != expected:
        return False
    for component in (path, *path.parents):
        if component == config:
            return True
        if component.is_symlink() or (hasattr(component, "is_junction") and component.is_junction()):
            return False
    return False


class OwnedCodeSessions:
    """Captured backend object and baseline, never a fresh backend lookup at exit."""

    def __init__(self, backend, *, config_root, baseline, output, evidence):
        self.backend = backend
        self.config_root = Path(config_root).resolve()
        self.baseline_ids = frozenset(item.instance_id for item in baseline)
        self.output = Path(output)
        self.evidence = evidence
        self.closed = False
        evidence.update(status="registered", baseline_instance_ids=sorted(self.baseline_ids),
                        initial_session_id=str(getattr(backend, "navigation_session_id", "") or ""),
                        targets=[], shutdown_requests=[], termination_pids=[], remaining=[], excluded=[])
        evidence["unregistered_exit_wait"] = {"targets": [], "elapsed_seconds": 0.0,
            "timeout_seconds": UNREGISTERED_EXIT_WAIT_SECONDS, "status": "not_required"}

    def _check_root(self):
        config = os.environ.get("SCREPH_CONFIG_DIR", "")
        if (not config or Path(config).resolve() != self.config_root
                or agent_runtime.CODEGEN_INSTANCES_DIR.resolve() != self.config_root / "runtime/codegen/instances"
                or get_codegen_sessions_root().resolve() != self.config_root / "runtime/codegen/sessions"):
            raise RuntimeError("Detached Code cleanup configuration changed")

    def _admitted(self, session_id):
        instances = agent_runtime.list_codegen_instances(clean_stale=False)
        if len(instances) > 256:
            raise RuntimeError("Detached Code registry exceeds the cleanup limit")
        paths = build_codegen_session_paths(session_id)
        if paths.session_id != session_id:
            raise RuntimeError("Detached Code backend session identity is invalid")
        admitted = []
        for instance in instances:
            if instance.instance_id in self.baseline_ids:
                continue
            reason = ""
            if instance.session_id != session_id:
                reason = "different_session"
            elif not (_exact_owned_path(instance.context_path, paths.context_path, self.config_root)
                      and _exact_owned_path(instance.shutdown_request_path, paths.shutdown_request_path, self.config_root)):
                reason = "foreign_session_paths"
            if reason:
                row = {"instance_id": instance.instance_id, "reason": reason}
                if row not in self.evidence["excluded"]:
                    if len(self.evidence["excluded"]) >= 256:
                        raise RuntimeError("Detached Code exclusions exceed the cleanup limit")
                    self.evidence["excluded"].append(row)
                continue
            admitted.append(instance)
        return admitted

    def _check_session(self, session_id):
        self._check_root()
        if str(getattr(self.backend, "navigation_session_id", "") or "") != session_id:
            raise RuntimeError("Detached Code backend session changed during cleanup")

    def _wait_unregistered_exit(self, session_id, targets):
        """Observe captured OS identities after unregister; never acquire kill authority.

        Window teardown can unregister before native hosts and threads finish.
        Registry-only termination must remain unable to signal that process.
        One shared deadline bounds this observation, independent of target count.
        """
        self._check_session(session_id)
        registered = {item.instance_id: item for item in self._admitted(session_id)}
        pending = {key: item for key, item in targets.items()
                   if key not in registered and _same_process(item)}
        if not pending:
            return
        wait = self.evidence["unregistered_exit_wait"]
        wait.update(targets=[item.reference() for item in pending.values()], status="waiting")
        started = monotonic()
        deadline = started + UNREGISTERED_EXIT_WAIT_SECONDS
        paths = build_codegen_session_paths(session_id)
        try:
            while pending:
                self._check_session(session_id)
                for item in pending.values():
                    if not (_exact_owned_path(item.context_path, paths.context_path, self.config_root)
                            and _exact_owned_path(item.shutdown_request_path, paths.shutdown_request_path, self.config_root)):
                        raise RuntimeError("Detached Code session paths changed during exit wait")
                # Discovery validates the current registry, but does not admit
                # additional PIDs into this captured observation-only phase.
                registered = {item.instance_id: item for item in self._admitted(session_id)}
                for key, item in pending.items():
                    current = registered.get(key)
                    if current is not None and current.reference() != item.reference():
                        raise RuntimeError("Detached Code launch identity changed during exit wait")
                pending = {key: item for key, item in pending.items() if _same_process(item)}
                if not pending:
                    wait["status"] = "exited"
                    return
                if monotonic() >= deadline:
                    wait["status"] = "timeout"
                    return
                sleep(min(.05, max(0.0, deadline - monotonic())))
        finally:
            wait["elapsed_seconds"] = round(monotonic() - started, 6)

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self._check_root()
            session_id = str(getattr(self.backend, "navigation_session_id", "") or "")
            self.evidence["session_id"] = session_id
            if not session_id:
                self.evidence["status"] = "no_owned_session"
                return
            if len(session_id) > 128:
                raise RuntimeError("Detached Code backend session identity exceeds the limit")
            targets = {}
            deadline = monotonic() + 2.0
            while True:
                self._check_session(session_id)
                new = []
                for instance in self._admitted(session_id):
                    previous = targets.get(instance.instance_id)
                    if previous is not None and previous.reference() != instance.reference():
                        raise RuntimeError("Detached Code launch identity changed during cleanup")
                    if previous is None:
                        if len(targets) >= 256:
                            raise RuntimeError("Detached Code launches exceed the cleanup limit")
                        targets[instance.instance_id] = instance
                        new.append(instance)
                self.evidence["targets"] = [item.reference() for item in targets.values()]
                if new:
                    request = agent_runtime.build_codegen_shutdown_request(
                        target_instance_ids=tuple(targets),
                        reason="Owned Application Test Lab Explorer journey finished",
                    )
                    path = build_codegen_session_paths(session_id).shutdown_request_path
                    agent_runtime.write_codegen_shutdown_request_file(path, request)
                    self.evidence["shutdown_requests"].append({"request_id": request.request_id,
                        "target_instance_ids": list(request.target_instance_ids), "path": str(path)})
                alive = [item for item in targets.values() if _same_process(item)]
                if targets and not alive:
                    break
                if monotonic() >= deadline:
                    if alive:
                        self.evidence["termination_pids"] = agent_runtime.terminate_codegen_instances(alive)
                    break
                # External Code has its own event loop. Never reenter the Lab GUI.
                sleep(min(.05, max(0.0, deadline - monotonic())))
            self._wait_unregistered_exit(session_id, targets)
            self._check_session(session_id)
            # Include late registration before asserting cleanup. It still needs
            # the exact captured session and paths, never just a descendant PID.
            remaining = {item.instance_id: item for item in self._admitted(session_id)}
            remaining.update({key: item for key, item in targets.items() if _same_process(item)})
            self.evidence["remaining"] = [item.reference() for item in remaining.values() if _same_process(item)]
            if self.evidence["remaining"]:
                raise RuntimeError("Owned detached Code instances did not stop")
            self.evidence["status"] = "stopped" if targets else "no_owned_instances"
        except Exception as error:
            self.evidence.update(status="failed", error=str(error)[:4096])
            raise
        finally:
            self.output.mkdir(parents=True, exist_ok=True)
            path = self.output / "owned-code-cleanup.json"
            self.evidence["receipt_path"] = str(path)
            path.write_text(json.dumps(self.evidence, ensure_ascii=False, indent=2), encoding="utf-8")


def register_owned_code_cleanup(ex):
    """Call before prepare_agent: its later window.close callback runs first."""
    require_disposable_settings(ex)
    config = Path(os.environ["SCREPH_CONFIG_DIR"]).resolve()
    if (agent_runtime.CODEGEN_INSTANCES_DIR.resolve() != config / "runtime/codegen/instances"
            or get_codegen_sessions_root().resolve() != config / "runtime/codegen/sessions"):
        raise RuntimeError("Detached Code registry is outside the disposable Lab configuration")
    baseline = agent_runtime.list_codegen_instances(clean_stale=False)
    if len(baseline) > 256:
        raise RuntimeError("Detached Code registry exceeds the cleanup limit")
    from screen_selector.selector.application import code_tool_service
    backend = code_tool_service._resolve_backend(ex.selector.action_handler)
    evidence = {}
    owner = OwnedCodeSessions(backend, config_root=config, baseline=baseline,
                             output=ex.output, evidence=evidence)
    ex.owned_code_sessions = owner
    ex.final_evidence["owned_code_cleanup"] = evidence
    ex.defer(owner.close)
    return owner
