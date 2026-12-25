"""Bounded durable settings history. Persisted values and runtime receipts differ."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
import sqlite3
import threading
from uuid import uuid4

from settings_core.stores import SettingsStoreError
from utils.app_paths import get_runtime_file
from .settings_history_contracts import (
    MAX_HISTORY_BYTES, MAX_RECORD_BYTES, STORE_IDS, SettingsHistoryError,
    SettingsChangeAttribution, changed_settings_values, current_settings_change, exact_json,
    safe_flat_values, safe_settings_values, settings_change, user_settings_change, safe_key, _text,
)

logger = logging.getLogger(__name__)
MAX_GROUPS = 500
MAX_CHECKPOINTS = 20


def _now():
    return datetime.now(timezone.utc).isoformat()


class SettingsHistory:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self._connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS groups (
                    id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
                    actor TEXT NOT NULL, label TEXT NOT NULL, metadata TEXT NOT NULL,
                    application TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS writes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, operation_id TEXT NOT NULL,
                    created_at TEXT NOT NULL, store_id TEXT NOT NULL,
                    changes TEXT NOT NULL, persisted INTEGER,
                    FOREIGN KEY(operation_id) REFERENCES groups(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS checkpoints (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL,
                    task_id TEXT NOT NULL, stores TEXT NOT NULL
                );
            """)

    @contextmanager
    def _connection(self):
        with self._lock:
            db = sqlite3.connect(self.path, timeout=5)
            try:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys=ON")
                page_size = db.execute("PRAGMA page_size").fetchone()[0]
                db.execute(f"PRAGMA max_page_count={MAX_HISTORY_BYTES // page_size}")
                with db:
                    yield db
            finally:
                db.close()

    def _prune(self, db, *, current_operation=""):
        # Ambiguous receipts are retained. Eviction must not invent a known
        # result after a crash or after a failed final history mark.
        count = db.execute("SELECT COUNT(*) FROM groups").fetchone()[0]
        excess = count - MAX_GROUPS
        if excess > 0:
            rows = db.execute("""
                SELECT g.id FROM groups g WHERE g.id != ?
                AND NOT EXISTS (SELECT 1 FROM writes w WHERE w.operation_id=g.id AND w.persisted IS NULL)
                ORDER BY g.created_at, g.rowid LIMIT ?
            """, (current_operation, excess)).fetchall()
            if len(rows) < excess:
                raise SettingsHistoryError("settings.history.pending_limit")
            db.executemany("DELETE FROM groups WHERE id=?", [(row[0],) for row in rows])

    def _reserve_capacity(self, db, byte_count, *, current_operation=""):
        """Evict completed history before SQLite reaches its physical cap."""
        while True:
            page_size = db.execute("PRAGMA page_size").fetchone()[0]
            pages = db.execute("PRAGMA page_count").fetchone()[0]
            free = db.execute("PRAGMA freelist_count").fetchone()[0]
            if (pages - free) * page_size + byte_count + 64 * 1024 <= MAX_HISTORY_BYTES:
                return
            oldest = db.execute("""
                SELECT g.id FROM groups g WHERE g.id != ?
                AND NOT EXISTS (SELECT 1 FROM writes w WHERE w.operation_id=g.id AND w.persisted IS NULL)
                ORDER BY g.created_at,g.rowid LIMIT 1
            """, (current_operation,)).fetchone()
            if oldest is None:
                raise SettingsHistoryError("settings.history.capacity_exceeded")
            db.execute("DELETE FROM groups WHERE id=?", (oldest[0],))

    @contextmanager
    def track_write(self, store_id, before, after, *, labels=None, apply_boundaries=None,
                    before_known=True):
        if store_id not in STORE_IDS:
            raise SettingsHistoryError("settings.history.invalid_store")
        before, after = safe_flat_values(before), safe_flat_values(after)
        changes = []
        labels, apply_boundaries = labels or {}, apply_boundaries or {}
        for key in sorted(set(before) | set(after)):
            before_present, after_present = key in before, key in after
            if (before_known and before_present == after_present
                    and exact_json(before.get(key)) == exact_json(after.get(key))):
                continue
            changes.append({"store_id": store_id, "key": key,
                "before": before.get(key), "after": after.get(key),
                "before_present": before_present if before_known else None,
                "after_present": after_present,
                "label": _text(labels.get(key, key)),
                "apply_boundary": _text(apply_boundaries.get(key, "not_verified")),
            })
            if not before_known:
                changes[-1]["before_known"] = False
        if not changes:
            yield []
            return
        payload = exact_json(changes)
        attribution = current_settings_change() or SettingsChangeAttribution()
        created_at = _now()
        with self._connection() as db:
            self._reserve_capacity(db, len(payload.encode("utf-8")), current_operation=attribution.operation_id)
            db.execute("INSERT OR IGNORE INTO groups(id,created_at,actor,label,metadata) VALUES(?,?,?,?,?)",
                       (attribution.operation_id, created_at, attribution.actor,
                        attribution.label, exact_json(attribution.metadata())))
            row = db.execute("SELECT actor,metadata FROM groups WHERE id=?", (attribution.operation_id,)).fetchone()
            if row["actor"] != attribution.actor or row["metadata"] != exact_json(attribution.metadata()):
                raise SettingsHistoryError("settings.history.operation_origin_changed")
            cursor = db.execute("INSERT INTO writes(operation_id,created_at,store_id,changes) VALUES(?,?,?,?)",
                (attribution.operation_id, created_at, store_id, payload))
            row_id = cursor.lastrowid
            self._prune(db, current_operation=attribution.operation_id)
        attribution.row_ids.append(row_id)
        try:
            yield [row_id]
        except Exception:
            self._finish_write(row_id, persisted=False)
            raise
        else:
            self._finish_write(row_id, persisted=True)

    def _finish_write(self, row_id, *, persisted):
        try:
            with self._connection() as db:
                db.execute("UPDATE writes SET persisted=? WHERE id=?", (int(persisted), row_id))
        except (sqlite3.Error, OSError):
            # A failed history acknowledgment cannot undo, replay, or falsely
            # report failure of a write that the owner already persisted.
            logger.exception("settings.history.final_mark_failed; pending receipt retained")

    def set_application(self, operation_id, applied, details=None):
        _text(operation_id)
        _text(applied)
        details = details or {}
        if not isinstance(details, dict):
            raise SettingsHistoryError("settings.history.invalid_receipt")
        allowed = {"error_code", "persisted", "verified_live_keys", "ui_drafts_preserved",
                   "owner_projection_error", "current_read_error", "apply_boundaries"}
        clean = {}
        for key, value in details.items():
            if key not in allowed:
                continue
            if key == "verified_live_keys":
                if not isinstance(value, (list, tuple)) or not all(safe_key(item) for item in value):
                    raise SettingsHistoryError("settings.history.invalid_receipt")
            elif key in {"persisted", "ui_drafts_preserved"}:
                if type(value) is not bool:
                    raise SettingsHistoryError("settings.history.invalid_receipt")
            elif key == "apply_boundaries":
                if not isinstance(value, dict) or not all(safe_key(item) and isinstance(boundary, str) and len(boundary) <= 256 for item, boundary in value.items()):
                    raise SettingsHistoryError("settings.history.invalid_receipt")
            elif not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{0,256}", value):
                raise SettingsHistoryError("settings.history.invalid_receipt")
            clean[key] = value
        payload = exact_json({"applied": applied, "details": clean})
        with self._connection() as db:
            cursor = db.execute("UPDATE groups SET application=? WHERE id=?", (payload, operation_id))
            if not cursor.rowcount:
                raise KeyError(operation_id)

    def list_changes(self, actor="all"):
        if actor not in {"all", "user", "agent", "system", "unknown"}:
            raise SettingsHistoryError("settings.history.invalid_actor")
        with self._connection() as db:
            rows = db.execute("SELECT * FROM groups " + ("WHERE actor=? " if actor != "all" else "")
                              + "ORDER BY created_at DESC,rowid DESC", (() if actor == "all" else (actor,))).fetchall()
            result = []
            for group in rows:
                writes = db.execute("SELECT * FROM writes WHERE operation_id=? ORDER BY id", (group["id"],)).fetchall()
                changes = {}
                evidence = []
                for write in writes:
                    persisted_write = None if write["persisted"] is None else bool(write["persisted"])
                    write_changes = json.loads(write["changes"])
                    evidence.append({"id": write["id"], "created_at": write["created_at"],
                                     "store_id": write["store_id"], "persisted": persisted_write,
                                     "changes": write_changes})
                    for item in write_changes:
                        identity = (item["store_id"], item["key"])
                        if identity in changes:
                            merged = changes[identity]
                            if merged["persisted"] is True and persisted_write is not True:
                                # An attempted value cannot overwrite the last
                                # successful owner receipt. Keep it in writes.
                                continue
                            if merged["persisted"] is not True and persisted_write is True:
                                changes[identity] = dict(item)
                                changes[identity]["persisted"] = True
                                continue
                            merged["after"] = item["after"]
                            merged["after_present"] = item["after_present"]
                        else:
                            changes[identity] = dict(item)
                        changes[identity]["persisted"] = persisted_write
                statuses = [row["persisted"] for row in writes]
                persisted = None if None in statuses else all(statuses)
                result.append({"id": group["id"], "created_at": group["created_at"],
                    "time": group["created_at"], "actor": group["actor"], "label": group["label"],
                    "source": group["label"], "metadata": json.loads(group["metadata"]),
                    "changes": list(changes.values()), "persisted": persisted,
                    "partial": any(status == 1 for status in statuses) and any(status != 1 for status in statuses),
                    "writes": evidence,
                    "row_ids": [row["id"] for row in writes],
                    "application": json.loads(group["application"]),
                })
            return result

    def save_checkpoint(self, name, stores, *, task_id=""):
        name, task_id = _text(name), _text(task_id)
        if not name.strip() or not isinstance(stores, dict) or not stores:
            raise SettingsHistoryError("settings.history.invalid_checkpoint")
        if any(store not in STORE_IDS for store in stores):
            raise SettingsHistoryError("settings.history.invalid_store")
        clean = {store: safe_flat_values(values) for store, values in stores.items()}
        payload = exact_json(clean)
        checkpoint = {"id": uuid4().hex, "name": name, "created_at": _now(), "task_id": task_id, "stores": clean}
        with self._connection() as db:
            self._reserve_capacity(db, len(payload.encode("utf-8")))
            count = db.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0]
            if count >= MAX_CHECKPOINTS:
                oldest = db.execute("SELECT id FROM checkpoints WHERE task_id != '' ORDER BY created_at,rowid LIMIT 1").fetchone()
                if oldest is None:
                    raise SettingsHistoryError("settings.history.named_checkpoint_limit")
                db.execute("DELETE FROM checkpoints WHERE id=?", (oldest[0],))
            db.execute("INSERT INTO checkpoints VALUES(?,?,?,?,?)", tuple(checkpoint[key] for key in ("id", "name", "created_at", "task_id")) + (payload,))
        return checkpoint

    def list_checkpoints(self):
        with self._connection() as db:
            return [{**dict(row), "stores": json.loads(row["stores"])} for row in db.execute(
                "SELECT * FROM checkpoints ORDER BY created_at DESC,rowid DESC")]

    def get_checkpoint(self, checkpoint_id):
        with self._connection() as db:
            row = db.execute("SELECT * FROM checkpoints WHERE id=?", (checkpoint_id,)).fetchone()
            if row is None:
                raise KeyError(checkpoint_id)
            return {**dict(row), "stores": json.loads(row["stores"])}

    def delete_checkpoint(self, checkpoint_id):
        """Delete one explicitly selected checkpoint; retain its change history."""
        _text(checkpoint_id)
        with self._connection() as db:
            cursor = db.execute("DELETE FROM checkpoints WHERE id=?", (checkpoint_id,))
            return bool(cursor.rowcount)


