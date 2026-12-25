"""SQLite schema for the small local training-run control protocol."""

from __future__ import annotations

import sqlite3

from project_core.serialization import sha256_bytes
RUN_CONTROL_SCHEMA_VERSION = 5

RUN_CONTROL_DDL = (
    """
    CREATE TABLE IF NOT EXISTS runs (
        run_id TEXT PRIMARY KEY,
        experiment_id TEXT NOT NULL,
        spec_ref TEXT NOT NULL,
        spec_digest TEXT NOT NULL CHECK (
            length(spec_digest) = 71
            AND substr(spec_digest, 1, 7) = 'sha256:'
            AND substr(spec_digest, 8) NOT GLOB '*[^0-9a-f]*'
        ),
        state TEXT NOT NULL CHECK (
            state IN (
                'created', 'preflight', 'queued', 'running', 'evaluating',
                'exporting', 'completed', 'failed', 'cancelled', 'interrupted'
            )
        ),
        revision INTEGER NOT NULL CHECK (revision >= 1),
        active_attempt_id TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        terminal_at TEXT,
        CHECK (
            (state IN ('completed', 'failed', 'cancelled') AND terminal_at IS NOT NULL)
            OR
            (state NOT IN ('completed', 'failed', 'cancelled') AND terminal_at IS NULL)
        ),
        FOREIGN KEY (run_id, active_attempt_id)
            REFERENCES attempts(run_id, attempt_id)
            DEFERRABLE INITIALLY DEFERRED
    )
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS attempts (
        attempt_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL,
        attempt_number INTEGER NOT NULL CHECK (attempt_number >= 1),
        state TEXT NOT NULL CHECK (
            state IN (
                'created', 'preparing', 'running', 'validating', 'cancelling',
                'completed', 'failed', 'cancelled', 'interrupted'
            )
        ),
        revision INTEGER NOT NULL CHECK (revision >= 1),
        process_identity_payload BLOB CHECK (
            process_identity_payload IS NULL OR (
                typeof(process_identity_payload) = 'blob'
                AND length(process_identity_payload) BETWEEN 1 AND 4096
            )
        ),
        process_identity_sha256 TEXT CHECK (
            process_identity_sha256 IS NULL OR (
                length(process_identity_sha256) = 71
                AND substr(process_identity_sha256, 1, 7) = 'sha256:'
                AND substr(process_identity_sha256, 8) NOT GLOB '*[^0-9a-f]*'
            )
        ),
        worker_identity_payload BLOB CHECK (
            worker_identity_payload IS NULL OR (
                typeof(worker_identity_payload) = 'blob'
                AND length(worker_identity_payload) BETWEEN 1 AND 4096
            )
        ),
        worker_identity_sha256 TEXT CHECK (
            worker_identity_sha256 IS NULL OR (
                length(worker_identity_sha256) = 71
                AND substr(worker_identity_sha256, 1, 7) = 'sha256:'
                AND substr(worker_identity_sha256, 8) NOT GLOB '*[^0-9a-f]*'
            )
        ),
        launch_nonce TEXT,
        resume_checkpoint_ref TEXT,
        resume_checkpoint_digest TEXT,
        created_at TEXT NOT NULL,
        started_at TEXT,
        heartbeat_at TEXT,
        terminal_at TEXT,
        terminal_failure_code TEXT,
        UNIQUE (run_id, attempt_number),
        UNIQUE (run_id, attempt_id),
        CHECK (
            (resume_checkpoint_ref IS NULL AND resume_checkpoint_digest IS NULL)
            OR
            (
                resume_checkpoint_ref IS NOT NULL
                AND resume_checkpoint_digest IS NOT NULL
                AND length(resume_checkpoint_digest) = 71
                AND substr(resume_checkpoint_digest, 1, 7) = 'sha256:'
                AND substr(resume_checkpoint_digest, 8) NOT GLOB '*[^0-9a-f]*'
            )
        ),
        CHECK (
            (process_identity_payload IS NULL AND process_identity_sha256 IS NULL AND launch_nonce IS NULL)
            OR
            (process_identity_payload IS NOT NULL AND process_identity_sha256 IS NOT NULL AND launch_nonce IS NOT NULL)
        ),
        CHECK (
            (worker_identity_payload IS NULL AND worker_identity_sha256 IS NULL)
            OR
            (worker_identity_payload IS NOT NULL AND worker_identity_sha256 IS NOT NULL
                AND process_identity_payload IS NOT NULL)
        ),
        CHECK (
            (state IN ('completed', 'failed', 'cancelled', 'interrupted') AND terminal_at IS NOT NULL)
            OR
            (state NOT IN ('completed', 'failed', 'cancelled', 'interrupted') AND terminal_at IS NULL)
        ),
        FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE RESTRICT
    )
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS execution_ownership (
        run_id TEXT NOT NULL,
        attempt_id TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK (revision >= 1),
        containment_payload BLOB CHECK (
            containment_payload IS NULL OR (
                typeof(containment_payload) = 'blob'
                AND length(containment_payload) BETWEEN 1 AND 8192
            )
        ),
        containment_sha256 TEXT CHECK (
            containment_sha256 IS NULL OR (
                length(containment_sha256) = 71
                AND substr(containment_sha256, 1, 7) = 'sha256:'
                AND substr(containment_sha256, 8) NOT GLOB '*[^0-9a-f]*'
            )
        ),
        activation_payload BLOB CHECK (
            activation_payload IS NULL OR (
                typeof(activation_payload) = 'blob'
                AND length(activation_payload) BETWEEN 1 AND 8192
            )
        ),
        activation_sha256 TEXT CHECK (
            activation_sha256 IS NULL OR (
                length(activation_sha256) = 71
                AND substr(activation_sha256, 1, 7) = 'sha256:'
                AND substr(activation_sha256, 8) NOT GLOB '*[^0-9a-f]*'
            )
        ),
        cleanup_payload BLOB CHECK (
            cleanup_payload IS NULL OR (
                typeof(cleanup_payload) = 'blob'
                AND length(cleanup_payload) BETWEEN 1 AND 8192
            )
        ),
        cleanup_sha256 TEXT CHECK (
            cleanup_sha256 IS NULL OR (
                length(cleanup_sha256) = 71
                AND substr(cleanup_sha256, 1, 7) = 'sha256:'
                AND substr(cleanup_sha256, 8) NOT GLOB '*[^0-9a-f]*'
            )
        ),
        recovery_payload BLOB CHECK (
            recovery_payload IS NULL OR (
                typeof(recovery_payload) = 'blob'
                AND length(recovery_payload) BETWEEN 1 AND 8192
            )
        ),
        recovery_sha256 TEXT CHECK (
            recovery_sha256 IS NULL OR (
                length(recovery_sha256) = 71
                AND substr(recovery_sha256, 1, 7) = 'sha256:'
                AND substr(recovery_sha256, 8) NOT GLOB '*[^0-9a-f]*'
            )
        ),
        reservation_payload BLOB CHECK (
            reservation_payload IS NULL OR (
                typeof(reservation_payload) = 'blob'
                AND length(reservation_payload) BETWEEN 1 AND 8192
            )
        ),
        reservation_sha256 TEXT CHECK (
            reservation_sha256 IS NULL OR (
                length(reservation_sha256) = 71
                AND substr(reservation_sha256, 1, 7) = 'sha256:'
                AND substr(reservation_sha256, 8) NOT GLOB '*[^0-9a-f]*'
            )
        ),
        reservation_failure_code TEXT,
        PRIMARY KEY (run_id, attempt_id),
        CHECK ((containment_payload IS NULL) = (containment_sha256 IS NULL)),
        CHECK ((activation_payload IS NULL) = (activation_sha256 IS NULL)),
        CHECK ((cleanup_payload IS NULL) = (cleanup_sha256 IS NULL)),
        CHECK ((recovery_payload IS NULL) = (recovery_sha256 IS NULL)),
        CHECK ((reservation_payload IS NULL) = (reservation_sha256 IS NULL)),
        CHECK (activation_payload IS NULL OR containment_payload IS NOT NULL),
        CHECK (reservation_failure_code IS NULL OR (
            (reservation_payload IS NOT NULL OR recovery_payload IS NOT NULL)
            AND length(reservation_failure_code) BETWEEN 1 AND 160
        )),
        FOREIGN KEY (run_id, attempt_id)
            REFERENCES attempts(run_id, attempt_id) ON DELETE RESTRICT
    )
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS leases (
        run_id TEXT NOT NULL,
        nonce TEXT NOT NULL,
        attempt_id TEXT NOT NULL,
        owner_kind TEXT NOT NULL CHECK (owner_kind IN ('supervisor', 'reconciler')),
        owner_id TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK (revision >= 1),
        acquired_at TEXT NOT NULL,
        heartbeat_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        released_at TEXT,
        release_reason TEXT CHECK (
            release_reason IS NULL OR release_reason IN (
                'superseded', 'expired', 'completed', 'failed', 'cancelled',
                'interrupted'
            )
        ),
        PRIMARY KEY (run_id, nonce),
        UNIQUE (run_id, nonce, attempt_id),
        CHECK (
            (released_at IS NULL AND release_reason IS NULL)
            OR
            (released_at IS NOT NULL AND release_reason IS NOT NULL)
        ),
        FOREIGN KEY (run_id, attempt_id)
            REFERENCES attempts(run_id, attempt_id) ON DELETE RESTRICT
    )
    """.strip(),
    """
    CREATE UNIQUE INDEX IF NOT EXISTS uq_leases_one_active_run
        ON leases(run_id)
        WHERE released_at IS NULL
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS events (
        event_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL,
        attempt_id TEXT NOT NULL,
        lease_nonce TEXT NOT NULL,
        sequence INTEGER NOT NULL CHECK (sequence >= 1),
        run_revision INTEGER NOT NULL CHECK (run_revision >= 1),
        event_type TEXT NOT NULL CHECK (
            event_type IN (
                'attempt_started', 'phase_changed', 'progress_reported',
                'metric_reported', 'checkpoint_published', 'execution_cleanup_pending',
                'command_acknowledged', 'run_completed', 'run_failed',
                'run_cancelled', 'run_interrupted'
            )
        ),
        canonical_payload BLOB NOT NULL CHECK (
            typeof(canonical_payload) = 'blob'
            AND length(canonical_payload) BETWEEN 1 AND 262144
        ),
        payload_sha256 TEXT NOT NULL CHECK (
            length(payload_sha256) = 71
            AND substr(payload_sha256, 1, 7) = 'sha256:'
            AND substr(payload_sha256, 8) NOT GLOB '*[^0-9a-f]*'
        ),
        occurred_at TEXT NOT NULL,
        UNIQUE (run_id, sequence),
        UNIQUE (run_id, event_id, attempt_id, lease_nonce),
        FOREIGN KEY (run_id, lease_nonce, attempt_id)
            REFERENCES leases(run_id, nonce, attempt_id) ON DELETE RESTRICT
    )
    """.strip(),
    """
    CREATE TABLE IF NOT EXISTS commands (
        command_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL,
        attempt_id TEXT NOT NULL,
        sequence INTEGER NOT NULL CHECK (sequence >= 1),
        expected_run_revision INTEGER NOT NULL CHECK (expected_run_revision >= 1),
        expected_lease_nonce TEXT NOT NULL,
        command_type TEXT NOT NULL CHECK (command_type = 'cancel'),
        canonical_payload BLOB NOT NULL CHECK (
            typeof(canonical_payload) = 'blob'
            AND length(canonical_payload) BETWEEN 1 AND 65536
        ),
        payload_sha256 TEXT NOT NULL CHECK (
            length(payload_sha256) = 71
            AND substr(payload_sha256, 1, 7) = 'sha256:'
            AND substr(payload_sha256, 8) NOT GLOB '*[^0-9a-f]*'
        ),
        state TEXT NOT NULL CHECK (state IN ('pending', 'accepted', 'applied')),
        requested_by_actor_ref TEXT NOT NULL,
        correlation_id TEXT NOT NULL,
        created_at TEXT NOT NULL,
        acknowledged_at TEXT,
        ack_event_id TEXT,
        failure_code TEXT,
        UNIQUE (run_id, sequence),
        CHECK (
            (state = 'pending' AND acknowledged_at IS NULL AND ack_event_id IS NULL AND failure_code IS NULL)
            OR
            (state IN ('accepted', 'applied') AND acknowledged_at IS NOT NULL AND ack_event_id IS NOT NULL AND failure_code IS NULL)
        ),
        FOREIGN KEY (run_id, expected_lease_nonce, attempt_id)
            REFERENCES leases(run_id, nonce, attempt_id) ON DELETE RESTRICT,
        FOREIGN KEY (
            run_id, ack_event_id, attempt_id, expected_lease_nonce
        ) REFERENCES events(
            run_id, event_id, attempt_id, lease_nonce
        ) ON DELETE RESTRICT
    )
    """.strip(),
)

