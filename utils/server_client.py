"""Shared server/client helpers for Screph update and dependency feeds."""

from __future__ import annotations

import json
import logging
import math
import os
from contextlib import contextmanager
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Mapping

import requests

logger = logging.getLogger(__name__)


ProgressCallback = Callable[[str, int, int], None]
CancellationCallback = Callable[[], bool]


class ServerClientError(RuntimeError):
    pass


def append_url_suffix(url: str, suffix: str) -> str:
    parsed = urllib.parse.urlsplit(str(url or ""))
    if not parsed.scheme:
        return str(url or "") + suffix
    return urllib.parse.urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path + suffix,
            parsed.query,
            parsed.fragment,
        )
    )


def sibling_url(url: str, filename: str) -> str:
    url = str(url or "")
    filename = str(filename or "").strip()
    if not filename:
        raise ServerClientError("Sibling URL filename is empty.")
    parsed = urllib.parse.urlsplit(url)
    if not parsed.scheme:
        return str(Path(url).parent / filename)
    directory = parsed.path.rsplit("/", 1)[0]
    path = f"{directory}/{filename}" if directory else filename
    return urllib.parse.urlunsplit(
        (parsed.scheme, parsed.netloc, path, parsed.query, parsed.fragment)
    )


def join_url_path(base_url: str, *parts: str) -> str:
    base_url = str(base_url or "").strip()
    parsed = urllib.parse.urlsplit(base_url)
    path = parsed.path.rstrip("/")
    for part in parts:
        normalized = str(part or "").strip("/")
        if not normalized:
            continue
        path = f"{path}/{urllib.parse.quote(normalized)}" if path else normalized
    if not parsed.scheme:
        return path
    return urllib.parse.urlunsplit(
        (parsed.scheme, parsed.netloc, path, parsed.query, parsed.fragment)
    )


def assert_supported_download_url(
    url: str,
    *,
    allow_file_url: bool = False,
    label: str = "Download URL",
) -> None:
    try:
        parsed = urllib.parse.urlsplit(str(url or ""))
    except ValueError as exc:
        raise ServerClientError(f"{label} is invalid: {exc}") from exc
    scheme = parsed.scheme.lower()
    if scheme == "https":
        if not parsed.hostname:
            raise ServerClientError(f"{label} host is empty: {url}")
        if parsed.username is not None or parsed.password is not None:
            raise ServerClientError(f"{label} must not contain URL credentials")
        try:
            parsed.port
        except ValueError as exc:
            raise ServerClientError(f"{label} has an invalid port") from exc
        return
    if scheme == "file" and allow_file_url:
        return
    if scheme == "file":
        raise ServerClientError(
            f"{label} must use https://. Use file:// only for local/offline smoke."
        )
    raise ServerClientError(
        f"{label} must use https:// URLs; downloads require https:// transport: {url}"
    )


def assert_redirect_safe(
    original_url: str,
    final_url: str,
    *,
    allowed_redirect_hosts: tuple[str, ...] = (),
) -> None:
    original = urllib.parse.urlsplit(str(original_url or ""))
    final = urllib.parse.urlsplit(str(final_url or ""))
    if original.scheme.lower() != "https":
        return
    if final.scheme.lower() != "https":
        raise ServerClientError(
            f"Download redirected away from HTTPS: {original_url} -> {final_url}"
        )
    if (final.netloc.lower() != original.netloc.lower()
            and final.netloc.lower() not in allowed_redirect_hosts):
        raise ServerClientError(
            "Download redirected to a different host: "
            f"{original.netloc} -> {final.netloc}"
        )


def _file_url_path(url: str) -> Path:
    parsed = urllib.parse.urlsplit(str(url or ""))
    if parsed.netloc and parsed.netloc.lower() != "localhost":
        raise ServerClientError("File URLs must refer to the local computer")
    # url2pathname already decodes escapes; decoding twice changes literal % names.
    path_text = urllib.request.url2pathname(parsed.path)
    return Path(path_text)


class NoRedirectSession(requests.Session):
    """HTTP session whose caller owns redirect policy and response consumption."""

    def resolve_redirects(self, *_args, **_kwargs):
        # Session.send builds Response.next even with allow_redirects=False, and
        # the standard resolver consumes the whole redirect body in that path.
        return iter(())


@contextmanager
def _request_once(method: str, url: str, *, headers, timeout_sec: float):
    with NoRedirectSession() as session:
        with session.request(
            method, url, headers=headers, stream=True,
            timeout=timeout_sec, allow_redirects=False,
        ) as response:
            yield response


