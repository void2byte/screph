"""Recognition of published markup for clients of the LAN recognition server (ADR-044).

``ProjectRecognition`` holds frozen revisions of the markup projects this
computer publishes and evaluates, on pixels a client sent:

- saved bindings of named elements (``/evaluate``) through ``project_cv``, on the
  client's pixels or on a source image the published project itself holds
  (a client's preflight on the frame the markup was authored on);
- stock single methods with explicit parameters (``/explicit``), only the
  modes listed in ``EXPLICIT_MODES``;
- exact-scale template matching (``/match``);
- a text recipe (``/text``) through the text method of this computer.

A revision is a private copy of the project document: the published file may
be replaced while a client still runs on the revision it started with. Saved
Python steps are never executed for a network client. Nothing a client sent is
written to disk. A frame sent to ``/evaluate`` can be reused for
``FRAME_HOLD_S`` after its last use, by shape and either a server-issued ID
or a verified SHA-256 within one address and CV session. All sessions on one address share the same quota.
Other pixels live in memory for one request. Text results and explicitly
tracked template placements may retain digests and small results, never images.

The project lock covers revision and frame bookkeeping only. A bounded pool shares
independent CV jobs between callers. Each job keeps a local reference to its
frame, and the request pins the revision directory through the last running job.
A separate lock still bounds preparation of previously unseen subjects.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import threading
import time
import uuid

import numpy as np

from screph_client import framing
from screph_client.contracts import (DEFAULT_FRAME_MODE, FRAME_MODES, MAX_JOBS, MAX_PREPARE_TIMEOUT_S,
                                     MAX_PREPARED_SUBJECTS, MAX_TIMEOUT_S, MIN_TIMEOUT_S, RECOGNITION_SCHEMA,
                                     RecognitionError, observation_frame_id, project_name, valid_frame_id,
                                     valid_frame_shape, valid_sha256)
from screph_client.framing import decode_arrays, encode_arrays, encodings, unpack
from vision.ocr_lan_server import RouteRefusal

from .recognition_pool import DEFAULT_LANES, PoolStopped, RecognitionPool
from .recognition_reuse import ResultCache, reuse_options
from vision.cv_algorithms.template_tracking import TemplateTrack, pixel_digest

# Stock methods a client may run with its own parameters. Other modes, pipelines,
# graphs and Python steps are reachable only as bindings saved in a published project.
EXPLICIT_MODES = frozenset({"Template-Match", "GUI-Circular-Progress"})
MAX_REVISIONS = 4
MAX_SUBJECTS_PER_REVISION = 2048
MAX_TIMELINE_SOURCES = 50_000
MAX_SOURCE_IMAGE_BYTES = 32 * 1024 * 1024
ARRAY_KEY = "$array"
_READ_ATTEMPTS = 5
# Reusable frame limits per IP and across the server.
FRAME_HOLD_S = 30.0
MAX_HELD_FRAMES_PER_CLIENT = 8
MAX_HELD_FRAMES = 16


@dataclass(frozen=True, slots=True)
class _FrameKey:
    address: str
    session: str
    shape: tuple[int, ...]
    mode: str
    identity: str


class _SourceView:
    """``ProjectFileView``: the frozen document, artifacts of the published project.

    Only artifact references are resolved, and only inside the published
    project folder. Screph verifies each artifact against its content address,
    so a newer publication can only supply identical bytes or fail.
    """

    def __init__(self, snapshot, source_dir):
        self._snapshot = Path(snapshot).absolute()
        self._source_dir = Path(source_dir).absolute()

    @property
    def canonical_path(self):
        return self._snapshot

    def resolve_project_ref(self, ref):
        path = (self._source_dir / ref).resolve()
        if not path.is_relative_to(self._source_dir.resolve()):
            raise ValueError(f"Artifact reference leaves the published project: {ref!r}")
        return path


@dataclass
class _Revision:
    name: str
    sha256: str
    directory: Path | None
    path: Path
    view: _SourceView
    document: bytes
    timeline_sources: list
    source_stat: tuple
    prepared: dict = field(default_factory=dict)
    readers: int = 0
    used: float = 0.0
    sources: list | None = None  # source image rows of the document, parsed on first use


def _jsonable(value, depth=0):
    """A bounded JSON projection of a CV payload; arrays and unknown objects are dropped."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        number = float(value)
        return number if math.isfinite(number) else None
    if depth >= 12:
        return None
    if isinstance(value, dict):
        return {str(key): _jsonable(item, depth + 1) for key, item in list(value.items())[:512]}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item, depth + 1) for item in value[:4096]]
    if isinstance(value, np.ndarray):
        return _jsonable(value.tolist(), depth + 1) if value.size <= 64 else None
    return None


def _restore_arrays(value, arrays):
    if isinstance(value, dict):
        if set(value) == {ARRAY_KEY}:
            index = value[ARRAY_KEY]
            if type(index) is not int or not 0 <= index < len(arrays):
                raise RouteRefusal(400, "array_reference_invalid")
            return arrays[index]
        return {key: _restore_arrays(item, arrays) for key, item in value.items()}
    if isinstance(value, list):
        return [_restore_arrays(item, arrays) for item in value]
    return value


