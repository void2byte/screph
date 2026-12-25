from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from time import monotonic as _monotonic
from time import sleep as _sleep


logger = logging.getLogger(__name__)

PENDING_STATUSES = {
    "pending_user_send",
    "pending_codex_readiness_unconfirmed",
}

ACTIVE_STATUSES = {
    "processing",
    "sending_to_codex",
}

FINAL_STATUSES = {
    "context_attached_prompt_copied_for_user",
    "cancelled_user",
    "failed_invalid_agent_handoff_v2",
    "failed_invalid_request_id",
    "failed_attachment_missing",
    "failed_attach_file_command",
    "failed_attach_files_command",
    "failed_copy_prompt",
    "failed_codex_commands_unavailable",
    "failed_missing_codex_file_command",
    "failed_missing_codex_sidebar_command",
    "failed_open_codex_sidebar",
    "failed_no_codex_attachments",
    "failed_read_request",
    "failed_invalid_json",
    "failed_request_too_large",
    "failed_pending_queue_full",
    "failed_workspace_mismatch",
    "failed_attachment_outside_workspace",
    "failed_invalid_attachment_manifest",
    "failed_attachment_changed",
    "failed_scan_requests",
    "failed_unexpected_bridge_error",
    "rejected_empty_message",
}

NON_RETRYABLE_FINAL_STATUSES = {
    "failed_request_too_large",
    "failed_pending_queue_full",
    "failed_attach_file_command",
    "failed_attach_files_command",
    "failed_copy_prompt",
    "failed_attachment_changed",
    "failed_attachment_outside_workspace",
    "failed_invalid_attachment_manifest",
    "failed_invalid_agent_handoff_v2",
    "failed_invalid_request_id",
    "failed_workspace_mismatch",
}


def bridge_marker_path(request_path: Path) -> Path:
    request = Path(request_path)
    requests_dir = request.parent
    artifacts_dir = requests_dir.parent
    return artifacts_dir / "responses" / f"{request.stem}.bridge.json"


def _read_marker(marker_path: Path) -> dict | None:
    try:
        return json.loads(marker_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except Exception:
        logger.exception("Failed to read the Codex bridge response: %s", marker_path)
        return None


def _monitor_response(
    *,
    request_path: Path,
    timeout_seconds: float,
    interval_seconds: float,
) -> None:
    marker_path = bridge_marker_path(request_path)
    deadline = _monotonic() + timeout_seconds
    last_status = ""
    while _monotonic() < deadline:
        marker = _read_marker(marker_path)
        if marker:
            status = str(marker.get("status") or "").strip()
            details = str(marker.get("details") or "").strip()
            if status and status != last_status:
                logger.info(
                    "Codex bridge response: status=%s details=%s marker=%s",
                    status,
                    details,
                    marker_path,
                )
                last_status = status
            if status in PENDING_STATUSES:
                logger.info(
                    "Codex bridge queued request and is waiting for user action: "
                    "status=%s details=%s marker=%s",
                    status,
                    details,
                    marker_path,
                )
                return
            if status in FINAL_STATUSES:
                return
            if status and status not in ACTIVE_STATUSES:
                return
        _sleep(interval_seconds)
    logger.error(
        "The Codex bridge did not report a result within %.1f sec. "
        "The VS Code extension probably was not activated or did not process the request. "
        "request=%s marker=%s",
        timeout_seconds,
        request_path,
        marker_path,
    )


def start_bridge_response_monitor(
    request_path: Path,
    *,
    timeout_seconds: float = 150.0,
    interval_seconds: float = 0.5,
) -> None:
    thread = threading.Thread(
        target=_monitor_response,
        kwargs={
            "request_path": Path(request_path),
            "timeout_seconds": timeout_seconds,
            "interval_seconds": interval_seconds,
        },
        name="ScrephCodexBridgeResponseMonitor",
        daemon=True,
    )
    thread.start()
