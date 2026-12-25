"""Independent ROS publisher/consumer; run only with the selected ROS Python.

Control uses bounded JSON lines; actual images and observations travel over DDS.
The child imports no Screph modules, Qt, or image processing dependencies.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import sys
import threading
import time


def consumer_decision(value):
    """The external program applies its kit rule to the actual CV scalar."""
    observation = value.get("observation") if isinstance(value, dict) else None
    if (not isinstance(observation, dict) or observation.get("method") != "Contours"
            or observation.get("status") != "ok"):
        return None
    metrics = observation.get("metrics")
    count = metrics.get("contours_count") if isinstance(metrics, dict) else None
    if (type(count) not in (int, float) or not math.isfinite(count)
            or not 0 <= count <= 100000 or int(count) != count):
        return None
    count = int(count)
    return {"count": count, "required_count": 6,
            "decision": "complete" if count == 6 else "missing" if count < 6 else "excess"}


def load_frames(path):
    manifest = json.loads(Path(path).read_text(encoding="utf-8"))
    if manifest.get("schema") != "screph.ros-film.inputs.v1" or len(manifest["frames"]) != 3:
        raise ValueError("film_input_manifest_invalid")
    frames = []
    for row in manifest["frames"]:
        width, height = row["width"], row["height"]
        if (type(width) is not int or type(height) is not int or min(width, height) <= 0
                or width * height * 3 > 16 * 1024 * 1024 or row["encoding"] != "bgr8"
                or row["step"] != width * 3):
            raise ValueError("film_input_dimensions_invalid")
        with Path(row["wire_path"]).open("rb") as stream:
            raw = stream.read(16 * 1024 * 1024 + 1)
        if len(raw) != width * height * 3 or hashlib.sha256(raw).hexdigest() != row["frame_sha256"]:
            raise ValueError("film_input_pixels_changed")
        frames.append((row, raw))
    return frames


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--prefix", required=True)
    parser.add_argument("--session", required=True)
    parser.add_argument("--qos", choices=("sensor_data", "reliable"), default="reliable")
    parser.add_argument("--lifetime", type=float, default=1800)
    args = parser.parse_args()
    protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr

    def emit(value):
        protocol.write(json.dumps(value, allow_nan=False, separators=(",", ":")) + "\n")

    frames = load_frames(args.manifest)
    import rclpy
    from rclpy.qos import QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
    from rclpy.utilities import get_rmw_implementation_identifier
    from sensor_msgs.msg import Image
    from std_msgs.msg import String

    commands = queue.Queue(maxsize=16)
    input_closed = threading.Event()

    def read_input():
        try:
            while True:
                line = sys.stdin.readline(8193)
                if not line or len(line) > 8192 or not line.endswith("\n"):
                    break
                commands.put(json.loads(line), timeout=1)
        except (ValueError, queue.Full):
            pass
        finally:
            input_closed.set()

    rclpy.init(args=[])
    node = rclpy.create_node("screph_film_peer_" + str(os.getpid()))
    threading.Thread(target=read_input, daemon=True).start()
    counts = {"published": 0, "result": 0, "invalid_result": 0}
    qos = (qos_profile_sensor_data if args.qos == "sensor_data" else
           QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE))
    publisher = node.create_publisher(Image, args.prefix + "/input", qos)

    def receive(message):
        if len(message.data.encode("utf-8")) > 1024 * 1024:
            counts["invalid_result"] += 1
            return
        try:
            value = json.loads(message.data)
        except ValueError:
            counts["invalid_result"] += 1
            return
        counts["result"] += 1
        emit({"event": "result", "value": value, "consumer": consumer_decision(value),
              "consumer_pid": os.getpid()})

    node.create_subscription(String, args.prefix + "/result", receive, qos)
    emit({"event": "ready", "pid": os.getpid(), "domain_id": os.environ.get("ROS_DOMAIN_ID"),
          "rmw": get_rmw_implementation_identifier(), "qos": args.qos,
          "source": "reviewed synthetic PNG dataset; no physical camera"})
    image = None
    generation = 0
    next_publish = 0
    deadline = time.monotonic() + args.lifetime
    try:
        while time.monotonic() < deadline and not input_closed.is_set():
            try:
                command = commands.get_nowait()
            except queue.Empty:
                command = None
            if command is not None:
                op = command["op"]
                if op == "frame":
                    index = command["index"]
                    if type(index) is not int or not 0 <= index < len(frames):
                        raise ValueError("film_frame_index_invalid")
                    row, raw = frames[index]
                    generation += 1
                    image = Image()
                    image.width, image.height = row["width"], row["height"]
                    image.encoding, image.step, image.is_bigendian = "bgr8", row["step"], 0
                    image.data = raw
                    image.header.stamp.sec = generation
                    image.header.stamp.nanosec = 0
                    image.header.frame_id = f"screph_film_{args.session}_{index}_{generation}"
                    header = {"sec": generation, "nanosec": 0, "frame_id": image.header.frame_id}
                    emit({"event": "ack", "id": command["id"], "op": op, "index": index,
                          "generation": generation, "header": header,
                          "frame_sha256": row["frame_sha256"]})
                    next_publish = 0
                elif op in {"stats", "stop"}:
                    emit({"event": "ack", "id": command["id"], "op": op,
                          "counts": dict(counts), "input_subscribers": publisher.get_subscription_count()})
                    if op == "stop":
                        break
                else:
                    raise ValueError("film_peer_command_invalid")
            now = time.monotonic()
            if image is not None and now >= next_publish:
                publisher.publish(image)
                counts["published"] += 1
                if next_publish == 0:
                    emit({"event": "published", "header": header, "generation": generation,
                          "counts": dict(counts)})
                next_publish = now + .20
            rclpy.spin_once(node, timeout_sec=.01)
    finally:
        node.destroy_node()
        rclpy.shutdown()
        protocol.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
