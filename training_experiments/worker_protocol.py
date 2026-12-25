"""Byte-exact JSON line transport shared by isolated ML workers."""

from __future__ import annotations

from collections.abc import Mapping
import json
import sys
from typing import BinaryIO


def write_worker_event(
    document: Mapping[str, object],
    *,
    stream: BinaryIO | None = None,
) -> None:
    """Write one UTF-8 JSON object regardless of the Windows console code page."""

    payload = json.dumps(
        dict(document),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    output = stream if stream is not None else sys.stdout.buffer
    output.write(payload + b"\n")
    output.flush()


__all__ = ["write_worker_event"]
