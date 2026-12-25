"""Export bounded JSON receipts; SQLite remains authoritative."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from utils.app_paths import get_runtime_file

from ..control_store import ControlStore
from ..contracts import TRANSPORT_SCHEMA_URI, TRANSPORT_SCHEMA_VERSION

MAX_RECEIPT_BYTES = 256 * 1024
MAX_RECEIPT_JSON_COLUMN_CHARS = 2048


def _compact_json_column(
    row: dict[str, Any],
    column: str,
) -> dict[str, Any]:
    compacted = dict(row)
    value = str(compacted.get(column) or "")
    if len(value) <= MAX_RECEIPT_JSON_COLUMN_CHARS:
        return compacted
    raw = value.encode("utf-8")
    compacted[column] = json.dumps(
        {
            "truncated_for_receipt": True,
            "original_sha256_bytes": (
                "sha256:" + hashlib.sha256(raw).hexdigest()
            ),
            "original_size_bytes": len(raw),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return compacted


def _serialize(payload: dict[str, Any]) -> bytes:
    return (
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def export_delivery_receipt(
    store: ControlStore,
    delivery_id: str,
    *,
    output_root: Path | None = None,
) -> Path:
    snapshot: dict[str, Any] = store.delivery_snapshot(delivery_id)
    attempts = list(snapshot.get("attempts") or [])[-32:]
    evidence = [
        _compact_json_column(dict(item), "summary_json")
        for item in list(snapshot.get("evidence") or [])[-64:]
    ]
    results = [
        _compact_json_column(dict(item), "result_json")
        for item in list(snapshot.get("results") or [])[-8:]
    ]
    payload = {
        "$schema": TRANSPORT_SCHEMA_URI,
        "json_role": "agent_delivery_receipt",
        "schema_version": TRANSPORT_SCHEMA_VERSION,
        "delivery": snapshot["delivery"],
        "observed_state": snapshot["observed_state"],
        "attempts": attempts,
        "evidence": evidence,
        "results": results,
        "authoritative_store": "local_sqlite_control_plane",
    }
    serialized = _serialize(payload)
    # Receipts are diagnostic projections, not the authoritative store.
    # Preserve the newest evidence while dropping oldest rows if a large
    # history still exceeds the hard export boundary.
    for collection in ("evidence", "attempts", "results"):
        while (
            len(serialized) > MAX_RECEIPT_BYTES
            and payload[collection]
        ):
            payload[collection].pop(0)
            serialized = _serialize(payload)
    if len(serialized) > MAX_RECEIPT_BYTES:
        raise ValueError("bounded delivery receipt exceeds its byte limit")
    root = Path(
        output_root
        or get_runtime_file(
            "runtime",
            "agent_handoff",
            "v2",
            "exported_receipts",
        )
    )
    target = root / str(snapshot["delivery"]["task_id"]) / (
        f"{delivery_id}.json"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_temp = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    temporary = Path(raw_temp)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(serialized)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target
