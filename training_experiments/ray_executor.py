"""Ray Jobs control-plane adapter with no dependency on the ``ray`` package."""

from __future__ import annotations

from dataclasses import dataclass
from ipaddress import ip_address
import json
from pathlib import Path
from typing import Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

RAY_TERMINAL_STATUSES = frozenset({"SUCCEEDED", "STOPPED", "FAILED"})
RAY_ACTIVE_STATUSES = frozenset({"PENDING", "RUNNING"})


class RayExecutorError(RuntimeError):
    pass


class RayJobNotFoundError(RayExecutorError):
    pass


@dataclass(frozen=True, slots=True)
class RayJobInfo:
    submission_id: str
    status: str
    message: str
    metadata: tuple[tuple[str, str], ...]

    @property
    def is_terminal(self) -> bool:
        return self.status in RAY_TERMINAL_STATUSES


class _NoDashboardRedirects(HTTPRedirectHandler):
    """Only the configured dashboard may receive a token or job submission."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class RayJobsClient:
    """Small official REST API client suitable for the base GUI runtime."""

    def __init__(
        self,
        dashboard_url: str,
        *,
        timeout_seconds: float = 10.0,
        auth_token_path: str = "",
    ) -> None:
        split = urlsplit(str(dashboard_url).strip())
        if split.scheme not in {"http", "https"} or not split.netloc:
            raise ValueError("Ray dashboard URL must be an absolute HTTP(S) URL")
        if split.username is not None or split.password is not None:
            raise ValueError(
                "Credentials must not be embedded in the Ray dashboard URL"
            )
        if split.scheme == "http" and not _is_loopback_host(split.hostname):
            raise ValueError(
                "Remote Ray dashboard URLs require HTTPS or a local tunnel"
            )
        self._base_url = urlunsplit(
            (split.scheme, split.netloc, split.path.rstrip("/"), "", "")
        )
        self._timeout_seconds = float(timeout_seconds)
        if not 0.1 <= self._timeout_seconds <= 120.0:
            raise ValueError("Ray request timeout must be in 0.1..120 seconds")
        self._authorization = _read_bearer_token(auth_token_path)
        self._opener = build_opener(_NoDashboardRedirects())

    def version(self) -> dict[str, object]:
        payload = self._request_json("GET", "/api/version")
        if not isinstance(payload, dict):
            raise RayExecutorError("Ray version response is invalid")
        return payload

    def submit_job(
        self,
        *,
        submission_id: str,
        entrypoint: str,
        metadata: Mapping[str, str],
        runtime_env: Mapping[str, object] | None = None,
    ) -> str:
        _validate_submission_id(submission_id)
        if not str(entrypoint).strip():
            raise ValueError("Ray job entrypoint is required")
        normalized_metadata = {str(key): str(value) for key, value in metadata.items()}
        existing = self.get_job_info(submission_id, missing_ok=True)
        if existing is not None:
            existing_metadata = dict(existing.metadata)
            if any(
                existing_metadata.get(key) != value
                for key, value in normalized_metadata.items()
            ):
                raise RayExecutorError(
                    "Ray submission ID already belongs to a different training job"
                )
            return submission_id
        response = self._request_json(
            "POST",
            "/api/jobs/",
            {
                "submission_id": submission_id,
                "entrypoint": str(entrypoint),
                "metadata": normalized_metadata,
                "runtime_env": dict(runtime_env or {}),
            },
        )
        if not isinstance(response, Mapping):
            raise RayExecutorError("Ray submit response is invalid")
        returned = response.get("submission_id") or response.get("job_id")
        if returned != submission_id:
            raise RayExecutorError("Ray returned a different submission identity")
        return submission_id

    def get_job_info(
        self,
        submission_id: str,
        *,
        missing_ok: bool = False,
    ) -> RayJobInfo | None:
        _validate_submission_id(submission_id)
        try:
            response = self._request_json(
                "GET", f"/api/jobs/{quote(submission_id, safe='')}"
            )
        except RayJobNotFoundError:
            if missing_ok:
                return None
            raise
        if not isinstance(response, Mapping):
            raise RayExecutorError("Ray job response is invalid")
        returned = response.get("submission_id")
        status = str(response.get("status") or "")
        if returned != submission_id or status not in (
            RAY_ACTIVE_STATUSES | RAY_TERMINAL_STATUSES
        ):
            raise RayExecutorError("Ray job identity or status is invalid")
        metadata = response.get("metadata")
        if not isinstance(metadata, Mapping):
            metadata = {}
        return RayJobInfo(
            submission_id=submission_id,
            status=status,
            message=str(response.get("message") or ""),
            metadata=tuple(
                sorted((str(key), str(value)) for key, value in metadata.items())
            ),
        )

    def stop_job(self, submission_id: str) -> None:
        _validate_submission_id(submission_id)
        self._request_json(
            "POST",
            f"/api/jobs/{quote(submission_id, safe='')}/stop",
        )

    def get_job_logs(self, submission_id: str) -> str:
        """Return bounded Ray driver logs for terminal GUI diagnostics."""

        _validate_submission_id(submission_id)
        response = self._request_json(
            "GET",
            f"/api/jobs/{quote(submission_id, safe='')}/logs",
        )
        if not isinstance(response, Mapping) or type(response.get("logs")) is not str:
            raise RayExecutorError("Ray job logs response is invalid")
        return response["logs"]

    def _request_json(
        self,
        method: str,
        path: str,
        body: Mapping[str, object] | None = None,
    ) -> object:
        data = None
        headers = {"Accept": "application/json"}
        if self._authorization:
            headers["Authorization"] = self._authorization
        if body is not None:
            data = json.dumps(
                body,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(
            self._base_url + path,
            data=data,
            headers=headers,
            method=method,
        )
        try:
            with self._opener.open(request, timeout=self._timeout_seconds) as response:
                payload = response.read(4 * 1024 * 1024 + 1)
        except HTTPError as error:
            detail = error.read(8192).decode("utf-8", errors="replace").strip()
            if error.code == 404:
                raise RayJobNotFoundError("Ray job was not found") from error
            raise RayExecutorError(
                f"Ray Jobs API returned HTTP {error.code}: {detail}"
            ) from error
        except (URLError, TimeoutError, OSError) as error:
            raise RayExecutorError(f"Ray Jobs API is unavailable: {error}") from error
        if len(payload) > 4 * 1024 * 1024:
            raise RayExecutorError("Ray Jobs API response is too large")
        try:
            return json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise RayExecutorError("Ray Jobs API returned invalid JSON") from error


def _validate_submission_id(value: str) -> str:
    normalized = str(value)
    if (
        not normalized
        or len(normalized) > 128
        or any(
            character
            not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
            for character in normalized
        )
    ):
        raise ValueError("Ray submission_id is not portable")
    return normalized


def _read_bearer_token(path: str) -> str:
    normalized = str(path or "").strip()
    if not normalized:
        return ""
    token_path = Path(normalized).expanduser()
    if not token_path.is_absolute():
        raise ValueError("Ray authentication token file must be absolute")
    payload = token_path.resolve(strict=True).read_bytes()
    if len(payload) > 16 * 1024:
        raise ValueError("Ray authentication token file is too large")
    try:
        token = payload.decode("utf-8").strip()
    except UnicodeDecodeError as error:
        raise ValueError("Ray authentication token file is not UTF-8") from error
    if not token or any(character.isspace() for character in token):
        raise ValueError("Ray authentication token file is invalid")
    return f"Bearer {token}"


def _is_loopback_host(hostname: str | None) -> bool:
    if not hostname:
        return False
    if hostname.casefold() == "localhost":
        return True
    try:
        return ip_address(hostname).is_loopback
    except ValueError:
        return False


__all__ = [
    "RAY_ACTIVE_STATUSES",
    "RAY_TERMINAL_STATUSES",
    "RayExecutorError",
    "RayJobInfo",
    "RayJobNotFoundError",
    "RayJobsClient",
]
