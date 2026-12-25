"""Session isolation, bounded ownership and stop-before-publish regressions."""
from dataclasses import replace
import sys
import threading

import numpy as np
import pytest

from ros_integration.frames import RosFrame, wire_from_frame
from ros_integration.service import RosIntegrationError, RosIntegrationService
from ros_integration.settings_schema import RosConfig


class Client:
    def __init__(self, *args, **kwargs):
        self.running = False
        self.cancelled = False
        self.calls = []
        self.events = []
        self.stop_errors = 0
        self.available = True

    def start(self):
        self.running = True
        return {"available": self.available}

    def request(self, op, args=None):
        if self.cancelled:
            raise RuntimeError("cancelled")
        self.calls.append((op, args))
        if op == "topics":
            return [{"name": "/camera/image_raw", "types": ["sensor_msgs/msg/Image"]}]
        if op == "subscribe_image":
            self.events.append({"event": "image", "subscription_id": args["subscription_id"],
                                "image": wire_from_frame(frame())})
        return {}

    def poll_events(self):
        events, self.events = self.events, []
        return events

    def cancel_pending(self):
        self.cancelled = True

    def stop(self):
        if self.stop_errors:
            self.stop_errors -= 1
            raise RuntimeError("failed to reap")
        self.running = False


def frame():
    return RosFrame(np.zeros((2, 3, 3), dtype=np.uint8),
                    {"sec": 5, "nanosec": 10, "frame_id": "camera"}, {})


def service(mode="exchange", client=None, **config):
    client = client or Client()
    result = RosIntegrationService(None, client_factory=lambda *a, **kw: client)
    result.configure(RosConfig(mode=mode, python_executable=sys.executable, **config))
    return result, client


def test_codegen_starts_nothing_and_exchange_cannot_start_live():
    instance, client = service("codegen")
    assert instance.cleanup_complete and not instance.connected
    with pytest.raises(RosIntegrationError, match="ros_level_disabled"):
        instance.connect(admission=instance.prepare_connection())
    assert not client.running and not client.calls
    instance.configure(replace(instance.config, mode="exchange"))
    instance.connect(admission=instance.prepare_connection())
    try:
        with pytest.raises(RosIntegrationError, match="ros_level_disabled"):
            instance.start_live()
    finally:
        instance.disconnect()


def test_snapshot_unsubscribes_and_publish_preserves_header():
    instance, client = service()
    instance.connect(admission=instance.prepare_connection())
    try:
        assert instance.topics()[0]["name"] == "/camera/image_raw"
        got = instance.capture_once()
        assert got.header == frame().header
        assert [op for op, _ in client.calls][-1] == "unsubscribe"
        instance.publish_frame(got)
        assert client.calls[-1][1]["image"]["header"] == got.header
        assert instance.last_frame is got
        with pytest.raises(RosIntegrationError, match="ros_session_still_active"):
            instance.configure(RosConfig())
    finally:
        instance.disconnect()
    assert instance.last_frame is None and instance.cleanup_complete


def test_missing_runtime_and_failed_cleanup_are_not_ready():
    instance, client = service()
    client.available = False
    with pytest.raises(RosIntegrationError, match="ros_runtime_missing"):
        instance.connect(admission=instance.prepare_connection())
    assert instance.cleanup_complete and not client.running
    instance, client = service()
    instance.connect(admission=instance.prepare_connection())
    client.stop_errors = 1
    with pytest.raises(RosIntegrationError, match="ros_bridge_cleanup_failed"):
        instance.disconnect()
    assert not instance.cleanup_complete
    assert instance._failed_clients == [client]
    with pytest.raises(RosIntegrationError, match="ros_session_still_active"):
        instance.configure(RosConfig())
    instance.disconnect()
    assert instance.cleanup_complete and not client.running


def test_stop_cancels_start_in_progress():
    entered, release = threading.Event(), threading.Event()
    class Slow(Client):
        def start(self):
            entered.set()
            assert release.wait(5)
            return super().start()
    instance, client = service(client=Slow())
    errors = []
    admission = instance.prepare_connection()
    def connect():
        try:
            instance.connect(admission=admission)
        except Exception as exc:
            errors.append(exc)
    thread = threading.Thread(target=connect)
    thread.start()
    try:
        assert entered.wait(5)
        instance.request_stop()
        assert client.cancelled and not instance.cleanup_complete
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    assert errors[0].code == "ros_session_cancelled"
    assert instance.cleanup_complete and not instance.connected


