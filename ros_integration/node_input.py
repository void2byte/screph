"""Strict authored input contract for an exported ROS program (no ROS imports)."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import re
from urllib.parse import urlsplit

SCHEMA = "screph.ros.node-input.v1"
MODES = ("ros_interface", "ros_topic", "camera", "image_file", "image_folder", "video_file", "network_stream")


def canonical_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def input_digest(value):
    return hashlib.sha256(canonical_bytes(validate_input(value))).hexdigest()


def topic_input(topic="/camera/image_raw", qos="sensor_data"):
    return {"schema": SCHEMA, "mode": "ros_topic", "topic": topic,
            "message_type": "sensor_msgs/msg/Image", "qos": qos}


def interface_input():
    return {**topic_input("image"), "mode": "ros_interface"}


def validate_input(value):
    if not isinstance(value, dict) or value.get("schema") != SCHEMA or value.get("mode") not in MODES:
        raise ValueError("Invalid ROS program input contract")
    mode = value["mode"]
    value = deepcopy(value)
    keys = {"schema", "mode"}
    def text(key, *, optional=False):
        item = value.get(key, "")
        if type(item) is not str or len(item.encode("utf-8")) > 4096 or any(c in item for c in "\x00\r\n") or (not item and not optional):
            raise ValueError("Invalid input field: " + key)
        return item
    def integer(key, low, high):
        item = value.get(key)
        if type(item) is not int or not low <= item <= high:
            raise ValueError("Invalid input field: " + key)
    if mode in {"ros_interface", "ros_topic"}:
        keys |= {"topic", "message_type", "qos"}
        if not re.fullmatch(r"/?[A-Za-z_][A-Za-z0-9_]*(?:/[A-Za-z_][A-Za-z0-9_]*)*", text("topic")):
            raise ValueError("Invalid ROS input topic")
        if value.get("message_type") not in {"sensor_msgs/msg/Image", "sensor_msgs/msg/CompressedImage"} or value.get("qos") not in {"sensor_data", "reliable"}:
            raise ValueError("Invalid ROS input message type or QoS")
    elif mode == "camera":
        keys |= {"device", "backend", "width", "height"}
        device = value.get("device")
        if not (type(device) is int and 0 <= device <= 255):
            if "://" in text("device"):
                raise ValueError("Use network_stream for a URL, not a camera device")
        if value.get("backend") not in {"auto", "dshow", "msmf", "v4l2"}:
            raise ValueError("Unsupported camera backend")
        integer("width", 0, 16384); integer("height", 0, 16384)
    else:
        if mode == "network_stream":
            keys |= {"url", "url_env", "open_timeout_ms", "read_timeout_ms"}
            url, env = text("url", optional=True), text("url_env", optional=True)
            if bool(url) == bool(env):
                raise ValueError("Specify a stream URL or an environment variable")
            if env and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", env):
                raise ValueError("Invalid stream environment variable")
            if url:
                parsed = urlsplit(url)
                if parsed.scheme.lower() not in {"rtsp", "http", "https"} or not parsed.hostname:
                    raise ValueError("Use an RTSP or HTTP(S) stream URL")
                if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
                    raise ValueError("Use an environment variable for stream credentials or query tokens")
            integer("open_timeout_ms", 100, 30000); integer("read_timeout_ms", 100, 30000)
        else:
            keys |= {"path", "interval_ms", "repeat"}
            text("path"); integer("interval_ms", 1, 60000)
            if type(value.get("repeat")) is not bool:
                raise ValueError("Invalid input repeat flag")
            if mode == "image_folder":
                keys |= {"order"}
                if value.get("order") != "name":
                    raise ValueError("Folder order must be lexical by name")
    if mode not in {"ros_interface", "ros_topic"}:
        keys.add("frame_id")
        value.setdefault("frame_id", "input_image")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_/]{0,254}", text("frame_id")):
            raise ValueError("Invalid image coordinate frame ID")
    if set(value) != keys or len(canonical_bytes(value)) > 16384:
        raise ValueError("Unexpected ROS input fields")
    return deepcopy(value)


def configured_input(config):
    return validate_input(config.node_input or interface_input())
