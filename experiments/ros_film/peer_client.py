"""Bounded peer owner: start/close in jobs, commands and poll on the GUI thread."""
from __future__ import annotations

from collections import deque
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import queue
import subprocess
import threading
from uuid import uuid4


def verify_receipt(value, *, header, frame, expected):
    """Accept only a current, exact saved Contours observation received via DDS."""
    if not isinstance(value, dict) or value.get("schema") != "screph.ros.observation.v1":
        raise ValueError("receipt_schema_invalid")
    if not header or value.get("header") != header:
        raise ValueError("receipt_stale_header")
    project, observation = value.get("project"), value.get("observation")
    if not isinstance(project, dict) or not isinstance(observation, dict) or not expected:
        raise ValueError("receipt_identity_missing")
    for key, wire_key in (("project_id", "project_id"), ("project_sha256", "sha256"),
                          ("subject_id", "subject_id")):
        if project.get(wire_key) != expected[key] or observation.get(key) != expected[key]:
            raise ValueError("receipt_project_mismatch")
    for key in ("subject_uuid", "binding_sha256"):
        if expected.get(key) is not None and observation.get(key) != expected[key]:
            raise ValueError("receipt_binding_mismatch")
    if observation.get("method") != "Contours" or observation.get("status") != "ok":
        raise ValueError("receipt_operation_failed")
    issues = observation.get("issues")
    if (not isinstance(issues, list) or any(not isinstance(issue, dict)
            or issue.get("status") not in {"ok", "ok_empty"} for issue in issues)
            or observation.get("code_failures")):
        raise ValueError("receipt_operation_failed")
    if (observation.get("frame_sha256") != frame["frame_sha256"]
            or observation.get("frame_size_px") != {"w": frame["width"], "h": frame["height"]}):
        raise ValueError("receipt_pixels_mismatch")
    metrics = observation.get("metrics")
    count = metrics.get("contours_count") if isinstance(metrics, dict) else None
    if (type(count) not in (int, float) or not math.isfinite(count)
            or not 0 <= count <= 100000 or int(count) != count):
        raise ValueError("receipt_count_invalid")
    count = int(count)
    decision = "complete" if count == 6 else "missing" if count < 6 else "excess"
    return {"schema": "screph.ros-film.consumer-receipt.v1", "transport": "DDS",
            "header": deepcopy(header), "frame_index": frame["index"],
            "frame_sha256": frame["frame_sha256"], "source_sha256": frame["source_sha256"],
            "project": deepcopy(project), "subject_uuid": observation.get("subject_uuid"),
            "binding_sha256": observation.get("binding_sha256"), "method": "Contours", "status": "ok",
            "metrics": {"contours_count": count}, "count": count, "required_count": 6,
            "decision": decision, "observation": deepcopy(observation)}


