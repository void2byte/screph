"""External-only generated-node qualification; independent DDS and fresh pixels."""
import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
import numpy as np
import rclpy
from rclpy.qos import QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import Image, CompressedImage
from std_msgs.msg import String
from std_srvs.srv import Trigger


def main():
    root = Path(sys.argv[1]).resolve()
    package_root = root / "src/screph_cv_node"
    sys.path.insert(0, str(package_root))
    package = importlib.import_module("screph_cv_node")
    manifest = json.loads(Path(package.__file__).with_name("package_manifest.json").read_bytes())
    source = manifest["node_input"]
    mode = source["mode"]
    contract = manifest["subjects"][manifest["default_subject_id"]]
    run = importlib.import_module("screph_cv_node.cv_methods").CV_METHODS[manifest["default_subject_id"]]
    expected = []
    for index in range(3):
        image = np.zeros(contract["input"]["shape"], dtype=np.uint8)
        image[4:14, 4 + index * 4:12 + index * 4] = (70 + index * 70, 100, 250)
        expected.append(image)
    server = None
    if mode == "network_stream":
        encoded = [cv2.imencode(".jpg", image)[1].tobytes() for image in expected]
        expected = [cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR) for data in encoded]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.end_headers()
                try:
                    for index in range(100):
                        data = encoded[index % 3]
                        self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")
                        self.wfile.flush(); time.sleep(.15)
                except (BrokenPipeError, ConnectionResetError): pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        os.environ[source["url_env"]] = "http://127.0.0.1:" + str(server.server_port) + "/stream"
        # FFmpeg's JPEG colour conversion differs by a few pixel units from
        # imdecode. Independently decode the actual transport for the baseline.
        probe = cv2.VideoCapture(os.environ[source["url_env"]], cv2.CAP_FFMPEG)
        expected = []
        for _ in range(3):
            ok, image = probe.read(); assert ok
            expected.append(image)
        probe.release()
    elif mode in {"image_file", "image_folder", "video_file", "camera"}:
        location = Path(source.get("path", source.get("device")))
        if mode == "image_folder":
            location.mkdir()
            for index, image in enumerate(expected): cv2.imwrite(str(location / (str(index) + ".png")), image)
        elif mode == "image_file":
            cv2.imwrite(str(location), expected[0]); expected = expected[:1]
        else:
            writer = cv2.VideoWriter(str(location), cv2.VideoWriter_fourcc(*"MJPG"), 5,
                                     (expected[0].shape[1], expected[0].shape[0]))
            assert writer.isOpened()
            for image in expected: writer.write(image)
            writer.release()
            reader = cv2.VideoCapture(str(location)); expected = []
            while True:
                ok, image = reader.read()
                if not ok: break
                expected.append(image)
            reader.release()
    expected_by_hash = {hashlib.sha256(image.tobytes()).hexdigest(): image for image in expected}
    rclpy.init()
    node = rclpy.create_node("independent_input_probe")
    qos = QoSProfile(depth=30, reliability=ReliabilityPolicy.RELIABLE)
    receipts = []
    output_reliability = (ReliabilityPolicy.RELIABLE if manifest["ros"]["output_qos"] == "reliable" else ReliabilityPolicy.BEST_EFFORT)
    node.create_subscription(String, manifest["ros"]["result_topic"], lambda msg: receipts.append(json.loads(msg.data)),
                             QoSProfile(depth=30, reliability=output_reliability))
    service_prefix = "/qualification/screph_cv/" if mode == "ros_interface" else "/screph_cv/"
    clients = {key: node.create_client(Trigger, service_prefix + key) for key in ("status", "stop", "shutdown")}
    def wait(predicate, timeout=25):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=.02)
            if predicate(): return
        raise TimeoutError("Input qualification timed out")
    def call(key):
        assert clients[key].wait_for_service(timeout_sec=20)
        future = clients[key].call_async(Trigger.Request()); wait(future.done)
        response = future.result(); assert response.success
        return json.loads(response.message) if key == "status" else response.message
    command = [sys.executable, "-m", "screph_cv_node.node"]
    if mode == "ros_interface": command += ["--ros-args", "-r", "__ns:=/qualification", "-r", "image:=/late/input"]
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    report = {"mode": mode, "source": source, "command": command[1:], "passed": False}
    log = (root / "node.log").open("w", encoding="utf-8")
    node_environment = os.environ.copy()
    if mode == "ros_interface":
        node_environment.pop("ROS_DOMAIN_ID", None)  # prove the saved non-default domain on plain run
    process = subprocess.Popen(command, cwd=package_root, env=node_environment, stdout=log, stderr=log, **options)
    try:
        first = call("status")
        output_topics = [manifest["ros"]["result_topic"]] + [
            manifest["ros"]["image_topic"].rstrip("/") + "/port_" + hashlib.sha256(row["key"].encode()).hexdigest()[:12]
            for row in contract["outputs"] if row["kind"] in {"image", "mask"}]
        wait(lambda: all(node.get_publishers_info_by_topic(topic) for topic in output_topics))
        endpoint_qos = {}
        for topic in output_topics:
            endpoints = node.get_publishers_info_by_topic(topic)
            assert len(endpoints) == 1 and endpoints[0].qos_profile.reliability == output_reliability
            endpoint_qos[topic] = endpoints[0].qos_profile.reliability.name
        report["output_endpoint_qos"] = endpoint_qos
        assert first["domain_id"] == int(os.environ["ROS_DOMAIN_ID"])
        if mode == "ros_interface": assert first["input_topic"] == "/late/input"
        if mode in {"ros_interface", "ros_topic"}:
            # The logical node is already running before any publisher exists.
            assert not receipts
            kind = CompressedImage if source["message_type"].endswith("CompressedImage") else Image
            publisher = node.create_publisher(kind, "/late/input" if mode == "ros_interface" else source["topic"], qos)
            wait(lambda: publisher.get_subscription_count() > 0)
            for index, image in enumerate(expected):
                message = kind(); message.header.frame_id = "independent_camera"
                message.header.stamp.sec = 100 + index
                if kind is Image:
                    message.height, message.width = image.shape[:2]; message.encoding = "bgr8"
                    message.step = image.shape[1] * 3; message.data = image.tobytes()
                else:
                    message.format = "png"; message.data = cv2.imencode(".png", image)[1].tobytes()
                publisher.publish(message)
                wait(lambda: any(row["header"]["sec"] == 100 + index for row in receipts))
        wait(lambda: expected_by_hash.keys() <= {row["source_sha256"] for row in receipts})
        for receipt in receipts:
            assert receipt["status"] == "ok" and receipt["input_mode"] == mode
            image = expected_by_hash[receipt["source_sha256"]]
            baseline = run(image)
            for key, port in baseline["ports"].items():
                if port["kind"] in {"image", "mask"}:
                    assert receipt["ports"][key]["sha256"] == hashlib.sha256(port["value"].tobytes()).hexdigest()
        call("stop"); before = call("status")
        count = len(receipts)
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline: rclpy.spin_once(node, timeout_sec=.02)
        after = call("status")
        assert after["published"] == before["published"] and len(receipts) == count
        assert after["source_cleanup_complete"]
        report.update(passed=True, received=len(receipts), unique_hashes=sorted(expected_by_hash), stop=after,
                      node_pid=process.pid, independent_receiver_pid=os.getpid())
    finally:
        if process.poll() is None:
            call("shutdown")
        process.wait(timeout=15); log.close()
        report["exit_code"] = process.returncode
        report["received_hashes"] = sorted({row["source_sha256"] for row in receipts})
        report["received"] = len(receipts)
        node.destroy_node(); rclpy.shutdown()
        if server: server.shutdown(); server.server_close()
        report["forbidden_imports"] = sorted({"screen_selector", "PySide6", "automation_runtime", "ros_integration"}.intersection(sys.modules))
        (root / "proof.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    assert process.returncode == 0 and not report["forbidden_imports"]
    print(json.dumps({"passed": True, "mode": mode, "receipts": len(receipts)}))


if __name__ == "__main__": main()