def default_settings_history_path():
    """Return the canonical path without creating a directory or database."""
    path = Path(get_runtime_file("settings_modules", "settings.json"))
    return path.parent / (path.stem + ".history") / "history.sqlite3"


def get_settings_history(manager=None):
    attribution = current_settings_change()
    if manager is None and attribution is not None and attribution.history is not None:
        return attribution.history
    settings_path = getattr(manager, "settings_path", None)
    if settings_path is None:
        return SettingsHistory(default_settings_history_path())
    path = Path(settings_path)
    history_path = path.parent / (path.stem + ".history") / "history.sqlite3"
    if manager is not None:
        history = getattr(manager, "_settings_change_history", None)
        if history is not None and history.path == history_path:
            return history
    history = SettingsHistory(history_path)
    if manager is not None:
        manager._settings_change_history = history
    return history


class CentralSettingsHistoryStore:
    """One owner store boundary covers typed service writes and full saves."""
    def __init__(self, store, manager):
        self.store, self.manager = store, manager
        self.path = store.path
        self._held_writer_lock = None
        self._allow_unavailable_reset = False
        # The revision read by ``commit`` for the write it is publishing; valid
        # only while this owner holds the writer lock.
        self._transaction_revision = None

    def load(self):
        return self.store.load()

    @contextmanager
    def read_transaction(self):
        """Observe one persisted revision without publishing session edits."""
        with self._writer_transaction():
            yield self.store.load()

    def commit(self, prepare, *, publish):
        """Prepare against fresh disk values and publish under one writer lock.

        ``prepare`` receives the persisted revision and must not modify it:
        ``save`` records the change against that same revision instead of
        reading the file a second time inside the transaction.
        """
        with self._writer_transaction():
            persisted = self.store.load()
            candidate = prepare(persisted)
            previous = self._transaction_revision
            self._transaction_revision = (persisted,)
            try:
                publish(candidate)
            finally:
                self._transaction_revision = previous
            return candidate

    def reset(self, values, *, publish):
        """Only an explicit owner reset can replace an unreadable old store."""
        with self._writer_transaction():
            self._allow_unavailable_reset = True
            try:
                publish(values)
                return values
            finally:
                self._allow_unavailable_reset = False

    @contextmanager
    def _writer_transaction(self):
        from project_core.locking import AdvisoryFileLock

        with self.manager._save_lock:
            if self._held_writer_lock is not None:
                # RLock makes this state local to the same owner/thread. A
                # checked restore can call the normal writer without re-locking
                # the OS handle; a second manager must acquire its own handle.
                yield
                return
            path = Path(self.path).expanduser().resolve()
            path.parent.mkdir(parents=True, exist_ok=True)
            # Desktop and detached Code share this store. A short concurrent
            # write is contention, not a persistence failure; keep the wait
            # bounded and preserve the same OS lock and checked-write guard.
            with AdvisoryFileLock(path.with_suffix(path.suffix + ".lock"),
                                  timeout_seconds=1.0) as lock:
                self._held_writer_lock = lock
                try:
                    yield
                finally:
                    self._held_writer_lock = None

    @contextmanager
    def checked_write(self, expected_snapshot):
        """Keep the persisted revision current through owner validation/write."""
        with self._writer_transaction():
            current = json.dumps(self.store.load(), ensure_ascii=False, sort_keys=True,
                                 allow_nan=False, separators=(",", ":"))
            expected = json.dumps(expected_snapshot, ensure_ascii=False, sort_keys=True,
                                  allow_nan=False, separators=(",", ":"))
            if current != expected:
                raise SettingsHistoryError("settings.history.owner_state_stale")
            yield

    def save(self, values):
        from .agent_settings import apply_boundary
        manager = self.manager
        registry = manager._settings_registry
        with self._writer_transaction():
            if self._transaction_revision is not None:
                (persisted,) = self._transaction_revision
            else:
                try:
                    persisted = self.store.load()
                except (SettingsStoreError, OSError):
                    if not self._allow_unavailable_reset:
                        raise
                    persisted = None
            if persisted is None:
                # The old file is unreadable: every current value is recorded.
                before, after = {}, safe_settings_values(values, registry)
            else:
                before, after = changed_settings_values(persisted, values, registry)
            attribution = current_settings_change()
            history = (attribution.history if attribution is not None else None) or get_settings_history(manager)
            labels = {}
            for key in set(before) | set(after):
                spec = registry.get(key)
                labels[key] = (spec.description or spec.key) if spec is not None else key
            with history.track_write("central", before, after, labels=labels,
                                     apply_boundaries={key: apply_boundary(key) for key in after},
                                     before_known=persisted is not None):
                self.store.save(values)