def _remove_dead_snapshots(root: Path) -> None:
    """Folders ``<pid>-<id>`` of server processes that no longer exist.

    Without psutil (a client's environment running a test server) the folders stay."""
    try:
        import psutil
    except ImportError:
        return
    for directory in sorted(root.glob("*-*")) if root.is_dir() else ():
        head = directory.name.split("-", 1)[0]
        if directory.is_dir() and head.isdigit() and int(head) != os.getpid() and not psutil.pid_exists(int(head)):
            shutil.rmtree(directory, ignore_errors=True)


class ProjectRecognition:
    def __init__(self, projects, snapshot_root, *, pinned_projects=None, text_recognizer=None, text_backends=(), clock=time.monotonic,
                 lifecycle="standalone", cv_lanes=DEFAULT_LANES, cv_max_lanes=None, on_wait=None,
                 reuse=None):
        """``projects``: published name -> project document path.

        For a read-only release pass snapshot_root=None and pinned_projects mapping
        every name to its expected SHA-256. The source is then the snapshot.

        ``text_recognizer`` is this computer's neural recognizer
        (``recognize(image, *, backend, command, timeout_sec, execution)``);
        without it ``/text`` is refused.
        """
        if lifecycle not in ("standalone", "desktop"):
            raise ValueError("Invalid recognition service lifecycle")
        self._lifecycle = lifecycle
        self._projects = {project_name(name): Path(path) for name, path in dict(projects).items()}
        self._root = None if snapshot_root is None else Path(snapshot_root)
        self._pins = dict(pinned_projects or {})
        if self._root is None:
            if (not self._pins or self._pins.keys() != self._projects.keys()
                    or not all(map(valid_sha256, self._pins.values()))):
                raise ValueError("Read-only projects require an exact digest for each name")
        elif pinned_projects is not None:
            raise ValueError("Choose either a mutable publication or a read-only release")
        self._text_recognizer, self._text_backends = text_recognizer, tuple(text_backends)
        self._clock = clock
        policy = self._policy = reuse_options(reuse)
        self._reuse = ResultCache(clock, policy["reuse_ttl_s"], capacity=policy["reuse_entries"],
                                  max_bytes=policy["reuse_mib"] << 20)
        self._cv = RecognitionPool(cv_lanes, max_lanes=cv_max_lanes, on_wait=on_wait)
        self._lock = threading.Lock()
        self._prepare_lock = threading.Lock()
        self._revisions: dict[str, dict[str, _Revision]] = {name: {} for name in self._projects}
        # Each entry holds [frame, last use], touched under the lock only.
        self._frames: OrderedDict[_FrameKey, list] = OrderedDict()
        self._frame_generation = uuid.uuid4().hex
        self._frame_number = 0
        self._closed = False
        if self._root is not None:
            _remove_dead_snapshots(self._root)

    # --- composition -------------------------------------------------------
    def routes(self):
        return {"/project": self._project, "/evaluate": self._evaluate, "/explicit": self._explicit,
                "/match": self._match, "/text": self._text}

    def status(self):
        """Published projects and what this computer can decode; no paths."""
        projects = []
        for name, source in self._projects.items():
            held = list(self._revisions[name].values())  # a request may add a revision meanwhile
            projects.append(dict(name=name, available=source.is_file(),
                                 revisions=[dict(project_sha256=rev.sha256, prepared=len(rev.prepared))
                                            for rev in held]))
        return dict(schema=RECOGNITION_SCHEMA, projects=projects, cv_workers=self._cv.status(),
                    encodings=list(encodings()),
                    explicit_modes=sorted(EXPLICIT_MODES), text=self._text_recognizer is not None,
                    frame_modes=list(FRAME_MODES), default_frame_mode=DEFAULT_FRAME_MODE,
                    frame_hold_s=FRAME_HOLD_S, lifecycle=self._lifecycle, reuse=dict(self._policy))

    def worker_snapshot(self):
        """Local service operator only. The signed LAN status keeps aggregate counts."""
        return self._cv.snapshot()

    def close(self):
        with self._lock:
            self._closed = True
        self._cv.close()
        with self._lock:
            for held in self._revisions.values():
                for revision in held.values():
                    if revision.directory is not None:
                        shutil.rmtree(revision.directory, ignore_errors=True)
                held.clear()
            self._frames.clear()
            self._reuse.close()

    # --- frames held between requests (called under the lock) ----------------
    def _expire_frames(self):
        now = self._clock()
        for key in [key for key, (_, used) in self._frames.items() if now - used >= FRAME_HOLD_S]:
            del self._frames[key]

    def _hold_frame(self, key, frame):
        self._expire_frames()
        self._frames[key] = [frame, self._clock()]
        self._frames.move_to_end(key)
        own = [item for item in self._frames if item.address == key.address]  # least recently used first
        for stale in own[:-MAX_HELD_FRAMES_PER_CLIENT]:
            del self._frames[stale]
        while len(self._frames) > MAX_HELD_FRAMES:
            self._frames.popitem(last=False)

    def _held_frame(self, key):
        self._expire_frames()
        entry = self._frames.get(key)
        if entry is None or not framing.frame_valid(entry[0]):
            self._frames.pop(key, None)
            raise RouteRefusal(410, "frame_not_held")
        entry[1] = self._clock()
        self._frames.move_to_end(key)
        return entry[0]

    # --- request plumbing --------------------------------------------------
    def _request(self, body, *, max_timeout=MAX_TIMEOUT_S):
        try:
            head, payload = unpack(body)
            if head.get("schema") != RECOGNITION_SCHEMA:
                raise RouteRefusal(400, "schema_unsupported")
            timeout = head.get("timeout_s")
            if type(timeout) not in (int, float) or not MIN_TIMEOUT_S <= timeout <= max_timeout:
                raise RouteRefusal(400, "timeout_out_of_range")
            arrays = decode_arrays(head.get("arrays") or [], payload)
        except RecognitionError as error:
            raise RouteRefusal(400, str(error)) from None
        return head, arrays, float(timeout)

    def _array(self, head, arrays, key):
        index = head.get(key)
        if type(index) is not int or not 0 <= index < len(arrays):
            raise RouteRefusal(400, f"{key}_array_required")
        return arrays[index]

    def _run(self, timeout, operation):
        """``operation(deadline)`` under the project state lock, within the request deadline."""
        queued = time.perf_counter()
        if not self._lock.acquire(timeout=timeout):
            raise RouteRefusal(503, "server_busy_beyond_deadline")
        try:
            if self._closed:
                raise RouteRefusal(503, "server_is_stopping")
            started = time.perf_counter()
            value, payload = operation(queued + timeout)
            value.update(schema=RECOGNITION_SCHEMA, queue_ms=(started - queued) * 1000,
                         server_ms=(time.perf_counter() - started) * 1000)
            return value, payload
        finally:
            self._lock.release()

    # --- revisions (called under the lock) ----------------------------------
    def _source(self, name):
        try:
            source = self._projects[project_name(name)]
        except (KeyError, ValueError):
            raise RouteRefusal(404, "project_not_published") from None
        return source

    def _current(self, name) -> _Revision:
        source = self._source(name)
        held = self._revisions[name]
        try:
            info = source.stat()
        except OSError:
            raise RouteRefusal(503, "project_file_unavailable") from None
        stat = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        for revision in held.values():
            if revision.source_stat == stat:
                revision.used = self._clock()
                return revision
        data = None
        for attempt in range(_READ_ATTEMPTS):  # the publisher may be replacing the file right now
            try:
                data = source.read_bytes()
                json.loads(data.decode("utf-8-sig"))
                break
            except (OSError, ValueError):
                data = None
                if attempt + 1 < _READ_ATTEMPTS:
                    time.sleep(0.5)
        if data is None:
            raise RouteRefusal(503, "project_file_unreadable")
        digest = hashlib.sha256(data).hexdigest()
        if self._pins and digest != self._pins[name]:
            raise RouteRefusal(409, "project_revision_not_held")
        revision = held.get(digest)
        if revision is not None:
            revision.source_stat, revision.used = stat, self._clock()
            return revision
        directory, snapshot = None, source
        if self._root is not None:
            directory = self._root / f"{os.getpid()}-{uuid.uuid4().hex[:12]}"
            directory.mkdir(parents=True)
            snapshot = directory / source.name
            snapshot.write_bytes(data)
        revision = _Revision(name=name, sha256=digest, directory=directory, path=snapshot,
                             view=_SourceView(snapshot, source.parent), document=data,
                             timeline_sources=self._timeline_sources(source), source_stat=stat,
                             used=self._clock())
        held[digest] = revision
        if self._pins:  # Only one digest can ever be admitted per name. No directory to evict.
            return revision
        while len(held) > MAX_REVISIONS:
            oldest = min((rev for rev in held.values() if rev is not revision and not rev.readers),
                         key=lambda rev: rev.used, default=None)
            if oldest is None:
                del held[digest]
                shutil.rmtree(directory, ignore_errors=True)
                raise RouteRefusal(503, "server_busy_beyond_deadline")
            shutil.rmtree(oldest.directory, ignore_errors=True)
            del held[oldest.sha256]
        return revision

    @staticmethod
    def _timeline_sources(source):
        """Frames the markup was authored on: ``asset@revision`` -> stored path of the frame."""
        state = source.with_name(source.stem + ".timeline-state.json")
        try:
            rows = json.loads(state.read_text(encoding="utf-8-sig")).get("sources", ())
        except (OSError, ValueError, AttributeError):
            return []
        result = []
        for row in rows[:MAX_TIMELINE_SOURCES] if isinstance(rows, list) else ():
            if isinstance(row, dict):
                result.append(dict(asset_id=str(row.get("asset_id") or ""),
                                   asset_revision_id=str(row.get("asset_revision_id") or ""),
                                   path=str(row.get("path") or "").replace("\\", "/")))
        return result

    def _held(self, name, digest) -> _Revision:
        self._source(name)
        if self._pins:
            if digest != self._pins[name]:
                raise RouteRefusal(409, "project_revision_not_held")
            return self._current(name)
        revision = self._revisions[name].get(digest) if isinstance(digest, str) else None
        if revision is None and valid_sha256(digest):
            # A restarted server holds nothing, yet the published file is usually still the
            # revision a running client pinned: read it again instead of stopping that client.
            try:
                current = self._current(name)
            except RouteRefusal:
                current = None
            if current is not None and current.sha256 == digest:
                revision = current
        if revision is None:
            raise RouteRefusal(409, "project_revision_not_held")
        revision.used = self._clock()
        return revision

    def _locked(self, deadline, function, waits=None):
        """``function()`` under the project state lock, waiting no longer than ``deadline``."""
        queued = time.perf_counter()
        if not self._lock.acquire(timeout=max(0.0, deadline - queued)):
            raise RouteRefusal(503, "server_busy_beyond_deadline")
        try:
            if waits is not None:
                waits["state"] += time.perf_counter() - queued
            if self._closed:
                raise RouteRefusal(503, "server_is_stopping")
            return function()
        finally:
            self._lock.release()

    def _build(self, revision, subjects, *, isolate):
        """Prepared executors for ``subjects``, built outside the project lock.

        With ``isolate`` a subject that cannot be prepared gets its own error (one
        job of ``/evaluate`` never fails the others); otherwise the request fails.
        """
        from .project_cv import ProjectCVError, prepare_project_cv

        built, errors = {}, {}

        def batch_of(batch):
            executor = prepare_project_cv(revision.path, batch, project_files=revision.view,
                                          persist_validation=revision.directory is not None)
            if executor.project_sha256 != revision.sha256:
                raise RouteRefusal(409, "project_revision_not_held")
            built.update({subject: executor for subject in batch})

        try:
            for start in range(0, len(subjects), MAX_PREPARED_SUBJECTS):
                batch = tuple(subjects[start:start + MAX_PREPARED_SUBJECTS])
                try:
                    batch_of(batch)
                except ProjectCVError as error:
                    if not isolate:
                        raise RouteRefusal(400, str(error), subjects=list(batch)[:16]) from None
                    for subject in batch:
                        try:
                            batch_of((subject,))
                        except ProjectCVError as single:
                            errors[subject] = str(single)
        except OSError:
            # The revision was dropped (newer publications, the server stopping) while it was prepared.
            raise RouteRefusal(409, "project_revision_not_held") from None
        return built, errors

    def _ensure_prepared(self, resolve, subjects, deadline, *, isolate, waits=None):
        """The revision ``resolve()`` names, with ``subjects`` prepared; preparation does not hold
        the project lock, so other clients' calls go on meanwhile. Returns (revision, errors)."""
        revision = self._locked(deadline, resolve, waits)
        wanted = sorted({subject for subject in subjects if subject not in revision.prepared})
        if not wanted:
            return revision, {}
        if len(revision.prepared) + len(wanted) > MAX_SUBJECTS_PER_REVISION:
            if not isolate:
                raise RouteRefusal(400, "prepared_subject_limit")
            return revision, {subject: "prepared_subject_limit" for subject in wanted}
        queued = time.perf_counter()
        if not self._prepare_lock.acquire(timeout=max(0.0, deadline - queued)):
            raise RouteRefusal(503, "server_busy_beyond_deadline")
        try:
            if waits is not None:
                waits["prepare"] += time.perf_counter() - queued
            # Another request may have prepared some of them while this one waited.
            built, errors = self._build(revision, [s for s in wanted if s not in revision.prepared],
                                        isolate=isolate)
        finally:
            self._prepare_lock.release()

        def install():
            if self._revisions[revision.name].get(revision.sha256) is not revision:
                raise RouteRefusal(409, "project_revision_not_held")
            if len(revision.prepared.keys() | built.keys()) > MAX_SUBJECTS_PER_REVISION:
                if not isolate:
                    raise RouteRefusal(400, "prepared_subject_limit")
                errors.update({s: "prepared_subject_limit" for s in built if s not in revision.prepared})
                return
            revision.prepared.update(built)

        if built:
            self._locked(deadline, install, waits)
        return revision, errors

    @staticmethod
    def _request_info(client, head):
        # A session partitions scheduling and frame reuse within the admitted address.
        # It is a label supplied by the client, never an authorization credential.
        session = head.get("cv_session")
        if (type(session) is not str or len(session) != 32
                or any(char not in "0123456789abcdef" for char in session)):
            raise RouteRefusal(400, "cv_session_invalid")
        pid = head.get("cv_pid")
        if pid is not None and (type(pid) is not int or not 1 <= pid < 2**32):
            raise RouteRefusal(400, "cv_pid_invalid")
        return dict(client=client, session=session, client_pid=pid,
                    request_id=uuid.uuid4().hex[:16])

    def _parallel(self, info, deadline, subjects, evaluate):
        try:
            return self._cv.evaluate(info, subjects, evaluate, deadline)
        except PoolStopped:
            raise RouteRefusal(503, "server_is_stopping") from None

    def _single(self, client, head, timeout, operation, label):
        before = time.perf_counter()
        deadline = before + timeout
        info = self._request_info(client, head)
        # Observe shutdown at admission, even for operations without a project.
        self._locked(deadline, lambda: None)
        admission_wait = time.perf_counter() - before
        rows, wait = self._parallel(info, deadline, [label], lambda _: operation(deadline))
        wait += admission_wait
        if isinstance(rows[0], dict):
            raise RouteRefusal(503, "server_busy_beyond_deadline")
        value, payload = rows[0]
        value.update(schema=RECOGNITION_SCHEMA, request_id=info["request_id"], queue_ms=wait * 1000,
                     state_wait_ms=admission_wait * 1000, worker_wait_ms=(wait - admission_wait) * 1000,
                     server_ms=max(0., time.perf_counter() - before - wait) * 1000)
        return value, payload

    # --- routes ------------------------------------------------------------
    def _project(self, body, client):
        head, _, timeout = self._request(body, max_timeout=MAX_PREPARE_TIMEOUT_S)
        prepare = head.get("prepare") or []
        if (type(prepare) is not list or len(prepare) > MAX_SUBJECTS_PER_REVISION
                or any(type(item) is not str or not item.strip() for item in prepare)):
            raise RouteRefusal(400, "prepare_list_invalid")

        pinned = head.get("project_sha256")
        known = head.get("known_sha256")
        if known is not None and not valid_sha256(known):
            raise RouteRefusal(400, "known_sha256_invalid")

        name = head.get("project")
        deadline = time.perf_counter() + timeout
        started = time.perf_counter()
        waits = dict(state=0., prepare=0.)
        # A running client prepares further elements on the revision it started with.
        revision, _ = self._ensure_prepared(
            (lambda: self._held(name, pinned)) if pinned is not None else (lambda: self._current(name)),
            prepare, deadline, isolate=False, waits=waits)
        prepare_ms = (time.perf_counter() - started) * 1000

        def operation(_deadline):
            value = dict(project=revision.name, project_sha256=revision.sha256, prepare_ms=prepare_ms,
                         tracked_crop_percent=(self._policy["tracked_crop_percent"]
                                               if self._policy["send_tracked_crop"] else 0),
                         prepared=sorted(revision.prepared), timeline_sources=revision.timeline_sources)
            if known == revision.sha256:
                # The client holds this document already: megabytes of markup per prepare otherwise.
                return dict(value, document_omitted=True), b""
            return value, revision.document

        value, payload = self._run(max(0.05, deadline - time.perf_counter()), operation)
        value["queue_ms"] += 1000 * sum(waits.values())
        value["state_wait_ms"] = 1000 * waits["state"]
        value["prepare_wait_ms"] = 1000 * waits["prepare"]
        value["server_ms"] = max(0., 1000 * (time.perf_counter() - started) - value["queue_ms"])
        return value, payload

    def _frame_input(self, head, arrays, body, client, session):
        """Check identifiers before looking up a held allocation or reserving a CV lane."""
        if "source_frame_ref" in head:
            fields = {"frame", "frame_sha256", "frame_shape", "frame_id", "frame_mode"}
            if type(head["source_frame_ref"]) is not dict or arrays or fields.intersection(head):
                raise RouteRefusal(400, "source_frame_ref_excludes_pixels")
            return None, None
        mode = head.get("frame_mode")
        if mode not in FRAME_MODES:
            raise RouteRefusal(400, "frame_mode_invalid")
        shape = head.get("frame_shape")
        if not valid_frame_shape(shape):
            raise RouteRefusal(400, "frame_shape_invalid")
        upload = bool(arrays) or "frame" in head
        if mode == "fast":
            # Only the service can allocate an ID. A client cannot rebind it to new data.
            if "frame_sha256" in head or (upload and "frame_id" in head):
                raise RouteRefusal(400, "frame_identity_conflict")
            identity = head.get("frame_id", "")
            if not upload and not valid_frame_id(identity):
                raise RouteRefusal(400, "frame_id_invalid")
        else:
            if "frame_id" in head:
                raise RouteRefusal(400, "frame_identity_conflict")
            identity = head.get("frame_sha256")
            if not valid_sha256(identity):
                raise RouteRefusal(400, "frame_sha256_invalid")
        key = _FrameKey(client, session, tuple(shape), mode, identity)
        if not upload:
            return key, None
        if len(arrays) != 1:
            raise RouteRefusal(400, "frame_array_required")
        frame = self._array(head, arrays, "frame")
        if frame.shape != key.shape:
            raise RouteRefusal(400, "frame_shape_mismatch")
        if mode == "verified":
            raw = body if isinstance(body, framing.Parts) and head["arrays"][0]["encoding"] == "raw" else None
            if framing.frame_digest(frame, raw=raw) != identity:
                raise RouteRefusal(400, "frame_sha256_mismatch")
        return key, frame

    def _evaluate(self, body, client):
        started = time.perf_counter()
        from .project_cv import ProjectCVError

        head, arrays, timeout = self._request(body)
        info = self._request_info(client, head)
        reference = head.get("source_frame_ref")
        frame_key, frame = self._frame_input(head, arrays, body, client, info["session"])
        jobs = head.get("jobs")
        if type(jobs) is not list or not 1 <= len(jobs) <= MAX_JOBS or any(type(job) is not dict for job in jobs):
            raise RouteRefusal(400, "jobs_invalid")
        # A patch can share a placement with full-frame queries. Its allocation,
        # identity and observation coordinates always describe the actual upload.
        window = head.get("track_window")
        if window is not None:
            if (frame is None or len(jobs) != 1 or jobs[0].get("track_id") is None
                    or jobs[0].get("crop") is not None or type(window) is not list
                    or len(window) != 4 or any(type(n) is not int for n in window)):
                raise RouteRefusal(400, "track_window_invalid")
            x, y, width, height = window
            if (not valid_frame_shape((height, width))
                    or not 0 <= x <= width - frame.shape[1] or not 0 <= y <= height - frame.shape[0]):
                raise RouteRefusal(400, "track_window_invalid")
        plans = []
        for job in jobs:
            subject, crop, hint = job.get("subject_id"), job.get("crop"), job.get("search_hint")
            if type(subject) is not str or not subject.strip():
                raise RouteRefusal(400, "subject_id_required")
            track_id = job.get("track_id")
            if track_id is not None and (type(track_id) is not str or len(track_id) != 32
                                         or any(c not in "0123456789abcdef" for c in track_id)):
                raise RouteRefusal(400, "track_id_invalid")
            if reference is not None and (crop is not None or hint is not None or track_id is not None):
                raise RouteRefusal(400, "source_frame_takes_whole_image")
            if crop is not None:
                height, width = frame_key.shape[:2]
                if (type(crop) is not list or len(crop) != 4 or any(type(n) is not int for n in crop)
                        or not (0 <= crop[0] < crop[2] <= width and 0 <= crop[1] < crop[3] <= height)):
                    raise RouteRefusal(400, "crop_outside_frame")
            if hint is not None:
                if type(hint) is not dict or not hint or set(hint) - {"point", "region"}:
                    raise RouteRefusal(400, "search_hint_invalid")
                hint = {key: tuple(value) if type(value) is list else value for key, value in hint.items()}
            plans.append((subject, crop, hint))

        # Prepare before dispatch. Take no CV lane while waiting for the project.
        request_deadline = started + timeout
        waits = dict(state=0., prepare=0.)
        revision, unprepared = self._ensure_prepared(
            lambda: self._held(head.get("project"), head.get("project_sha256")),
            [subject for subject, _, _ in plans], request_deadline, isolate=True, waits=waits)

        def pin():
            nonlocal frame_key
            if self._revisions[revision.name].get(revision.sha256) is not revision:
                raise RouteRefusal(409, "project_revision_not_held")
            source_image = pixels_frame = None
            held = False
            if reference is not None:
                source_image = self._source_image(revision, reference)
            else:
                if frame is None:
                    pixels_frame = self._held_frame(frame_key)
                else:
                    if not framing.frame_valid(frame):
                        raise RouteRefusal(422, "frame_expired")
                    pixels_frame = frame
                    if frame_key.mode == "fast":
                        self._frame_number += 1
                        frame_key = _FrameKey(client, info["session"], frame.shape, "fast",
                                              f"{self._frame_generation}.{self._frame_number}")
                    if window is None:
                        self._hold_frame(frame_key, frame)
                held = window is None
            executors = {s: revision.prepared[s] for s, _, _ in plans if s not in unprepared}
            revision.readers += 1
            return source_image, pixels_frame, held, executors

        source_image, pixels_frame, held, executors = self._locked(request_deadline, pin, waits)

        frame_id = frame_key.identity if frame_key is not None and frame_key.mode == "fast" else None
        tracks = {}

        def evaluate(index):
            if pixels_frame is not None and not framing.frame_valid(pixels_frame):
                return {"error": "frame_expired"}
            subject, crop, hint = plans[index]
            if subject in unprepared:
                return {"error": unprepared[subject]}
            try:
                if source_image is not None:
                    pixels = source_image  # decoded by the executor exactly as for a local caller
                else:
                    pixels = (pixels_frame if crop is None
                              else pixels_frame[crop[1]:crop[3], crop[0]:crop[2]])
                # Saved Python steps stay unauthorized: a network client cannot allow code execution.
                options = {"search_hint": hint}
                if frame_id is not None:
                    options["frame_id"] = observation_frame_id(frame_id, crop)
                track_id = (jobs[index].get("track_id") if self._policy["reuse_position"]
                            or self._policy["reuse_misses"] else None)
                if track_id is not None:
                    shape = frame_key.shape
                    origin = crop[:2] if crop else (0, 0)
                    if window is not None:
                        origin = window[:2]
                        shape = (window[3], window[2], *shape[2:])
                    key = ("template", client, info["session"], revision.name, revision.sha256,
                           subject, shape, track_id)
                    track = TemplateTrack(self._reuse.get(key), origin,
                                          reuse_position=self._policy["reuse_position"],
                                          reuse_misses=self._policy["reuse_misses"])
                    options["template_track"] = track
                observation = executors[subject].evaluate(subject, pixels, **options)
                row = _jsonable(observation.to_dict())
                if track_id is not None and not track.hit:
                    valid = observation.status in ("ok", "ok_empty")
                    tracks[index] = key, track.result if valid else None
                # The client learns the published name, not a path of this computer.
                row["project_path"] = revision.name
                return row
            except RouteRefusal as refusal:
                return {"error": refusal.error}
            except ProjectCVError as error:
                return {"error": str(error)}
            except Exception as error:  # noqa: BLE001 - one job never fails the others
                return {"error": "evaluation_failed",
                        "detail": f"{type(error).__name__}: {error}"[:300]}

        try:
            results, waits["lanes"] = self._parallel(
                info, request_deadline, [s for s, _, _ in plans], evaluate)
            # A lost lease invalidates the entire batch, including results computed before the loss.
            if pixels_frame is not None and not framing.frame_valid(pixels_frame):
                with self._lock:
                    entry = self._frames.get(frame_key)
                    if entry is not None and entry[0] is pixels_frame:
                        del self._frames[frame_key]
                raise RouteRefusal(422, "frame_expired")
            # Publish completed searches only after validating the whole batch's lease.
            for index in sorted(tracks):
                key, value = tracks[index]
                if value is None:
                    self._reuse.discard(key)
                else:
                    self._reuse.put(key, value)
        finally:
            with self._lock:
                revision.readers -= 1
        elapsed = time.perf_counter() - started
        queued = sum(waits.values())
        return dict(schema=RECOGNITION_SCHEMA, project=revision.name, project_sha256=revision.sha256,
                    results=results, frame_held=held, **({"frame_id": frame_id} if frame_id else {}),
                    request_id=info["request_id"], queue_ms=queued * 1000,
                    server_ms=max(0., elapsed - queued) * 1000,
                    state_wait_ms=waits["state"] * 1000, prepare_wait_ms=waits["prepare"] * 1000,
                    worker_wait_ms=waits["lanes"] * 1000), None

    @staticmethod
    def _source_image(revision, reference):
        """The one source image of the revision named by ``reference``, verified against the document.

        The image is read from the published project folder and never sent to the client.
        """
        from screen_selector.capture.domain.temporal_identity import SourceFrameRef

        try:
            wanted = SourceFrameRef.from_dict(reference)
        except Exception:  # noqa: BLE001 - any malformed reference is one refusal
            raise RouteRefusal(400, "source_frame_ref_invalid") from None
        if revision.sources is None:
            try:
                revision.sources = list(json.loads(revision.document.decode("utf-8-sig")).get("source_images") or ())
            except (ValueError, AttributeError):
                revision.sources = []
        found = []
        for row in revision.sources:
            declared = row.get("source_frame_ref") if isinstance(row, dict) else None
            if not isinstance(declared, dict):
                continue
            try:
                if SourceFrameRef.from_dict(declared) == wanted:
                    found.append(row)
            except Exception:  # noqa: BLE001 - a malformed row names no frame
                continue
        if len(found) != 1:
            raise RouteRefusal(400, "source_frame_missing_or_ambiguous")
        relative = Path(str(found[0].get("path") or ""))
        if relative.is_absolute() or not relative.parts or any(part in {".", ".."} for part in relative.parts):
            raise RouteRefusal(400, "source_image_not_project_local")
        try:
            path = revision.view.resolve_project_ref(relative.as_posix())
            data = path.read_bytes() if path.is_file() and path.stat().st_size <= MAX_SOURCE_IMAGE_BYTES else None
        except (OSError, ValueError):
            data = None
        if data is None:
            raise RouteRefusal(503, "source_image_unavailable")
        if hashlib.sha256(data).hexdigest() != str(found[0].get("sha256") or "").removeprefix("sha256:"):
            raise RouteRefusal(409, "source_image_changed")
        return path

    def _explicit(self, body, client):
        head, arrays, timeout = self._request(body)
        image = self._array(head, arrays, "image")
        mode, cv_mode = head.get("mode"), head.get("cv_app_mode")
        if mode not in EXPLICIT_MODES:
            raise RouteRefusal(400, "mode_not_served")
        if type(cv_mode) is not str or not cv_mode:
            raise RouteRefusal(400, "cv_app_mode_required")
        params = head.get("params")
        identity = head.get("input_identity")
        if type(params) is not dict or (identity is not None and type(identity) is not dict):
            raise RouteRefusal(400, "params_invalid")
        params = _restore_arrays(params, arrays)
        self._require_sent_references(params)

        def operation(_deadline):
            from screen_selector.cv.methods.core.preview_policy import without_previews
            from screen_selector.cv.processing.algorithms_runner import run_explicit_mode_frame
            from screen_selector.cv.programmable.values_projection import project_cv_values

            with without_previews():
                result = run_explicit_mode_frame(mode=mode, ui_mode="single_method", cv_app_mode=cv_mode,
                                                 roi_img=image, params=params, input_identity=identity,
                                                 allow_custom_execution=False)
            issues = [{"status": issue.normalized_status().value, "code": str(issue.code or "")[:120],
                       "message": str(issue.message or "")[:500], "source": str(issue.source or "")[:120]}
                      for issue in result.normalized_issues()[:16]]
            reply = dict(status=result.normalized_status().value, issues=issues,
                         detections=_jsonable(list(result.detections or [])[:256]),
                         metrics=_jsonable(result.metrics or {}), text=str(result.text or "")[:4096],
                         source_identity=_jsonable(result.data.get("source_identity")),
                         spatial=_jsonable(result.data.get("spatial")), **project_cv_values(result.values))
            value, payload = dict(result=reply), None
            if head.get("want_mask") is True:
                mask = result.mask
                usable = isinstance(mask, np.ndarray) and mask.dtype == np.uint8 and mask.ndim == 2 and mask.size
                value["reply_arrays"], payload = encode_arrays([mask] if usable else [])
            return value, payload

        return self._single(client, head, timeout, operation, mode)

    @staticmethod
    def _require_sent_references(params):
        """A reference image of an explicit call is pixels of the request, never a file of this computer.

        A plain path would make the method read that file from the server's disk.
        """
        from screen_selector.cv.reference_assets import PIXELS_KEY, PREFIX

        sent = params.get(PIXELS_KEY)
        for key in ("template_path", "reference_path"):
            value = params.get(key)
            if value in (None, ""):
                continue
            if (not isinstance(value, str) or not value.startswith(PREFIX) or not isinstance(sent, dict)
                    or not isinstance(sent.get(value), np.ndarray)):
                raise RouteRefusal(400, "reference_pixels_required")

    def _match(self, body, client):
        head, arrays, timeout = self._request(body)
        image, template = self._array(head, arrays, "image"), self._array(head, arrays, "template")

        def operation(_deadline):
            from .image_matching import match_template_image

            try:
                result = match_template_image(image, template, threshold=head.get("threshold"),
                                              top_k=head.get("top_k"), nms_iou=head.get("nms_iou"))
            except (TypeError, ValueError) as error:
                raise RouteRefusal(400, f"{type(error).__name__}: {error}"[:300]) from None
            return dict(result=_jsonable(result)), None

        return self._single(client, head, timeout, operation, "/match")

    def _text(self, body, client):
        head, arrays, timeout = self._request(body)
        # A stateless text request has no cache namespace. Never share results
        # between callers based only on their network address.
        info = self._request_info(client, head) if "cv_session" in head else None
        image = self._array(head, arrays, "image")
        if self._text_recognizer is None:
            raise RouteRefusal(400, "text_not_served")
        backend = head.get("backend")
        if backend not in self._text_backends:
            raise RouteRefusal(400, "backend is not served by this computer")
        scale, conf_min = head.get("scale"), head.get("conf_min")
        if type(scale) is not int or not 1 <= scale <= 4 or type(conf_min) is not int or not 0 <= conf_min <= 100:
            raise RouteRefusal(400, "text_recipe_invalid")
        requested = head.get("use_cache", info is not None)
        if type(requested) is not bool:
            raise RouteRefusal(400, "text_recipe_invalid")
        if requested and info is None:
            raise RouteRefusal(400, "cv_session_invalid")
        use_cache = requested and self._policy["reuse_text"]
        queued = time.perf_counter()
        self._locked(queued + timeout, lambda: None)
        started = time.perf_counter()
        from screen_selector.cv.methods.text_ocr.gui import TextOCRParams
        from screen_selector.cv.methods.text_ocr.runner import run_text_ocr

        params = TextOCRParams(backend=backend, language=str(head.get("language") or "eng"), scale=scale,
                               preprocess=str(head.get("preprocess") or "none"), conf_min=conf_min)
        if not framing.frame_valid(image):
            raise RouteRefusal(422, "frame_expired")
        metrics = None
        if use_cache:
            recipe = hashlib.sha256(json.dumps(params.to_dict(), sort_keys=True).encode()).digest()
            key = ("text", client, info["session"], recipe, image.shape, pixel_digest(image))
            metrics = self._reuse.get(key)
        hit = metrics is not None
        if not hit:
            # The model owns its queue. Preprocessing needs a writable copy only on a miss.
            engine = (dict(service_recognizer=self._text_recognizer) if self._pins
                      else dict(neural_recognizer=self._text_recognizer))
            _, _, metrics, _ = run_text_ocr(np.array(image), params, timeout_sec=timeout, **engine)
            metrics = _jsonable(metrics)
        if not framing.frame_valid(image):
            raise RouteRefusal(422, "frame_expired")
        if (use_cache and not hit and "ocr_data" in metrics
                and not {"error", "error_code", "ocr_failure", "ocr_remote_fallback"}.intersection(metrics)):
            # The next call spends no time in the model. Never replay this invocation's timings.
            self._reuse.put(key, {name: 0.0 if name in ("ocr_elapsed_ms", "ocr_inference_ms") else value
                                  for name, value in metrics.items()})
        return dict(schema=RECOGNITION_SCHEMA, metrics=metrics, cache_hit=hit,
                    request_id=info["request_id"] if info else uuid.uuid4().hex[:16],
                    queue_ms=(started - queued) * 1000, server_ms=(time.perf_counter() - started) * 1000), None
