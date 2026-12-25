"""Standalone source validation and ROS entity contracts with explicit fakes."""

import base64
import importlib.machinery
import importlib.util
import io
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

from ros_integration.bridge import transport


SOURCE = Path(__file__).resolve().parents[1] / "ros_integration/bridge/assets/worker.py.txt"
loader = importlib.machinery.SourceFileLoader("ros_bridge_test_worker", str(SOURCE))
spec = importlib.util.spec_from_loader(loader.name, loader)
worker = importlib.util.module_from_spec(spec)
loader.exec_module(worker)


def image(**changes):
    value = {"height": 2, "width": 2, "encoding": "bgr8", "is_bigendian": 0,
             "step": 8, "data_base64": base64.b64encode(bytes(range(16))).decode(),
             "header": {"sec": -1, "nanosec": 999999999, "frame_id": "camera"}}
    value.update(changes)
    return value


def test_asset_and_parent_protocol_limits_are_identical():
    for name in ("PROTOCOL_VERSION", "MAX_JSON_LINE", "MAX_IMAGE_BYTES", "MAX_SUBSCRIPTIONS", "MAX_REQUESTS"):
        assert getattr(worker, name) == getattr(transport, name)
    assert "sys.path" not in SOURCE.read_text()


def test_padded_rows_and_ros_timestamp_survive_validation():
    assert worker.image_data(image()) == bytes(range(16))


def test_base64_padding_cannot_allocate_pixels_above_decode_limit(monkeypatch):
    monkeypatch.setattr(worker, "MAX_IMAGE_BYTES", 10)
    encoded = base64.b64encode(bytes(12)).decode()
    with pytest.raises(worker.ProtocolError) as error:
        worker.image_data(image(height=1, width=1, step=9, data_base64=encoded))
    assert error.value.code == "image_too_large"


@pytest.mark.parametrize("changes,code", [
    ({"encoding": "16UC1"}, "unsupported_encoding"),
    ({"height": 0}, "invalid_argument"), ({"height": True}, "invalid_argument"),
    ({"step": 5}, "invalid_argument"), ({"height": 3}, "invalid_image"),
    ({"data_base64": "!"}, "invalid_image"),
    ({"height": worker.MAX_IMAGE_BYTES, "step": 8}, "image_too_large"),
    ({"header": {"sec": 0, "nanosec": 10 ** 9, "frame_id": "camera"}}, "invalid_argument"),
])
def test_image_validation_rejects_invalid_and_unbounded_pixels(changes, code):
    with pytest.raises(worker.ProtocolError) as error:
        worker.image_data(image(**changes))
    assert error.value.code == code


@pytest.mark.parametrize("raw", [b"[]\n", b"not-json\n", b'{"id":true,"op":"hello","args":{}}\n',
                                  b'{"id":1,"op":"hello","args":NaN}\n'])
def test_invalid_requests(raw):
    with pytest.raises(worker.ProtocolError):
        worker.read_request(io.BytesIO(raw))


def test_oversize_and_incomplete_request_line():
    with pytest.raises(worker.ProtocolError) as error:
        worker.read_request(io.BytesIO(b"x" * (worker.MAX_JSON_LINE + 2)))
    assert error.value.code == "message_too_large"
    with pytest.raises(worker.ProtocolError):
        worker.read_request(io.BytesIO(b'{"id":1,"op":"hello","args":{}}'))


class BlockedStream:
    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.data = bytearray()

    def write(self, data):
        self.entered.set()
        self.release.wait(2)
        # Exercise partial writes as well as blocked output.
        count = min(7, len(data))
        self.data.extend(data[:count])
        return count

    def flush(self):
        pass


