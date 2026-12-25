"""One session owner for optional ROS exchange; no Qt or ROS SDK dependency."""
from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
import threading
import time
from uuid import uuid4

from .frames import RosFrame, frame_from_wire, wire_from_frame
from .settings_schema import RosConfig, read_config


class RosIntegrationError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class RosIntegrationService:
    def __init__(self, settings_manager, *, client_factory=None):
        self.settings_manager = settings_manager
        self.config = read_config(settings_manager)
        self._client_factory = client_factory
        self._state = threading.RLock()
        self._operations = threading.Lock()
        self._client = None
        self._starting = False
        self._starting_client = None
        self._stoppers = []
        self._failed_clients = []
        self._generation = 0
        self._subscription = ""
        self._project_sha256 = None
        self._cancel = threading.Event()
        self._last_frame = None
        self._cleanup_error = ""

    @property
    def last_frame(self):
        with self._state:
            return self._last_frame

    @property
    def connected(self):
        with self._state:
            return self._client is not None and self._client.running and not self._cancel.is_set()

    @property
    def live(self):
        with self._state:
            return bool(self._subscription) and self.connected

    @property
    def cleanup_complete(self):
        with self._state:
            return (self._client is None and not self._starting and not self._operations.locked()
                    and not self._failed_clients and not self._cleanup_error
                    and not any(t.is_alive() for t in self._stoppers))

    @property
    def cleanup_error_code(self):
        with self._state:
            return self._cleanup_error

    def configure(self, config: RosConfig):
        """GUI-thread preference commit, only after the old session is drained."""
        if not isinstance(config, RosConfig):
            raise ValueError("Expected RosConfig")
        with self._state:
            if not self.cleanup_complete:
                raise RosIntegrationError("ros_session_still_active")
            if self.settings_manager is not None:
                if self.settings_manager.update_settings({"ros_integration": asdict(config)}) is False:
                    raise RosIntegrationError("ros_settings_save_failed")
            self.config = config
            self._last_frame = None

    def _require_level(self, level="exchange"):
        ranks = {"codegen": 0, "exchange": 1, "live": 2}
        if ranks[self.config.mode] < ranks[level]:
            raise RosIntegrationError("ros_level_disabled")

    def _snapshot(self, level="exchange"):
        with self._state:
            self._require_level(level)
            if not self.connected:
                raise RosIntegrationError("ros_not_connected")
            return self._client, self._generation, self.config

    def _check(self, client, generation):
        with self._state:
            if self._cancel.is_set() or client is not self._client or generation != self._generation:
                raise RosIntegrationError("ros_session_cancelled")

    def prepare_connection(self):
        """Admit a GUI command before queuing work; Stop invalidates this ticket."""
        with self._state:
            self._require_level()
            if not self.cleanup_complete:
                raise RosIntegrationError("ros_session_still_active")
            self._generation += 1
            self._cancel.clear()
            return self._generation

    def connect(self, *, admission):
        with self._operations:
            with self._state:
                self._require_level()
                if admission != self._generation or self._cancel.is_set():
                    raise RosIntegrationError("ros_session_cancelled")
                if (self._client is not None or self._starting or self._failed_clients
                        or self._cleanup_error or any(t.is_alive() for t in self._stoppers)):
                    raise RosIntegrationError("ros_session_still_active")
                config = self.config
                if not Path(config.python_executable).is_absolute() or not Path(config.python_executable).is_file():
                    raise RosIntegrationError("ros_python_unavailable")
                generation = self._generation
                self._starting = True
                self._cleanup_error = ""
            client = None
            try:
                factory = self._client_factory
                if factory is None:
                    from .bridge.transport import RosBridgeClient
                    factory = RosBridgeClient
                client = factory(config.python_executable, domain_id=config.domain_id)
                with self._state:
                    self._starting_client = client
                    if self._cancel.is_set() or generation != self._generation:
                        raise RosIntegrationError("ros_session_cancelled")
                info = client.start()
                with self._state:
                    if self._cancel.is_set() or generation != self._generation:
                        raise RosIntegrationError("ros_session_cancelled")
                    if info.get("available") is not True:
                        raise RosIntegrationError("ros_runtime_missing")
                    self._client = client
                    self._last_frame = None
                return info
            except BaseException:
                if client is not None:
                    try:
                        client.stop()
                    except Exception:
                        with self._state:
                            self._failed_clients.append(client)
                            self._cleanup_error = "ros_bridge_cleanup_failed"
                raise
            finally:
                with self._state:
                    self._starting = False
                    self._starting_client = None

    def request_stop(self):
        """Invalidate immediately, then reap the owned child off the GUI thread."""
        with self._state:
            self._cancel.set()
            self._generation += 1
            self._subscription = ""
            self._project_sha256 = None
            self._last_frame = None
            client, self._client = self._client, None
            # Cancel dispatch synchronously. An already written ROS command
            # cannot be recalled; no queued/new command may cross Stop.
            clients, self._failed_clients = self._failed_clients, []
            if client is not None:
                clients.append(client)
            for pending in (*clients, self._starting_client):
                if pending is not None:
                    pending.cancel_pending()
            if not clients:
                return
            self._cleanup_error = ""
            def cleanup():
                for owned in clients:
                    try:
                        owned.stop()
                    except Exception:
                        with self._state:
                            self._failed_clients.append(owned)
                            self._cleanup_error = "ros_bridge_cleanup_failed"
            thread = threading.Thread(target=cleanup, name="screph-ros-cleanup", daemon=False)
            self._stoppers = [t for t in self._stoppers if t.is_alive()] + [thread]
            thread.start()

    def disconnect(self):
        self.request_stop()
        # connect's startup is bounded by the transport and checks cancellation
        # before publishing the client. No GUI callers wait here.
        with self._operations:
            pass
        with self._state:
            threads = list(self._stoppers)
        for thread in threads:
            thread.join(timeout=8)
        if not self.cleanup_complete or self.cleanup_error_code:
            raise RosIntegrationError(self.cleanup_error_code or "ros_bridge_cleanup_pending")

    def topics(self):
        with self._operations:
            client, generation, _ = self._snapshot()
            result = client.request("topics")
            self._check(client, generation)
            return result

    def _frame(self, event, subscription, client, generation, config):
        if event.get("event") != "image" or event.get("subscription_id") != subscription:
            return None
        frame = frame_from_wire(event["image"], metadata={
            "topic": config.input_topic, "message_type": "sensor_msgs/msg/Image",
            "session_id": str(generation), "clock": "ros", "received_monotonic_ns": time.monotonic_ns(),
        })
        with self._state:
            self._check(client, generation)
            self._last_frame = frame
        return frame

    def _subscription_request(self, client, operation, arguments):
        try:
            return client.request(operation, arguments)
        except Exception:
            # A timed-out reply does not mean the ROS subscription was never
            # created/deleted. Reap its process instead of losing its identity.
            self.request_stop()
            raise

    def capture_once(self, timeout=5):
        if not isinstance(timeout, (int, float)) or not 0 < timeout <= 60:
            raise ValueError("Snapshot timeout must be in (0,60]")
        with self._operations:
            client, generation, config = self._snapshot()
            if self.live:
                raise RosIntegrationError("ros_stop_live_before_snapshot")
            subscription = uuid4().hex
            self._subscription_request(client, "subscribe_image", {
                "topic": config.input_topic, "qos": config.qos, "subscription_id": subscription})
            try:
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    self._check(client, generation)
                    for event in client.poll_events():
                        frame = self._frame(event, subscription, client, generation, config)
                        if frame is not None:
                            return frame
                    self._cancel.wait(0.02)
                raise RosIntegrationError("ros_snapshot_timeout")
            finally:
                if not self._cancel.is_set():
                    self._subscription_request(client, "unsubscribe", {"subscription_id": subscription})

    def start_live(self):
        with self._operations:
            client, generation, config = self._snapshot("live")
            if self.live:
                raise RosIntegrationError("ros_live_already_started")
            subscription = uuid4().hex
            self._subscription_request(client, "subscribe_image", {
                "topic": config.input_topic, "qos": config.qos, "subscription_id": subscription})
            with self._state:
                self._check(client, generation)
                self._subscription = subscription
                self._project_sha256 = None

    def stop_live(self):
        # Stopping a live stream also invalidates any in-flight CV publication.
        self.disconnect()

    def next_frame(self):
        with self._state:
            if not self._subscription:
                return None
            client, generation, config = self._snapshot("live")
            subscription = self._subscription
        newest = None
        for event in client.poll_events():
            frame = self._frame(event, subscription, client, generation, config)
            if frame is not None:
                newest = frame
        return newest

    def publish_frame(self, frame: RosFrame):
        with self._operations:
            client, generation, config = self._snapshot()
            image = wire_from_frame(frame)
            self._check(client, generation)
            result = client.request("publish_image", {"topic": config.image_topic, "qos": config.qos, "image": image})
            self._check(client, generation)
            return result

    def evaluate_and_publish(self, frame: RosFrame):
        with self._operations:
            client, generation, config = self._snapshot("live")
            if frame.metadata.get("session_id") != str(generation) or not self.live:
                raise RosIntegrationError("ros_stale_live_frame")
            if not config.project_path or not config.subject_id:
                raise RosIntegrationError("ros_saved_cv_not_selected")
            from .adapters.cv import evaluate_frame, saved_project_sha256
            with self._state:
                self._check(client, generation)
                project_sha256 = self._project_sha256
            if project_sha256 is None:
                # Preview has no CV dependency. The first explicit evaluation
                # pins the saved revision until Stop, including after CV errors.
                project_sha256 = saved_project_sha256(config.project_path)
                with self._state:
                    self._check(client, generation)
                    self._project_sha256 = project_sha256
            def checkpoint():
                try:
                    self._check(client, generation)
                except RosIntegrationError:
                    raise InterruptedError("ROS session cancelled") from None
            result = evaluate_frame(config.project_path, config.subject_id, frame,
                                    checkpoint=checkpoint, expected_sha256=project_sha256)
            text = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            if len(text.encode("utf-8")) > 1024 * 1024:
                raise RosIntegrationError("ros_observation_too_large")
            self._check(client, generation)
            client.request("publish_text", {"topic": config.result_topic, "text": text, "qos": config.qos})
            self._check(client, generation)
            return result
