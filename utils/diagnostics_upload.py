from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any

import requests

from utils.crash_reporting import (
    export_diagnostics_bundle,
    get_crash_report_manager,
    get_latest_crash_report_dir,
    get_saved_crash_reports,
)
from auth_core.tls_policy import resolve_auth_tls_policy
from utils.environment import get_api_base_url
from utils.file_publication import write_json_atomic
from utils.server_client import (
    NoRedirectSession,
    ServerClientError,
    assert_supported_download_url,
    read_response_bytes,
)


logger = logging.getLogger(__name__)
MAX_BUNDLE_SIZE_BYTES = 25 * 1024 * 1024
MAX_RESPONSE_BYTES = 1024 * 1024
RECEIPT_NAME = "upload_receipt.json"
RECEIPT_SCHEMA = "screph.diagnostics-upload.v1"
MAX_RECEIPT_BYTES = 16 * 1024


@dataclass(frozen=True)
class UploadedReport:
    """The number that a site gave to a report, and the exact bytes it stands for."""

    report_id: int
    bundle_sha256: str
    uploaded_at: str
    origin: str

    @property
    def reference(self) -> str:
        """How a message names the report in every language; «№» belongs to the requests of the chat."""
        return f"D-{self.report_id}"

    def is_named_in(self, text: str) -> bool:
        return re.search(rf"(?<!\w){self.reference}(?!\d)", text) is not None


@dataclass(frozen=True)
class DiagnosticsUploadResult:
    ok: bool
    message: str
    status_code: int = 0
    report_id: int | None = None
    bundle_path: Path | None = None
    response_payload: dict[str, Any] | None = None
    uploaded: UploadedReport | None = None
    already_uploaded: bool = False


# One upload of a saved report at a time: the second one finds the number of the first.
_saved_report_upload = Lock()
# The folder of the running session still changes and disappears at a normal exit, so its
# number lives as long as the process. A later crash there is another report.
_upload_of_this_run: UploadedReport | None = None


def _origin(base_url: str | None) -> str:
    return str(base_url or get_api_base_url()).strip().rstrip("/")


def _read_receipt(report_dir: str | Path) -> UploadedReport | None:
    path = Path(report_dir) / RECEIPT_NAME
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_RECEIPT_BYTES + 1)
        payload = json.loads(raw) if len(raw) <= MAX_RECEIPT_BYTES else None
        if not isinstance(payload, dict) or payload.get("schema") != RECEIPT_SCHEMA:
            raise ValueError("unknown format")
        report = UploadedReport(*(payload.get(name) for name in
                                  ("report_id", "bundle_sha256", "uploaded_at", "origin")))
        if (type(report.report_id) is not int or report.report_id <= 0
                or not isinstance(report.origin, str) or not isinstance(report.bundle_sha256, str)
                or not re.fullmatch(r"[0-9a-f]{64}", report.bundle_sha256)
                or datetime.fromisoformat(report.uploaded_at).tzinfo is None):
            raise ValueError("invalid values")
        return report
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError) as exc:
        logger.warning("The number of an uploaded report is not readable: %s", exc)
        return None


def _remember_upload(report: UploadedReport, report_dir: str | Path | None) -> None:
    global _upload_of_this_run
    if report_dir is not None:
        folder = Path(report_dir)
        try:
            times = folder.stat()
            write_json_atomic(folder / RECEIPT_NAME, {
                "schema": RECEIPT_SCHEMA, "report_id": report.report_id,
                "bundle_sha256": report.bundle_sha256, "uploaded_at": report.uploaded_at,
                "origin": report.origin,
            }, overwrite=True)
            # Reports are ordered by the time of the folder. The number must not make this report
            # look newer than a crash that has not been sent yet.
            os.utime(folder, ns=(times.st_atime_ns, times.st_mtime_ns))
            return
        except OSError as exc:
            logger.warning("The number of the uploaded report is kept only until exit: %s", exc)
    _upload_of_this_run = report


def get_uploaded_report(
    report_dir: str | Path, *, origin: str | None = None
) -> UploadedReport | None:
    """The number that this site has already given to a saved report."""
    report = _read_receipt(report_dir)
    return report if report is not None and report.origin == _origin(origin) else None


def known_upload_result(
    report_dir: str | Path, *, base_url: str | None = None
) -> DiagnosticsUploadResult | None:
    """The answer for a saved report that needs no second upload, or None."""
    known = get_uploaded_report(report_dir, origin=base_url)
    return None if known is None else DiagnosticsUploadResult(
        True, "Diagnostics report was uploaded before", report_id=known.report_id,
        uploaded=known, already_uploaded=True,
    )


def _known_uploads(*, origin: str | None = None) -> list[UploadedReport]:
    """Everything this copy has sent to one site and still knows, newest first."""
    wanted = _origin(origin)
    known = [_upload_of_this_run, *(_read_receipt(saved.report_dir) for saved in get_saved_crash_reports())]
    return sorted((report for report in known if report is not None and report.origin == wanted),
                  key=lambda report: datetime.fromisoformat(report.uploaded_at), reverse=True)


def latest_uploaded_report(*, origin: str | None = None) -> UploadedReport | None:
    return next(iter(_known_uploads(origin=origin)), None)


