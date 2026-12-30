"""Client of the LAN recognition server (ADR-044).

``RecognitionClient`` asks one Screph PC of the local network to evaluate
saved markup bindings, explicit CV methods, template matching and text
recipes on pixels this computer captured. The computer that runs it needs no
Screph: only this package and numpy.

There is no local executor behind this client. A server that does not answer
raises ``RecognitionUnavailable``; after such a failure the server is not
asked again for ``RETRY_AFTER_S`` so that an unreachable PC does not add its
connect timeout to every observation. Only a confirmed frame cache miss
allows a reference to be replaced with a full upload.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import hashlib
import json
import os
import threading
import time
import uuid
import weakref

import numpy as np

from . import framing
from .contracts import (DEFAULT_FRAME_MODE, FRAME_MODES, MAX_JOBS, MAX_PREPARE_TIMEOUT_S, MAX_TIMEOUT_S,
                        MIN_TIMEOUT_S, OCR_SCHEMA, RECOGNITION_SCHEMA, ProjectChanged, RecognitionError,
                        RecognitionUnavailable, observation_frame_id, project_name, valid_frame_id,
                        valid_frame_shape, valid_sha256)
from .framing import decode_arrays, encode_arrays, encodings, frame_digest, pack_parts
from .transport import TRANSPORT_MARGIN_S, SignedChannel

# After a transport failure the server is not tried again for this long.
RETRY_AFTER_S = 30.0
# Keep a confirmed service ID or content digest for this long (the
# server holds it 30 s after its last use) and for at most this many frames.
FRAME_REUSE_S = 20.0
MAX_REUSED_FRAMES = 4
ARRAY_KEY = "$array"
# How an explicit call carries a reference image (Screph ``screen_selector.cv.reference_assets``):
# the reference parameter names a URI with this prefix, its pixels travel under this key.
REFERENCE_PREFIX = "screph-cv-reference:"
REFERENCE_PIXELS_KEY = "_screph_reference_images"


def _tracked_crop(jobs, shape, percent):
    """Send only a small, isolated tracking patch if the server has no full frame."""
    if not percent or len(jobs) != 1 or not isinstance(jobs[0], dict) or not jobs[0].get("track_id"):
        return None
    crop = jobs[0].get("crop")
    if (not isinstance(crop, (list, tuple)) or len(crop) != 4
            or any(type(n) is not int for n in crop)):
        return None
    x, y, right, bottom = crop
    height, width = shape[:2]
    if (0 <= x < right <= width and 0 <= y < bottom <= height
            and (right - x) * (bottom - y) * 100 <= width * height * percent):
        return crop
    return None


def with_reference_pixels(params, pixels, *, parameter="template_path", name="sent") -> dict:
    """``params`` of an explicit call whose reference image is ``pixels``.

    ``parameter`` is ``template_path`` (Template-Match) or ``reference_path`` (the
    reference methods). The array travels with the request and the method reads it
    from the parameters, in this process as on the recognition server, which never
    opens a file a client names. ``name`` distinguishes several references of one call.
    """
    if not isinstance(pixels, np.ndarray) or pixels.dtype != np.uint8 or pixels.ndim not in (2, 3):
        raise ValueError("A reference image is a uint8 BGR or gray array")
    uri = REFERENCE_PREFIX + str(name)
    result = dict(params)
    images = dict(result.get(REFERENCE_PIXELS_KEY) or {})
    images[uri] = np.ascontiguousarray(pixels)
    result[parameter] = uri
    result[REFERENCE_PIXELS_KEY] = images
    return result


@dataclass(frozen=True)
class ProjectSnapshot:
    """One revision of a published markup project as the server holds it."""
    name: str
    sha256: str
    document: bytes = field(repr=False)
    timeline_sources: tuple = ()
    prepared: tuple = ()

    def json(self) -> dict:
        return json.loads(self.document.decode("utf-8-sig"))


def _timeout(value, upper=MAX_TIMEOUT_S) -> float:
    value = float(value)
    if not MIN_TIMEOUT_S <= value <= upper:
        raise ValueError(f"Timeout must be within {MIN_TIMEOUT_S:g}..{upper:g} s")
    return value


def _lift_arrays(value, arrays):
    """Replace arrays inside JSON-like parameters by ``{"$array": index}``."""
    if isinstance(value, np.ndarray):
        arrays.append(value)
        return {ARRAY_KEY: len(arrays) - 1}
    if isinstance(value, dict):
        return {str(key): _lift_arrays(item, arrays) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_lift_arrays(item, arrays) for item in value]
    if isinstance(value, np.generic):
        return value.item()
    return value


@dataclass(frozen=True, slots=True)
class _Held:
    confirmed: float
    identity: str
    owner: weakref.ReferenceType | None


class RecognitionClient:
    """One CV session with either server-issued frame IDs or verified pixel digests."""

    def __init__(self, host, port, key, *, frame_encoding="raw", frame_mode=DEFAULT_FRAME_MODE,
                 clock=time.monotonic, channel=None):
        if frame_mode not in FRAME_MODES:
            raise ValueError("frame_mode must be fast or verified")
        self._frame_mode = frame_mode
        if frame_encoding not in ("raw", "zstd"):
            raise ValueError("frame_encoding must be raw or zstd")
        self._cv_session = uuid.uuid4().hex
        self._channel = channel if channel is not None else SignedChannel(host, port, key, clock=clock)
        self.endpoint = self._channel.endpoint
        self.frame_encoding = frame_encoding
        self.clock = clock
        self._skip_until = 0.0
        self._skip_reason = ""
        self._server_encodings = None
        self._tracked_crop_percent = 0  # Enabled by the service during project preparation.
        self._held_frames: OrderedDict[tuple, _Held] = OrderedDict()
        self._held_lock = threading.Lock()
        # Project name -> (SHA-256, bytes) of the last document received: preparing further
        # elements of that revision does not download it again.
        self._documents: dict[str, tuple[str, bytes]] = {}
        # Timing of the last answered request, in milliseconds.
        self.last_timing = {}

    @property
    def frame_mode(self):
        return self._frame_mode

    def close(self):
        self._channel.close()
        with self._held_lock:
            self._held_frames.clear()

    # --- transport ---------------------------------------------------------
    def _encoding(self):
        if self.frame_encoding == "raw":
            return "raw"
        if "zstd" not in encodings():
            raise RecognitionError("frame_encoding zstd needs the zstandard module on this computer")
        if self._server_encodings is None:
            self.status()
        if "zstd" not in (self._server_encodings or ()):
            raise RecognitionError(f"Recognition server {self.endpoint} does not read zstd frames")
        return "zstd"

    def _ask(self, path, head, arrays=(), *, timeout):
        if self.clock() < self._skip_until:
            raise RecognitionUnavailable(
                f"Recognition server {self.endpoint} is skipped after a recent failure: {self._skip_reason}")
        try:
            # The first zstd frame asks the server for its encodings: that failure starts the pause too.
            encoding = self._encoding() if arrays else "raw"
            descriptors, payload = encode_arrays(list(arrays), encoding=encoding)
            if path in ("/evaluate", "/match", "/explicit", "/text"):
                head = dict(head, cv_session=self._cv_session, cv_pid=os.getpid())
            body = pack_parts(dict(head, schema=RECOGNITION_SCHEMA, arrays=descriptors, timeout_s=timeout), payload)
            if (path == "/evaluate" and head.get("frame_mode") == "verified"
                    and encoding == "raw" and len(arrays) == 1 and isinstance(body, framing.Parts)):
                body.reuse_frame_digest(arrays[0])
            started = time.perf_counter()
            value, reply_payload = self._channel.request(path, body, timeout=timeout + TRANSPORT_MARGIN_S)
        except RecognitionUnavailable as error:
            self._skip_until = self.clock() + RETRY_AFTER_S
            self._skip_reason = str(error)[:200]
            raise
        except RecognitionError as error:
            if error.status == 409:
                raise ProjectChanged(str(error), status=409, payload=error.payload) from None
            raise
        total_ms = (time.perf_counter() - started) * 1000
        if value.get("schema") != RECOGNITION_SCHEMA:
            raise RecognitionError("Recognition server speaks another protocol")
        queue_ms, server_ms = value.get("queue_ms") or 0.0, value.get("server_ms") or 0.0
        self.last_timing = dict(path=path, total_ms=total_ms, queue_ms=queue_ms, server_ms=server_ms,
                                transport_ms=max(0.0, total_ms - queue_ms - server_ms),
                                request_bytes=len(body))
        for key in ("request_id", "state_wait_ms", "prepare_wait_ms", "worker_wait_ms", "cache_hit"):
            if key in value:
                self.last_timing[key] = value[key]
        return value, reply_payload

    # --- routes ------------------------------------------------------------
    def status(self, *, timeout_sec=5.0) -> dict:
        """Text backends, published projects and frame encodings of the server."""
        value, _ = self._channel.request("/status", b"", timeout=_timeout(timeout_sec))
        if value.get("schema") != OCR_SCHEMA:
            raise RecognitionError("Recognition server speaks another protocol")
        recognition = value.get("recognition")
        self._server_encodings = tuple(recognition.get("encodings") or ()) if type(recognition) is dict else ()
        return value

    def project(self, name, *, prepare=(), revision=None, timeout_sec=600.0) -> ProjectSnapshot:
        """The current revision of a published project, or ``revision`` while the server holds it.

        ``prepare`` lists element ids whose saved bindings the server prepares
        before it answers. A program pins ``revision`` to prepare further
        elements of the document it started with; ``ProjectChanged`` means the
        server no longer holds it.
        """
        prepare = [str(item) for item in prepare]
        head = dict(project=project_name(name), prepare=prepare)
        if revision is not None:
            head["project_sha256"] = str(revision)
        known = self._documents.get(head["project"])
        if known is not None:
            # The server sends the document only when its revision differs from this one.
            head["known_sha256"] = known[0]
        value, payload = self._ask("/project", head, timeout=_timeout(timeout_sec, MAX_PREPARE_TIMEOUT_S))
        digest = value.get("project_sha256")
        if type(digest) is not str:
            raise RecognitionError("Recognition server sent no project revision")
        if value.get("document_omitted") is True:
            if known is None or known[0] != digest:
                raise RecognitionError("Recognition server omitted a document this client does not hold")
            document = known[1]
        else:
            document = bytes(payload)
            if hashlib.sha256(document).hexdigest() != digest:
                raise RecognitionError("Recognition server sent a document that differs from its revision")
        percent = value.get("tracked_crop_percent", 0)
        if type(percent) is not int or not 0 <= percent <= 100:
            raise RecognitionError("Invalid tracked crop policy")
        self._tracked_crop_percent = percent
        self._documents[head["project"]] = (digest, document)
        return ProjectSnapshot(name=name, sha256=digest, document=document,
                               timeline_sources=tuple(value.get("timeline_sources") or ()),
                               prepared=tuple(value.get("prepared") or ()))

    def evaluate(self, name, revision, frame, jobs, *, timeout_sec=30.0) -> list[dict]:
        """Saved bindings of ``jobs`` on one frame: an observation or ``{"error"}`` per job.

        A job is ``{"subject_id", "crop": [x1, y1, x2, y2] | None,
        "search_hint": {"point": [x, y], "region": [x1, y1, x2, y2]} | None}``;
        ``crop`` selects the pixels of ``frame`` the binding is evaluated on.
        For one previously located template, pass ``track_id`` (a UUID hex string
        per source generation). A matching patch may return just that placement.
        Omit it for exhaustive searches, uniqueness checks and source preflight.
        For one small tracked crop, an available full-frame reference takes priority.
        Otherwise only that crop travels and its ID identifies the uploaded pixels.
        In fast mode reusing the same frozen ndarray permits a reference by service ID.
        Writable arrays are independent uploads. Verified mode identifies pixels by SHA-256.
        ``ProjectChanged`` means the server no longer holds ``revision``.
        """
        jobs = list(jobs)
        if not 1 <= len(jobs) <= MAX_JOBS:
            raise ValueError(f"1..{MAX_JOBS} jobs per frame")
        timeout = _timeout(timeout_sec)
        if not isinstance(frame, np.ndarray) or frame.dtype != np.uint8 or not valid_frame_shape(frame.shape):
            raise ValueError("frame_requires_bgr_or_gray_uint8")
        framing.require_frame_valid(frame)
        head = dict(project=project_name(name), project_sha256=str(revision), jobs=jobs,
                    frame_shape=frame.shape, frame_mode=self.frame_mode)
        fast = self.frame_mode == "fast"
        if fast:
            # Never keep a borrowed frame alive. A reused object address is not proof of identity.
            key = ((id(frame), frame.shape, frame.strides, frame.ctypes.data)
                   if framing.frozen_array(frame) else None)
        else:
            head["frame_sha256"] = frame_digest(frame)
            key = (frame.shape, head["frame_sha256"])
        with self._held_lock:
            held = self._held_frames.get(key)
        value = None
        if (held is not None and self.clock() - held.confirmed < FRAME_REUSE_S
                and (not fast or held.owner() is frame)):
            reference = dict(head, frame_id=held.identity) if fast else head
            try:
                value, _ = self._ask("/evaluate", reference, timeout=timeout)
            except RecognitionError as error:
                if isinstance(error, RecognitionUnavailable) or error.status != 410 or error.code != "frame_not_held":
                    raise
                with self._held_lock:
                    if self._held_frames.get(key) is held:
                        del self._held_frames[key]
        if value is None:
            framing.require_frame_valid(frame)
            upload = frame
            crop = _tracked_crop(jobs, frame.shape, self._tracked_crop_percent)
            if crop is not None:
                x, y, right, bottom = crop
                upload = np.ascontiguousarray(frame[y:bottom, x:right])
                jobs = [dict(jobs[0], crop=None)]
                head.update(jobs=jobs, frame_shape=upload.shape,
                            track_window=[x, y, frame.shape[1], frame.shape[0]])
                if not fast:
                    head["frame_sha256"] = frame_digest(upload)
                key = None  # The patch's allocation must never stand in for the full input.
            value, _ = self._ask("/evaluate", dict(head, frame=0), [upload], timeout=timeout)
            held = None
        framing.require_frame_valid(frame)
        results = value.get("results")
        if type(results) is not list or len(results) != len(jobs) or any(type(row) is not dict for row in results):
            raise RecognitionError("Recognition server returned an invalid result list")
        if fast:
            identity = value.get("frame_id")
            if not valid_frame_id(identity) or (held is not None and identity != held.identity):
                raise RecognitionError("Recognition server returned an invalid frame ID")
        else:
            if "frame_id" in value:
                raise RecognitionError("Recognition server returned an unexpected frame ID")
            identity = head["frame_sha256"]
        for row, job in zip(results, jobs):
            if "error" in row:
                continue
            crop = job.get("crop")
            if fast:
                if "frame_sha256" in row or row.get("frame_id") != observation_frame_id(identity, crop):
                    raise RecognitionError("Recognition server returned an invalid frame ID")
            else:
                digest = row.get("frame_sha256")
                if ("frame_id" in row or not valid_sha256(digest)
                        or (crop is None and digest != identity)):
                    raise RecognitionError("Recognition server returned an invalid frame SHA-256")
        if value.get("frame_held") is True and key is not None:
            with self._held_lock:
                self._held_frames[key] = _Held(self.clock(), identity, weakref.ref(frame) if fast else None)
                self._held_frames.move_to_end(key)
                while len(self._held_frames) > MAX_REUSED_FRAMES:
                    self._held_frames.popitem(last=False)
        return results

    def evaluate_source_frame(self, name, revision, source_frame_ref, subject_ids, *, timeout_sec=60.0) -> list[dict]:
        """Saved bindings on a source image the published project holds: a preflight on the
        frame the markup was authored on. The image stays on the server; ``source_frame_ref``
        names it as the project document does. One observation or ``{"error"}`` per element.
        """
        subjects = [str(item) for item in subject_ids]
        if not 1 <= len(subjects) <= MAX_JOBS:
            raise ValueError(f"1..{MAX_JOBS} elements per source frame")
        value, _ = self._ask("/evaluate", dict(project=project_name(name), project_sha256=str(revision),
                                               source_frame_ref=dict(source_frame_ref),
                                               jobs=[{"subject_id": subject} for subject in subjects]),
                             timeout=_timeout(timeout_sec))
        results = value.get("results")
        if (type(results) is not list or len(results) != len(subjects)
                or any(type(row) is not dict for row in results)):
            raise RecognitionError("Recognition server returned an invalid result list")
        return results

    def explicit(self, image, *, mode, params=None, cv_app_mode="general", input_identity=None,
                 want_mask=False, timeout_sec=30.0) -> dict:
        """One stock CV method with explicit parameters on ``image``.

        Arrays inside ``params`` (template pixels) travel with the request.
        The reply holds ``status``, ``issues``, ``detections``, ``values``,
        ``metrics``, ``text``, ``source_identity``, ``spatial`` and, when
        ``want_mask`` is set, ``mask`` as an array (None when the method made none).
        """
        arrays = [image]
        lifted = _lift_arrays(dict(params or {}), arrays)
        value, payload = self._ask("/explicit", dict(image=0, mode=str(mode), cv_app_mode=str(cv_app_mode),
                                                     params=lifted, input_identity=input_identity,
                                                     want_mask=bool(want_mask)),
                                   arrays, timeout=_timeout(timeout_sec))
        result = value.get("result")
        if type(result) is not dict:
            raise RecognitionError("Recognition server returned an invalid result")
        if want_mask:
            masks = decode_arrays(value.get("reply_arrays") or [], payload)
            result["mask"] = masks[0] if masks else None
        return result

    def match_template(self, image, template, *, threshold=.92, top_k=20, nms_iou=.25, timeout_sec=30.0) -> dict:
        """Exact-scale template matching: ``{"matches": [{"rect", "score"}], "best_score"}``."""
        value, _ = self._ask("/match", dict(image=0, template=1, threshold=float(threshold), top_k=int(top_k),
                                            nms_iou=float(nms_iou)), [image, template],
                             timeout=_timeout(timeout_sec))
        result = value.get("result")
        if type(result) is not dict or type(result.get("matches")) is not list:
            raise RecognitionError("Recognition server returned an invalid result")
        return result

    def read_text(self, image, *, backend, language="eng", scale=2, preprocess="none", conf_min=40,
                  timeout_sec=30.0, use_cache=True) -> dict:
        """Read a text field. For model warm-up pass use_cache=False to exercise the worker."""
        value, _ = self._ask("/text", dict(image=0, backend=str(backend), language=str(language), scale=int(scale),
                                           preprocess=str(preprocess), conf_min=int(conf_min), use_cache=use_cache), [image],
                             timeout=_timeout(timeout_sec))
        metrics = value.get("metrics")
        if type(metrics) is not dict:
            raise RecognitionError("Recognition server returned invalid text metrics")
        return metrics


_CACHE = {}
_CACHE_LOCK = threading.Lock()


def recognition_client(host, port, key, *, frame_encoding="raw", frame_mode=DEFAULT_FRAME_MODE) -> RecognitionClient:
    """Keep each frame mode's session and connection for the selected endpoint."""
    if frame_mode not in FRAME_MODES:
        raise ValueError("frame_mode must be fast or verified")
    endpoint = (str(host), port, frame_encoding, hashlib.sha256(bytes(key)).hexdigest())
    identity = (endpoint, frame_mode)
    with _CACHE_LOCK:
        client = _CACHE.get(identity)
        if client is None:
            client = RecognitionClient(host, port, key, frame_encoding=frame_encoding, frame_mode=frame_mode)
            for cached in list(_CACHE):
                if cached[0] != endpoint:
                    _CACHE.pop(cached).close()
            _CACHE[identity] = client
        return client
