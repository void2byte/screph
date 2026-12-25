"""Local run evidence. Only the producer can append. Readers have no executor or source."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
from threading import Lock

from runtime.portable_values import portable_to_document

_SCHEMA = 2
_MAX_EVENT = 64 * 1024


class HistoryError(RuntimeError):
    """Stable diagnostic for callers which must not expose paths or transport exceptions."""


def _encode(data):
    raw = json.dumps(portable_to_document(data), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if len(raw.encode("utf-8")) > _MAX_EVENT:
        raise HistoryError("history.event_too_large")
    return raw


def _identity(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError("history.invalid_identity")
    return value


def _page(after, limit):
    if type(after) is not int or not 0 <= after < 2**63 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("history.invalid_page")


@contextmanager
def _database(path, *, write=False):
    mode = "rw" if write else "ro"
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=.1)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            with db:
                yield db
    except (sqlite3.Error, OSError, json.JSONDecodeError) as error:
        raise HistoryError("history.write_failed" if write else "history.read_failed") from error


def _header(db):
    row = db.execute("SELECT version, run_id, versions FROM run").fetchone()
    if not row or row[0] != _SCHEMA:
        raise HistoryError("history.invalid_schema")
    versions = json.loads(row[2])
    if not isinstance(versions, dict):
        raise HistoryError("history.invalid_schema")
    return {"schema": row[0], "run_id": _identity(row[1]), "versions": versions}


class RunHistory:
    """One new file per run. The owner explicitly approves fields, versions and context."""

    def __init__(self, path: Path, *, run_id: str, versions: Mapping, fields: tuple[str, ...] = (),
                 review_skips: tuple[str, ...] = ()):
        self.path = Path(path).absolute()
        self.run_id = _identity(run_id)
        if (not isinstance(versions, Mapping) or not versions or not isinstance(fields, tuple)
                or not isinstance(review_skips, tuple)):
            raise ValueError("history.invalid_policy")
        self._fields = frozenset(_identity(field) for field in fields)
        self._review_skips = frozenset(_identity(reason) for reason in review_skips)
        self._failed = False
        self._sessions = set()
        self._bindings = Lock()
        self._writer = Lock()  # A frame can be recorded by one thread while another records its command.
        metadata = _encode(versions)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(mode=0o600, exist_ok=False)
        with _database(self.path, write=True) as db:
            # A slow reader of a previous snapshot must not block a new intent.
            if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                raise HistoryError("history.concurrent_reads_unavailable")
            db.execute("CREATE TABLE run (version INTEGER, run_id TEXT, versions TEXT)")
            db.execute("INSERT INTO run VALUES (?, ?, ?)", (_SCHEMA, self.run_id, metadata))
            db.execute("CREATE TABLE events (seq INTEGER PRIMARY KEY, step TEXT, session TEXT, "
                       "phase TEXT, data TEXT)")
            db.execute("CREATE INDEX by_step ON events(step, seq)")
            db.execute("CREATE INDEX by_session ON events(session, seq)")

    def claim_session(self, session_id):
        """A new writer is always a new session, even if a previous one has finished."""
        with self._bindings:
            if session_id in self._sessions:
                raise HistoryError("history.session_already_bound")
            self._sessions.add(_identity(session_id))

    def select(self, values):
        return {key: value for key, value in values.items() if key in self._fields}

    def append(self, step_id, session_id, phase, **data):
        if self._failed:
            raise HistoryError("history.writer_stopped")
        try:
            if data.get("status") == "skipped" and data.get("reason") in self._review_skips:
                data["review"] = True
            raw = _encode(data)
            with self._writer, _database(self.path, write=True) as db:
                db.execute("BEGIN IMMEDIATE")
                if _header(db)["run_id"] != self.run_id:
                    raise HistoryError("history.run_changed")
                seq = db.execute("INSERT INTO events(step, session, phase, data) VALUES (?, ?, ?, ?)",
                                 (step_id, session_id, phase, raw)).lastrowid
            return seq
        except Exception as error:
            # Never silently continue an audited run across a missing command or receipt.
            self._failed = True
            if isinstance(error, HistoryError):
                raise
            raise HistoryError("history.write_failed") from error

    def observe(self, step_id, packet, observation, *, command_id, elapsed_ns, after=None, completed_at_ns=None):
        ref = packet.frame_ref
        frame = dict(frame_id=ref.frame_id, sequence=ref.sequence, captured_at_ns=ref.captured_at_ns,
                     source_id=ref.source_id, coordinate_space_revision=ref.coordinate_space_revision,
                     width=packet.width, height=packet.height, stride=packet.stride,
                     pixel_format=packet.pixel_format, xxh3_128=packet.pixel_checksum)
        details = {}
        if after is not None:
            details["after"] = dict(frame_id=after.frame_id, sequence=after.sequence,
                                    captured_at_ns=after.captured_at_ns, completed_at_ns=completed_at_ns)
        if "transfer" in self._fields and "received_at_ns" in packet.metadata:
            details["transfer"] = {key: packet.metadata[key] for key in
                                   ("received_at_ns", "roundtrip_ns", "response_bytes", "capture_ns",
                                    "encode_ns", "decode_ns", "payload_bytes") if key in packet.metadata}
            frame.update({key: ref.metadata[key] for key in ("node", "clock", "timestamp_origin")
                          if key in ref.metadata})
        if observation is not None:
            details.update(values=self.select(observation.values), request=self.select(observation.request))
        return self.append(step_id, ref.session_id, "observation", frame=frame, checking=bool(command_id),
                           command_id=command_id, recognition_ns=elapsed_ns, **details)


def _event(row):
    seq, step, session, phase, data = row
    payload = json.loads(data)
    if not isinstance(payload, dict) or type(seq) is not int or seq < 1:
        raise HistoryError("history.invalid_schema")
    return dict(seq=seq, step_id=_identity(step), session_id=_identity(session),
                phase=_identity(phase), data=payload)


def _summary(event):
    phase, data = event["phase"], event["data"]
    status = data.get("status", "incomplete")
    issue = None
    if phase == "intent":
        issue = "receipt_missing"
    elif status == "skipped" and data.get("review"):
        issue = data["reason"]
    elif status in ("blocked", "rejected", "unconfirmed", "unknown", "accepted"):
        issue = data["reason"] if status in ("blocked", "unconfirmed") else "command_" + status
    elif status == "completed" and data.get("confirmation_required"):
        issue = "verification_missing"
    elif status == "incomplete":
        issue = "observation_incomplete"
    return dict(step_id=event["step_id"], session_id=event["session_id"], seq=event["seq"],
                status=status, issue=issue, command_id=data.get("command_id", ""))


class HistoryView:
    """Bound read-only view. A replaced file cannot silently redirect an active reader."""

    def __init__(self, path: Path, *, run_id: str):
        self._path = Path(path).absolute()
        self.run_id = _identity(run_id)

    @classmethod
    def open(cls, path: Path):
        """Local owner selects a file. Remote tools only receive a pre-bound view."""
        with _database(Path(path).absolute()) as db:
            return cls(path, run_id=_header(db)["run_id"])

    @contextmanager
    def _read(self):
        with _database(self._path) as db:
            db.execute("BEGIN")
            header = _header(db)
            if header["run_id"] != self.run_id:
                raise HistoryError("history.run_changed")
            count, first, last = db.execute("SELECT count(*), min(seq), coalesce(max(seq), 0) FROM events").fetchone()
            if count != last or (count and first != 1):
                raise HistoryError("history.sequence_gap")
            yield db, header

    def events(self, *, after=0, limit=20, session_id=None, step_id=None):
        """One ordered snapshot. The returned cursor can be reused even on an empty page."""
        _page(after, limit)
        filters, values = [], []
        if session_id is not None:
            filters.append("session=?")
            values.append(_identity(session_id))
        if step_id is not None:
            filters.append("step=?")
            values.append(_identity(step_id))
        scope = " AND ".join(filters) or "1"
        with self._read() as (db, header):
            last = db.execute(f"SELECT * FROM events WHERE {scope} ORDER BY seq DESC LIMIT 1", values).fetchone()
            if step_id is not None and last is None:
                raise HistoryError("history.step_missing")
            head = last[0] if last else 0
            if after > head:
                raise HistoryError("history.cursor_ahead")
            rows = db.execute(f"SELECT * FROM events WHERE {scope} AND seq>? ORDER BY seq LIMIT ?",
                              (*values, after, limit + 1)).fetchall()
            events = [_event(row) for row in rows[:limit]]
            page = dict(**header, events=events, head=head, cursor=events[-1]["seq"] if events else after,
                        more=len(rows) > limit)
            if step_id is not None:
                page["summary"] = _summary(_event(last))
            return page

    def activity(self, *, step_id=None, before=None, limit=50, unchanged_since=None):
        """One consistent newest-first page and its selection, even during concurrent writes."""
        _page(0, limit)
        if before is not None:
            _page(before, limit)
        with self._read() as (db, header):
            seq = db.execute("SELECT coalesce(max(seq), 0) FROM events").fetchone()[0]
            if seq == unchanged_since:
                return None
            rows = db.execute(
                "SELECT * FROM events WHERE seq IN (SELECT max(seq) FROM events GROUP BY step) "
                "AND seq < ? ORDER BY seq DESC LIMIT ?", (before if before is not None else 2**63 - 1, limit + 1)
            ).fetchall()
            steps = [_summary(_event(row)) for row in rows[:limit]]
            if step_id is None and steps:
                step_id = steps[0]["step_id"]
            events, omitted = [], 0
            if step_id is not None:
                count = db.execute("SELECT count(*) FROM events WHERE step=?", (_identity(step_id),)).fetchone()[0]
                if not count:
                    raise HistoryError("history.step_missing")
                # Preserve the binding, first decision and latest verification even for long waits.
                for offset, size in ([(0, 100)] if count <= 100 else [(0, 50), (count - 50, 50)]):
                    events.extend(_event(row) for row in db.execute(
                        "SELECT * FROM events WHERE step=? ORDER BY seq LIMIT ? OFFSET ?", (step_id, size, offset)))
                omitted = max(count - 100, 0)
            return dict(**header, seq=seq, steps=steps, events=events, omitted=omitted,
                        older=steps[-1]["seq"] if len(rows) > limit else None)

    def steps(self, *, after=0, limit=20, incidents=False):
        """One current state per decision. Later verification can resolve an earlier incident."""
        _page(after, limit)
        if type(incidents) is not bool:
            raise ValueError("history.invalid_filter")
        with self._read() as (db, header):
            rows = db.execute("SELECT * FROM events WHERE seq IN (SELECT max(seq) FROM events GROUP BY step) "
                              "AND seq > ? ORDER BY seq", (after,))
            selected = []
            for row in rows:
                step = _summary(_event(row))
                if not incidents or step["issue"]:
                    selected.append(step)
                if len(selected) > limit:
                    break
            return dict(**header, steps=selected[:limit],
                        next_after=selected[limit - 1]["seq"] if len(selected) > limit else None)

    def single_step(self, step_id):
        """Only for owner-sealed, single-case recordings. Never ignore a second execution."""
        with self._read() as (db, header):
            rows = db.execute("SELECT * FROM events ORDER BY seq LIMIT 101").fetchall()
            if not rows or len(rows) > 100 or any(row[1] != _identity(step_id) for row in rows):
                raise HistoryError("history.single_step_required")
            events = [_event(row) for row in rows]
            return dict(**header, summary=_summary(events[-1]), events=events, next_after=None)

    def step(self, step_id, *, after=0, limit=20, session_id=None):
        page = self.events(step_id=_identity(step_id), session_id=session_id, after=after, limit=limit)
        page["next_after"] = page["cursor"] if page["more"] else None
        return page


def compare_steps(original: HistoryView, step_id: str, candidate: HistoryView, candidate_step_id: str):
    """Compare observable behavior, ignoring run-local IDs, timestamps and processing costs."""
    return compare_pages(original.step(step_id, limit=100), candidate.step(candidate_step_id, limit=100))


def _equal(left, right):
    # Python equates True with 1, including inside dictionaries. They differ on the wire.
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)


def compare_pages(left, right):
    """Compare two complete in-memory pages without reopening a possibly active journal."""
    if left["next_after"] or right["next_after"]:
        raise HistoryError("history.compare_limit")
    a, b = left["events"], right["events"]
    difference = None
    for i, (old, new) in enumerate(zip(a, b)):
        phase = old["phase"]
        if phase != new["phase"]:
            difference = "phase"
        elif phase == "begin":
            continue
        elif phase == "observation":
            for key in ("checking", "frame", "request", "values"):
                x, y = old["data"].get(key), new["data"].get(key)
                if key == "frame":
                    x, y = ([f[k] for k in ("xxh3_128", "width", "height", "stride", "pixel_format")]
                            for f in (x, y))
                if not _equal(x, y):
                    difference = key
                    break
        else:
            for key in ("operation", "arguments", "reason", "status", "confirmation_required", "review"):
                if not _equal(old["data"].get(key), new["data"].get(key)):
                    difference = key
                    break
        if difference:
            break
    if difference is None and len(a) != len(b):
        i, difference = min(len(a), len(b)), "event_count"
    return dict(original_run_id=left["run_id"], candidate_run_id=right["run_id"],
                original=left["summary"], candidate=right["summary"],
                versions_match=_equal(left["versions"], right["versions"]),
                first_difference=None if difference is None else dict(
                    index=i, field=difference,
                    original_seq=a[i]["seq"] if i < len(a) else None,
                    candidate_seq=b[i]["seq"] if i < len(b) else None),
                same_behavior=difference is None)
