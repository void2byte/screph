"""Finite ownership of one Workbench open, its I/O and ordered cleanup."""
from __future__ import annotations

from contextlib import contextmanager
import threading
from collections.abc import Iterator

from runtime.control import ControlAck, ControlCommandEnvelope
from runtime.control.ports import ControlSubscription
from runtime.inspection.ports import InspectionSubscription

from .contracts import RunInspectionError


class RuntimeTargetAttachment:
    def __init__(self, generation: int) -> None:
        self.generation = generation
        # Raw provider results remain owned even if protocol validation fails.
        self.handle: object | None = None
        self.control_subscription: ControlSubscription | None = None
        self.inspection_subscription: InspectionSubscription | None = None
        self.last_ack: ControlAck | None = None
        self.last_command: ControlCommandEnvelope | None = None
        self._closing = False
        self._pins = 1  # The caller owns opening before any provider callback.
        self._cleanup_running = False
        self._lock = threading.RLock()

    @property
    def closing(self) -> bool:
        with self._lock:
            return self._closing

    @property
    def cleanup_complete(self) -> bool:
        with self._lock:
            return (self._closing and not self._pins and not self._cleanup_running
                    and self.handle is None and self.control_subscription is None
                    and self.inspection_subscription is None)

    def require_open_admission(self) -> None:
        with self._lock:
            if self._closing:
                raise RunInspectionError("Session attachment is closing")

    def adopt_handle(self, handle: object) -> None:
        with self._lock:
            if not self._pins or self.handle is not None:
                raise RunInspectionError("Session handle adoption is not admitted")
            self.handle = handle

    def adopt_control_subscription(self, subscription: ControlSubscription) -> None:
        with self._lock:
            self.control_subscription = subscription

    def adopt_inspection_subscription(self, subscription: InspectionSubscription) -> None:
        with self._lock:
            self.inspection_subscription = subscription

    def finish_open(self) -> None:
        with self._lock:
            self._pins -= 1

    @contextmanager
    def pin(self) -> Iterator[None]:
        with self._lock:
            self.require_open_admission()
            self._pins += 1
        try:
            yield
        finally:
            with self._lock:
                self._pins -= 1

    def record_ack(self, command: ControlCommandEnvelope, ack: ControlAck) -> None:
        # A close request cannot erase the outcome of an already admitted command.
        with self._lock:
            self.last_command, self.last_ack = command, ack

    def request_close(self) -> None:
        with self._lock:
            self._closing = True

    def finish_cleanup(self) -> None:
        self.request_close()
        with self._lock:
            if self._pins or self._cleanup_running:
                raise RunInspectionError("Session attachment cleanup is pending while owner I/O is active")
            self._cleanup_running = True
        errors = []
        try:
            for field in ("handle", "inspection_subscription", "control_subscription"):
                with self._lock:
                    resource = getattr(self, field)
                if resource is None:
                    continue
                try:
                    resource.close()
                except Exception as error:
                    errors.append(error)
                else:
                    with self._lock:
                        setattr(self, field, None)
            if errors:
                raise RunInspectionError("Session attachment cleanup failed: " + "; ".join(map(str, errors))) from errors[0]
        finally:
            with self._lock:
                self._cleanup_running = False
