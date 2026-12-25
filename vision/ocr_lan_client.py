"""Client of the LAN recognition server with the operator's fallback policy.

``LanRecognizer.recognize`` has the signature of a neural recognizer and returns
the same worker report. A request is never re-sent to the server. When the
server cannot answer, the explicit ``local`` policy runs the same recognition on
this computer (a pure read, safe to repeat) and says so in the report; the
``error`` policy raises. After a failure the server is skipped for a short time
so an unreachable PC does not add its connect timeout to every recognition.

The signed channel is the standalone ``screph_client.transport``; a program
without Screph uses ``screph_client.RecognitionClient`` instead of this class.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time

import numpy as np

from screph_client.contracts import (MAX_PIXELS, OCR_SCHEMA, RecognitionConfigurationError, RecognitionError)
from screph_client.transport import TRANSPORT_MARGIN_S, SignedChannel

from .ocr_lan_contracts import FALLBACKS

logger = logging.getLogger(__name__)
# After a failure the server is not tried again for this long.
RETRY_AFTER_S = 30.0


def expected_model_digests(backend):
    """Pinned SHA-256 of the two models this computer would load, when known."""
    from .ocr_neural import COMPONENT_ID, PROFILES, managed_asset_specs_for_component
    if backend not in PROFILES:
        return None
    specs = {spec.id: spec for spec in managed_asset_specs_for_component(COMPONENT_ID)}
    pair = [specs.get("rapidocr." + name) for name in PROFILES[backend][-2:]]
    if any(spec is None or not spec.is_pinned for spec in pair):
        return None
    return tuple(spec.sha256 for spec in pair)


class LanRecognizer:
    def __init__(self, host, port, key, *, fallback="local", clock=time.monotonic):
        if fallback not in FALLBACKS:
            raise RecognitionConfigurationError("Fallback must be one of: " + ", ".join(FALLBACKS))
        self._channel = SignedChannel(host, port, key, clock=clock)
        self.host, self.port, self.endpoint = self._channel.host, self._channel.port, self._channel.endpoint
        self.fallback, self.clock = fallback, clock
        self._skip_until = 0.0
        self._last_warning = 0.0

    def close(self):
        self._channel.close()

    def status(self, *, timeout_sec=5.0):
        value, _ = self._channel.request("/status", b"", timeout=timeout_sec)
        if value.get("schema") != OCR_SCHEMA:
            raise RecognitionError("Recognition server speaks another protocol")
        return value

    def _remote(self, image, backend, timeout_sec):
        body = np.ascontiguousarray(image).tobytes()
        shape = ",".join(str(n) for n in image.shape)
        value, _ = self._channel.request(
            "/recognize", body, shape=shape,
            headers={"X-OCR-Backend": backend, "X-OCR-Timeout": repr(float(timeout_sec))},
            timeout=timeout_sec + TRANSPORT_MARGIN_S)
        report = value.get("report")
        if value.get("schema") != OCR_SCHEMA or type(report) is not dict or type(report.get("lines")) is not list:
            raise RecognitionError("Recognition server returned an invalid report")
        expected = expected_model_digests(backend)
        served = [row.get("sha256") for row in report.get("model_assets") or [] if type(row) is dict]
        if expected is not None and tuple(served) != expected:
            raise RecognitionError("Recognition server uses other model files than this computer pins")
        report["recognition_host"] = self.endpoint
        report["remote_server_ms"] = value.get("server_ms")
        return report

    def recognize(self, image, *, backend, command=None, timeout_sec=30.0, execution=None, local=None):
        """Recognize on the server; ``local`` is this computer's recognizer.

        ``execution`` describes this computer and is used only by ``local``:
        the server runs the model with its own threads and device.
        """
        if (not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim not in (2, 3)
                or not 0 < image.size <= MAX_PIXELS):
            raise ValueError("OCR requires a nonempty uint8 image within its bound")
        reason = None
        if self.clock() < self._skip_until:
            reason = "server skipped after a recent failure"
        else:
            try:
                return self._remote(image, backend, float(timeout_sec))
            except RecognitionError as error:
                reason = f"{type(error).__name__}: {error}"[:300]
                self._skip_until = self.clock() + RETRY_AFTER_S
        if self.fallback != "local" or local is None:
            raise RecognitionError(f"Recognition server {self.endpoint} is unavailable: {reason}")
        if self.clock() - self._last_warning >= RETRY_AFTER_S or self._last_warning == 0.0:
            self._last_warning = self.clock()
            logger.warning("Recognition server %s is unavailable (%s); recognizing on this computer",
                           self.endpoint, reason)
        report = dict(local(image, backend=backend, command=command, timeout_sec=timeout_sec,
                            execution=execution))
        report["recognition_host"] = "local"
        report["remote_fallback"] = reason
        return report


_CACHE = {}
_CACHE_LOCK = threading.Lock()


def lan_recognizer(host, port, key, *, fallback):
    """One recognizer per endpoint and policy: keeps its connection and backoff."""
    identity = (str(host), port, fallback, hashlib.sha256(bytes(key)).hexdigest())
    with _CACHE_LOCK:
        recognizer = _CACHE.get(identity)
        if recognizer is None:
            for stale in _CACHE.values():
                stale.close()
            _CACHE.clear()
            recognizer = _CACHE[identity] = LanRecognizer(host, port, key, fallback=fallback)
        return recognizer


def main(argv=None):
    """``python -m vision.ocr_lan_client HOST PORT``: one status line as JSON."""
    import sys
    from .ocr_lan_contracts import read_shared_key

    args = sys.argv[1:] if argv is None else argv
    try:
        recognizer = LanRecognizer(args[0], int(args[1]), read_shared_key(), fallback="error")
        started = time.perf_counter()
        status = recognizer.status()
        status["round_trip_ms"] = round((time.perf_counter() - started) * 1000, 1)
        recognition = status.get("recognition") if type(status.get("recognition")) is dict else {}
        print(json.dumps({"ok": True, "projects": [row.get("name") for row in recognition.get("projects") or []],
                          **{k: status.get(k) for k in ("backends", "threads", "device", "round_trip_ms")}}))
    except (RecognitionError, RecognitionConfigurationError, OSError, ValueError, IndexError) as error:
        print(json.dumps({"ok": False, "error": f"{type(error).__name__}: {error}"[:300]}))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
