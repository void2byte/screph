"""Serialize live device owners and preserve receipts independently of application decisions."""

from __future__ import annotations

from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
from time import time_ns

from .protocol import DESKTOP_RESOURCE, PROCESS_RESOURCE, Refused, require


def journal_directory():
    """The worker and its management process must run as the same node owner."""
    return Path(os.environ["LOCALAPPDATA"]) / "Screph" / "ScrephData" / "runtime" / "host-execution"


def _files(directory, resource):
    base = Path(directory) / sha256(resource.encode("utf-8")).hexdigest()
    return base.with_suffix(".owner"), base.with_suffix(".sqlite3")


def _acquire(lock):
    db = sqlite3.connect(lock, timeout=0, check_same_thread=False)
    try:
        db.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as error:
        db.close()
        if error.sqlite_errorcode in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise Refused("execution.resource_busy") from None
        raise
    return db


def _journal(path, *, create):
    mode = "rwc" if create else "rw"
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True, isolation_level=None, timeout=2)
    db.execute("PRAGMA synchronous=FULL")
    return db


@contextmanager
def _review_transaction(directory, resource):
    """Use the exact device lock without constructing a Ledger that can admit commands."""
    lock, path = _files(directory, resource)
    require(lock.is_file() and path.is_file(), "review.journal_missing")
    with closing(_acquire(lock)), closing(_journal(path, create=False)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        require({"commands", "origins", "decisions", "terminations"} <= tables, "review.origin_missing")
        yield db


def _unsettled(db):
    return db.execute("SELECT id FROM commands WHERE NOT settled LIMIT 1").fetchone() is not None


@contextmanager
def observation_fence(directory):
    """Exclude a live desktop owner without admitting input or altering an unresolved command."""
    lock, _ = _files(directory, DESKTOP_RESOURCE)
    lock.parent.mkdir(parents=True, exist_ok=True)
    with closing(_acquire(lock)):
        yield


class Ledger:
    """A retained SQLite write lock and a separate durable journal on node-local storage."""

    def __init__(self, directory, resource, *, pending_exit=None):
        lock, self.path = _files(directory, resource)
        lock.parent.mkdir(parents=True, exist_ok=True)
        self._lock = _acquire(lock)
        self._process_lock = None
        try:
            with closing(self._connect()) as db:
                db.execute("CREATE TABLE IF NOT EXISTS commands (id TEXT PRIMARY KEY, grant_id TEXT NOT NULL, "
                           "fingerprint TEXT NOT NULL, receipt TEXT NOT NULL, settled INTEGER NOT NULL)")
                db.execute("CREATE TABLE IF NOT EXISTS origins (id TEXT PRIMARY KEY, context TEXT NOT NULL, "
                           "closed_at_ns INTEGER)")
                db.execute("CREATE TABLE IF NOT EXISTS decisions (id TEXT PRIMARY KEY, record TEXT NOT NULL)")
                db.execute("CREATE TABLE IF NOT EXISTS terminations (grant_id TEXT PRIMARY KEY, report TEXT NOT NULL)")
                # Only process transitions have a lifecycle protocol. A window
                # never has to prove an application effect to claim the device.
                if resource == PROCESS_RESOURCE:
                    require(not _unsettled(db), "execution.reconciliation_required")
            if pending_exit is not None:
                # Hold the process fence through input cleanup to exclude concurrent review.
                from .exit_node import validate_pending
                from .window_plan import ExitWindow

                require(resource == DESKTOP_RESOURCE and type(pending_exit) is ExitWindow, "session.invalid_exit")
                process_lock, path = _files(directory, PROCESS_RESOURCE)
                self._process_lock = _acquire(process_lock)
                request = pending_exit.request
                with closing(_journal(path, create=False)) as db:
                    row = self._exit_record(db, request.grant, request.command_id)
                    validate_pending(directory, pending_exit, row)
        except BaseException:
            self.close()
            raise

    def _connect(self):
        return _journal(self.path, create=True)

    @staticmethod
    @contextmanager
    def exit_review(directory, grant, command_id, *, settled):
        """Lock the last process command for evidence only. Keep both journals immutable."""
        with _review_transaction(directory, PROCESS_RESOURCE) as db:
            record = Ledger._exit_record(db, grant, command_id)
            require(record["settled"] == settled and bool(record["decision"]) == settled, "session.exit_unverified")
            yield record

    @staticmethod
    def _exit_record(db, grant, command_id):
        row = db.execute(
            "SELECT c.id, c.grant_id, c.settled, c.fingerprint, c.receipt, o.context, o.closed_at_ns, "
            "t.report, d.record FROM commands c LEFT JOIN origins o ON o.id=c.id "
            "LEFT JOIN terminations t ON t.grant_id=c.grant_id LEFT JOIN decisions d ON d.id=c.id "
            "ORDER BY c.rowid DESC LIMIT 1").fetchone()
        require(row and row[:2] == (command_id, grant), "session.stop_superseded")
        require(all(row[3:8])
                and not db.execute("SELECT id FROM commands WHERE NOT settled AND id<>?",
                                   (command_id,)).fetchone(), "session.exit_unverified")
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='confirmations'").fetchone():
            require(not db.execute("SELECT 1 FROM confirmations WHERE id=?", (command_id,)).fetchone(),
                    "session.exit_unverified")
        return dict(settled=bool(row[2]), fingerprint=row[3], receipt=json.loads(row[4]), origin=json.loads(row[5]),
                   closed_at_ns=row[6], report=json.loads(row[7]),
                   decision=json.loads(row[8]) if row[8] else None)

    @staticmethod
    def rejected_admission(directory, grant):
        """Only an admission refusal before movement. A decision or missing receipt cannot authorize a new action."""
        _, path = _files(directory, DESKTOP_RESOURCE)
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            rows = db.execute(
                "SELECT c.id, c.receipt, c.settled, o.context, t.report, d.record FROM commands c "
                "LEFT JOIN origins o ON o.id=c.id LEFT JOIN terminations t ON t.grant_id=c.grant_id "
                "LEFT JOIN decisions d ON d.id=c.id WHERE c.grant_id=? LIMIT 2", (grant,)).fetchall()
            require(len(rows) == 1 and all(rows[0][:5]) and rows[0][5] is None, "session.invalid_rejection")
            command, receipt, _, origin, report, _ = rows[0]
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='confirmations'").fetchone():
                require(not db.execute("SELECT 1 FROM confirmations WHERE id=?", (command,)).fetchone(),
                        "session.invalid_rejection")
            return command, json.loads(receipt), json.loads(origin), json.loads(report)

    @staticmethod
    def closed_exit_action(directory, grant):
        """Read an immutable proof while the caller owns the desktop. Never use an operator decision as input."""
        _, path = _files(directory, DESKTOP_RESOURCE)
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            require(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='confirmations'").fetchone(),
                    "session.exit_unverified")
            rows = db.execute(
                "SELECT c.id, c.receipt, c.settled, o.context, f.evidence, t.report, d.record FROM commands c "
                "LEFT JOIN origins o ON o.id=c.id LEFT JOIN confirmations f ON f.id=c.id "
                "LEFT JOIN terminations t ON t.grant_id=c.grant_id LEFT JOIN decisions d ON d.id=c.id "
                "WHERE c.grant_id=? LIMIT 2", (grant,)).fetchall()
            require(len(rows) == 1 and all(rows[0][:6]) and rows[0][6] is None, "session.exit_unverified")
            command, receipt, _, origin, proof, report, _ = rows[0]
            return command, *(json.loads(item) for item in (receipt, origin, proof, report))

    @staticmethod
    def confirm_window_exit(directory, grant, command_id, *, verify, commit):
        """A separate observed exit may settle its request. Preserve both original receipts verbatim."""
        with _review_transaction(directory, PROCESS_RESOURCE) as db:
            record = Ledger._exit_record(db, grant, command_id)
            require(record["decision"] is None, "session.exit_unverified")
            result = verify(record)
            if record["settled"]:
                require(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='exit_confirmations'").fetchone(),
                        "session.exit_unverified")
                saved = db.execute("SELECT evidence FROM exit_confirmations WHERE id=?", (command_id,)).fetchone()
                require(saved and json.loads(saved[0]) == result, "session.exit_unverified")
            else:
                require(commit, "session.exit_unverified")
                db.execute("CREATE TABLE IF NOT EXISTS exit_confirmations (id TEXT PRIMARY KEY, evidence TEXT NOT NULL)")
                db.execute("INSERT INTO exit_confirmations VALUES (?,?)", (command_id, json.dumps(result, allow_nan=False)))
                update = db.execute("UPDATE commands SET settled=1 WHERE id=? AND grant_id=? AND fingerprint=? AND NOT settled",
                                    (command_id, grant, record["fingerprint"]))
                require(update.rowcount == 1, "execution.journal_changed")
            return result

    @staticmethod
    @contextmanager
    def exit_witness(directory):
        """Exclude input while the designated owner inspects an unresolved exit. Never admit a grant."""
        lock, _ = _files(directory, DESKTOP_RESOURCE)
        with closing(_acquire(lock)):
            yield

    @staticmethod
    def inspect(directory, resource, command_id):
        """Read only, also after a crash. This operation never settles or retries a command."""
        _, path = _files(directory, resource)
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT grant_id, fingerprint, receipt, settled FROM commands WHERE id=?",
                             (command_id,)).fetchone()
        if row:
            return dict(grant=row[0], fingerprint=row[1], receipt=json.loads(row[2]), settled=bool(row[3]))
        return None

    @staticmethod
    def bound_receipt(directory, resource, grant, command_id, *, release, instance_id):
        """One read-only lookup of a receipt owned by a particular resource. No admission or decision."""
        _, path = _files(directory, resource)
        require(path.is_file() and path.resolve() == path, "execution.not_found")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            row = db.execute(
                "SELECT c.receipt, o.context, c.settled, t.report FROM commands c JOIN origins o ON o.id=c.id "
                "LEFT JOIN terminations t ON t.grant_id=c.grant_id WHERE c.id=? AND c.grant_id=?",
                (command_id, grant)).fetchone()
        require(row, "execution.not_found")
        receipt, origin = json.loads(row[0]), json.loads(row[1])
        require(receipt["id"] == command_id and origin["resource"] == resource
                and origin["instance_id"] == instance_id and origin["release"] == release,
                "execution.wrong_resource")
        return dict(receipt=receipt, grant=grant, release=release, settled=bool(row[2]),
                    stop_report=json.loads(row[3]) if row[3] else None)

    @staticmethod
    def confirmed_process(directory, grant, command_id, *, exited):
        """Only closed, settled transitions. A stop cannot be used after another process effect."""
        with _review_transaction(directory, PROCESS_RESOURCE) as db:
            require(not _unsettled(db), "execution.process_reconciliation_required")
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            require("confirmations" in tables, "session.start_not_recorded")
            row = db.execute(
                "SELECT o.context, c.receipt, f.evidence, t.report FROM commands c JOIN origins o ON o.id=c.id "
                "JOIN confirmations f ON f.id=c.id JOIN terminations t ON t.grant_id=c.grant_id "
                "WHERE c.id=? AND c.grant_id=? AND c.settled=1", (command_id, grant)).fetchone()
            require(row, "session.start_not_recorded")
            if exited:
                require(db.execute("SELECT id FROM commands ORDER BY rowid DESC LIMIT 1").fetchone() == (command_id,),
                        "session.stop_superseded")
                identity = None
            else:
                require("process_windows" in tables, "session.start_not_recorded")
                identity = db.execute("SELECT pid, created_at FROM process_windows WHERE id=?", (command_id,)).fetchone()
                require(identity, "session.start_not_recorded")
            return identity, *(json.loads(item) for item in row)

    def lookup(self, grant, command_id, fingerprint=None):
        with closing(self._connect()) as db:
            row = db.execute("SELECT grant_id, fingerprint, receipt FROM commands WHERE id=?", (command_id,)).fetchone()
        if row is None:
            return None
        require(grant == row[0] and (fingerprint is None or fingerprint == row[1]), "execution.id_conflict")
        return json.loads(row[2])

    def insert(self, grant, fingerprint, receipt, *, settled, origin):
        """The reservation and its immutable attribution are one durable fact."""
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO commands VALUES (?,?,?,?,?)",
                       (receipt["id"], grant, fingerprint, json.dumps(receipt), int(settled)))
            db.execute("INSERT INTO origins (id, context) VALUES (?,?)", (receipt["id"], json.dumps(origin)))

    def close_grant(self, grant, report, command_id):
        """A failed cancellation can be recorded, but only full cleanup can acknowledge the owner."""
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO terminations VALUES (?,?)", (grant, json.dumps(report)))
            if command_id is None:
                return
            require(report["grant"] == grant and report["cancellation"] == "returned"
                    and report["command_id"] == command_id, "execution.invalid_stop_report")
            cursor = db.execute("UPDATE origins SET closed_at_ns=? WHERE id=? AND closed_at_ns IS NULL "
                                "AND EXISTS (SELECT 1 FROM commands WHERE id=? AND grant_id=? AND NOT settled)",
                                (time_ns(), command_id, command_id, grant))
            require(cursor.rowcount == 1, "execution.journal_changed")

    def finish(self, grant, receipt, *, settled=False):
        with closing(self._connect()) as db:
            cursor = db.execute("UPDATE commands SET receipt=?, settled=? WHERE id=? AND grant_id=? AND NOT settled",
                                (json.dumps(receipt), int(settled), receipt["id"], grant))
            require(cursor.rowcount == 1, "execution.journal_changed")

    def confirm(self, grant, command_id, *, proof=None, local_identity=None):
        with closing(self._connect()) as db, db:
            if proof is not None:
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE TABLE IF NOT EXISTS confirmations (id TEXT PRIMARY KEY, evidence TEXT NOT NULL)")
                db.execute("INSERT INTO confirmations VALUES (?,?)", (command_id, json.dumps(proof, allow_nan=False)))
                if local_identity is not None:
                    # Only the local window owner can use this selector. Keep it out of review snapshots.
                    db.execute("CREATE TABLE IF NOT EXISTS process_windows (id TEXT PRIMARY KEY, "
                               "pid INTEGER NOT NULL, created_at INTEGER NOT NULL)")
                    db.execute("INSERT INTO process_windows VALUES (?,?,?)", (command_id, *local_identity))
            cursor = db.execute("UPDATE commands SET settled=1 WHERE id=? AND grant_id=? AND NOT settled",
                                (command_id, grant))
            require(cursor.rowcount == 1, "execution.journal_changed")

    def close(self):
        if self._process_lock is not None:
            self._process_lock.close()
        self._lock.close()
