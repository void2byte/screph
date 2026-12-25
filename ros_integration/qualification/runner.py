"""Coordinate real service/CV execution and independent DDS receipt checks."""
from __future__ import annotations

import base64
from collections import deque
import hashlib
import json
import os
from pathlib import Path
import platform
import queue
import re
import subprocess
import threading
import time
from uuid import uuid4

import numpy as np

from ros_integration.adapters.cv import evaluate_frame, saved_project_sha256
from ros_integration.bridge.environment import build_child_environment
from ros_integration.frames import RosFrame
from ros_integration.service import RosIntegrationService
from ros_integration.settings_schema import RosConfig

from .fixture import (
    PROJECT_ID, SUBJECT_ID, SUBJECT_UUID, create_saved_project, expected_pixels, read_authored_pixels,
)


class QualificationError(RuntimeError):
    """Fixed diagnostic code, never raw runtime logs or environment contents."""


def require(condition, code):
    if not condition:
        raise QualificationError(code)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False,
                                     separators=(",", ":")).encode()).hexdigest()


def diagnostic_tail(value, ros_python):
    """Keep bounded native loader diagnostics, without credentials or local roots."""
    value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", value)
    for root, label in ((str(Path(ros_python).parent), "<ros-environment>"),
                        (str(Path(__file__).resolve().parents[2]), "<checkout>"),
                        (str(Path.home()), "<home>")):
        value = value.replace(root, label).replace(root.replace("\\", "/"), label)
    value = re.sub(r"(?i)(bearer\s+)\S+", r"\1<redacted>", value)
    value = re.sub(
        r"(?i)((?:[\w-]*(?:token|password|secret|api[_-]?key|credential)[\w-]*|authorization)"
        r"\s*[=:]\s*)[^\r\n]+", r"\1<redacted>", value,
    )
    value = re.sub(r"([a-zA-Z][a-zA-Z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@", r"\1<redacted>@", value)
    return value.encode("utf-8")[-16384:].decode("utf-8", errors="replace")


class Peer:
    """Own only this test's peer process; never attach to existing ROS nodes."""

    def __init__(self, python, prefix, qos, timeout):
        self.timeout = timeout
        self.sequence = 0
        self.events = queue.Queue(maxsize=512)
        self.pending = deque(maxlen=512)
        self._stderr = ""
        self._stderr_lock = threading.Lock()
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        self.process = subprocess.Popen(
            [str(python), "-u", str(Path(__file__).with_name("peer.py")),
             "--prefix", prefix, "--qos", qos, "--lifetime", str(max(300, timeout * 24))],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", env=build_child_environment(python), **options,
        )
        self.closed = threading.Event()
        self.reader = threading.Thread(target=self._read, name="qualification-peer", daemon=True)
        self.stderr_reader = threading.Thread(target=self._read_stderr, name="qualification-peer-stderr", daemon=True)
        self.reader.start()
        self.stderr_reader.start()

    @property
    def stderr_tail(self):
        with self._stderr_lock:
            return self._stderr

    def _read_stderr(self):
        try:
            while chunk := self.process.stderr.read(1024):
                with self._stderr_lock:
                    self._stderr = (self._stderr + chunk)[-16384:]
        except (OSError, ValueError):
            pass

    def _read(self):
        try:
            while True:
                line = self.process.stdout.readline(2 * 1024 * 1024)
                if not line:
                    return
                if not line.endswith("\n"):
                    return
                self.events.put(json.loads(line), timeout=1)
        except (ValueError, OSError, queue.Full):
            return
        finally:
            self.closed.set()

    def find(self, predicate, timeout=None):
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        while True:
            for event in tuple(self.pending):
                if predicate(event):
                    self.pending.remove(event)
                    return event
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            if self.closed.is_set() and self.events.empty():
                raise QualificationError("dds_peer_exited")
            try:
                self.pending.append(self.events.get(timeout=min(remaining, 0.05)))
            except queue.Empty:
                pass

    def command(self, op, **args):
        self.sequence += 1
        self.process.stdin.write(json.dumps({"id": self.sequence, "op": op, **args}) + "\n")
        self.process.stdin.flush()
        result = self.find(lambda event: event.get("event") == "ack" and event.get("id") == self.sequence)
        require(result is not None, "dds_peer_command_timeout")
        return result

    def close(self):
        try:
            if self.process.poll() is None:
                try:
                    self.command("stop")
                except (QualificationError, OSError):
                    pass
                try:
                    self.process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.process.terminate()
                    try:
                        self.process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        self.process.kill()
                        self.process.wait(timeout=2)
        finally:
            self.reader.join(timeout=1)
            self.stderr_reader.join(timeout=1)
            for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
                stream.close()


