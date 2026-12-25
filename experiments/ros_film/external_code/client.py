"""Host ownership of two isolated ROS processes; commands never block the GUI."""
from collections import deque
from copy import deepcopy
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
from uuid import uuid4

from .contracts import SCHEMA, export_identity, measure_ports, geometry_agrees, verify_authored_input


class _Child:
    def __init__(self, python, arguments, directory, domain_id):
        self.python, self.arguments, self.directory, self.domain_id = python, arguments, directory, domain_id
        self.process = None
        self.events = queue.Queue(maxsize=256)
        self.commands = queue.Queue(maxsize=16)
        self.threads = []
        self.stderr = deque(maxlen=16)
        self.closing = False
        self.state = {"ready": False, "pid": None, "acks": {}, "counts": {}, "error": "", "cleanup_complete": False}

    def start(self):
        from ros_integration.bridge.environment import build_child_environment
        environment = build_child_environment(self.python, domain_id=self.domain_id)
        environment.pop("PYTHONPATH", None)
        environment.pop("PYTHONHOME", None)
        environment["PYTHONNOUSERSITE"] = "1"
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        self.process = subprocess.Popen([str(self.python), "-u", str(Path(__file__).with_name("node.py")), *self.arguments],
            cwd=self.directory, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1, **options)
        self.state["pid"] = self.process.pid
        for target in (self._read, self._write, self._errors):
            thread = threading.Thread(target=target, daemon=True)
            self.threads.append(thread)
            thread.start()

    def _read(self):
        try:
            while line := self.process.stdout.readline(4 * 1024 * 1024 + 1):
                if not line.endswith("\n") or len(line) > 4 * 1024 * 1024:
                    raise ValueError("External node protocol exceeded bound")
                self.events.put(json.loads(line), timeout=1)
        except (ValueError, OSError, queue.Full) as exc:
            self.state["error"] = str(exc)

    def _write(self):
        try:
            while True:
                command = self.commands.get()
                if command is None:
                    return
                self.process.stdin.write(json.dumps(command) + "\n")
                self.process.stdin.flush()
        except (OSError, ValueError):
            return

    def _errors(self):
        try:
            while chunk := self.process.stderr.read(1024):
                self.stderr.append(chunk)
        except (OSError, ValueError):
            return

    def command(self, op):
        if self.process is None or self.process.poll() is not None:
            raise RuntimeError("External node is not running")
        command_id = uuid4().hex
        self.commands.put_nowait({"id": command_id, "op": op})
        if op == "close":
            self.closing = True
        return command_id

    def poll(self):
        receipts = []
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            kind = event["event"]
            if kind == "ready":
                self.state.update(ready=True, runtime=event, pid=event["pid"], supervisor_pid=self.process.pid)
            elif kind == "ack":
                self.state["acks"][event["id"]] = event
                self.state["counts"] = event["counts"]
                while len(self.state["acks"]) > 64:
                    self.state["acks"].pop(next(iter(self.state["acks"])))
            elif kind == "receipt":
                receipts.append(event)
            elif kind == "error":
                self.state["error"] = event["error"]
            elif kind == "closed":
                self.state["counts"] = event["counts"]
        if self.process is not None and self.process.poll() is not None:
            self.state["ready"] = False
            self.state["exit_code"] = self.process.returncode
            if self.process.returncode:
                self.state["error"] = self.state["error"] or "".join(self.stderr)[-2000:] or "External node exited unsuccessfully"
            elif not self.closing:
                self.state["error"] = self.state["error"] or "External node exited before requested close"
        return receipts

    def close(self, timeout):
        if self.process is None:
            self.state["cleanup_complete"] = True
            return
        forced = False
        try:
            if self.process.poll() is None:
                self.command("close")
                self.process.wait(timeout=timeout)
        except (subprocess.TimeoutExpired, queue.Full):
            forced = True
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(self.process.pid), "/T", "/F"],
                    capture_output=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)
        finally:
            try:
                self.commands.put_nowait(None)
            except queue.Full:
                pass
            for thread in self.threads:
                thread.join(timeout=.5)
            self.poll()
            for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
                stream.close()
            self.state["forced"] = forced
            self.state["cleanup_complete"] = not forced and self.process.returncode == 0 and all(not thread.is_alive() for thread in self.threads)


def verify_receipt(event, identity, expected, executor_pid, consumer_pid):
    value = event.get("value", {})
    verify_authored_input(value, identity, require_domain=False)
    if not expected or value.get("header") != expected["header"] or value.get("source_sha256") != expected["frame_sha256"]:
        raise ValueError("External receipt is stale or has different pixels")
    for key in ("package_manifest_sha256", "source_shape", "roi", "canonical_sha256", "project_id"):
        if value.get(key) != identity[key]:
            raise ValueError("External receipt export identity differs")
    if (value.get("schema") != SCHEMA or value.get("executor_pid") != executor_pid
            or value.get("subject_id") != identity["cv_code_subject_id"]
            or event.get("consumer_pid") != consumer_pid or executor_pid == consumer_pid
            or event.get("transport") != "DDS" or value.get("status") != "ok"):
        raise ValueError("External receipt process or status differs")
    geometries = measure_ports(value)
    if not geometry_agrees(event.get("geometries"), geometries):
        raise ValueError("Independent consumer geometry differs")
    return {**deepcopy(value), "geometries": deepcopy(event["geometries"]),
            "entrypoint": identity["entrypoint"], "export_manifest_sha256": identity["export_manifest_sha256"],
            "cv_code_subject_id": identity["cv_code_subject_id"], "frame_sha256": value["source_sha256"],
            "consumer_pid": consumer_pid, "transport": "DDS", "frame_index": expected["frame_index"]}