def uploaded_report_named_in(text: str, *, origin: str | None = None) -> UploadedReport | None:
    """The report whose number the person sees in the message. Removing the number detaches it."""
    return next((report for report in _known_uploads(origin=origin) if report.is_named_in(text)), None)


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


def upload_diagnostics_bundle(
    auth_token: str = "",
    *,
    bundle_path: str | Path | None = None,
    report_dir: str | Path | None = None,
    note: str = "",
    source: str = "desktop_manual",
    base_url: str | None = None,
    client_version: str = "",
    metadata: dict[str, Any] | None = None,
    timeout_seconds: int = 120,
) -> DiagnosticsUploadResult:
    """Send an explicitly selected report, optionally associated with an account.

    ``report_dir`` names the saved report inside the bundle. A report that this site has
    already accepted is not sent again: the result carries its known number.
    """
    token = str(auth_token or "").strip()

    resolved_bundle: Path | None = None
    status_code = 0
    if report_dir is not None:
        _saved_report_upload.acquire()
    try:
        resolved_base_url = _origin(base_url)
        known = None if report_dir is None else known_upload_result(report_dir, base_url=resolved_base_url)
        if known is not None:
            return known
        upload_url = get_diagnostics_upload_url(resolved_base_url)
        assert_supported_download_url(upload_url, label="Diagnostics URL")
        tls_policy = resolve_auth_tls_policy(resolved_base_url)
        resolved_bundle = (
            Path(bundle_path).expanduser().resolve()
            if bundle_path is not None
            else export_diagnostics_bundle()
        )
        if resolved_bundle is None or not resolved_bundle.is_file():
            raise ValueError("No diagnostics bundle available for upload")
        if resolved_bundle.suffix.lower() != ".zip":
            raise ValueError("Only ZIP diagnostics bundles are supported")
        with resolved_bundle.open("rb") as bundle_file:
            before = os.fstat(bundle_file.fileno())
            if not 0 < before.st_size <= MAX_BUNDLE_SIZE_BYTES:
                raise ValueError("Diagnostics bundle must be nonempty and no larger than 25 MB")
            # Requests buffers multipart files itself. Give it a bounded snapshot
            # so growth after stat cannot turn this into an unbounded read.
            bundle_bytes = bundle_file.read(before.st_size + 1)
            after = os.fstat(bundle_file.fileno())
            if len(bundle_bytes) != before.st_size or (
                before.st_size, before.st_mtime_ns
            ) != (after.st_size, after.st_mtime_ns):
                raise ValueError("Diagnostics bundle changed while reading")
        request_metadata = build_diagnostics_metadata()
        if metadata is not None:
            if not isinstance(metadata, dict):
                raise ValueError("Diagnostics metadata must be an object")
            request_metadata.update(metadata)
        data = {
            "source": str(source or "desktop_manual"),
            "note": str(note or "").strip(),
            "client_version": str(client_version or ""),
            "metadata": json.dumps(request_metadata, ensure_ascii=False, allow_nan=False),
        }
        with NoRedirectSession() as session:
            with session.post(
                upload_url,
                data=data,
                files={"bundle": (resolved_bundle.name, bundle_bytes, "application/zip")},
                headers={"Authorization": f"Token {token}"} if token else {},
                timeout=timeout_seconds,
                verify=tls_policy.verify_ssl,
                allow_redirects=False,
                stream=True,
            ) as response:
                status_code = response.status_code
                if 300 <= status_code < 400:
                    raise ValueError("Diagnostics upload redirects are not allowed")
                response_bytes = read_response_bytes(
                    response, max_bytes=MAX_RESPONSE_BYTES, label="Diagnostics response",
                )
        payload = json.loads(response_bytes)
        if not isinstance(payload, dict):
            raise ValueError("Server returned an invalid diagnostics response")
        if 200 <= status_code < 300:
            report_id = payload.get("report_id")
            if payload.get("ok") is not True or type(report_id) is not int or report_id <= 0:
                raise ValueError("Server did not confirm the diagnostics report")
            uploaded = UploadedReport(
                report_id, hashlib.sha256(bundle_bytes).hexdigest(),
                datetime.now(timezone.utc).isoformat(), resolved_base_url,
            )
            _remember_upload(uploaded, report_dir)
            return DiagnosticsUploadResult(
                True,
                str(payload.get("message") or "Diagnostics report uploaded"),
                status_code=status_code,
                report_id=report_id,
                bundle_path=resolved_bundle,
                response_payload=payload,
                uploaded=uploaded,
            )
        return DiagnosticsUploadResult(
            False,
            str(payload.get("error") or payload.get("detail") or f"Upload failed with status {status_code}"),
            status_code=status_code,
            bundle_path=resolved_bundle,
            response_payload=payload,
        )
    except (OSError, ValueError, TypeError, ServerClientError, requests.RequestException) as exc:
        logger.error("Diagnostics upload failed: %s", exc)
        return DiagnosticsUploadResult(
            False,
            f"Diagnostics upload failed: {exc}",
            status_code=status_code,
            bundle_path=resolved_bundle,
        )
    finally:
        if report_dir is not None:
            _saved_report_upload.release()