def wait_frame(service, expected_header, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        frame = service.next_frame()
        if frame is not None and frame.header == expected_header:
            return frame
        time.sleep(0.02)
    raise QualificationError("live_frame_timeout")


def check_frame(frame, encoding, expected_header, topic):
    require(frame.header == expected_header, "input_header_mismatch")
    require(np.array_equal(frame.image, expected_pixels(encoding)), "input_pixels_mismatch")
    require(frame.metadata.get("source_encoding") == encoding, "input_encoding_mismatch")
    require(frame.metadata.get("topic") == topic, "input_topic_mismatch")
    require(not frame.image.flags.writeable, "input_pixels_not_owned_readonly")


def publication_receipt(peer, action, kind, header, timeout):
    """Retry explicitly during volatile DDS discovery; always require a receipt."""
    deadline = time.monotonic() + timeout
    attempts = 0
    while time.monotonic() < deadline:
        attempts += 1
        result = action()
        event = peer.find(lambda event: event.get("event") == kind and
                          (event.get("header") if kind == "image" else
                           event.get("value", {}).get("header")) == header,
                          timeout=min(0.4, max(0, deadline - time.monotonic())))
        if event is not None:
            return result, event, attempts
    raise QualificationError("dds_" + kind + "_receipt_timeout")


def check_image_receipt(event, frame):
    encoding = "mono8" if frame.image.ndim == 2 else "bgr8"
    require(event["header"] == frame.header, "output_image_header_mismatch")
    require((event["width"], event["height"]) == (32, 24), "output_image_size_mismatch")
    require(event["encoding"] == encoding, "output_image_encoding_mismatch")
    require(event["step"] == 32 * (1 if encoding == "mono8" else 3), "output_image_stride_mismatch")
    require(event["is_bigendian"] == 0, "output_image_endian_mismatch")
    require(base64.b64decode(event["data_base64"], validate=True) == frame.image.tobytes(),
            "output_image_pixels_mismatch")


def stop_and_check(service):
    # Read-only inspection records the actual service-owned process being reaped.
    client = service._client
    process = client._process if client is not None else None
    service.request_stop()
    require(not service.connected and not service.live, "stop_not_immediate")
    service.disconnect()
    require(service.cleanup_complete and not service.cleanup_error_code, "stop_cleanup_incomplete")
    require(client is not None and not client.running, "bridge_still_running")
    require(process is not None and process.poll() is not None, "bridge_process_not_reaped")
    require(process.returncode == 0, "bridge_idle_stop_not_graceful")
    require(service.last_frame is None, "stop_retained_frame")
    return {"pid": process.pid, "exit_code": process.returncode,
            "cleanup_complete": True, "connected": False, "live": False, "running": False}


def rejected(action, codes):
    try:
        action()
    except (ValueError, RuntimeError) as exc:
        code = getattr(exc, "code", str(exc))
        require(code in codes, "unexpected_guard_error")
        return code
    raise QualificationError("guard_did_not_reject")


def run_mode(ros_python, project, directory, qos, domain, timeout, evidence):
    prefix = "/screph_qualification_" + uuid4().hex
    config = RosConfig(mode="live", python_executable=str(ros_python), domain_id=domain,
                       input_topic=prefix + "/input", image_topic=prefix + "/image",
                       result_topic=prefix + "/result", qos=qos,
                       project_path=str(project), subject_id=SUBJECT_UUID)
    service = RosIntegrationService(None)
    service.configure(config)
    peer = Peer(ros_python, prefix, qos, timeout)
    report = {"qos": qos, "topic_prefix": prefix, "cases": [], "stops": []}
    evidence["modes"].append(report)
    original = project.read_bytes()
    pinned = saved_project_sha256(project)
    try:
        report["environment"] = peer.find(lambda event: event.get("event") == "ready")
        require(report["environment"] is not None, "dds_peer_start_timeout")
        require(report["environment"]["rmw"] == os.environ.get("RMW_IMPLEMENTATION"),
                "dds_peer_rmw_mismatch")
        report["bridge"] = service.connect(admission=service.prepare_connection())
        for index, encoding in enumerate(("rgb8", "bgr8", "mono8"), 1):
            report["stage"] = "snapshot_" + encoding
            expected_header = peer.command("frame", encoding=encoding, sequence=index)["header"]
            snapshot = service.capture_once(timeout=min(timeout, 60))
            check_frame(snapshot, encoding, expected_header, config.input_topic)
            _, image_receipt, image_attempts = publication_receipt(
                peer, lambda: service.publish_frame(snapshot), "image", snapshot.header, timeout)
            check_image_receipt(image_receipt, snapshot)
            service.start_live()
            report["stage"] = "live_" + encoding
            frame = wait_frame(service, expected_header, timeout)
            check_frame(frame, encoding, expected_header, config.input_topic)
            reference_frame = RosFrame(expected_pixels(encoding), expected_header, {})
            baseline = evaluate_frame(project, SUBJECT_UUID, reference_frame, expected_sha256=pinned)
            saved_source_baseline = evaluate_frame(
                project, SUBJECT_UUID, RosFrame(read_authored_pixels(project), expected_header, {}),
                expected_sha256=pinned,
            )
            require(baseline["observation"]["status"] == "ok", "baseline_cv_not_ok")
            require(bool(baseline["observation"]["source_regions"]), "baseline_cv_no_regions")
            require(baseline["observation"]["coordinate_mapping"] == "identity", "baseline_coordinate_mismatch")
            require(not saved_source_baseline["observation"]["source_regions"], "saved_source_unexpected_regions")
            require(baseline["observation"]["frame_sha256"] !=
                    saved_source_baseline["observation"]["frame_sha256"], "live_input_matches_saved_source")
            actual, receipt, attempts = publication_receipt(
                peer, lambda: service.evaluate_and_publish(frame), "result", frame.header, timeout)
            for label, value in (("baseline", baseline), ("saved-source-baseline", saved_source_baseline),
                                 ("result", receipt["value"])):
                (directory / (qos + "-" + encoding + "-" + label + ".json")).write_text(
                    json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            require(actual == baseline, "saved_cv_baseline_mismatch")
            require(receipt["value"] == actual, "dds_cv_result_mismatch")
            require(actual["project"] == {"project_id": PROJECT_ID, "sha256": pinned,
                                           "subject_id": SUBJECT_ID}, "result_project_identity_mismatch")
            require(project.read_bytes() == original, "cv_mutated_saved_project")
            case = {"encoding": encoding, "input_row_padding": 7, "header": frame.header,
                    "input_pixels_sha256": hashlib.sha256(frame.image.tobytes()).hexdigest(),
                    "result_sha256": digest(actual), "image_publication_attempts": image_attempts,
                    "result_publication_attempts": attempts, "exact_baseline_equal": True,
                    "exact_dds_receipt_equal": True, "status": "passed",
                    "saved_source_contrast": {
                        "saved_source_region_count": len(saved_source_baseline["observation"]["source_regions"]),
                        "live_region_count": len(actual["observation"]["source_regions"]),
                        "saved_source_frame_sha256": saved_source_baseline["observation"]["frame_sha256"],
                        "live_frame_sha256": actual["observation"]["frame_sha256"],
                        "different_pixels_and_cv_output": True,
                    }}
            report["cases"].append(case)
            # A changed saved revision must not escape to DDS.
            report["stage"] = "saved_revision_guard_" + encoding
            # Let any explicit discovery retries arrive before counting the
            # no-publication window. No publish command is issued in this gap.
            time.sleep(0.5)
            before_counts = peer.command("stats")["counts"]
            try:
                project.write_bytes(original + b"\n")
                case["changed_project_rejection"] = rejected(
                    lambda: service.evaluate_and_publish(frame), {"ros.cv_saved_project_changed"})
            finally:
                project.write_bytes(original)
            report["stops"].append(stop_and_check(service))
            case["stopped_session_rejection"] = rejected(
                lambda: service.evaluate_and_publish(frame), {"ros_not_connected"})
            # Reconnect using the same production owner, then reject the old generation.
            service.connect(admission=service.prepare_connection())
            service.start_live()
            case["stale_frame_rejection"] = rejected(
                lambda: service.evaluate_and_publish(frame), {"ros_stale_live_frame"})
            time.sleep(0.5)
            after_counts = peer.command("stats")["counts"]
            require(after_counts["result"] == before_counts["result"], "guarded_result_reached_dds")
            report["stops"].append(stop_and_check(service))
            if index < 3:
                service.connect(admission=service.prepare_connection())
        report["stage"] = "complete"
        report["status"] = "passed"
    finally:
        try:
            service.disconnect()
        finally:
            peer.close()
            report["peer_exit_code"] = peer.process.returncode
            report["peer_stderr_tail"] = diagnostic_tail(peer.stderr_tail, ros_python)
            report["peer_reaped"] = peer.process.poll() is not None
            report["final_cleanup_complete"] = service.cleanup_complete
            if project.read_bytes() != original:
                project.write_bytes(original)


def run(ros_python: Path, output: Path, domain: int, timeout: float):
    output.mkdir(parents=True, exist_ok=False)
    evidence = {"schema": "screph.ros.dds-qualification.v1", "status": "running",
                "coordinator_python": platform.python_version(), "platform": platform.system(),
                "domain_id": domain, "localhost_only": os.environ.get("ROS_LOCALHOST_ONLY") == "1",
                "requested_rmw": os.environ.get("RMW_IMPLEMENTATION", ""),
                "network_profile": os.environ.get("SCREPH_ROS_QUALIFICATION_NETWORK_PROFILE", "external"),
                "modes": [], "scope": "real DDS service and saved CPU CV; no GUI or packaged build",
                "inflight_cv_race": "not exercised; deterministic stopped/stale/revision guards exercised"}
    started = time.monotonic()
    try:
        require(evidence["localhost_only"], "qualification_requires_localhost_environment")
        project = create_saved_project(output / "fixture")
        evidence["project_sha256"] = saved_project_sha256(project)
        for qos in ("sensor_data", "reliable"):
            run_mode(ros_python, project, output, qos, domain, timeout, evidence)
        evidence["status"] = "passed"
    except Exception as exc:
        evidence["status"] = "failed"
        evidence["failure"] = {"type": type(exc).__name__,
                               "code": str(exc) if isinstance(exc, QualificationError) else
                               getattr(exc, "code", "qualification_runtime_error")}
    finally:
        evidence["elapsed_seconds"] = round(time.monotonic() - started, 3)
        (output / "evidence.json").write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + "\n",
                                              encoding="utf-8")
    return 0 if evidence["status"] == "passed" else 1
