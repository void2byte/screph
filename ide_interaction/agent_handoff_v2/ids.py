"""Opaque sortable identifiers used by the v2 handoff control plane."""

from __future__ import annotations

import os
import threading
import time

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_lock = threading.Lock()
_last_timestamp_ms = -1
_last_random = 0


def _encode_crockford(value: int, length: int) -> str:
    chars = ["0"] * length
    for index in range(length - 1, -1, -1):
        chars[index] = _CROCKFORD[value & 31]
        value >>= 5
    return "".join(chars)


def new_opaque_id() -> str:
    """Return a monotonic ULID without exposing paths or user content."""

    global _last_timestamp_ms, _last_random
    with _lock:
        timestamp_ms = int(time.time_ns() // 1_000_000)
        if timestamp_ms == _last_timestamp_ms:
            _last_random = (_last_random + 1) & ((1 << 80) - 1)
        else:
            _last_timestamp_ms = timestamp_ms
            _last_random = int.from_bytes(os.urandom(10), "big")
        return _encode_crockford(timestamp_ms, 10) + _encode_crockford(
            _last_random,
            16,
        )