@contextmanager
def _open_response(
    url: str, *, timeout_sec: float, user_agent: str,
    method: str = "GET", allowed_redirect_hosts: tuple[str, ...] = (),
    cancellation_callback: CancellationCallback | None = None,
):
    headers = {"User-Agent": user_agent} if user_agent else None
    current_url = url
    for _hop in range(6):
        _raise_if_canceled(cancellation_callback)
        with _request_once(method, current_url, headers=headers, timeout_sec=timeout_sec) as response:
            assert_redirect_safe(url, response.url, allowed_redirect_hosts=allowed_redirect_hosts)
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("Location")
                if not location:
                    raise ServerClientError("Download redirect has no Location")
                next_url = urllib.parse.urljoin(current_url, location)
                assert_supported_download_url(next_url)
                assert_redirect_safe(url, next_url, allowed_redirect_hosts=allowed_redirect_hosts)
                current_url = next_url
                continue
            if 300 <= response.status_code < 400:
                raise ServerClientError(f"Unexpected download status: {response.status_code}")
            response.raise_for_status()
            yield response
            return
    raise ServerClientError("Download exceeded the redirect limit")


def _content_length(response) -> int | None:
    raw = response.headers.get("Content-Length")
    if raw is None:
        return None
    value = str(raw).strip()
    if not value or len(value) > 20 or not value.isascii() or not value.isdecimal():
        raise ServerClientError("Invalid Content-Length")
    return int(value)


def _check_transfer_options(*, timeout_sec: float, max_bytes: int | None, chunk_size: int) -> None:
    if type(timeout_sec) not in {int, float} or not math.isfinite(timeout_sec) or timeout_sec <= 0:
        raise ServerClientError("Download timeout must be finite and positive")
    if type(chunk_size) is not int or not 0 < chunk_size <= 16 * 1024 * 1024:
        raise ServerClientError("Download chunk size must be between 1 byte and 16 MiB")
    if max_bytes is not None and (type(max_bytes) is not int or max_bytes < 0):
        raise ServerClientError("Download size limit must be a non-negative integer")


def _check_received_length(response, received: int, expected: int | None) -> None:
    encoding = str(response.headers.get("Content-Encoding") or "").strip().lower()
    if expected is not None and encoding in {"", "identity"} and received != expected:
        raise ServerClientError(f"Incomplete download: expected {expected} bytes, received {received}")


def _raise_if_canceled(cancellation_callback: CancellationCallback | None) -> None:
    if cancellation_callback is not None and cancellation_callback():
        raise ServerClientError("Download was canceled.")


def read_response_bytes(
    response, *, max_bytes: int, label: str,
    cancellation_callback: CancellationCallback | None = None,
) -> bytes:
    """Read a streaming response within a decoded-byte budget; caller closes it."""
    if type(max_bytes) is not int or max_bytes < 0:
        raise ServerClientError("Response size limit must be a non-negative integer")
    content_length = _content_length(response)
    if content_length is not None and content_length > max_bytes:
        raise ServerClientError(f"{label} is too large: {content_length} bytes")
    chunks: list[bytes] = []
    bytes_read = 0
    for chunk in response.iter_content(chunk_size=64 * 1024):
        _raise_if_canceled(cancellation_callback)
        if not chunk:
            continue
        bytes_read += len(chunk)
        if bytes_read > max_bytes:
            raise ServerClientError(f"{label} exceeded maximum size: {max_bytes} bytes")
        chunks.append(chunk)
    _raise_if_canceled(cancellation_callback)
    _check_received_length(response, bytes_read, content_length)
    return b"".join(chunks)


def fetch_url_bytes(
    *,
    url: str,
    label: str,
    max_bytes: int,
    timeout_sec: float = 30.0,
    allow_file_url: bool = False,
    user_agent: str = "",
    cancellation_callback: CancellationCallback | None = None,
) -> bytes:
    if max_bytes is None:
        raise ServerClientError("Download size limit is required")
    _check_transfer_options(timeout_sec=timeout_sec, max_bytes=max_bytes, chunk_size=65536)
    assert_supported_download_url(url, allow_file_url=allow_file_url, label=label)
    _raise_if_canceled(cancellation_callback)
    parsed = urllib.parse.urlsplit(str(url or ""))
    if parsed.scheme.lower() == "file":
        source = _file_url_path(url)
        if not source.is_file():
            raise ServerClientError(f"{label} file URL target is missing: {source}")
        size = source.stat().st_size
        if size > max_bytes:
            raise ServerClientError(f"{label} is too large: {size} bytes")
        with source.open("rb") as handle:
            payload = handle.read(max_bytes + 1)
        _raise_if_canceled(cancellation_callback)
        if len(payload) > max_bytes:
            raise ServerClientError(f"{label} exceeded maximum size: {max_bytes} bytes")
        return payload

    try:
        with _open_response(
            url, timeout_sec=timeout_sec, user_agent=user_agent,
            cancellation_callback=cancellation_callback,
        ) as response:
            return read_response_bytes(
                response, max_bytes=max_bytes, label=label,
                cancellation_callback=cancellation_callback,
            )
    except ServerClientError:
        raise
    except requests.RequestException as exc:
        raise ServerClientError(str(exc)) from exc