RUN_CONTROL_DDL_SHA256 = sha256_bytes(
    ("\n;\n".join(RUN_CONTROL_DDL) + "\n").encode("utf-8")
)

RUN_CONTROL_TABLE_COLUMNS = {
    "runs": (
        "run_id",
        "experiment_id",
        "spec_ref",
        "spec_digest",
        "state",
        "revision",
        "active_attempt_id",
        "created_at",
        "updated_at",
        "terminal_at",
    ),
    "attempts": (
        "attempt_id",
        "run_id",
        "attempt_number",
        "state",
        "revision",
        "process_identity_payload",
        "process_identity_sha256",
        "worker_identity_payload",
        "worker_identity_sha256",
        "launch_nonce",
        "resume_checkpoint_ref",
        "resume_checkpoint_digest",
        "created_at",
        "started_at",
        "heartbeat_at",
        "terminal_at",
        "terminal_failure_code",
    ),
    "execution_ownership": (
        "run_id", "attempt_id", "revision",
        "containment_payload", "containment_sha256",
        "activation_payload", "activation_sha256",
        "cleanup_payload", "cleanup_sha256",
        "recovery_payload", "recovery_sha256",
        "reservation_payload", "reservation_sha256", "reservation_failure_code",
    ),
    "leases": (
        "run_id",
        "nonce",
        "attempt_id",
        "owner_kind",
        "owner_id",
        "revision",
        "acquired_at",
        "heartbeat_at",
        "expires_at",
        "released_at",
        "release_reason",
    ),
    "events": (
        "event_id",
        "run_id",
        "attempt_id",
        "lease_nonce",
        "sequence",
        "run_revision",
        "event_type",
        "canonical_payload",
        "payload_sha256",
        "occurred_at",
    ),
    "commands": (
        "command_id",
        "run_id",
        "attempt_id",
        "sequence",
        "expected_run_revision",
        "expected_lease_nonce",
        "command_type",
        "canonical_payload",
        "payload_sha256",
        "state",
        "requested_by_actor_ref",
        "correlation_id",
        "created_at",
        "acknowledged_at",
        "ack_event_id",
        "failure_code",
    ),
}