class FilmPeerClient:
    """Own a single external process; no rclpy is imported into Screph.

    Run start() and close() in Test Lab Jobs. select_frame(), expect_result(),
    request_stats(), request_close(), poll(), snapshot never wait for a child.
    Poll periodically on the owner thread; worker threads only handle pipes.
    """

    def __init__(self, ros_python, input_paths_file, output_dir, *, domain_id=89,
                 prefix="/screph/ros_film", qos="reliable"):
        self.python = Path(ros_python).resolve(strict=True)
        self.input_paths_file = input_paths_file
        self.output_dir = Path(output_dir).resolve()
        self.domain_id, self.prefix, self.qos = domain_id, prefix, qos
        self.session = uuid4().hex[:12]
        self.process = None
        self._events = queue.Queue(maxsize=128)
        self._commands = queue.Queue(maxsize=16)
        self._stopping = threading.Event()
        self._threads = []
        self._sequence = 0
        self._selected_command = None
        self._expected = None
        self._frames = []
        self._stderr = deque(maxlen=16)
        self._state = {"ready": False, "selected_frame": None, "generation": 0, "header": None,
                       "published": 0, "verified_receipt": None, "rejected_receipts": 0,
                       "error": "", "cleanup_complete": False, "acks": {}}

    def start(self):
        from ros_integration.bridge.environment import build_child_environment
        from .prepare_inputs import prepare_inputs
        if self.process is not None or self._stopping.is_set():
            raise RuntimeError("film_peer_already_started_or_closed")
        self.output_dir.mkdir(parents=True, exist_ok=False)
        manifest = prepare_inputs(self.output_dir / "inputs", self.input_paths_file)
        self._frames = json.loads(manifest.read_text(encoding="utf-8"))["frames"]
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        self.process = subprocess.Popen(
            [str(self.python), "-u", str(Path(__file__).with_name("peer.py")),
             "--manifest", str(manifest), "--prefix", self.prefix, "--qos", self.qos,
             "--session", self.session], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", bufsize=1,
            env=build_child_environment(self.python, domain_id=self.domain_id), **options)
        self._state["pid"] = self.process.pid
        self._state["input_manifest"] = str(manifest)
        for name, target in (("stdout", self._read), ("stderr", self._read_stderr), ("stdin", self._write)):
            thread = threading.Thread(target=target, name="ros-film-peer-" + name, daemon=True)
            self._threads.append(thread)
            thread.start()
        return self.snapshot

    def _read(self):
        try:
            while True:
                line = self.process.stdout.readline(2 * 1024 * 1024)
                if not line:
                    return
                if not line.endswith("\n"):
                    raise ValueError("film_peer_protocol_limit")
                self._events.put(json.loads(line), timeout=1)
        except (ValueError, OSError, queue.Full):
            self._stopping.set()

    def _read_stderr(self):
        try:
            while chunk := self.process.stderr.read(1024):
                self._stderr.append(chunk)
        except (OSError, ValueError):
            pass

    def _write(self):
        try:
            while not self._stopping.is_set():
                try:
                    command = self._commands.get(timeout=.05)
                except queue.Empty:
                    continue
                if self._stopping.is_set():
                    break
                self.process.stdin.write(json.dumps(command, allow_nan=False) + "\n")
                self.process.stdin.flush()
        except (OSError, ValueError):
            self._stopping.set()
        finally:
            try:
                self.process.stdin.close()
            except OSError:
                pass

    def _command(self, op, **values):
        if self.process is None or self.process.poll() is not None or self._stopping.is_set():
            raise RuntimeError("film_peer_not_running")
        self._sequence += 1
        self._commands.put_nowait({"op": op, "id": self._sequence, **values})
        return self._sequence

    def select_frame(self, index):
        if type(index) is not int or not 0 <= index < 3:
            raise ValueError("film_frame_index_invalid")
        command = self._command("frame", index=index)
        self._selected_command = command
        self._state.update(selected_frame=index, header=None, verified_receipt=None)
        return command

    def expect_result(self, project_id, project_sha256, subject_id, subject_uuid=None, binding_sha256=None):
        if not all(isinstance(value, str) and value for value in (project_id, project_sha256, subject_id)):
            raise ValueError("film_expected_identity_invalid")
        self._expected = dict(project_id=project_id, project_sha256=project_sha256, subject_id=subject_id,
                              subject_uuid=subject_uuid, binding_sha256=binding_sha256)
        self._state["verified_receipt"] = None

    def request_stats(self):
        return self._command("stats")

    def poll(self):
        for _ in range(128):
            try:
                event = self._events.get_nowait()
            except queue.Empty:
                break
            if not isinstance(event, dict):
                self._state["error"] = "film_peer_protocol_invalid"
                continue
            kind = event.get("event")
            if kind == "ready":
                self._state.update(ready=True, runtime=event)
            elif kind == "ack":
                acks = self._state["acks"]
                acks[event["id"]] = event
                while len(acks) > 16:
                    del acks[next(iter(acks))]
                if event.get("op") == "frame" and event["id"] == self._selected_command:
                    self._state.update(header=event["header"], generation=event["generation"])
                if "counts" in event:
                    self._state.update(event["counts"])
                    self._state["input_subscribers"] = event.get("input_subscribers", 0)
            elif kind == "published":
                self._state.update(event["counts"])
                self._state["published_header"] = event["header"]
            elif kind == "result":
                try:
                    index = self._state["selected_frame"]
                    if index is None:
                        raise ValueError("receipt_no_selected_frame")
                    receipt = verify_receipt(event.get("value"), header=self._state["header"],
                                             frame=self._frames[index], expected=self._expected)
                    consumer = event.get("consumer")
                    if (not isinstance(consumer, dict) or any(consumer.get(key) != receipt[key]
                            for key in ("count", "required_count", "decision"))
                            or event.get("consumer_pid") != self.process.pid):
                        raise ValueError("receipt_external_consumer_mismatch")
                    receipt["consumer_pid"] = event["consumer_pid"]
                except ValueError as error:
                    self._state["rejected_receipts"] += 1
                    self._state["last_rejection"] = str(error)
                else:
                    receipt["generation"] = self._state["generation"]
                    self._state["verified_receipt"] = receipt
                    destination = self.output_dir / f"receipt-{receipt['generation']:03d}.json"
                    if not destination.exists():
                        destination.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
                    self._state["receipt_path"] = str(destination)
        if self.process is not None and self.process.poll() is not None:
            self._state["exit_code"] = self.process.returncode
            if not self._stopping.is_set():
                self._state["error"] = "film_peer_exited"
        return self.snapshot

    @property
    def snapshot(self):
        return deepcopy(self._state)

    def request_close(self):
        self._stopping.set()

    def close(self, timeout=6):
        """Bounded cleanup in a Job; only the process handle created here is touched."""
        self.request_close()
        process = self.process
        if process is not None:
            if process.poll() is None:
                try:
                    process.wait(timeout=max(.1, min(float(timeout), 6)))
                except subprocess.TimeoutExpired:
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=2)
            for thread in self._threads:
                thread.join(timeout=1)
            if any(thread.is_alive() for thread in self._threads):
                raise RuntimeError("film_peer_reader_cleanup_incomplete")
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()
            self._state.update(exit_code=process.returncode, ready=False)
        self._state["cleanup_complete"] = True
        if self.output_dir.is_dir():
            (self.output_dir / "cleanup.json").write_text(json.dumps({
                "pid": process.pid if process else None, "exit_code": process.returncode if process else None,
                "cleanup_complete": True, "owned_process_stopped": process is None or process.poll() is not None,
            }, indent=2), encoding="utf-8")
        return self.snapshot