def _write_download_chunks(
    chunks, *, destination: Path, label: str, expected_size: int | None,
    max_bytes: int | None, progress_callback: ProgressCallback | None,
    cancellation_callback: CancellationCallback | None,
    response=None,
) -> None:
    if expected_size is not None and max_bytes is not None and expected_size > max_bytes:
        raise ServerClientError(f"{label} is too large: {expected_size} bytes")
    created_identity = None
    try:
        with destination.open("xb") as target:
            identity = os.fstat(target.fileno())
            created_identity = (identity.st_dev, identity.st_ino)
            received = 0
            for chunk in chunks:
                _raise_if_canceled(cancellation_callback)
                if not chunk:
                    continue
                received += len(chunk)
                if max_bytes is not None and received > max_bytes:
                    raise ServerClientError(f"{label} exceeded maximum size: {max_bytes} bytes")
                target.write(chunk)
                if progress_callback is not None:
                    progress_callback(label, received, expected_size or 0)
            _raise_if_canceled(cancellation_callback)
            if response is not None:
                _check_received_length(response, received, expected_size)
            elif received != expected_size:
                raise ServerClientError(f"Local file changed during download: {label}")
            target.flush()
            os.fsync(target.fileno())
            if received == 0 and progress_callback is not None:
                progress_callback(label, 0, expected_size or 0)
    except BaseException:
        if created_identity is not None:
            try:
                current = destination.stat(follow_symlinks=False)
                if (current.st_dev, current.st_ino) == created_identity:
                    destination.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                logger.warning("Could not remove incomplete download: %s", destination, exc_info=True)
        raise


def download_url_to_file(
    *, url: str, destination: Path, label: str, timeout_sec: float = 60.0,
    allow_file_url: bool = False, allowed_redirect_hosts: tuple[str, ...] = (),
    user_agent: str = "", progress_callback: ProgressCallback | None = None,
    cancellation_callback: CancellationCallback | None = None,
    chunk_size: int = 1024 * 1024, max_bytes: int | None = None,
) -> None:
    _check_transfer_options(timeout_sec=timeout_sec, max_bytes=max_bytes, chunk_size=chunk_size)
    assert_supported_download_url(url, allow_file_url=allow_file_url, label=label)
    _raise_if_canceled(cancellation_callback)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    parsed = urllib.parse.urlsplit(url)
    try:
        if os.path.lexists(destination):
            raise ServerClientError(f"Download destination already exists: {destination}")
        if parsed.scheme.lower() == "file":
            source = _file_url_path(url)
            if not source.is_file():
                raise ServerClientError(f"{label} file URL target is missing: {source}")
            with source.open("rb") as stream:
                total = os.fstat(stream.fileno()).st_size
                limit = total if max_bytes is None else min(total, max_bytes)
                _write_download_chunks(
                    iter(lambda: stream.read(chunk_size), b""), destination=destination,
                    label=label, expected_size=total, max_bytes=limit,
                    progress_callback=progress_callback, cancellation_callback=cancellation_callback,
                )
            return
        with _open_response(
            url, timeout_sec=timeout_sec, user_agent=user_agent,
            allowed_redirect_hosts=allowed_redirect_hosts,
            cancellation_callback=cancellation_callback,
        ) as response:
            _write_download_chunks(
                response.iter_content(chunk_size=chunk_size), destination=destination,
                label=label, expected_size=_content_length(response), max_bytes=max_bytes,
                progress_callback=progress_callback, cancellation_callback=cancellation_callback,
                response=response,
            )
    except ServerClientError:
        raise
    except (requests.RequestException, OSError) as exc:
        raise ServerClientError(str(exc)) from exc


def content_length_report(
    *,
    url: str,
    allow_file_url: bool = False,
    timeout_sec: float = 30.0,
    user_agent: str = "",
) -> dict[str, object]:
    try:
        _check_transfer_options(timeout_sec=timeout_sec, max_bytes=None, chunk_size=1)
        assert_supported_download_url(
            url,
            allow_file_url=allow_file_url,
            label="Content-Length URL",
        )
        parsed = urllib.parse.urlsplit(str(url or ""))
        if parsed.scheme.lower() == "file":
            source = _file_url_path(url)
            if not source.is_file():
                raise ServerClientError(f"File URL target is missing: {source}")
            return {"available": True, "value": source.stat().st_size}
        with _open_response(url, method="HEAD", timeout_sec=timeout_sec, user_agent=user_agent) as response:
            length = _content_length(response)
            if length is None:
                return {"available": False, "error": "Content-Length is missing"}
            return {"available": True, "value": length}
    except Exception as exc:
        return {
            "available": False,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }


def read_json_object_from_bytes(
    *,
    payload_bytes: bytes,
    label: str,
) -> Mapping[str, Any]:
    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
    except Exception as exc:
        raise ServerClientError(f"{label} is invalid JSON: {exc}") from exc
    if not isinstance(payload, Mapping):
        raise ServerClientError(f"{label} root must be an object.")
    return payload
