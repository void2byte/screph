"""One bounded helper request with cooperative cancellation, independent of Qt."""
from __future__ import annotations

import json
import os
import subprocess
import time
from uuid import uuid4

from .command import windows_ui_command
from .search_script import UIA_SEARCH_SCRIPT
from .tree_script import UIA_TREE_SCRIPT


def query(locator: dict, *, timeout: float, cancel=None) -> dict:
    return _query({"locator": locator}, script=UIA_SEARCH_SCRIPT, timeout=timeout,
                  cancel=cancel, max_response_bytes=65536)


def query_tree(window: dict, *, timeout: float, max_nodes: int, max_depth: int, cancel=None) -> dict:
    return _query({"window": window, "max_nodes": max_nodes, "max_depth": max_depth},
                  script=UIA_TREE_SCRIPT, timeout=timeout, cancel=cancel,
                  max_response_bytes=4_194_304)


def _query(payload: dict, *, script: str, timeout: float, cancel, max_response_bytes: int) -> dict:
    def checkpoint():
        if cancel is not None:
            cancel()

    checkpoint()
    request_id = uuid4().hex
    request = {"request_id": request_id, **payload}
    raw = (json.dumps(request, ensure_ascii=False) + "\n").encode("utf-8")
    process = None
    try:
        try:
            program, arguments = windows_ui_command(script)
            process = subprocess.Popen(
                [program, *arguments], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except (OSError, ValueError):
            return {"status": "unavailable", "reason": "helper_unavailable", "candidates": []}
        deadline = time.monotonic() + timeout
        while True:
            checkpoint()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {"status": "timeout", "reason": "query_timeout", "candidates": []}
            try:
                stdout, _ = process.communicate(input=raw, timeout=min(remaining, 0.05))
                break
            except subprocess.TimeoutExpired:
                raw = None  # communicate resumes the same bounded request
            except OSError:
                return {"status": "unavailable", "reason": "helper_failed", "candidates": []}
        checkpoint()
        if process.returncode != 0 or len(stdout) > max_response_bytes:
            return {"status": "unavailable", "reason": "helper_failed", "candidates": []}
        try:
            response = json.loads(stdout)
            if not isinstance(response, dict) or response.get("request_id") != request_id:
                raise ValueError("Invalid response identity")
        except ValueError:
            return {"status": "unavailable", "reason": "invalid_response", "candidates": []}
        return response
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            # Reap the helper and pipe threads after killing a blocked provider.
            process.communicate(timeout=1.0)