def test_stop_invalidates_deferred_connect_before_any_client_is_created():
    """A job admitted before Close must not revive the closed session later."""
    instance, client = service()
    admission = instance.prepare_connection()
    entered, release = threading.Event(), threading.Event()
    created, errors = [], []

    def factory(*args, **kwargs):
        created.append(client)
        return client

    instance._client_factory = factory

    def delayed_job():
        # Model preemption after the Qt job's initial token checkpoint.
        entered.set()
        assert release.wait(5)
        try:
            instance.connect(admission=admission)
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=delayed_job)
    thread.start()
    try:
        assert entered.wait(5)
        instance.request_stop()
        assert instance.cleanup_complete
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    assert len(errors) == 1 and errors[0].code == "ros_session_cancelled"
    assert created == []
    assert not client.running and not instance.connected
    assert instance.cleanup_complete


def test_new_admission_rejects_old_attempt_and_allows_explicit_reconnect():
    instance, client = service()
    old = instance.prepare_connection()
    instance.request_stop()
    new = instance.prepare_connection()
    assert new != old
    with pytest.raises(RosIntegrationError, match="ros_session_cancelled"):
        instance.connect(admission=old)
    assert not client.running
    instance.connect(admission=new)
    try:
        assert instance.connected
    finally:
        instance.disconnect()


def test_stop_during_client_construction_reaps_without_starting_client():
    instance, client = service()
    admission = instance.prepare_connection()
    entered, release = threading.Event(), threading.Event()
    errors, starts = [], []
    original_start = client.start

    def observed_start():
        starts.append(True)
        return original_start()

    def factory(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return client

    client.start = observed_start
    instance._client_factory = factory

    def work():
        try:
            instance.connect(admission=admission)
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=work)
    thread.start()
    try:
        assert entered.wait(5)
        instance.request_stop()
        assert not instance.cleanup_complete
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    assert len(errors) == 1 and errors[0].code == "ros_session_cancelled"
    assert starts == []
    assert instance.cleanup_complete and not instance.connected


def test_live_uses_pinned_project_and_rejects_old_frame(monkeypatch):
    from ros_integration.adapters import cv
    reads = []
    def read_project(path):
        reads.append(path)
        return "a" * 64
    monkeypatch.setattr(cv, "saved_project_sha256", read_project)
    seen = []
    def evaluate(path, subject, frame, *, checkpoint, expected_sha256):
        checkpoint()
        seen.append(expected_sha256)
        return {"header": frame.header, "value": 1}
    monkeypatch.setattr(cv, "evaluate_frame", evaluate)
    instance, client = service("live", project_path="saved.json", subject_id="subject")
    instance.connect(admission=instance.prepare_connection())
    instance.start_live()
    assert reads == []
    got = instance.next_frame()
    instance.evaluate_and_publish(got)
    # Pausing CV while preview continues must not reset the selected revision.
    assert instance.next_frame() is None
    instance.evaluate_and_publish(got)
    assert seen == ["a" * 64, "a" * 64]
    assert reads == ["saved.json"]
    assert client.calls[-1][0] == "publish_text"
    instance.stop_live()
    assert instance.cleanup_complete and not instance.live
    assert instance._project_sha256 is None
    with pytest.raises(RosIntegrationError, match="ros_not_connected"):
        instance.evaluate_and_publish(got)


@pytest.mark.parametrize("selected", [False, True])
def test_live_preview_does_not_require_saved_cv(tmp_path, selected):
    instance, client = service(
        "live", project_path=str(tmp_path / "missing.json") if selected else "",
        subject_id="subject" if selected else "",
    )
    instance.connect(admission=instance.prepare_connection())
    try:
        instance.start_live()
        got = instance.next_frame()
        assert instance.live and got is not None
        error = "ros.cv_saved_project_invalid" if selected else "ros_saved_cv_not_selected"
        with pytest.raises(ValueError, match=error):
            instance.evaluate_and_publish(got)
        assert instance.live and instance._project_sha256 is None
        assert not any(op == "publish_text" for op, _ in client.calls)
    finally:
        instance.disconnect()


def test_first_project_read_pins_revision_even_if_cv_fails(tmp_path, monkeypatch):
    import automation_runtime

    project = tmp_path / "project.json"
    project.write_text(
        '{"json_role":"canonical_project","project_info":{"project_id":"project-1"}}',
        encoding="utf-8",
    )
    runs = []
    def fail_cv(*args, **kwargs):
        runs.append(True)
        raise RuntimeError("Invalid saved CV subject or recipe")
    monkeypatch.setattr(automation_runtime, "evaluate_project_cv", fail_cv)
    instance, client = service("live", project_path=str(project), subject_id="subject")
    instance.connect(admission=instance.prepare_connection())
    try:
        instance.start_live()
        # Edits before the first explicit CV request are still allowed.
        project.write_bytes(project.read_bytes() + b"\n")
        got = instance.next_frame()
        with pytest.raises(ValueError, match="ros.cv_execution_failed"):
            instance.evaluate_and_publish(got)
        pinned = instance._project_sha256
        assert pinned
        project.write_bytes(project.read_bytes() + b"\n")
        with pytest.raises(ValueError, match="ros.cv_saved_project_changed"):
            instance.evaluate_and_publish(got)
        assert instance._project_sha256 == pinned
        assert runs == [True]
        assert not any(op == "publish_text" for op, _ in client.calls)
    finally:
        instance.disconnect()


