"""Bounded, non-GUI stdio qualification of the published shared workspace."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import subprocess
from threading import Event, Lock, Thread
from time import monotonic
import tomllib


MAX_RESPONSE_BYTES = 64 * 1024 * 1024
MAX_STDERR_BYTES = 64 * 1024
MAX_CONFIG_BYTES = 256 * 1024
MAX_TASK_BYTES = 8 * 1024 * 1024
_IDENTIFIER = re.compile(r"[A-Za-z0-9_.:-]{1,160}")


class _ProbeFailure(RuntimeError):
    """Only constant, content-free diagnostic codes may escape the worker."""


def _require(condition, code):
    if not condition:
        raise _ProbeFailure(code)


def _task_hash(path):
    digest = hashlib.sha256()
    size = 0
    with Path(path).open("rb") as stream:
        while chunk := stream.read(64 * 1024):
            size += len(chunk)
            _require(size <= MAX_TASK_BYTES, "stdio_probe_task_limit")
            digest.update(chunk)
    return digest.hexdigest()


def _payload(reply):
    result = reply.get("result")
    _require(isinstance(result, dict) and not result.get("isError") and "error" not in reply,
             "stdio_probe_live_call_rejected")
    content = result.get("content")
    _require(isinstance(content, list), "stdio_probe_invalid_content")
    texts = [item.get("text") for item in content if isinstance(item, dict) and item.get("type") == "text"]
    _require(len(texts) == 1 and isinstance(texts[0], str), "stdio_probe_invalid_content")
    value = json.loads(texts[0])
    _require(isinstance(value, dict), "stdio_probe_invalid_payload")
    return value


class StdioProbe:
    """Run four MCP reads through the actual generated command, never an SDK fallback.

    Start only after the scenario has drained Stop A. The caller polls ``done``
    from its GUI lifecycle and owns B until this worker and child have stopped.
    ``result`` and ``error`` retain no context, bearer, endpoint or source paths.
    """

    def __init__(self, bundle_a, bundle_b, *, expected_b_request_id,
                 expected_b_task_text_hash=None, timeout_seconds=30):
        self.bundle_a, self.bundle_b = bundle_a, bundle_b
        self.expected_b_request_id = expected_b_request_id
        self.expected_b_task_text_hash = expected_b_task_text_hash
        self.timeout_seconds = min(30.0, max(0.01, float(timeout_seconds)))
        self.done = Event()
        self.result = {}
        self.error = ""
        self._cancelled = Event()
        self._start_lock = Lock()
        self._thread = None

    def start(self):
        with self._start_lock:
            if self._thread is not None:
                raise RuntimeError("Stdio probe already started")
            self._thread = Thread(target=self._run, name="screph-shared-stdio-probe", daemon=True)
            self._thread.start()
        return self

    def cancel(self):
        """Request cancellation without waiting for a child from the GUI thread."""
        self._cancelled.set()

    def _metadata(self):
        a, b = self.bundle_a, self.bundle_b
        _require(Path(a.workspace).resolve() == Path(b.workspace).resolve(), "stdio_probe_workspace_mismatch")
        _require(Path(a.prompt_path).resolve() != Path(b.prompt_path).resolve(), "stdio_probe_shared_task_path")
        _require(a.connection_id != b.connection_id and all(
            isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value)
            for value in (a.connection_id, b.connection_id)), "stdio_probe_invalid_connection_ids")
        _require(isinstance(self.expected_b_request_id, str)
                 and _IDENTIFIER.fullmatch(self.expected_b_request_id), "stdio_probe_invalid_expected_request")
        if self.expected_b_task_text_hash is not None:
            _require(isinstance(self.expected_b_task_text_hash, str) and re.fullmatch(
                r"[0-9a-f]{64}", self.expected_b_task_text_hash), "stdio_probe_invalid_expected_hash")
        return {"shared_workspace": True, "different_task_paths": True,
                "connection_a_id": a.connection_id, "connection_b_id": b.connection_id,
                "task_a_sha256": _task_hash(a.prompt_path), "task_b_sha256": _task_hash(b.prompt_path)}

    def _command(self):
        config = Path(self.bundle_b.workspace) / ".codex" / "config.toml"
        with config.open("rb") as stream:
            raw = stream.read(MAX_CONFIG_BYTES + 1)
        _require(len(raw) <= MAX_CONFIG_BYTES, "stdio_probe_config_limit")
        server = tomllib.loads(raw.decode("utf-8"))["mcp_servers"]["screph"]
        command, args = server["command"], server["args"]
        _require(isinstance(command, str) and Path(command).is_absolute()
                 and isinstance(args, list) and len(args) <= 64
                 and all(isinstance(value, str) and len(value) <= 16384 for value in args)
                 and "--stdio" in args, "stdio_probe_invalid_command")
        return [command, *args]

    def _requests(self):
        return [{"jsonrpc": "2.0", "id": identifier, "method": "tools/call", "params": {
            "name": name, "arguments": {"connection_id": selector}}}
            for identifier, name, selector in (
                ("revoked_a_context", "screph_context", self.bundle_a.connection_id),
                ("b_context", "screph_context", self.bundle_b.connection_id),
                ("b_catalog", "screph_catalog", self.bundle_b.connection_id),
                ("b_status", "screph_status", self.bundle_b.connection_id))]

    def _observe(self, index, reply):
        identifiers = ("revoked_a_context", "b_context", "b_catalog", "b_status")
        _require(isinstance(reply, dict) and reply.get("jsonrpc") == "2.0"
                 and reply.get("id") == identifiers[index]
                 and (("result" in reply) != ("error" in reply)), "stdio_probe_response_identity")
        if index == 0:
            rejected = isinstance(reply.get("error"), dict) or (
                isinstance(reply.get("result"), dict) and reply["result"].get("isError") is True)
            _require(rejected, "stdio_probe_revoked_a_accepted")
            return {"revoked_a_rejected": True}
        payload = _payload(reply)
        if index in (1, 3):
            _require(payload.get("request_id") == self.expected_b_request_id,
                     "stdio_probe_b_context_request_mismatch" if index == 1 else "stdio_probe_b_status_request_mismatch")
            if index == 3:
                return {"b_status_request_id": self.expected_b_request_id}
            evidence = {"b_context_request_id": self.expected_b_request_id}
            task = payload.get("task")
            if isinstance(task, str):
                evidence["b_context_task_sha256"] = hashlib.sha256(task.encode("utf-8")).hexdigest()
            if self.expected_b_task_text_hash is not None:
                _require(evidence.get("b_context_task_sha256") == self.expected_b_task_text_hash,
                         "stdio_probe_b_task_hash_mismatch")
            return evidence
        tools = payload.get("tools")
        _require(isinstance(tools, list) and 0 < len(tools) <= 1024, "stdio_probe_invalid_catalog")
        names = [item.get("name") if isinstance(item, dict) else None for item in tools]
        _require(all(isinstance(name, str) and _IDENTIFIER.fullmatch(name) for name in names),
                 "stdio_probe_invalid_catalog_names")
        return {"catalog_names": names}

    def _run(self):
        child = None
        readers = []
        reader_failed = Event()
        rows = []
        reader_errors = []
        deadline = monotonic() + self.timeout_seconds
        try:
            evidence = self._metadata()
            command = self._command()
            _require(not self._cancelled.is_set(), "stdio_probe_cancelled")
            child = subprocess.Popen(command, cwd=self.bundle_b.workspace, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

            def read_output():
                try:
                    for index in range(4):
                        line = child.stdout.readline(MAX_RESPONSE_BYTES + 1)
                        _require(0 < len(line) <= MAX_RESPONSE_BYTES and line.endswith(b"\n"),
                                 "stdio_probe_response_limit_or_eof")
                        rows.append(self._observe(index, json.loads(line)))
                    _require(child.stdout.read(1) == b"", "stdio_probe_extra_output")
                except _ProbeFailure as error:
                    reader_errors.append(str(error))
                    reader_failed.set()
                except Exception:
                    reader_errors.append("stdio_probe_invalid_response")
                    reader_failed.set()

            def read_errors():
                try:
                    # A pure stdlib router needs no diagnostic output. Bound it
                    # independently and never retain or report its raw bytes.
                    raw = child.stderr.read(MAX_STDERR_BYTES + 1)
                    _require(not raw, "stdio_probe_child_diagnostics")
                except _ProbeFailure as error:
                    reader_errors.append(str(error))
                    reader_failed.set()
                except Exception:
                    reader_errors.append("stdio_probe_stderr_read_failed")
                    reader_failed.set()

            readers = [Thread(target=read_output, name="screph-stdio-output", daemon=True),
                       Thread(target=read_errors, name="screph-stdio-errors", daemon=True)]
            for reader in readers:
                reader.start()
            child.stdin.write(b"".join(json.dumps(row).encode("utf-8") + b"\n" for row in self._requests()))
            child.stdin.close()
            while child.poll() is None:
                _require(not self._cancelled.is_set(), "stdio_probe_cancelled")
                _require(not reader_failed.is_set(), reader_errors[0] if reader_errors else "stdio_probe_read_failed")
                _require(monotonic() < deadline, "stdio_probe_timeout")
                self._cancelled.wait(min(0.02, max(0.001, deadline - monotonic())))
            for reader in readers:
                reader.join(max(0, deadline - monotonic()))
            _require(not any(reader.is_alive() for reader in readers), "stdio_probe_timeout")
            _require(not reader_failed.is_set(), reader_errors[0] if reader_errors else "stdio_probe_read_failed")
            _require(child.returncode == 0 and len(rows) == 4, "stdio_probe_child_failed")
            for row in rows:
                evidence.update(row)
            self.result = {"status": "passed", "transport": "generated_project_mcp_stdio",
                           "process_exit_code": child.returncode, **evidence}
        except _ProbeFailure as error:
            self.error = str(error)
        except Exception:
            self.error = "stdio_probe_failed"
        finally:
            try:
                if child is not None:
                    if child.poll() is None:
                        child.kill()
                    child.wait(timeout=3)
                    for reader in readers:
                        reader.join(3)
                    for stream in (child.stdin, child.stdout, child.stderr):
                        if stream is not None and not stream.closed:
                            stream.close()
            except Exception:
                self.error = "stdio_probe_child_cleanup_failed"
            finally:
                if self.error:
                    self.result = {"status": "failed", "error_code": self.error,
                                   "process_reaped": child is None or child.poll() is not None}
                self.done.set()
