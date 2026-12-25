"""Durable opening records. The same journal fences a direct lease or a continuation."""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import sqlite3
from time import time_ns

from runtime.host_capture.protocol import number, token

from .protocol import Refused, digest, hex_string, require

# These pause outcomes belong to the pilot's continuation procedure.
INPUT_PAUSES = frozenset({"window.operator_active"})
REVIEWABLE_TERMINATIONS = INPUT_PAUSES | {"execution.disconnected", "execution.lease_expired", "execution.finished"}


@dataclass(frozen=True, slots=True)
class InitialBinding:
    """One exact first run. Its record cannot be confused with a later admission to its suffix."""

    run: str

    def __post_init__(self):
        require(hex_string(self.run, 32), "resume.invalid_binding")


@dataclass(frozen=True, slots=True)
class ResumeBinding:
    """One exact interruption and restoration. Only opaque references cross the approval boundary."""

    interrupted_run: str
    session_run: str
    checkpoint: str

    def __post_init__(self):
        require(hex_string(self.interrupted_run, 32) and hex_string(self.session_run, 32)
                and self.interrupted_run != self.session_run and hex_string(self.checkpoint),
                "resume.invalid_binding")


@dataclass(frozen=True, slots=True)
class Admission:
    number: int
    previous: str
    run: str
    release: str
    resume: ResumeBinding | None
    family: str
    rights: tuple[str, ...]

    def __post_init__(self):
        require(number(self.number, 1) and hex_string(self.run, 32)
                and (self.number == 1 if self.resume is None else isinstance(self.resume, ResumeBinding)
                     and self.run not in (self.resume.interrupted_run, self.resume.session_run))
                and (self.previous == "" if self.number == 1 else hex_string(self.previous))
                and token(self.release) and hex_string(self.family) and isinstance(self.rights, tuple)
                and all(hex_string(op) for op in self.rights), "resume.invalid_admission")

    @property
    def binding(self):
        return self.resume if self.resume is not None else InitialBinding(self.run)

    @property
    def reference(self):
        return digest(asdict(self))


def refused(attempt, reason):
    return dict(attempt=attempt.reference, status="refused", reason=reason, grant=None, commands=[])


def check_observation_result(attempt, result):
    """A closed reader can report STOP without becoming a permit for another admission."""
    from .liveness import StopReport

    require(not attempt.rights and attempt.resume is None and attempt.release.startswith("observe.4.")
            and isinstance(result, dict) and result.get("commands") == [], "window.reader_required")
    if result.get("status") != "closed":
        check_result(attempt, result)
        return
    require(set(result) == {"attempt", "status", "reason", "grant", "commands", "stop"}
            and result["attempt"] == attempt.reference and hex_string(result["grant"]),
            "resume.invalid_resolution")
    report = StopReport.read(result["stop"], result["grant"])
    require(report.reason == result["reason"] and report.reason in ("execution.stopped", "execution.source_failed")
            and report.cancellation == "returned" and report.command_id is None and report.release is None,
            "resume.release_unverified")


def check_result(attempt, result):
    """No local exception, timer or missing command grants a second opening."""
    require(isinstance(result, dict) and set(result) == {"attempt", "status", "reason", "grant", "commands"}
            and result["attempt"] == attempt.reference and isinstance(result["commands"], list),
            "resume.invalid_resolution")
    if result["status"] == "refused":
        require(result["reason"] in ("execution.resource_busy", "resume.fenced")
                and result["grant"] is None and not result["commands"], "resume.invalid_refusal")
        return
    require(result["status"] == "released" and result["reason"] in REVIEWABLE_TERMINATIONS
            and hex_string(result["grant"]), "resume.release_unverified")
    seen = set()
    for row in result["commands"]:
        require(isinstance(row, dict) and set(row) == {"id", "step", "operation", "frame", "outcome"}
                and all(token(row[k]) for k in ("id", "step", "operation", "frame"))
                and row["id"] not in seen and row["outcome"] in ("effect_confirmed", "no_effect"),
                "resume.invalid_resolution")
        seen.add(row["id"])


@dataclass
class Entry:
    admission: Admission
    reserved_ns: int
    grant: str | None = None
    closed: bool = False
    resolution: dict | None = None
    history: str | None = None
    points: list[dict] = field(default_factory=list)
    consumed: bool = False
    last_activity_ns: int | None = None


def next_permit(entries):
    if not entries:
        return 1, ""
    require(entries[-1].resolution is not None and not entries[-1].consumed, "resume.already_claimed")
    return len(entries) + 1, digest(entries[-1].resolution)


