"""Custody of one managed proxy, from ownership claim through confirmed drain."""

from __future__ import annotations

import json
from pathlib import Path

from utils.file_publication import write_text_atomic


class ProxyLifecycle:
    """Keep the process and its exact ownership root together during teardown.

    The service serializes access. A failed close leaves this same owner in
    ``stopping``; a live process in that phase must never satisfy readiness.
    """

    def __init__(self, root: Path, ownership):
        self.root = root
        self.ownership = ownership
        self.process = None
        self.phase = "starting"

    @property
    def ready(self):
        return self.phase == "ready" and self.process is not None and self.process.is_running

    def attach(self, process):
        if self.phase != "starting" or self.process is not None:
            raise RuntimeError("OpenCodex process already has an owner")
        self.process = process

    def publish_ready(self, version):
        if self.phase != "starting" or self.process is None:
            raise RuntimeError("OpenCodex startup no longer owns a process")
        write_text_atomic(self.root / "owner.json", json.dumps({
            "pid": self.process.pid, "version": version,
        }), overwrite=True)
        self.phase = "ready"

    def close(self) -> bool:
        if self.phase == "closed":
            return True
        self.phase = "stopping"
        try:
            # Revoke cross-process readiness before drain starts. The proxy
            # can still answer /readyz while close is pending; other consumers
            # must not acquire authority from the formerly ready record.
            (self.root / "owner.json").unlink(missing_ok=True)
            if self.process is not None:
                self.process.close()
                receipt = self.process.wait(0)
                if receipt.process_tree_cleanup_error:
                    return False
            self.ownership.release()
        except Exception:
            return False
        self.phase = "closed"
        return True