class ExternalCodeSession:
    def __init__(self, ros_python, export_dir, export_manifest_sha256, output_dir, *, domain_id=178,
                 input_topic="/screph/ros_film/input", result_topic="/screph/ros_film/code_result"):
        self.python = Path(ros_python).resolve(strict=True)
        self.export_dir = Path(export_dir).resolve(strict=True)
        self.output_dir = Path(output_dir).resolve()
        self.domain_id = domain_id
        self.build_receipt = None
        self.identity = export_identity(self.export_dir, export_manifest_sha256)
        source = self.identity["node_input"]
        if (source["mode"] != "ros_topic" or source["topic"] != input_topic
                or self.identity["domain_id"] != domain_id):
            raise ValueError("Film transport must use the authored source and domain")
        arguments = ["--export-dir", str(self.export_dir), "--export-sha256", export_manifest_sha256,
                     "--input-topic", input_topic, "--result-topic", result_topic,
                     "--installed-workspace", str(self.output_dir / "package")]
        self.executor = _Child(self.python, ["--role", "executor", *arguments], self.output_dir, domain_id)
        self.consumer = _Child(self.python, ["--role", "consumer", *arguments], self.output_dir, domain_id)
        self.expected = None
        self._receipt = None
        self._receipts = deque(maxlen=64)
        self._rejected = 0
        self._last_rejection = ""
        self._started = False
        self._lifecycle_lock = threading.RLock()
        self._closing = threading.Event()

    def start(self):
        with self._lifecycle_lock:
            if self._started or self._closing.is_set():
                raise RuntimeError("External session already started or closing")
            self.output_dir.mkdir(parents=True, exist_ok=False)
            self._started = True
            try:
                from .build import build_package
                self.build_receipt = build_package(self.python, self.export_dir, self.output_dir / "package", self.identity, self.domain_id)
                for child in (self.consumer, self.executor):
                    if self._closing.is_set():
                        raise RuntimeError("External startup cancelled")
                    child.start()
                    # Popen may finish after close timed out waiting for this
                    # lock. The startup owner then closes the new handle itself.
                    if self._closing.is_set():
                        raise RuntimeError("External startup cancelled")
            except Exception:
                self.close()
                raise
            return self.snapshot

    def expect_frame(self, header, frame_sha256, frame_index=None):
        self.expected = {"header": deepcopy(header), "frame_sha256": str(frame_sha256), "frame_index": frame_index}
        self._receipt = None

    def request_stop(self):
        return self.executor.command("stop")

    def request_stats(self):
        return {"executor": self.executor.command("stats"), "consumer": self.consumer.command("stats")}

    def request_close(self):
        self._closing.set()
        if not self._lifecycle_lock.acquire(blocking=False):
            return
        try:
            for child in (self.executor, self.consumer):
                if child.process is not None and child.process.poll() is None:
                    child.command("close")
        finally:
            self._lifecycle_lock.release()

    def poll(self):
        self.executor.poll()
        for event in self.consumer.poll():
            try:
                receipt = verify_receipt(event, self.identity, self.expected, self.executor.state["pid"], self.consumer.state["pid"])
            except ValueError as exc:
                self._last_rejection = str(exc)
                if self._rejected == 0 and self.output_dir.exists():
                    (self.output_dir / "first-rejected.json").write_text(json.dumps({"reason": str(exc), "expected": self.expected, "event": event}, ensure_ascii=False, indent=2), encoding="utf-8")
                self._rejected += 1
                continue
            self._receipt = receipt
            if not self._receipts or receipt["header"] != self._receipts[-1]["header"]:
                self._receipts.append(receipt)
                (self.output_dir / f"receipt-{len(self._receipts):03d}.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
        return self.snapshot

    @property
    def snapshot(self):
        return {"ready": self.executor.state["ready"] and self.consumer.state["ready"],
                "executor": deepcopy(self.executor.state), "consumer": deepcopy(self.consumer.state),
                "verified_receipt": deepcopy(self._receipt), "receipts": deepcopy(list(self._receipts)),
                "rejected_receipts": self._rejected, "last_rejection": self._last_rejection, "identity": deepcopy(self.identity), "build": deepcopy(self.build_receipt),
                "error": self.executor.state["error"] or self.consumer.state["error"],
                "cleanup_complete": self.executor.state["cleanup_complete"] and self.consumer.state["cleanup_complete"]}

    def close(self, timeout=6):
        self._closing.set()
        if not self._lifecycle_lock.acquire(timeout=max(.01, min(float(timeout), 6))):
            raise TimeoutError("External startup still owns process creation; cleanup is pending")
        try:
            try:
                self.executor.close(timeout)
            finally:
                self.consumer.close(timeout)
            if self.output_dir.exists():
                (self.output_dir / "cleanup.json").write_text(json.dumps(self.snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
            return self.snapshot
        finally:
            self._lifecycle_lock.release()
