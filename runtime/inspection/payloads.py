"""Bounded in-memory storage for ephemeral runtime presentation payloads."""

from __future__ import annotations

import threading
import uuid
from collections import OrderedDict
from dataclasses import dataclass

from .contracts import EphemeralPayloadHandle, FrameReference


class EphemeralPayloadError(RuntimeError):
    """Base error for the bounded ephemeral payload registry."""


class PayloadExpiredError(EphemeralPayloadError):
    """A handle was evicted, released or belongs to another generation."""


class PayloadTooLargeError(EphemeralPayloadError):
    """One payload cannot fit within the configured registry budget."""


@dataclass(frozen=True, slots=True)
class EphemeralPayloadStats:
    payload_count: int
    total_bytes: int
    evicted_count: int


@dataclass(slots=True)
class _PayloadEntry:
    handle: EphemeralPayloadHandle
    payload: bytes


class BoundedEphemeralPayloadRegistry:
    """Thread-safe registry with deterministic oldest-first eviction."""

    def __init__(
        self,
        *,
        max_payloads: int = 64,
        max_total_bytes: int = 64 * 1024 * 1024,
    ) -> None:
        if isinstance(max_payloads, bool) or max_payloads <= 0:
            raise ValueError("max_payloads must be positive")
        if isinstance(max_total_bytes, bool) or max_total_bytes <= 0:
            raise ValueError("max_total_bytes must be positive")
        self._max_payloads = int(max_payloads)
        self._max_total_bytes = int(max_total_bytes)
        self._entries: OrderedDict[str, _PayloadEntry] = OrderedDict()
        self._generation = 0
        self._total_bytes = 0
        self._evicted_count = 0
        self._lock = threading.RLock()

    def publish(
        self,
        *,
        session_id: str,
        channel_id: str,
        payload: bytes | bytearray | memoryview,
        media_type: str,
        frame_ref: FrameReference | None = None,
    ) -> EphemeralPayloadHandle:
        if not isinstance(payload, (bytes, bytearray, memoryview)):
            raise TypeError("payload must be bytes-like")
        owned_payload = bytes(payload)
        if len(owned_payload) > self._max_total_bytes:
            raise PayloadTooLargeError(
                f"payload size {len(owned_payload)} exceeds registry budget "
                f"{self._max_total_bytes}"
            )
        with self._lock:
            self._generation += 1
            handle = EphemeralPayloadHandle(
                session_id=session_id,
                channel_id=channel_id,
                handle_id=uuid.uuid4().hex,
                generation=self._generation,
                media_type=media_type,
                size_bytes=len(owned_payload),
                frame_ref=frame_ref,
            )
            while self._entries and (
                len(self._entries) >= self._max_payloads
                or self._total_bytes + len(owned_payload) > self._max_total_bytes
            ):
                self._evict_oldest_locked()
            self._entries[handle.handle_id] = _PayloadEntry(handle, owned_payload)
            self._total_bytes += len(owned_payload)
            return handle

    def resolve(self, handle: EphemeralPayloadHandle) -> bytes:
        if not isinstance(handle, EphemeralPayloadHandle):
            raise TypeError("handle must be an EphemeralPayloadHandle")
        with self._lock:
            entry = self._entries.get(handle.handle_id)
            if entry is None or entry.handle != handle:
                raise PayloadExpiredError(
                    f"ephemeral payload is no longer available: {handle.handle_id}"
                )
            return entry.payload

    def release_session(self, session_id: str) -> None:
        normalized = str(session_id or "").strip()
        if not normalized:
            raise ValueError("session_id must be a non-empty string")
        with self._lock:
            for handle_id in tuple(self._entries):
                entry = self._entries[handle_id]
                if entry.handle.session_id == normalized:
                    self._remove_locked(handle_id, evicted=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._total_bytes = 0

    def stats(self) -> EphemeralPayloadStats:
        with self._lock:
            return EphemeralPayloadStats(
                payload_count=len(self._entries),
                total_bytes=self._total_bytes,
                evicted_count=self._evicted_count,
            )

    def _evict_oldest_locked(self) -> None:
        handle_id = next(iter(self._entries))
        self._remove_locked(handle_id, evicted=True)

    def _remove_locked(self, handle_id: str, *, evicted: bool) -> None:
        entry = self._entries.pop(handle_id)
        self._total_bytes -= len(entry.payload)
        if evicted:
            self._evicted_count += 1


__all__ = [
    "BoundedEphemeralPayloadRegistry",
    "EphemeralPayloadError",
    "EphemeralPayloadStats",
    "PayloadExpiredError",
    "PayloadTooLargeError",
]