def _check_successor(entries, attempt):
    require((attempt.number, attempt.previous) == next_permit(entries)
            and all(e.admission.run != attempt.run for e in entries), "resume.already_claimed")
    if entries:
        previous = entries[-1].admission
        require(previous.family == attempt.family and (not attempt.rights or
                previous.rights[-len(attempt.rights):] == attempt.rights), "resume.changed_assignment")


class AttemptJournal:
    """One local journal per owner. The key is independent of report location and session generation."""

    def __init__(self, directory, binding):
        require(isinstance(binding, (InitialBinding, ResumeBinding)), "resume.invalid_binding")
        self.binding = binding
        if isinstance(binding, InitialBinding):
            folder, run_id = "window-starts", binding.run
        else:
            folder, run_id = "continuations", binding.interrupted_run
        self.root = Path(directory).absolute() / folder
        self.path = self.root / (run_id + ".sqlite3")

    @contextmanager
    def _transaction(self):
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            require(self.path.resolve() == self.path, "resume.invalid_storage")
            with closing(sqlite3.connect(self.path, isolation_level=None, timeout=2)) as db, db:
                db.execute("PRAGMA synchronous=FULL")
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, admission INTEGER NOT NULL,"
                           "phase TEXT NOT NULL, recorded_ns INTEGER NOT NULL, data TEXT NOT NULL,"
                           "UNIQUE(admission,phase))")
                yield db, self._entries(db)
        except (sqlite3.Error, OSError, TypeError, ValueError, KeyError, RecursionError):
            raise Refused("resume.invalid_journal") from None

    def _entries(self, db):
        entries = []
        for i, phase, at, raw in db.execute("SELECT admission,phase,recorded_ns,data FROM events ORDER BY seq"):
            value = json.loads(raw)
            if phase == "reserved":
                if value["resume"] is not None:
                    value["resume"] = ResumeBinding(**value["resume"])
                value["rights"] = tuple(value["rights"])
                admission = Admission(**value)
                require(i == admission.number == len(entries) + 1 and admission.binding == self.binding
                        and number(at, 1), "resume.already_claimed")
                _check_successor(entries, admission)
                entries.append(Entry(admission, at))
            else:
                require(entries and i == len(entries), "resume.invalid_journal")
                self._apply(entries[-1], phase, value)
                if phase == "started" or phase.startswith("point."):
                    require(number(at, 1), "resume.invalid_journal")
                    entries[-1].last_activity_ns = at
        return entries

    @staticmethod
    def _apply(entry, phase, value):
        require(entry.resolution is None and not entry.consumed, "resume.already_claimed")
        if phase == "started":
            require(entry.grant is None and hex_string(value), "resume.invalid_start")
            entry.grant = value
        elif phase == "consumed":
            require(entry.grant and entry.grant == value, "resume.invalid_close")
            entry.consumed = True
        elif phase == f"point.{len(entry.points) + 1}":
            require(entry.grant and not entry.closed and isinstance(value, dict)
                    and value.get("run_id") == entry.admission.run, "resume.invalid_progress")
            entry.points.append(value)
        elif phase == "closed":
            require(entry.grant and entry.grant == value and not entry.closed, "resume.invalid_close")
            entry.closed = True
        else:
            require(phase == "resolved", "resume.invalid_journal")
            entry.history = value["history"]
            require(entry.history is None or hex_string(entry.history), "resume.invalid_journal")
            value = value["result"]
            check_result(entry.admission, value)
            require((entry.grant is None or entry.grant == value["grant"])
                    and (not entry.closed or value["status"] == "released"), "resume.grant_changed")
            entry.resolution = value

    def entries(self):
        with self._transaction() as (_, entries):
            return entries

    def append(self, attempt, phase, value=None, *, history=None):
        require(attempt.binding == self.binding, "resume.wrong_session")
        with self._transaction() as (db, entries):
            now = time_ns()
            if phase == "reserved":
                _check_successor(entries, attempt)
                value = asdict(attempt)
            else:
                require(entries and entries[-1].admission == attempt, "resume.wrong_attempt")
                if phase == "resolved":
                    value = dict(result=value, history=history)
                self._apply(entries[-1], phase, value)
            db.execute("INSERT INTO events(admission,phase,recorded_ns,data) VALUES(?,?,?,?)",
                       (attempt.number, phase, now, json.dumps(value, allow_nan=False)))
