"""Standalone actual DDS peer. Run with the explicitly selected ROS Python.

No Screph imports or numerical libraries are used by this script. stdin/stdout
carry test control and DDS receipts only; image/result exchange uses ROS topics.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import platform
import queue
import sys
import threading
import time
import xml.etree.ElementTree as ET


def make_image(Image, encoding, sequence):
    image = Image()
    image.width, image.height = 32, 24
    image.encoding = encoding
    channels = 1 if encoding == "mono8" else 3
    image.step = image.width * channels + 7
    image.is_bigendian = 0
    raw = bytearray()
    background = {"mono8": (17,), "rgb8": (91, 43, 17), "bgr8": (17, 43, 91)}[encoding]
    for y in range(image.height):
        for x in range(image.width):
            raw.extend((255,) * channels if 8 <= x < 24 and 6 <= y < 18 else background)
        raw.extend(b"\xa5" * 7)
    image.data = bytes(raw)
    image.header.stamp.sec = 41 + sequence
    image.header.stamp.nanosec = 123456789
    image.header.frame_id = "dds_camera_" + str(sequence)
    return image


def header(image):
    return {"sec": image.header.stamp.sec, "nanosec": image.header.stamp.nanosec,
            "frame_id": image.header.frame_id}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--prefix", required=True)
    parser.add_argument("--qos", choices=("sensor_data", "reliable"), required=True)
    parser.add_argument("--lifetime", type=float, default=300)
    args = parser.parse_args()
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr

    def emit(value):
        protocol.write(json.dumps(value, allow_nan=False, separators=(",", ":")) + "\n")

    import rclpy
    from rclpy.qos import QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
    from rclpy.utilities import get_rmw_implementation_identifier
    from sensor_msgs.msg import Image
    from std_msgs.msg import String
    from ament_index_python.packages import get_package_share_directory

    rclpy.init(args=[])
    node = rclpy.create_node("screph_qualification_peer_" + str(os.getpid()))
    commands = queue.Queue(maxsize=16)
    input_closed = threading.Event()

    def read_input():
        try:
            for line in sys.stdin:
                if len(line) > 8192:
                    break
                commands.put(json.loads(line), timeout=1)
        finally:
            input_closed.set()

    threading.Thread(target=read_input, daemon=True).start()
    qos = (qos_profile_sensor_data if args.qos == "sensor_data" else
           QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE))
    publisher = node.create_publisher(Image, args.prefix + "/input", qos)
    counts = {"image": 0, "result": 0, "published": 0}

    def receive_image(message):
        counts["image"] += 1
        emit({"event": "image", "header": header(message), "width": message.width,
              "height": message.height, "encoding": message.encoding, "step": message.step,
              "is_bigendian": message.is_bigendian,
              "data_base64": base64.b64encode(bytes(message.data)).decode("ascii")})

    def receive_result(message):
        counts["result"] += 1
        emit({"event": "result", "value": json.loads(message.data)})

    node.create_subscription(Image, args.prefix + "/image", receive_image, qos)
    node.create_subscription(String, args.prefix + "/result", receive_result, qos)
    versions = {}
    for package in ("rclpy", "sensor_msgs", "std_msgs", get_rmw_implementation_identifier()):
        try:
            versions[package] = ET.parse(Path(get_package_share_directory(package)) / "package.xml").findtext("version")
        except (LookupError, OSError, ET.ParseError):
            versions[package] = "unavailable"
    emit({"event": "ready", "python": platform.python_version(),
          "ros_distro": os.environ.get("ROS_DISTRO", ""),
          "rmw": get_rmw_implementation_identifier(), "packages": versions,
          "domain_id": os.environ.get("ROS_DOMAIN_ID"), "qos": args.qos,
          "pid": os.getpid()})
    image = None
    next_publish = 0
    deadline = time.monotonic() + args.lifetime
    try:
        while time.monotonic() < deadline and not input_closed.is_set():
            try:
                command = commands.get_nowait()
            except queue.Empty:
                command = None
            if command:
                op = command["op"]
                if op == "frame":
                    image = make_image(Image, command["encoding"], command["sequence"])
                    emit({"event": "ack", "id": command["id"], "header": header(image)})
                elif op == "stats":
                    emit({"event": "ack", "id": command["id"], "counts": dict(counts),
                          "input_subscribers": publisher.get_subscription_count()})
                elif op == "stop":
                    emit({"event": "ack", "id": command["id"], "counts": dict(counts)})
                    break
                else:
                    raise ValueError("unknown_qualification_peer_command")
            now = time.monotonic()
            if image is not None and now >= next_publish:
                publisher.publish(image)
                counts["published"] += 1
                next_publish = now + 0.05
            rclpy.spin_once(node, timeout_sec=0.01)
    finally:
        node.destroy_node()
        rclpy.shutdown()
        protocol.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
