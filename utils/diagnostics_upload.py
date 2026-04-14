from __future__ import annotations

import json
import logging
import os
import platform
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import certifi
import requests

from utils.crash_reporting import (
    export_diagnostics_bundle,
    get_crash_report_manager,
    get_latest_crash_report_dir,
)
from utils.environment import get_api_base_url, is_development


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DiagnosticsUploadResult:
    ok: bool
    message: str
    status_code: int = 0
    report_id: int | None = None
    bundle_path: Path | None = None
    response_payload: dict[str, Any] | None = None


def get_diagnostics_upload_url(base_url: str | None = None) -> str:
    root = str(base_url or get_api_base_url()).rstrip("/")
    return f"{root}/api/v1/diagnostics-reports/"


def build_diagnostics_metadata() -> dict[str, Any]:
    manager = get_crash_report_manager()
    latest_dir = get_latest_crash_report_dir()
    metadata: dict[str, Any] = {
        "mode": os.environ.get("SCREPH_MODE", ""),
        "platform": platform.platform(),
        "python": sys.version,
        "cwd": os.getcwd(),
    }
    if manager is not None:
        metadata["session_id"] = manager.session_id
        metadata["report_dir"] = str(manager.report_dir)
    elif latest_dir is not None:
        metadata["session_id"] = latest_dir.name
        metadata["report_dir"] = str(latest_dir)
    return metadata


def _resolve_verify_parameter(base_url: str):
    parsed = urlparse(base_url)
    hostname = (parsed.hostname or "").lower()
    if (
        parsed.scheme == "https"
        and hostname in {"127.0.0.1", "localhost"}
        and is_development()
    ):
        return False
    return certifi.where()


def upload_diagnostics_bundle(
    auth_token: str,
    *,
    bundle_path: str | Path | None = None,
    note: str = "",
    source: str = "desktop_manual",
    base_url: str | None = None,
    client_version: str = "",
    metadata: Optional[dict[str, Any]] = None,
    timeout_seconds: int = 120,
) -> DiagnosticsUploadResult:
    token = str(auth_token or "").strip()
    if not token:
        return DiagnosticsUploadResult(False, "Missing auth token")

    resolved_bundle = (
        Path(bundle_path).expanduser().resolve()
        if bundle_path is not None
        else export_diagnostics_bundle()
    )
    if resolved_bundle is None or not resolved_bundle.exists():
        return DiagnosticsUploadResult(
            False,
            "No diagnostics bundle available for upload",
            bundle_path=resolved_bundle,
        )

    resolved_base_url = str(base_url or get_api_base_url()).rstrip("/")
    request_metadata = build_diagnostics_metadata()
    if metadata:
        request_metadata.update(metadata)

    data = {
        "source": str(source or "desktop_manual"),
        "note": str(note or "").strip(),
        "client_version": str(client_version or ""),
        "metadata": json.dumps(request_metadata, ensure_ascii=False),
    }
    headers = {"Authorization": f"Token {token}"}
    upload_url = get_diagnostics_upload_url(resolved_base_url)
    verify = _resolve_verify_parameter(resolved_base_url)

    try:
        with resolved_bundle.open("rb") as bundle_file:
            response = requests.post(
                upload_url,
                data=data,
                files={
                    "bundle": (
                        resolved_bundle.name,
                        bundle_file,
                        "application/zip",
                    )
                },
                headers=headers,
                timeout=timeout_seconds,
                verify=verify,
            )
    except requests.RequestException as exc:
        logger.error("Diagnostics upload failed: %s", exc)
        return DiagnosticsUploadResult(
            False,
            f"Upload request failed: {exc}",
            bundle_path=resolved_bundle,
        )

    try:
        payload = response.json()
    except ValueError:
        payload = {}

    if response.ok:
        message = str(payload.get("message") or "Diagnostics report uploaded")
        report_id = payload.get("report_id")
        try:
            report_id = int(report_id) if report_id is not None else None
        except Exception:
            report_id = None
        return DiagnosticsUploadResult(
            True,
            message,
            status_code=response.status_code,
            report_id=report_id,
            bundle_path=resolved_bundle,
            response_payload=payload,
        )

    message = str(
        payload.get("error")
        or payload.get("detail")
        or response.text.strip()
        or f"Upload failed with status {response.status_code}"
    )
    return DiagnosticsUploadResult(
        False,
        message,
        status_code=response.status_code,
        bundle_path=resolved_bundle,
        response_payload=payload,
    )
