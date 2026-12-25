"""Bounded HTTPS transfer for explicitly requested pinned dependency payloads."""
from __future__ import annotations

import hashlib
import json
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class PinnedAcquisitionError(RuntimeError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def validate_url(url, hosts):
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.hostname not in hosts or parts.username
            or parts.password or parts.port not in (None, 443) or parts.fragment):
        raise PinnedAcquisitionError("acquisition_source_untrusted")


class _Redirects(HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts
        self.max_redirections = 4
        self.max_repeats = 2

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl, self.hosts)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def transfer(url, *, hosts, maximum, checkpoint, destination=None, size=None, sha256=None):
    """Stream under byte/time limits, checking cancellation before every read."""
    validate_url(url, hosts)
    checkpoint()
    opener = build_opener(_Redirects(hosts))
    deadline = time.monotonic() + 300
    chunks, count, digest = [], 0, hashlib.sha256()
    output = destination.open("xb") if destination is not None else None
    try:
        with opener.open(Request(url, headers={"User-Agent": "Screph-Pinned-Runtime/1"}), timeout=15) as response:
            validate_url(response.url, hosts)
            declared = response.headers.get("Content-Length")
            if declared is not None and (not declared.isdecimal() or int(declared) > maximum
                                          or (size is not None and int(declared) != size)):
                raise PinnedAcquisitionError("acquisition_size_mismatch")
            while True:
                checkpoint()
                if time.monotonic() > deadline:
                    raise PinnedAcquisitionError("acquisition_timeout")
                chunk = response.read(min(65536, maximum - count + 1))
                if not chunk:
                    break
                count += len(chunk)
                if count > maximum:
                    raise PinnedAcquisitionError("acquisition_size_limit")
                digest.update(chunk)
                if output is None:
                    chunks.append(chunk)
                else:
                    output.write(chunk)
        checkpoint()
        if size is not None and count != size:
            raise PinnedAcquisitionError("acquisition_size_mismatch")
        if sha256 is not None and digest.hexdigest() != sha256:
            raise PinnedAcquisitionError("acquisition_digest_mismatch")
        return b"".join(chunks) if output is None else None
    finally:
        if output is not None:
            output.close()


def fetch_metadata(url, *, checkpoint):
    raw = transfer(url, hosts=("pypi.org",), maximum=2 * 1024 * 1024,
                   checkpoint=checkpoint)
    try:
        result = json.loads(raw)
    except (ValueError, UnicodeError) as error:
        raise PinnedAcquisitionError("acquisition_metadata_invalid") from error
    if not isinstance(result, dict):
        raise PinnedAcquisitionError("acquisition_metadata_invalid")
    return result
