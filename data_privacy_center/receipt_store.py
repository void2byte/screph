"""Append-only, metadata-only cleanup receipt journal."""

from __future__ import annotations

from collections import deque
import json
from pathlib import Path
from threading import RLock

from utils.app_paths import get_runtime_file

from .contracts import CleanupReceipt


class CleanupReceiptStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = (
            Path(path)
            if path is not None
            else get_runtime_file(
                "runtime",
                "data_privacy_center",
                "cleanup_receipts.jsonl",
            )
        )
        self._lock = RLock()

    def append(self, receipt: CleanupReceipt) -> None:
        if not isinstance(receipt, CleanupReceipt):
            raise TypeError("Cleanup receipt journal accepts CleanupReceipt.")
        encoded = json.dumps(
            receipt.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(encoded + "\n")
                handle.flush()

    def load_recent(self, *, limit: int = 50) -> tuple[dict, ...]:
        requested = max(0, int(limit))
        if requested == 0 or not self.path.exists():
            return ()
        rows: deque[dict] = deque(maxlen=requested)
        with self._lock:
            with self.path.open(
                "r",
                encoding="utf-8",
                errors="replace",
            ) as handle:
                for raw_line in handle:
                    try:
                        payload = json.loads(raw_line)
                    except (TypeError, ValueError):
                        continue
                    if isinstance(payload, dict):
                        rows.append(payload)
        return tuple(reversed(rows))


__all__ = ["CleanupReceiptStore"]