def test_stop_during_first_project_read_prevents_pin_and_cv(monkeypatch):
    from ros_integration.adapters import cv
    entered, release = threading.Event(), threading.Event()
    evaluated, errors = [], []
    def read_project(path):
        entered.set()
        assert release.wait(5)
        return "a" * 64
    monkeypatch.setattr(cv, "saved_project_sha256", read_project)
    monkeypatch.setattr(cv, "evaluate_frame", lambda *a, **kw: evaluated.append(True))
    instance, client = service("live", project_path="saved.json", subject_id="subject")
    instance.connect(admission=instance.prepare_connection())
    instance.start_live()
    got = instance.next_frame()
    def work():
        try:
            instance.evaluate_and_publish(got)
        except Exception as exc:
            errors.append(exc)
    thread = threading.Thread(target=work)
    thread.start()
    try:
        assert entered.wait(5)
        instance.request_stop()
        assert client.cancelled and not instance.cleanup_complete
    finally:
        release.set()
        thread.join(5)
        instance.disconnect()
    assert not thread.is_alive()
    assert len(errors) == 1 and errors[0].code == "ros_session_cancelled"
    assert instance._project_sha256 is None and evaluated == []
    assert not any(op == "publish_text" for op, _ in client.calls)
    assert instance.cleanup_complete


def test_stop_during_cv_prevents_publication_and_retains_operation(monkeypatch):
    from ros_integration.adapters import cv
    monkeypatch.setattr(cv, "saved_project_sha256", lambda path: "a" * 64)
    entered, release = threading.Event(), threading.Event()
    def evaluate(*args, checkpoint, expected_sha256):
        entered.set()
        assert release.wait(5)
        checkpoint()
        return {"should_not_publish": True}
    monkeypatch.setattr(cv, "evaluate_frame", evaluate)
    instance, client = service("live", project_path="saved.json", subject_id="subject")
    instance.connect(admission=instance.prepare_connection())
    instance.start_live()
    got = instance.next_frame()
    errors = []
    def work():
        try:
            instance.evaluate_and_publish(got)
        except Exception as exc:
            errors.append(exc)
    thread = threading.Thread(target=work)
    thread.start()
    try:
        assert entered.wait(5)
        instance.request_stop()
        assert client.cancelled and not instance.cleanup_complete
    finally:
        release.set()
        thread.join(5)
        instance.disconnect()
    assert isinstance(errors[0], InterruptedError)
    assert not any(op == "publish_text" for op, _ in client.calls)
    assert instance.cleanup_complete


def test_settings_commit_is_one_atomic_user_update():
    updates = []
    class Settings:
        def get_setting(self, key, default):
            return default
        def update_settings(self, values):
            updates.append(values)
            return True
    instance = RosIntegrationService(Settings())
    instance.configure(RosConfig(mode="live", domain_id=4))
    assert len(updates) == 1 and updates[0]["ros_integration"]["domain_id"] == 4


def test_dead_child_during_live_is_an_error_not_an_empty_camera():
    instance, client = service("live")
    instance.connect(admission=instance.prepare_connection())
    instance.start_live()
    client.running = False
    try:
        with pytest.raises(RosIntegrationError, match="ros_not_connected"):
            instance.next_frame()
    finally:
        instance.disconnect()
    assert instance.cleanup_complete


@pytest.mark.parametrize("operation", ["capture_once", "start_live", "unsubscribe"])
def test_uncertain_subscription_outcome_closes_owned_process(operation):
    class Uncertain(Client):
        def __init__(self):
            super().__init__()
            self.subscriptions = set()
        def request(self, op, args=None):
            if op == "subscribe_image":
                self.subscriptions.add(args["subscription_id"])
                if operation != "unsubscribe":
                    raise TimeoutError("Response lost after ROS created subscription")
            if op == "unsubscribe":
                raise TimeoutError("Subscription removal unconfirmed")
            return super().request(op, args)
        def stop(self):
            self.subscriptions.clear()
            super().stop()
    instance, client = service("live", client=Uncertain())
    instance.connect(admission=instance.prepare_connection())
    with pytest.raises(TimeoutError):
        getattr(instance, "capture_once" if operation == "unsubscribe" else operation)()
    assert not instance.connected and client.cancelled
    instance.disconnect()
    assert instance.cleanup_complete and not client.subscriptions and not client.running