RUN_CONTROL_REQUIRED_INDEXES = frozenset({"uq_leases_one_active_run"})


class RunControlSchemaError(RuntimeError):
    """The database cannot host the current local run-control schema."""


def configure_run_control_durability(connection: sqlite3.Connection) -> None:
    """Require FULL synchronization on this connection before schema or writes."""

    if not isinstance(connection, sqlite3.Connection):
        raise TypeError("connection must be sqlite3.Connection")
    if connection.in_transaction:
        raise RunControlSchemaError("durability setup requires no active transaction")
    connection.execute("PRAGMA synchronous = FULL")
    row = connection.execute("PRAGMA synchronous").fetchone()
    if row is None or type(row[0]) is not int or row[0] != 2:
        raise RunControlSchemaError("Run-control connection requires synchronous FULL")


def _attest_database_integrity(connection: sqlite3.Connection) -> None:
    quick_check = tuple(
        str(row[0]) for row in connection.execute("PRAGMA quick_check")
    )
    if quick_check != ("ok",):
        raise RunControlSchemaError(
            f"Run-control database quick_check failed: {quick_check!r}"
        )
    foreign_key_failures = tuple(connection.execute("PRAGMA foreign_key_check"))
    if foreign_key_failures:
        raise RunControlSchemaError(
            "Run-control database contains foreign-key violations"
        )