def test_worker_output_never_accumulates_old_frames():
    stream = BlockedStream()
    output = worker.Output(stream)
    try:
        output.image("first", {"event": "image", "frame": -1})
        assert stream.entered.wait(1)
        for frame in range(100):
            for sub in range(4):
                output.image(str(sub), {"event": "image", "frame": frame})
        with output.condition:
            assert len(output.images) == 4
            assert all(b'"frame":99' in data for data in output.images.values())
        output.discard_image("0")
        assert "0" not in output.images
    finally:
        stream.release.set()
        output.close()
    assert not output.thread.is_alive()
    assert stream.data.endswith(b"\n")


class Node:
    def __init__(self):
        self.created = []
        self.destroyed = []
        self.sent = []
        self.owner_thread = threading.get_ident()

    def create_subscription(self, cls, topic, callback, qos):
        assert threading.get_ident() == self.owner_thread
        item = SimpleNamespace(callback=callback, topic=topic, qos=qos)
        self.created.append(item)
        return item

    def destroy_subscription(self, item):
        self.destroyed.append(item)

    def create_publisher(self, cls, topic, qos):
        assert threading.get_ident() == self.owner_thread
        return SimpleNamespace(publish=self.sent.append)

    def get_topic_names_and_types(self):
        return [("/camera", ["sensor_msgs/msg/Image"])]


class Image:
    def __init__(self):
        self.header = SimpleNamespace(stamp=SimpleNamespace(sec=0, nanosec=0), frame_id="")


def runtime():
    output = SimpleNamespace(events=[], discard_image=lambda _: None)
    output.image = lambda identifier, event: output.events.append(event)
    instance = worker.Runtime(output)
    instance.node = Node()
    instance.Image = Image
    instance.String = SimpleNamespace
    instance.sensor_qos = "sensor"
    instance.reliable_qos = "reliable"
    return instance


def test_entities_are_owned_by_runtime_and_subscription_limit_is_enforced():
    instance = runtime()
    for number in range(4):
        args = {"topic": "/camera", "subscription_id": str(number), "qos": "sensor_data"}
        assert instance.operation("subscribe_image", args)["subscription_id"] == str(number)
    with pytest.raises(worker.ProtocolError) as error:
        instance.operation("subscribe_image", {"topic": "/camera", "subscription_id": "5"})
    assert error.value.code == "subscription_limit"
    assert instance.operation("unsubscribe", {"subscription_id": "0"})["removed"] is True
    assert instance.operation("unsubscribe", {"subscription_id": "0"})["removed"] is False
    assert len(instance.node.destroyed) == 1
    assert instance.operation("topics", {}) == [{"name": "/camera", "types": ["sensor_msgs/msg/Image"]}]


def test_publish_image_uses_exact_header_and_padded_rows():
    instance = runtime()
    assert instance.operation("publish_image", {"topic": "/debug", "image": image(), "qos": "reliable"})["published"]
    message = instance.node.sent[0]
    assert message.data == bytes(range(16))
    assert message.step == 8
    assert message.header.stamp.sec == -1
    assert message.header.stamp.nanosec == 999999999
    assert message.header.frame_id == "camera"


def test_incoming_frame_uses_same_layout_and_current_subscription():
    instance = runtime()
    instance.operation("subscribe_image", {"topic": "/camera", "subscription_id": "camera"})
    instance.operation("publish_image", {"topic": "/debug", "image": image()})
    message = instance.node.sent[0]
    instance.node.created[0].callback(message)
    assert instance.output.events[0]["image"] == image()
    instance.operation("unsubscribe", {"subscription_id": "camera"})
    instance.node.created[0].callback(message)
    assert len(instance.output.events) == 1


def test_application_text_is_bounded_and_arbitrary_actions_are_absent():
    instance = runtime()
    assert instance.operation("publish_text", {"topic": "/screph/status", "text": "done"})["published"]
    assert instance.node.sent[0].data == "done"
    with pytest.raises(worker.ProtocolError):
        instance.operation("publish_text", {"topic": "/screph/status", "text": "x" * (1024 * 1024 + 1)})
    for op in ("shell", "service", "robot_action"):
        with pytest.raises(worker.ProtocolError) as error:
            instance.operation(op, {})
        assert error.value.code == "unknown_operation"