def apply_run_control_schema(connection: sqlite3.Connection) -> None:
    """Install the current development schema or open an exact table set."""

    if not isinstance(connection, sqlite3.Connection):
        raise TypeError("connection must be sqlite3.Connection")
    if connection.in_transaction:
        raise RunControlSchemaError("schema installation requires no active transaction")

    configure_run_control_durability(connection)
    connection.execute("PRAGMA foreign_keys = ON")
    expected_tables = set(RUN_CONTROL_TABLE_COLUMNS)
    existing_tables = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    if existing_tables and existing_tables != expected_tables:
        raise RunControlSchemaError(
            "Run-control database has a partial or foreign table set: "
            f"{sorted(existing_tables)!r}"
        )
    user_version = connection.execute("PRAGMA user_version").fetchone()[0]
    if user_version != (RUN_CONTROL_SCHEMA_VERSION if existing_tables else 0):
        raise RunControlSchemaError("Run-control database has an obsolete or foreign schema version")
    try:
        connection.execute("BEGIN IMMEDIATE")
        for statement in RUN_CONTROL_DDL:
            connection.execute(statement)
        for table_name, expected_columns in RUN_CONTROL_TABLE_COLUMNS.items():
            actual_columns = tuple(
                str(row[1])
                for row in connection.execute(f'PRAGMA table_info("{table_name}")')
            )
            if actual_columns != expected_columns:
                raise RunControlSchemaError(
                    f"Unexpected columns for {table_name}: {actual_columns!r}"
                )
        _attest_database_integrity(connection)
        actual_indexes = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL"
            )
        }
        missing_indexes = RUN_CONTROL_REQUIRED_INDEXES - actual_indexes
        if missing_indexes:
            raise RunControlSchemaError(
                "Missing run-control indexes: "
                f"{sorted(missing_indexes)!r}"
            )
        connection.execute(f"PRAGMA user_version = {RUN_CONTROL_SCHEMA_VERSION}")
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


__all__ = [
    "RUN_CONTROL_DDL",
    "RUN_CONTROL_DDL_SHA256",
    "RUN_CONTROL_SCHEMA_VERSION",
    "RUN_CONTROL_REQUIRED_INDEXES",
    "RUN_CONTROL_TABLE_COLUMNS",
    "RunControlSchemaError",
    "apply_run_control_schema",
    "configure_run_control_durability",
]
