"""Transactional per-run control store shared by GUI clients and supervisors."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
import math
from pathlib import Path
import sqlite3
from typing import Mapping
from uuid import uuid4

from project_core import (
    canonical_json_bytes,
    parse_canonical_json_bytes,
    sha256_bytes,
    validate_artifact_ref,
    validate_sha256_digest,
    validate_utc_timestamp,
)
from training_experiments.contracts import (
    MAX_RUN_COMMAND_BYTES,
    MAX_RUN_EVENT_BYTES,
    require_valid_run_command,
    require_valid_run_event,
)
from training_experiments.metric_refs import metric_ref_for_name

from .contracts import (
    AttemptState,
    CommandState,
    ProcessIdentity,
    RunState,
    ensure_attempt_transition,
    ensure_command_transition,
    ensure_run_transition,
    validate_stable_identifier,
)
from .schema import RUN_CONTROL_SCHEMA_VERSION, apply_run_control_schema, configure_run_control_durability
from .execution_contracts import (
    MAX_EXECUTION_DOCUMENT_BYTES,
    EXECUTION_CLEANUP_PENDING_REASONS,
    ContainmentIdentity,
    ExecutionActivation,
    ExecutionCleanupEvidence,
    ExecutionOwnershipSnapshot,
    ExecutionRecoveryEvidence,
    FinalizationKind,
    FinalizationReservation,
    bounded_execution_bytes,
    containment_from_document,
    containment_to_document,
)
from screph_process.linux_scope_contracts import LinuxScopeTargetExitReceipt, LinuxScopeTargetIdentity
from screph_process.linux_scope_recovery import LinuxScopeRecoveryIdentity
from screph_process.windows_process_tree_contracts import WindowsProcessTreeIdentity

RUN_COMMAND_SCHEMA_ID = (
    "https://screph.local/schemas/screph-experiment-run-command-1.0.0.schema.json"
)
RUN_EVENT_SCHEMA_ID = (
    "https://screph.local/schemas/screph-experiment-run-event-2.0.0.schema.json"
)
RUN_CONTROL_SUPERVISOR_VERSION = "1.0.0"
DEFAULT_LEASE_SECONDS = 30
MAX_PROCESS_IDENTITY_BYTES = 4096


class RunControlStoreError(RuntimeError):
    """The durable run state is unavailable or violates its accepted contract."""


class RunControlConflictError(RunControlStoreError):
    """A concurrent actor changed the exact run/attempt/lease being addressed."""


class RunControlCancelPendingError(RunControlConflictError):
    """The committed cancel command won before successful finalization."""

    def __init__(self, command_id: str) -> None:
        self.command_id = validate_stable_identifier(command_id, field_name="command_id")
        super().__init__(f"Cancel command {command_id} precedes finalization")


class RunControlPrimaryFailureError(RunControlConflictError):
    """A primary execution failure cannot be replaced with cancellation/success."""

    def __init__(self, failure_code: str) -> None:
        self.failure_code = validate_stable_identifier(failure_code, field_name="failure_code")
        super().__init__(f"Primary execution failure must be preserved: {failure_code}")


class _ScopedConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


@dataclass(frozen=True, slots=True)
class RunControlSnapshot:
    database_path: str
    run_id: str
    experiment_id: str
    spec_ref: str
    spec_digest: str
    run_state: RunState
    run_revision: int
    run_updated_at: str
    attempt_id: str
    attempt_number: int
    attempt_state: AttemptState
    attempt_revision: int
    attempt_created_at: str
    resume_checkpoint_ref: str | None
    resume_checkpoint_digest: str | None
    process_identity: ProcessIdentity | None
    worker_identity: ProcessIdentity | None
    lease_nonce: str | None
    lease_revision: int | None
    lease_expires_at: str | None
    execution: ExecutionOwnershipSnapshot
    last_event_sequence: int
    last_command_sequence: int

    @property
    def is_terminal(self) -> bool:
        return self.run_state in {
            RunState.COMPLETED,
            RunState.FAILED,
            RunState.CANCELLED,
        }


@dataclass(frozen=True, slots=True)
class RunControlCommand:
    command_id: str
    sequence: int
    command_type: str
    state: CommandState
    payload: dict[str, object]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _utc_text(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _parse_utc(value: object) -> datetime:
    text = validate_utc_timestamp(value)
    return datetime.fromisoformat(text[:-1] + "+00:00")


def _required_text(value: object, *, field_name: str, maximum: int) -> str:
    if type(value) is not str:
        raise TypeError(f"{field_name} must be a string")
    text = value.strip()
    if not text or len(text) > maximum:
        raise ValueError(f"{field_name} must contain 1..{maximum} characters")
    return text


def _encode_process_identity(identity: ProcessIdentity) -> tuple[bytes, str]:
    if type(identity) is not ProcessIdentity:
        raise TypeError("identity must be ProcessIdentity")
    document = identity.to_document()
    ProcessIdentity.from_document(document)
    encoded = canonical_json_bytes(document)
    if len(encoded) > MAX_PROCESS_IDENTITY_BYTES:
        raise ValueError("Process identity exceeds its bounded payload")
    return encoded, sha256_bytes(encoded)


def _decode_process_identity(row: sqlite3.Row, *, worker: bool = False) -> ProcessIdentity | None:
    prefix = "worker_identity" if worker else "process_identity"
    encoded, digest = row[f"{prefix}_payload"], row[f"{prefix}_sha256"]
    if encoded is None and digest is None:
        if not worker and row["launch_nonce"] is not None:
            raise RunControlStoreError("Supervisor launch nonce lacks process identity")
        return None
    if type(encoded) is not bytes or type(digest) is not str:
        raise RunControlStoreError("Process identity payload/digest pair is invalid")
    try:
        if sha256_bytes(encoded) != validate_sha256_digest(digest):
            raise ValueError("identity digest does not match its bytes")
        document = parse_canonical_json_bytes(encoded, max_bytes=MAX_PROCESS_IDENTITY_BYTES)
        identity = ProcessIdentity.from_document(document)
        if identity.attempt_id != row["attempt_id"] or identity.launch_nonce != row["launch_nonce"]:
            raise ValueError("identity does not bind the stored attempt and nonce")
    except Exception as error:
        raise RunControlStoreError("Stored process identity violates its exact contract") from error
    return identity


def _same_process_environment(supervisor: ProcessIdentity, worker: ProcessIdentity) -> bool:
    if supervisor.platform != worker.platform:
        return False
    if supervisor.platform == "linux":
        return all(
            getattr(supervisor.birth, field) == getattr(worker.birth, field)
            for field in ("machine_id", "boot_id", "pid_namespace_inode")
        )
    return True


def _validate_attempt_identities(row: sqlite3.Row) -> tuple[ProcessIdentity | None, ProcessIdentity | None]:
    supervisor = _decode_process_identity(row)
    worker = _decode_process_identity(row, worker=True)
    if worker is not None and (supervisor is None or not _same_process_environment(supervisor, worker)):
        raise RunControlStoreError("Worker identity does not bind its supervisor environment")
    return supervisor, worker


def _encode_execution(document: dict) -> tuple[bytes, str]:
    encoded = bounded_execution_bytes(document)
    return encoded, sha256_bytes(encoded)


def _decode_execution_payload(row: sqlite3.Row, prefix: str, decoder):
    encoded, digest = row[f"{prefix}_payload"], row[f"{prefix}_sha256"]
    if encoded is None and digest is None:
        return None
    if type(encoded) is not bytes or type(digest) is not str:
        raise RunControlStoreError(f"Execution {prefix} payload/digest pair is invalid")
    try:
        if sha256_bytes(encoded) != validate_sha256_digest(digest):
            raise ValueError("execution digest does not match its bytes")
        document = parse_canonical_json_bytes(encoded, max_bytes=MAX_EXECUTION_DOCUMENT_BYTES)
        return decoder(document)
    except Exception as error:
        raise RunControlStoreError(f"Stored execution {prefix} violates its exact contract") from error


def _validate_containment_binding(identity: ContainmentIdentity, supervisor: ProcessIdentity | None) -> None:
    if supervisor is None:
        raise ValueError("Containment lacks an admitted supervisor")
    if type(identity) is LinuxScopeRecoveryIdentity:
        if supervisor.platform != "linux" or (
            identity.machine_id != supervisor.birth.machine_id
            or identity.boot_id != supervisor.birth.boot_id
        ):
            raise ValueError("Linux containment does not bind the supervisor environment")
    elif type(identity) is WindowsProcessTreeIdentity:
        if supervisor.platform != "windows":
            raise ValueError("Windows containment lacks a Windows supervisor")
    else:
        raise TypeError("Invalid containment identity")


def _validate_execution_binding(execution: ExecutionOwnershipSnapshot, attempt: sqlite3.Row) -> None:
    supervisor, worker = _validate_attempt_identities(attempt)
    if execution.containment is not None:
        _validate_containment_binding(execution.containment, supervisor)
    activation = execution.activation
    if worker != (None if activation is None else activation.worker_identity):
        raise ValueError("Worker identity and native activation disagree")
    if activation is not None:
        if supervisor is None or not _same_process_environment(supervisor, activation.worker_identity):
            raise ValueError("Activation does not bind the supervisor environment")
        if activation.worker_identity.launch_nonce != attempt["launch_nonce"]:
            raise ValueError("Activation does not bind the supervisor launch nonce")
        if type(execution.containment) is LinuxScopeRecoveryIdentity:
            if (type(activation.native_identity) is not LinuxScopeTargetIdentity
                    or activation.native_identity.launch_nonce != execution.containment.launch_nonce):
                raise ValueError("Native activation does not bind the original Linux scope")
        elif activation.native_identity != execution.containment:
            raise ValueError("Native activation does not bind the original Windows Job")
    cleanup = execution.cleanup
    if cleanup is not None and cleanup.target_exit is not None and execution.containment is not None:
        if activation is not None:
            if cleanup.target_exit.identity != activation.native_identity:
                raise ValueError("Target exit does not bind the native activation")
        elif type(execution.containment) is LinuxScopeRecoveryIdentity:
            if (type(cleanup.target_exit) is not LinuxScopeTargetExitReceipt
                    or cleanup.target_exit.identity.launch_nonce != execution.containment.launch_nonce):
                raise ValueError("Unacknowledged target exit does not bind the original scope")
        elif cleanup.target_exit.identity != execution.containment:
            raise ValueError("Suspended target exit does not bind the original Windows Job")
    recovery = execution.recovery
    if recovery is not None:
        if recovery.supervisor_identity != supervisor:
            raise ValueError("Recovery absence does not bind the supervisor identity")
        if recovery.scope_result is None and cleanup is None:
            raise ValueError("Recovery lacks a recorded live cleanup or Linux scope proof")
        if recovery.scope_result is not None and type(execution.containment) is not LinuxScopeRecoveryIdentity:
            raise ValueError("Scope proof lacks original Linux containment")
    reservation = execution.reservation
    if reservation is not None and reservation.run_id != attempt["run_id"]:
        raise ValueError("Finalization reservation does not bind the run")


class RunControlStore:
    """One-run SQLite owner with short CAS transactions and canonical wire rows."""

    def __init__(self, path: Path, run_id: str) -> None:
        self.path = Path(path).resolve(strict=True)
        self.run_id = validate_stable_identifier(run_id, field_name="run_id")

    @classmethod
    def create(
        cls,
        path: str | Path,
        *,
        run_id: str,
        experiment_id: str,
        spec_ref: str,
        spec_digest: str,
        attempt_id: str,
    ) -> RunControlStore:
        database_path = Path(path).expanduser().resolve(strict=False)
        run_id = validate_stable_identifier(run_id, field_name="run_id")
        experiment_id = validate_stable_identifier(
            experiment_id,
            field_name="experiment_id",
        )
        attempt_id = validate_stable_identifier(attempt_id, field_name="attempt_id")
        spec_ref = _required_text(spec_ref, field_name="spec_ref", maximum=512)
        spec_digest = validate_sha256_digest(spec_digest)
        database_path.parent.mkdir(parents=True, exist_ok=True)
        timestamp = _utc_text(_utc_now())
        with database_path.open("xb"):
            pass
        connection = None
        try:
            connection = cls._connect_path(database_path)
            apply_run_control_schema(connection)
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO runs(
                    run_id, experiment_id, spec_ref, spec_digest, state, revision,
                    active_attempt_id, created_at, updated_at, terminal_at
                ) VALUES (?, ?, ?, ?, ?, 1, NULL, ?, ?, NULL)
                """,
                (
                    run_id,
                    experiment_id,
                    spec_ref,
                    spec_digest,
                    RunState.CREATED.value,
                    timestamp,
                    timestamp,
                ),
            )
            connection.execute(
                """
                INSERT INTO attempts(
                    attempt_id, run_id, attempt_number, state, revision,
                    process_identity_payload, process_identity_sha256,
                    worker_identity_payload, worker_identity_sha256, launch_nonce,
                    resume_checkpoint_ref, resume_checkpoint_digest,
                    created_at, started_at, heartbeat_at, terminal_at,
                    terminal_failure_code
                ) VALUES (?, ?, 1, ?, 1, NULL, NULL, NULL, NULL, NULL, NULL, NULL, ?, NULL, NULL, NULL, NULL)
                """,
                (attempt_id, run_id, AttemptState.CREATED.value, timestamp),
            )
            connection.execute(
                "UPDATE runs SET active_attempt_id = ? WHERE run_id = ?",
                (attempt_id, run_id),
            )
            connection.execute(
                "INSERT INTO execution_ownership(run_id, attempt_id, revision) VALUES (?, ?, 1)",
                (run_id, attempt_id),
            )
            connection.commit()
            return cls(database_path, run_id)
        except BaseException:
            if connection is not None:
                connection.close()
                connection = None
            database_path.unlink(missing_ok=True)
            raise
        finally:
            if connection is not None:
                connection.close()

    @classmethod
    def open(cls, path: str | Path) -> RunControlStore:
        database_path = Path(path).expanduser().resolve(strict=True)
        connection = cls._connect_path(database_path)
        try:
            apply_run_control_schema(connection)
            connection.execute("BEGIN")
            rows = connection.execute(
                "SELECT run_id FROM runs ORDER BY run_id"
            ).fetchall()
            for attempt in connection.execute("SELECT * FROM attempts"):
                _validate_attempt_identities(attempt)
                cls(database_path, str(attempt["run_id"]))._execution_snapshot(connection, attempt)
        finally:
            connection.close()
        if len(rows) != 1:
            raise RunControlStoreError(
                f"Run-control database must contain exactly one run, found {len(rows)}"
            )
        return cls(database_path, str(rows[0][0]))

    @classmethod
    def inspect_lineage(cls, path: str | Path) -> tuple[RunControlSnapshot, tuple[str, str] | None]:
        """Read one committed run and its completed output in one read transaction.

        Inspection must not apply schema DDL, open a writable connection or
        change SQLite journal settings while the supervisor owns the run.
        """
        database_path = Path(path).expanduser().resolve(strict=True)
        connection = sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("BEGIN")
            if connection.execute("PRAGMA user_version").fetchone()[0] != RUN_CONTROL_SCHEMA_VERSION:
                raise RunControlStoreError("Run-control database schema version changed")
            rows = connection.execute("SELECT run_id FROM runs").fetchall()
            if len(rows) != 1:
                raise RunControlStoreError("Run-control database must contain exactly one run")
            store = cls(database_path, rows[0][0])
            snapshot = store._snapshot(connection)
            output = None
            if snapshot.run_state is RunState.COMPLETED:
                events = connection.execute(
                    "SELECT * FROM events WHERE run_id=? AND attempt_id=? AND event_type='run_completed'",
                    (snapshot.run_id, snapshot.attempt_id),
                ).fetchall()
                if len(events) != 1:
                    raise RunControlStoreError("Completed run is missing its exact output receipt")
                event = store._decode_event_row(events[0])
                if event["run_revision"] != snapshot.run_revision:
                    raise RunControlStoreError("Completion receipt belongs to a different run revision")
                payload = event["payload"]
                output = (validate_artifact_ref(payload["output_manifest_ref"]),
                          validate_sha256_digest(payload["output_manifest_digest"]))
            return snapshot, output
        finally:
            connection.close()

    @staticmethod
    def _connect_path(
        path: Path,
    ) -> sqlite3.Connection:
        if not path.is_file():
            raise FileNotFoundError(str(path))
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(
                f"{path.as_uri()}?mode=rw",
                uri=True,
                timeout=5.0,
                isolation_level=None,
                factory=_ScopedConnection,
            )
            connection.row_factory = sqlite3.Row
            configure_run_control_durability(connection)
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 5000")
            journal_mode = str(
                connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            ).lower()
            if journal_mode != "wal":
                raise RunControlStoreError(
                    f"Run-control filesystem does not support SQLite WAL: {journal_mode!r}"
                )
            return connection
        except Exception as error:
            if connection is not None:
                connection.close()
            if isinstance(error, RunControlStoreError):
                raise
            raise RunControlStoreError(
                f"Cannot open run-control database: {path}"
            ) from error

    def _connect(self) -> sqlite3.Connection:
        connection = self._connect_path(self.path)
        try:
            if connection.execute("PRAGMA user_version").fetchone()[0] != RUN_CONTROL_SCHEMA_VERSION:
                raise RunControlStoreError("Run-control database schema version changed")
            return connection
        except BaseException:
            connection.close()
            raise

    def snapshot(self) -> RunControlSnapshot:
        with self._connect() as connection:
            connection.execute("BEGIN")
            return self._snapshot(connection)

    def _snapshot(self, connection: sqlite3.Connection) -> RunControlSnapshot:
        row = connection.execute(
                """
                SELECT
                    r.run_id, r.experiment_id, r.spec_ref, r.spec_digest,
                    r.state AS run_state, r.revision AS run_revision,
                    r.updated_at AS run_updated_at,
                    a.attempt_id, a.attempt_number,
                    a.state AS attempt_state, a.revision AS attempt_revision,
                    a.created_at AS attempt_created_at,
                    a.resume_checkpoint_ref, a.resume_checkpoint_digest,
                    a.process_identity_payload, a.process_identity_sha256, a.launch_nonce,
                    a.worker_identity_payload, a.worker_identity_sha256,
                    l.nonce AS lease_nonce, l.revision AS lease_revision, l.expires_at AS lease_expires_at,
                    COALESCE((SELECT MAX(sequence) FROM events WHERE run_id = r.run_id), 0)
                        AS last_event_sequence,
                    COALESCE((SELECT MAX(sequence) FROM commands WHERE run_id = r.run_id), 0)
                        AS last_command_sequence
                FROM runs AS r
                JOIN attempts AS a
                    ON a.run_id = r.run_id AND a.attempt_id = r.active_attempt_id
                LEFT JOIN leases AS l
                    ON l.run_id = r.run_id
                    AND l.attempt_id = a.attempt_id
                    AND l.released_at IS NULL
                WHERE r.run_id = ?
                """,
                (self.run_id,),
            ).fetchone()
        if row is None:
            raise RunControlStoreError(f"Run-control record is missing: {self.run_id}")
        process_identity, worker_identity = _validate_attempt_identities(row)
        return RunControlSnapshot(
            database_path=str(self.path),
            run_id=str(row["run_id"]),
            experiment_id=str(row["experiment_id"]),
            spec_ref=str(row["spec_ref"]),
            spec_digest=str(row["spec_digest"]),
            run_state=RunState(str(row["run_state"])),
            run_revision=int(row["run_revision"]),
            run_updated_at=str(row["run_updated_at"]),
            attempt_id=str(row["attempt_id"]),
            attempt_number=int(row["attempt_number"]),
            attempt_state=AttemptState(str(row["attempt_state"])),
            attempt_revision=int(row["attempt_revision"]),
            attempt_created_at=str(row["attempt_created_at"]),
            resume_checkpoint_ref=(
                str(row["resume_checkpoint_ref"])
                if row["resume_checkpoint_ref"] is not None
                else None
            ),
            resume_checkpoint_digest=(
                str(row["resume_checkpoint_digest"])
                if row["resume_checkpoint_digest"] is not None
                else None
            ),
            process_identity=process_identity,
            worker_identity=worker_identity,
            lease_nonce=(
                str(row["lease_nonce"]) if row["lease_nonce"] is not None else None
            ),
            lease_revision=row["lease_revision"],
            lease_expires_at=(
                str(row["lease_expires_at"])
                if row["lease_expires_at"] is not None
                else None
            ),
            last_event_sequence=int(row["last_event_sequence"]),
            last_command_sequence=int(row["last_command_sequence"]),
            execution=self._execution_snapshot(connection, row),
        )

    def record_supervisor_launch(
        self,
        identity: ProcessIdentity,
    ) -> RunControlSnapshot:
        """Record the detached process identity before it acquires its lease."""

        encoded, digest = _encode_process_identity(identity)
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                run, attempt = self._current_rows(connection)
                self._require_execution_open(connection, attempt)
                if str(attempt["attempt_id"]) != identity.attempt_id:
                    raise RunControlConflictError(
                        "Supervisor launch no longer addresses the active attempt"
                    )
                stored = _decode_process_identity(attempt)
                if stored is not None:
                    if stored != identity:
                        raise RunControlConflictError(
                            "Supervisor process identity changed during launch"
                        )
                else:
                    run_state = RunState(str(run["state"]))
                    attempt_state = AttemptState(str(attempt["state"]))
                    if attempt_state is not AttemptState.CREATED or run_state not in {
                        RunState.CREATED,
                        RunState.QUEUED,
                    }:
                        raise RunControlConflictError(
                            "Supervisor launch can only target a created attempt"
                        )
                    connection.execute(
                        """
                        UPDATE attempts
                        SET process_identity_payload = ?, process_identity_sha256 = ?,
                            launch_nonce = ?, revision = revision + 1
                        WHERE run_id = ? AND attempt_id = ?
                        """,
                        (
                            sqlite3.Binary(encoded),
                            digest,
                            identity.launch_nonce,
                            self.run_id,
                            identity.attempt_id,
                        ),
                    )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return self.snapshot()

    def activate_supervisor(
        self,
        identity: ProcessIdentity,
        *,
        lease_nonce: str,
        owner_id: str,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
    ) -> RunControlSnapshot:
        encoded, digest = _encode_process_identity(identity)
        lease_nonce = validate_stable_identifier(
            lease_nonce,
            field_name="lease_nonce",
        )
        owner_id = validate_stable_identifier(owner_id, field_name="owner_id")
        if isinstance(lease_seconds, bool) or not 5 <= int(lease_seconds) <= 300:
            raise ValueError("lease_seconds must be in 5..300")
        now = _utc_now()
        timestamp = _utc_text(now)
        expires_at = _utc_text(now + timedelta(seconds=int(lease_seconds)))
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                run, attempt = self._current_rows(connection)
                self._require_execution_open(connection, attempt)
                run_state = RunState(str(run["state"]))
                attempt_state = AttemptState(str(attempt["state"]))
                initial_attempt = (
                    run_state is RunState.CREATED
                    and attempt["resume_checkpoint_ref"] is None
                )
                resumed_attempt = (
                    run_state is RunState.QUEUED
                    and attempt["resume_checkpoint_ref"] is not None
                )
                if (
                    attempt_state is not AttemptState.CREATED
                    or str(attempt["attempt_id"]) != identity.attempt_id
                    or not (initial_attempt or resumed_attempt)
                ):
                    raise RunControlConflictError(
                        "Supervisor activation no longer addresses the created attempt"
                    )
                stored_identity = _decode_process_identity(attempt)
                if (
                    stored_identity is not None
                    and stored_identity != identity
                ):
                    raise RunControlConflictError(
                        "Supervisor activation process identity changed"
                    )
                run_revision = int(run["revision"])
                if initial_attempt:
                    ensure_run_transition(RunState.CREATED, RunState.PREFLIGHT)
                    run_revision += 1
                    connection.execute(
                        "UPDATE runs SET state = ?, revision = ?, updated_at = ? WHERE run_id = ? AND revision = ?",
                        (
                            RunState.PREFLIGHT.value,
                            run_revision,
                            timestamp,
                            self.run_id,
                            int(run["revision"]),
                        ),
                    )
                    ensure_run_transition(RunState.PREFLIGHT, RunState.QUEUED)
                    run_revision += 1
                    connection.execute(
                        "UPDATE runs SET state = ?, revision = ?, updated_at = ? WHERE run_id = ?",
                        (RunState.QUEUED.value, run_revision, timestamp, self.run_id),
                    )
                ensure_attempt_transition(AttemptState.CREATED, AttemptState.PREPARING)
                connection.execute(
                    """
                    UPDATE attempts
                    SET state = ?, revision = revision + 1,
                        process_identity_payload = ?, process_identity_sha256 = ?, launch_nonce = ?,
                        started_at = ?, heartbeat_at = ?
                    WHERE run_id = ? AND attempt_id = ?
                    """,
                    (
                        AttemptState.PREPARING.value,
                        sqlite3.Binary(encoded),
                        digest,
                        identity.launch_nonce,
                        timestamp,
                        timestamp,
                        self.run_id,
                        identity.attempt_id,
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO leases(
                        run_id, nonce, attempt_id, owner_kind, owner_id, revision,
                        acquired_at, heartbeat_at, expires_at, released_at,
                        release_reason
                    ) VALUES (?, ?, ?, 'supervisor', ?, 1, ?, ?, ?, NULL, NULL)
                    """,
                    (
                        self.run_id,
                        lease_nonce,
                        identity.attempt_id,
                        owner_id,
                        timestamp,
                        timestamp,
                        expires_at,
                    ),
                )
                self._insert_event(
                    connection,
                    attempt_id=identity.attempt_id,
                    lease_nonce=lease_nonce,
                    run_revision=run_revision,
                    event_type="attempt_started",
                    payload={
                        "kind": "attempt_started",
                        "process_identity": {
                            **identity.to_document(),
                            "supervisor_version": RUN_CONTROL_SUPERVISOR_VERSION,
                        },
                    },
                    occurred_at=timestamp,
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return self.snapshot()

    def record_execution_containment(
        self, identity: ContainmentIdentity, *, expected_snapshot: RunControlSnapshot,
        lease_nonce: str,
    ) -> RunControlSnapshot:
        """Commit original containment before the trusted owner activates its target."""

        document = containment_to_document(identity)
        containment_from_document(document)
        encoded, digest = _encode_execution(document)
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                self._require_snapshot(connection, expected_snapshot)
                _run, attempt = self._current_rows(connection)
                lease = self._require_active_lease(connection, attempt_id=str(attempt["attempt_id"]), lease_nonce=lease_nonce)
                execution = self._require_execution_open(connection, attempt)
                if lease["owner_kind"] != "supervisor" or AttemptState(attempt["state"]) is not AttemptState.PREPARING:
                    raise RunControlConflictError("Containment requires the preparing supervisor lease")
                try:
                    _validate_containment_binding(identity, _decode_process_identity(attempt))
                except (TypeError, ValueError) as error:
                    raise RunControlConflictError("Containment does not bind the current supervisor") from error
                if execution.containment is not None:
                    if execution.containment != identity:
                        raise RunControlConflictError("Original containment cannot be replaced")
                else:
                    self._write_execution_payload(connection, attempt, "containment", encoded, digest)
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return self.snapshot()

    def record_execution_activation(
        self, activation: ExecutionActivation, *, lease_nonce: str,
    ) -> RunControlSnapshot:
        """Bind the trusted target ACK and its worker projection atomically."""

        if type(activation) is not ExecutionActivation:
            raise TypeError("activation must be ExecutionActivation")
        ExecutionActivation.from_document(activation.to_document())
        encoded, digest = _encode_execution(activation.to_document())
        worker = activation.worker_identity
        worker_encoded, worker_digest = _encode_process_identity(worker)
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                _run, attempt = self._current_rows(connection)
                lease = self._require_active_lease(connection, attempt_id=str(attempt["attempt_id"]), lease_nonce=lease_nonce)
                execution = self._require_execution_open(connection, attempt)
                supervisor = _decode_process_identity(attempt)
                if (lease["owner_kind"] != "supervisor" or AttemptState(attempt["state"]) is not AttemptState.PREPARING
                        or worker.attempt_id != attempt["attempt_id"] or worker.launch_nonce != attempt["launch_nonce"]
                        or supervisor is None or not _same_process_environment(supervisor, worker)
                        or activation.containment_digest != execution.containment_digest):
                    raise RunControlConflictError("Activation does not bind the preparing attempt and original containment")
                if type(execution.containment) is LinuxScopeRecoveryIdentity:
                    matches = (type(activation.native_identity) is LinuxScopeTargetIdentity
                               and activation.native_identity.launch_nonce == execution.containment.launch_nonce)
                else:
                    matches = execution.containment is not None and activation.native_identity == execution.containment
                if not matches:
                    raise RunControlConflictError("Target ACK does not bind original native containment")
                if execution.activation is not None:
                    if execution.activation != activation:
                        raise RunControlConflictError("Original target activation cannot be replaced")
                else:
                    connection.execute(
                        "UPDATE attempts SET worker_identity_payload = ?, worker_identity_sha256 = ? WHERE run_id = ? AND attempt_id = ?",
                        (sqlite3.Binary(worker_encoded), worker_digest, self.run_id, worker.attempt_id),
                    )
                    self._write_execution_payload(connection, attempt, "activation", encoded, digest)
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return self.snapshot()

    def record_execution_cleanup(
        self, evidence: ExecutionCleanupEvidence, *, lease_nonce: str,
    ) -> RunControlSnapshot:
        """Record final live-owner cleanup, independently of target success."""

        if type(evidence) is not ExecutionCleanupEvidence:
            raise TypeError("evidence must be ExecutionCleanupEvidence")
        ExecutionCleanupEvidence.from_document(evidence.to_document())
        encoded, digest = _encode_execution(evidence.to_document())
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                _run, attempt = self._current_rows(connection)
                lease = self._require_active_lease(connection, attempt_id=str(attempt["attempt_id"]), lease_nonce=lease_nonce)
                execution = self._execution_snapshot(connection, attempt)
                if (lease["owner_kind"] != "supervisor" or execution.reservation is not None or execution.recovery is not None
                        or evidence.containment_digest != execution.containment_digest
                        or evidence.activation_digest != execution.activation_digest):
                    raise RunControlConflictError("Cleanup does not bind the current live execution owner")
                if execution.containment is None and (
                    AttemptState(attempt["state"]) is not AttemptState.PREPARING
                    or execution.activation is not None or _decode_process_identity(attempt, worker=True) is not None
                ):
                    raise RunControlConflictError("Cleanup without admission requires a preparing, worker-free live owner")
                try:
                    _validate_execution_binding(replace(execution, cleanup=evidence, cleanup_digest=digest), attempt)
                except (TypeError, ValueError) as error:
                    raise RunControlConflictError("Target cleanup receipt does not bind original execution") from error
                if execution.cleanup is not None:
                    if execution.cleanup != evidence:
                        raise RunControlConflictError("Final live cleanup evidence cannot be replaced")
                else:
                    self._write_execution_payload(connection, attempt, "cleanup", encoded, digest)
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return self.snapshot()

    def reserve_finalization(
        self, kind: FinalizationKind, *, expected_snapshot: RunControlSnapshot,
        lease_nonce: str, failure_code: str | None = None,
    ) -> FinalizationReservation:
        """Linearize cleanup-backed finalization before artifact publication."""
        if type(kind) is not FinalizationKind:
            raise TypeError("kind must be FinalizationKind")
        if failure_code is not None:
            validate_stable_identifier(failure_code, field_name="failure_code")
        if kind is not FinalizationKind.FAILED and failure_code is not None:
            raise ValueError("Only failed finalization accepts a failure code")
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                observed = self._require_snapshot(connection, expected_snapshot)
                run, attempt = self._current_rows(connection)
                lease = self._require_active_lease(connection, attempt_id=observed.attempt_id, lease_nonce=lease_nonce)
                execution = observed.execution
                if execution.reservation is not None:
                    raise RunControlConflictError("Finalization is already reserved")
                if not execution.cleanup_proven:
                    raise RunControlConflictError("Original process-tree cleanup is unproven")
                primary_failure = self._primary_execution_failure(execution)
                if kind in {FinalizationKind.COMPLETED, FinalizationKind.CANCELLED, FinalizationKind.INTERRUPTED} and primary_failure is not None:
                    raise RunControlPrimaryFailureError(primary_failure)
                if kind is FinalizationKind.FAILED:
                    if primary_failure is not None and failure_code not in {None, primary_failure}:
                        raise RunControlPrimaryFailureError(primary_failure)
                    failure_code = primary_failure or failure_code
                    if failure_code is None:
                        raise ValueError("Failed finalization requires a failure code")
                if kind is FinalizationKind.COMPLETED:
                    cancel = self._pending_cancel_row(connection, observed.attempt_id)
                    if cancel is not None:
                        raise RunControlCancelPendingError(str(cancel["command_id"]))
                    cleanup = execution.cleanup
                    if (lease["owner_kind"] != "supervisor" or execution.activation is None or cleanup is None
                            or cleanup.target_exit is None or cleanup.target_exit.returncode != 0
                            or cleanup.target_status_error_code is not None
                            or observed.run_state is not RunState.RUNNING
                            or observed.attempt_state is not AttemptState.RUNNING):
                        raise RunControlConflictError("Completion requires exact target exit0 and full live cleanup")
                elif kind is FinalizationKind.CANCELLED:
                    cancel = self._pending_cancel_row(connection, observed.attempt_id)
                    if (lease["owner_kind"] != "supervisor" or cancel is None
                            or cancel["state"] != CommandState.ACCEPTED.value
                            or cancel["expected_lease_nonce"] != lease_nonce
                            or observed.attempt_state is not AttemptState.CANCELLING):
                        raise RunControlConflictError("Cancellation requires its accepted current-lease command")
                elif kind is FinalizationKind.INTERRUPTED:
                    if lease["owner_kind"] != "reconciler" or execution.recovery is None:
                        raise RunControlConflictError("Interruption requires reconciliation authority")
                    ensure_attempt_transition(observed.attempt_state, AttemptState.INTERRUPTED)
                    ensure_run_transition(observed.run_state, RunState.INTERRUPTED)
                elif kind is FinalizationKind.FAILED:
                    ensure_attempt_transition(observed.attempt_state, AttemptState.FAILED)
                    ensure_run_transition(observed.run_state, RunState.FAILED)
                reservation = self._persist_reservation(connection, attempt, execution, kind, lease_nonce, failure_code)
                if kind is FinalizationKind.COMPLETED:
                    ensure_attempt_transition(observed.attempt_state, AttemptState.VALIDATING)
                    ensure_run_transition(observed.run_state, RunState.EVALUATING)
                    timestamp = _utc_text(_utc_now())
                    connection.execute(
                        "UPDATE attempts SET state = ?, revision = revision + 1 WHERE run_id = ? AND attempt_id = ?",
                        (AttemptState.VALIDATING.value, self.run_id, observed.attempt_id),
                    )
                    connection.execute(
                        "UPDATE runs SET state = ?, revision = revision + 1, updated_at = ? WHERE run_id = ?",
                        (RunState.EVALUATING.value, timestamp, self.run_id),
                    )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return reservation

    def fail_before_activation(
        self,
        *,
        expected_snapshot: RunControlSnapshot,
        failure_code: str,
        reconciler_lease_nonce: str,
        owner_id: str,
    ) -> RunControlSnapshot:
        """Terminalize a run whose supervisor process could not be launched."""

        failure_code = validate_stable_identifier(
            failure_code,
            field_name="failure_code",
        )
        reconciler_lease_nonce = validate_stable_identifier(
            reconciler_lease_nonce,
            field_name="reconciler_lease_nonce",
        )
        owner_id = validate_stable_identifier(owner_id, field_name="owner_id")
        now = _utc_now()
        timestamp = _utc_text(now)
        expires_at = _utc_text(now + timedelta(seconds=DEFAULT_LEASE_SECONDS))
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                run, attempt = self._current_rows(connection)
                self._require_unactivated_snapshot(
                    connection, run, attempt, expected_snapshot, run_state=RunState.CREATED
                )
                if (
                    RunState(str(run["state"])) is not RunState.CREATED
                    or AttemptState(str(attempt["state"])) is not AttemptState.CREATED
                ):
                    raise RunControlConflictError(
                        "Only an unactivated run can record launch failure"
                    )
                connection.execute(
                    """
                    INSERT INTO leases(
                        run_id, nonce, attempt_id, owner_kind, owner_id, revision,
                        acquired_at, heartbeat_at, expires_at, released_at,
                        release_reason
                    ) VALUES (?, ?, ?, 'reconciler', ?, 1, ?, ?, ?, NULL, NULL)
                    """,
                    (
                        self.run_id,
                        reconciler_lease_nonce,
                        str(attempt["attempt_id"]),
                        owner_id,
                        timestamp,
                        timestamp,
                        expires_at,
                    ),
                )
                self._persist_reservation(
                    connection, attempt, self._execution_snapshot(connection, attempt),
                    FinalizationKind.FAILED, reconciler_lease_nonce, failure_code,
                )
                ensure_run_transition(RunState.CREATED, RunState.PREFLIGHT)
                ensure_run_transition(RunState.PREFLIGHT, RunState.FAILED)
                ensure_attempt_transition(
                    AttemptState.CREATED,
                    AttemptState.PREPARING,
                )
                ensure_attempt_transition(
                    AttemptState.PREPARING,
                    AttemptState.FAILED,
                )
                connection.execute(
                    "UPDATE runs SET state = ?, revision = revision + 2, updated_at = ?, terminal_at = ? WHERE run_id = ?",
                    (
                        RunState.FAILED.value,
                        timestamp,
                        timestamp,
                        self.run_id,
                    ),
                )
                connection.execute(
                    "UPDATE attempts SET state = ?, revision = revision + 2, terminal_at = ?, terminal_failure_code = ? WHERE run_id = ? AND attempt_id = ?",
                    (
                        AttemptState.FAILED.value,
                        timestamp,
                        failure_code,
                        self.run_id,
                        str(attempt["attempt_id"]),
                    ),
                )
                self._insert_event(
                    connection,
                    attempt_id=str(attempt["attempt_id"]),
                    lease_nonce=reconciler_lease_nonce,
                    run_revision=int(run["revision"]) + 2,
                    event_type="run_failed",
                    payload={
                        "kind": "run_failed",
                        "failure_code": failure_code,
                        "diagnostic_ref": None,
                        "diagnostic_digest": None,
                    },
                    occurred_at=timestamp,
                )
                self._release_lease(
                    connection,
                    lease_nonce=reconciler_lease_nonce,
                    timestamp=timestamp,
                    reason="failed",
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return self.snapshot()

    def claim_reconciliation(
        self, evidence: ExecutionRecoveryEvidence, *, expected_snapshot: RunControlSnapshot,
        reconciler_owner_ref: str, reconciler_lease_nonce: str,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
    ) -> RunControlSnapshot:
        """Claim an absent supervisor only after exact original-tree cleanup."""
        if type(evidence) is not ExecutionRecoveryEvidence:
            raise TypeError("evidence must be ExecutionRecoveryEvidence")
        ExecutionRecoveryEvidence.from_document(evidence.to_document())
        reconciler_owner_ref = validate_stable_identifier(reconciler_owner_ref, field_name="reconciler_owner_ref")
        reconciler_lease_nonce = validate_stable_identifier(reconciler_lease_nonce, field_name="reconciler_lease_nonce")
        if type(lease_seconds) is not int or not 5 <= lease_seconds <= 300:
            raise ValueError("lease_seconds must be an integer in 5..300")
        encoded, digest = _encode_execution(evidence.to_document())
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                observed = self._require_snapshot(connection, expected_snapshot)
                run, attempt = self._current_rows(connection)
                if observed.lease_nonce is None:
                    raise RunControlConflictError("Reconciliation requires an admitted supervisor lease")
                lease = self._require_active_lease(connection, attempt_id=observed.attempt_id, lease_nonce=observed.lease_nonce)
                if lease["owner_kind"] != "supervisor":
                    raise RunControlConflictError("A reconciler lease cannot be reclaimed using the old supervisor birth")
                now = _utc_now()
                if _parse_utc(lease["expires_at"]) > now:
                    raise RunControlConflictError("Supervisor lease is not expired at reconciliation admission")
                execution = observed.execution
                if (evidence.supervisor_identity != observed.process_identity
                        or evidence.containment_digest != execution.containment_digest
                        or execution.recovery is not None or reconciler_lease_nonce == observed.lease_nonce):
                    raise RunControlConflictError("Recovery does not bind the current original supervisor and containment")
                if execution.cleanup is None and evidence.scope_result is None:
                    raise RunControlConflictError("Original process-tree cleanup remains unknown")
                try:
                    _validate_execution_binding(replace(execution, recovery=evidence, recovery_digest=digest, reservation=None), attempt)
                except (TypeError, ValueError) as error:
                    raise RunControlConflictError("Recovery cleanup evidence does not bind original containment") from error
                ensure_run_transition(observed.run_state, RunState.INTERRUPTED)
                ensure_attempt_transition(observed.attempt_state, AttemptState.INTERRUPTED)
                if execution.reservation is not None and execution.reservation.lease_nonce != observed.lease_nonce:
                    raise RunControlConflictError("Old finalization permit lacks the absent supervisor authority")
                timestamp = _utc_text(now)
                self._release_lease(connection, lease_nonce=observed.lease_nonce, timestamp=timestamp, reason="expired")
                connection.execute(
                    """INSERT INTO leases(run_id, nonce, attempt_id, owner_kind, owner_id, revision,
                       acquired_at, heartbeat_at, expires_at, released_at, release_reason)
                       VALUES (?, ?, ?, 'reconciler', ?, 1, ?, ?, ?, NULL, NULL)""",
                    (self.run_id, reconciler_lease_nonce, observed.attempt_id, reconciler_owner_ref,
                     timestamp, timestamp, _utc_text(now + timedelta(seconds=lease_seconds))),
                )
                connection.execute(
                    """UPDATE execution_ownership SET reservation_payload = NULL, reservation_sha256 = NULL,
                       recovery_payload = ?, recovery_sha256 = ?, revision = revision + 1
                       WHERE run_id = ? AND attempt_id = ?""",
                    (sqlite3.Binary(encoded), digest, self.run_id, observed.attempt_id),
                )
                connection.execute(
                    "UPDATE attempts SET revision = revision + 1 WHERE run_id = ? AND attempt_id = ?",
                    (self.run_id, observed.attempt_id),
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return self.snapshot()

    def finish_interruption(
        self, reservation: FinalizationReservation, *, reason: str,
        last_checkpoint_ref: str | None = None, last_checkpoint_digest: str | None = None,
        checkpoint_epoch: int | None = None,
    ) -> RunControlSnapshot:
        """Commit interrupted state only after the reconciler's publication permit."""
        if reason not in {"lease_expired", "process_missing", "supervisor_unreachable"}:
            raise ValueError("unsupported interruption reason")
        present = last_checkpoint_ref is not None
        if present != (last_checkpoint_digest is not None) or present != (checkpoint_epoch is not None):
            raise ValueError("checkpoint interruption evidence is incomplete")
        if present:
            last_checkpoint_ref = validate_artifact_ref(last_checkpoint_ref)
            last_checkpoint_digest = validate_sha256_digest(last_checkpoint_digest)
            if type(checkpoint_epoch) is not int or not 0 < checkpoint_epoch < (1 << 63):
                raise ValueError("checkpoint_epoch must be a positive signed64 integer")
        timestamp = _utc_text(_utc_now())
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                run, attempt = self._current_rows(connection)
                self._require_reservation(connection, attempt, reservation, {FinalizationKind.INTERRUPTED})
                lease_nonce = reservation.lease_nonce
                ensure_run_transition(RunState(run["state"]), RunState.INTERRUPTED)
                ensure_attempt_transition(AttemptState(attempt["state"]), AttemptState.INTERRUPTED)
                run_revision = int(run["revision"]) + 1
                connection.execute(
                    "UPDATE runs SET state = ?, revision = ?, updated_at = ? WHERE run_id = ?",
                    (RunState.INTERRUPTED.value, run_revision, timestamp, self.run_id),
                )
                connection.execute(
                    """UPDATE attempts SET state = ?, revision = revision + 1, terminal_at = ?,
                       terminal_failure_code = ? WHERE run_id = ? AND attempt_id = ?""",
                    (AttemptState.INTERRUPTED.value, timestamp, "training.supervisor_interrupted",
                     self.run_id, reservation.attempt_id),
                )
                if present:
                    self._insert_event(
                        connection, attempt_id=reservation.attempt_id, lease_nonce=lease_nonce,
                        run_revision=run_revision, event_type="checkpoint_published",
                        payload={"kind": "checkpoint_published", "checkpoint_kind": "last",
                                 "artifact_ref": last_checkpoint_ref, "content_sha256": last_checkpoint_digest,
                                 "epoch": checkpoint_epoch}, occurred_at=timestamp,
                    )
                self._insert_event(
                    connection, attempt_id=reservation.attempt_id, lease_nonce=lease_nonce,
                    run_revision=run_revision, event_type="run_interrupted",
                    payload={"kind": "run_interrupted", "reason": reason,
                             "last_checkpoint_ref": last_checkpoint_ref,
                             "last_checkpoint_digest": last_checkpoint_digest}, occurred_at=timestamp,
                )
                self._release_lease(connection, lease_nonce=lease_nonce, timestamp=timestamp, reason="interrupted")
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return self.snapshot()

    def prepare_resume_attempt(
        self,
        *,
        attempt_id: str,
        checkpoint_ref: str,
        checkpoint_digest: str,
    ) -> RunControlSnapshot:
        """Create the next attempt from the checkpoint recorded by interruption."""

        attempt_id = validate_stable_identifier(attempt_id, field_name="attempt_id")
        checkpoint_ref = validate_artifact_ref(checkpoint_ref)
        checkpoint_digest = validate_sha256_digest(checkpoint_digest)
        timestamp = _utc_text(_utc_now())
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                run, attempt = self._current_rows(connection)
                if (
                    RunState(str(run["state"])) is not RunState.INTERRUPTED
                    or AttemptState(str(attempt["state"]))
                    is not AttemptState.INTERRUPTED
                ):
                    raise RunControlConflictError(
                        "Only an interrupted attempt can be resumed"
                    )
                execution = self._execution_snapshot(connection, attempt)
                if (execution.reservation is None or execution.reservation.kind is not FinalizationKind.INTERRUPTED
                        or not (execution.cleanup_proven or (
                            execution.containment is None and execution.reservation.evidence_digest is None
                        ))):
                    raise RunControlConflictError("Interrupted attempt lacks final original-tree cleanup evidence")
                active_lease = connection.execute(
                    "SELECT 1 FROM leases WHERE run_id = ? AND released_at IS NULL",
                    (self.run_id,),
                ).fetchone()
                if active_lease is not None:
                    raise RunControlConflictError(
                        "Interrupted run still has an active lease"
                    )
                interrupted_row = connection.execute(
                    """
                    SELECT event_id, attempt_id, lease_nonce, sequence,
                           run_revision, event_type, canonical_payload,
                           payload_sha256, occurred_at
                    FROM events
                    WHERE run_id = ? AND event_type = 'run_interrupted'
                    ORDER BY sequence DESC LIMIT 1
                    """,
                    (self.run_id,),
                ).fetchone()
                if interrupted_row is None:
                    raise RunControlStoreError(
                        "Interrupted run has no interruption event"
                    )
                interrupted_event = self._decode_event_row(interrupted_row)
                interrupted_payload = interrupted_event["payload"]
                if interrupted_payload.get("last_checkpoint_ref") != checkpoint_ref:
                    raise RunControlConflictError(
                        "Resume checkpoint is not the interrupted attempt output"
                    )
                if (
                    interrupted_payload.get("last_checkpoint_digest")
                    != checkpoint_digest
                ):
                    raise RunControlConflictError(
                        "Resume checkpoint digest changed after interruption"
                    )
                checkpoint_rows = connection.execute(
                    """
                    SELECT event_id, attempt_id, lease_nonce, sequence,
                           run_revision, event_type, canonical_payload,
                           payload_sha256, occurred_at
                    FROM events
                    WHERE run_id = ? AND event_type = 'checkpoint_published'
                    ORDER BY sequence DESC
                    """,
                    (self.run_id,),
                ).fetchall()
                checkpoint_matches = any(
                    (
                        event["payload"].get("artifact_ref") == checkpoint_ref
                        and event["payload"].get("content_sha256") == checkpoint_digest
                    )
                    for event in (
                        self._decode_event_row(row) for row in checkpoint_rows
                    )
                )
                if not checkpoint_matches:
                    raise RunControlConflictError(
                        "Resume checkpoint digest is absent from run evidence"
                    )
                attempt_number = int(
                    connection.execute(
                        "SELECT COALESCE(MAX(attempt_number), 0) + 1 FROM attempts WHERE run_id = ?",
                        (self.run_id,),
                    ).fetchone()[0]
                )
                connection.execute(
                    """
                INSERT INTO attempts(
                    attempt_id, run_id, attempt_number, state, revision,
                    process_identity_payload, process_identity_sha256,
                    worker_identity_payload, worker_identity_sha256, launch_nonce,
                    resume_checkpoint_ref, resume_checkpoint_digest,
                    created_at, started_at, heartbeat_at, terminal_at,
                    terminal_failure_code
                    ) VALUES (?, ?, ?, ?, 1, NULL, NULL, NULL, NULL, NULL, ?, ?, ?, NULL, NULL, NULL, NULL)
                    """,
                    (
                        attempt_id,
                        self.run_id,
                        attempt_number,
                        AttemptState.CREATED.value,
                        checkpoint_ref,
                        checkpoint_digest,
                        timestamp,
                    ),
                )
                ensure_run_transition(RunState.INTERRUPTED, RunState.QUEUED)
                connection.execute(
                    "INSERT INTO execution_ownership(run_id, attempt_id, revision) VALUES (?, ?, 1)",
                    (self.run_id, attempt_id),
                )
                connection.execute(
                    """
                    UPDATE runs
                    SET state = ?, revision = revision + 1,
                        active_attempt_id = ?, updated_at = ?
                    WHERE run_id = ?
                    """,
                    (
                        RunState.QUEUED.value,
                        attempt_id,
                        timestamp,
                        self.run_id,
                    ),
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return self.snapshot()

    def abort_resume_before_activation(
        self,
        *,
        expected_snapshot: RunControlSnapshot,
        reconciler_lease_nonce: str,
        owner_id: str,
    ) -> RunControlSnapshot:
        """Return a resumed attempt to interrupted when its process did not launch."""

        reconciler_lease_nonce = validate_stable_identifier(
            reconciler_lease_nonce,
            field_name="reconciler_lease_nonce",
        )
        owner_id = validate_stable_identifier(owner_id, field_name="owner_id")
        now = _utc_now()
        timestamp = _utc_text(now)
        expires_at = _utc_text(now + timedelta(seconds=DEFAULT_LEASE_SECONDS))
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                run, attempt = self._current_rows(connection)
                self._require_unactivated_snapshot(
                    connection, run, attempt, expected_snapshot, run_state=RunState.QUEUED
                )
                if (
                    RunState(str(run["state"])) is not RunState.QUEUED
                    or AttemptState(str(attempt["state"])) is not AttemptState.CREATED
                    or attempt["resume_checkpoint_ref"] is None
                ):
                    raise RunControlConflictError(
                        "Resume launch failure no longer addresses a queued attempt"
                    )
                connection.execute(
                    """
                    INSERT INTO leases(
                        run_id, nonce, attempt_id, owner_kind, owner_id, revision,
                        acquired_at, heartbeat_at, expires_at, released_at,
                        release_reason
                    ) VALUES (?, ?, ?, 'reconciler', ?, 1, ?, ?, ?, NULL, NULL)
                    """,
                    (
                        self.run_id,
                        reconciler_lease_nonce,
                        str(attempt["attempt_id"]),
                        owner_id,
                        timestamp,
                        timestamp,
                        expires_at,
                    ),
                )
                self._persist_reservation(
                    connection, attempt, self._execution_snapshot(connection, attempt),
                    FinalizationKind.INTERRUPTED, reconciler_lease_nonce,
                )
                ensure_run_transition(RunState.QUEUED, RunState.INTERRUPTED)
                ensure_attempt_transition(AttemptState.CREATED, AttemptState.PREPARING)
                ensure_attempt_transition(
                    AttemptState.PREPARING,
                    AttemptState.INTERRUPTED,
                )
                run_revision = int(run["revision"]) + 1
                connection.execute(
                    "UPDATE runs SET state = ?, revision = ?, updated_at = ? WHERE run_id = ?",
                    (
                        RunState.INTERRUPTED.value,
                        run_revision,
                        timestamp,
                        self.run_id,
                    ),
                )
                connection.execute(
                    """
                    UPDATE attempts
                    SET state = ?, revision = revision + 2, terminal_at = ?,
                        terminal_failure_code = ?
                    WHERE run_id = ? AND attempt_id = ?
                    """,
                    (
                        AttemptState.INTERRUPTED.value,
                        timestamp,
                        "training.resume_launch_failed",
                        self.run_id,
                        str(attempt["attempt_id"]),
                    ),
                )
                self._insert_event(
                    connection,
                    attempt_id=str(attempt["attempt_id"]),
                    lease_nonce=reconciler_lease_nonce,
                    run_revision=run_revision,
                    event_type="run_interrupted",
                    payload={
                        "kind": "run_interrupted",
                        "reason": "supervisor_unreachable",
                        "last_checkpoint_ref": str(attempt["resume_checkpoint_ref"]),
                        "last_checkpoint_digest": str(
                            attempt["resume_checkpoint_digest"]
                        ),
                    },
                    occurred_at=timestamp,
                )
                self._release_lease(
                    connection,
                    lease_nonce=reconciler_lease_nonce,
                    timestamp=timestamp,
                    reason="interrupted",
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return self.snapshot()

    def mark_training_started(self, *, lease_nonce: str) -> RunControlSnapshot:
        timestamp = _utc_text(_utc_now())
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                run, attempt = self._current_rows(connection)
                execution = self._require_execution_open(connection, attempt)
                if execution.activation is None:
                    raise RunControlConflictError("Training requires a confirmed native target activation")
                self._require_active_lease(
                    connection,
                    attempt_id=str(attempt["attempt_id"]),
                    lease_nonce=lease_nonce,
                )
                ensure_run_transition(RunState(str(run["state"])), RunState.RUNNING)
                ensure_attempt_transition(
                    AttemptState(str(attempt["state"])),
                    AttemptState.RUNNING,
                )
                run_revision = int(run["revision"]) + 1
                connection.execute(
                    "UPDATE runs SET state = ?, revision = ?, updated_at = ? WHERE run_id = ?",
                    (RunState.RUNNING.value, run_revision, timestamp, self.run_id),
                )
                connection.execute(
                    "UPDATE attempts SET state = ?, revision = revision + 1, heartbeat_at = ? WHERE run_id = ? AND attempt_id = ?",
                    (
                        AttemptState.RUNNING.value,
                        timestamp,
                        self.run_id,
                        str(attempt["attempt_id"]),
                    ),
                )
                self._insert_event(
                    connection,
                    attempt_id=str(attempt["attempt_id"]),
                    lease_nonce=lease_nonce,
                    run_revision=run_revision,
                    event_type="phase_changed",
                    payload={
                        "kind": "phase_changed",
                        "previous_phase": "queued",
                        "current_phase": "training",
                    },
                    occurred_at=timestamp,
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return self.snapshot()

    def heartbeat(
        self,
        *,
        lease_nonce: str,
        lease_seconds: int = DEFAULT_LEASE_SECONDS,
    ) -> None:
        now = _utc_now()
        timestamp = _utc_text(now)
        expires_at = _utc_text(now + timedelta(seconds=int(lease_seconds)))
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                _run, attempt = self._current_rows(connection)
                self._require_active_lease(
                    connection,
                    attempt_id=str(attempt["attempt_id"]),
                    lease_nonce=lease_nonce,
                )
                connection.execute(
                    "UPDATE attempts SET heartbeat_at = ? WHERE run_id = ? AND attempt_id = ?",
                    (timestamp, self.run_id, str(attempt["attempt_id"])),
                )
                connection.execute(
                    "UPDATE leases SET heartbeat_at = ?, expires_at = ?, revision = revision + 1 WHERE run_id = ? AND nonce = ? AND released_at IS NULL",
                    (timestamp, expires_at, self.run_id, lease_nonce),
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    def append_cleanup_pending(self, reasons, *, lease_nonce: str):
        """Record a bounded observation once per change for this exact attempt."""
        if (not isinstance(reasons, (tuple, list)) or not reasons
                or any(type(reason) is not str or reason not in EXECUTION_CLEANUP_PENDING_REASONS
                       for reason in reasons) or len(set(reasons)) != len(reasons)):
            raise ValueError("Cleanup pending reasons are invalid")
        normalized = sorted(reasons)
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                run, attempt = self._current_rows(connection)
                self._require_active_lease(
                    connection, attempt_id=str(attempt["attempt_id"]), lease_nonce=lease_nonce,
                )
                self._require_execution_open(connection, attempt)
                previous = connection.execute(
                    "SELECT * FROM events WHERE run_id = ? AND attempt_id = ? "
                    "AND event_type = 'execution_cleanup_pending' ORDER BY sequence DESC LIMIT 1",
                    (self.run_id, str(attempt["attempt_id"])),
                ).fetchone()
                if previous is not None and self._decode_event_row(previous)["payload"]["reasons"] == normalized:
                    connection.commit()
                    return None
                event = self._insert_event(
                    connection, attempt_id=str(attempt["attempt_id"]), lease_nonce=lease_nonce,
                    run_revision=int(run["revision"]), event_type="execution_cleanup_pending",
                    payload={"kind": "execution_cleanup_pending", "reasons": normalized},
                    occurred_at=_utc_text(_utc_now()),
                )
                connection.commit()
                return event
            except BaseException:
                connection.rollback()
                raise

    def append_progress(
        self,
        *,
        lease_nonce: str,
        completed_epochs: int,
        total_epochs: int,
        eta_seconds: float | None = None,
    ) -> dict[str, object]:
        if (
            isinstance(completed_epochs, bool)
            or isinstance(total_epochs, bool)
            or not 0 <= int(completed_epochs) <= int(total_epochs)
            or int(total_epochs) < 1
        ):
            raise ValueError("epoch progress is invalid")
        timestamp = _utc_text(_utc_now())
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                run, attempt = self._current_rows(connection)
                self._require_active_lease(
                    connection,
                    attempt_id=str(attempt["attempt_id"]),
                    lease_nonce=lease_nonce,
                )
                event = self._insert_event(
                    connection,
                    attempt_id=str(attempt["attempt_id"]),
                    lease_nonce=lease_nonce,
                    run_revision=int(run["revision"]),
                    event_type="progress_reported",
                    payload={
                        "kind": "progress_reported",
                        "phase": "training",
                        "completed_units": int(completed_epochs),
                        "total_units": int(total_epochs),
                        "unit": "epoch",
                        "eta_seconds": (
                            float(eta_seconds) if eta_seconds is not None else None
                        ),
                    },
                    occurred_at=timestamp,
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return event

    def append_metrics(
        self,
        *,
        lease_nonce: str,
        step: int,
        metrics: Mapping[str, float],
    ) -> tuple[dict[str, object], ...]:
        if isinstance(step, bool) or int(step) < 0:
            raise ValueError("metric step must be non-negative")
        normalized: list[tuple[str, float]] = []
        for name, value in sorted(metrics.items()):
            metric_name = validate_stable_identifier(name, field_name="metric name")
            number = float(value)
            if not math.isfinite(number):
                raise ValueError(f"metric {metric_name} must be finite")
            normalized.append((metric_name, number))
        if not normalized:
            return ()
        timestamp = _utc_text(_utc_now())
        events: list[dict[str, object]] = []
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                run, attempt = self._current_rows(connection)
                self._require_active_lease(
                    connection,
                    attempt_id=str(attempt["attempt_id"]),
                    lease_nonce=lease_nonce,
                )
                for name, value in normalized:
                    events.append(
                        self._insert_event(
                            connection,
                            attempt_id=str(attempt["attempt_id"]),
                            lease_nonce=lease_nonce,
                            run_revision=int(run["revision"]),
                            event_type="metric_reported",
                            payload={
                                "kind": "metric_reported",
                                "metric_ref": metric_ref_for_name(name),
                                "metric_version": "1.0.0",
                                "scope": (
                                    "training" if name == "train_loss" else "validation"
                                ),
                                "step": int(step),
                                "value": value,
                            },
                            occurred_at=timestamp,
                        )
                    )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return tuple(events)

    def request_cancel(
        self,
        *,
        requested_by_actor_ref: str = "actor:human:local",
    ) -> RunControlCommand:
        requested_by_actor_ref = validate_stable_identifier(
            requested_by_actor_ref,
            field_name="requested_by_actor_ref",
        )
        timestamp = _utc_text(_utc_now())
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                run, attempt = self._current_rows(connection)
                if self._execution_snapshot(connection, attempt).reservation is not None:
                    raise RunControlConflictError("Finalization admission no longer accepts cancellation")
                if RunState(str(run["state"])) is not RunState.RUNNING:
                    raise RunControlConflictError(
                        "Only a running attempt can be cancelled"
                    )
                lease = connection.execute(
                    "SELECT nonce FROM leases WHERE run_id = ? AND attempt_id = ? AND released_at IS NULL",
                    (self.run_id, str(attempt["attempt_id"])),
                ).fetchone()
                if lease is None:
                    raise RunControlConflictError("Running attempt has no active lease")
                existing = connection.execute(
                    """
                    SELECT command_id, sequence, command_type, state,
                           canonical_payload, payload_sha256
                    FROM commands
                    WHERE run_id = ? AND attempt_id = ? AND command_type = 'cancel'
                        AND state IN ('pending', 'accepted')
                    ORDER BY sequence DESC LIMIT 1
                    """,
                    (self.run_id, str(attempt["attempt_id"])),
                ).fetchone()
                if existing is not None:
                    command = self._decode_command_row(existing)
                    connection.commit()
                    return command
                sequence = int(
                    connection.execute(
                        "SELECT COALESCE(MAX(sequence), 0) + 1 FROM commands WHERE run_id = ?",
                        (self.run_id,),
                    ).fetchone()[0]
                )
                command_id = f"command:{uuid4().hex}"
                document = {
                    "$schema": RUN_COMMAND_SCHEMA_ID,
                    "json_role": "training_run_command",
                    "schema_version": "1.0.0",
                    "canonical_profile": "screph.canonical-json.v1",
                    "command_id": command_id,
                    "run_id": self.run_id,
                    "attempt_id": str(attempt["attempt_id"]),
                    "sequence": sequence,
                    "expected_run_revision": int(run["revision"]),
                    "expected_lease_nonce": str(lease["nonce"]),
                    "command_type": "cancel",
                    "payload": {"kind": "cancel", "reason": "user_requested"},
                    "requested_by_actor_ref": requested_by_actor_ref,
                    "correlation_id": f"correlation:{uuid4().hex}",
                    "created_at": timestamp,
                }
                require_valid_run_command(document)
                encoded = canonical_json_bytes(document)
                connection.execute(
                    """
                    INSERT INTO commands(
                        command_id, run_id, attempt_id, sequence,
                        expected_run_revision, expected_lease_nonce, command_type,
                        canonical_payload, payload_sha256, state,
                        requested_by_actor_ref, correlation_id, created_at,
                        acknowledged_at, ack_event_id, failure_code
                    ) VALUES (?, ?, ?, ?, ?, ?, 'cancel', ?, ?, 'pending', ?, ?, ?, NULL, NULL, NULL)
                    """,
                    (
                        command_id,
                        self.run_id,
                        str(attempt["attempt_id"]),
                        sequence,
                        int(run["revision"]),
                        str(lease["nonce"]),
                        sqlite3.Binary(encoded),
                        sha256_bytes(encoded),
                        requested_by_actor_ref,
                        str(document["correlation_id"]),
                        timestamp,
                    ),
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return RunControlCommand(
            command_id=command_id,
            sequence=sequence,
            command_type="cancel",
            state=CommandState.PENDING,
            payload=dict(document),
        )

    def pending_commands(self) -> tuple[RunControlCommand, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT command_id, sequence, command_type, state,
                       canonical_payload, payload_sha256
                FROM commands AS c
                WHERE c.run_id = ? AND c.state = 'pending'
                    AND c.attempt_id = (
                        SELECT active_attempt_id FROM runs WHERE run_id = c.run_id
                    )
                ORDER BY c.sequence
                """,
                (self.run_id,),
            ).fetchall()
        return tuple(self._decode_command_row(row) for row in rows)

    def accept_cancel(
        self,
        command_id: str,
        *,
        lease_nonce: str,
    ) -> RunControlCommand:
        command_id = validate_stable_identifier(command_id, field_name="command_id")
        timestamp = _utc_text(_utc_now())
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                run, attempt = self._current_rows(connection)
                if self._execution_snapshot(connection, attempt).reservation is not None:
                    raise RunControlConflictError("Finalization admission no longer accepts cancellation")
                self._require_active_lease(
                    connection,
                    attempt_id=str(attempt["attempt_id"]),
                    lease_nonce=lease_nonce,
                )
                row = connection.execute(
                    "SELECT * FROM commands WHERE run_id = ? AND command_id = ?",
                    (self.run_id, command_id),
                ).fetchone()
                if row is None or str(row["command_type"]) != "cancel":
                    raise RunControlConflictError("Cancel command is unavailable")
                if (
                    str(row["state"]) != CommandState.PENDING.value
                    or int(row["expected_run_revision"]) != int(run["revision"])
                    or str(row["expected_lease_nonce"]) != lease_nonce
                ):
                    raise RunControlConflictError(
                        "Cancel command no longer targets this lease"
                    )
                ensure_command_transition(CommandState.PENDING, CommandState.ACCEPTED)
                ensure_attempt_transition(
                    AttemptState(str(attempt["state"])),
                    AttemptState.CANCELLING,
                )
                connection.execute(
                    "UPDATE attempts SET state = ?, revision = revision + 1 WHERE run_id = ? AND attempt_id = ?",
                    (
                        AttemptState.CANCELLING.value,
                        self.run_id,
                        str(attempt["attempt_id"]),
                    ),
                )
                event = self._insert_event(
                    connection,
                    attempt_id=str(attempt["attempt_id"]),
                    lease_nonce=lease_nonce,
                    run_revision=int(run["revision"]),
                    event_type="command_acknowledged",
                    payload={
                        "kind": "command_acknowledged",
                        "command_id": command_id,
                        "command_sequence": int(row["sequence"]),
                        "command_state": CommandState.ACCEPTED.value,
                        "failure_code": None,
                    },
                    occurred_at=timestamp,
                )
                connection.execute(
                    """
                    UPDATE commands
                    SET state = 'accepted', acknowledged_at = ?, ack_event_id = ?
                    WHERE run_id = ? AND command_id = ? AND state = 'pending'
                    """,
                    (timestamp, str(event["event_id"]), self.run_id, command_id),
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return RunControlCommand(
            command_id=command_id,
            sequence=int(row["sequence"]),
            command_type="cancel",
            state=CommandState.ACCEPTED,
            payload=dict(parse_canonical_json_bytes(bytes(row["canonical_payload"]))),
        )

    def finish_cancel(
        self,
        command_id: str,
        reservation: FinalizationReservation,
    ) -> RunControlSnapshot:
        command_id = validate_stable_identifier(command_id, field_name="command_id")
        timestamp = _utc_text(_utc_now())
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                run, attempt = self._current_rows(connection)
                self._require_reservation(connection, attempt, reservation, {FinalizationKind.CANCELLED})
                lease_nonce = reservation.lease_nonce
                command = connection.execute(
                    "SELECT * FROM commands WHERE run_id = ? AND command_id = ?",
                    (self.run_id, command_id),
                ).fetchone()
                if (command is None or str(command["state"]) != CommandState.ACCEPTED
                        or command["attempt_id"] != attempt["attempt_id"]
                        or command["expected_lease_nonce"] != lease_nonce):
                    raise RunControlConflictError(
                        "Accepted cancel command is unavailable"
                    )
                ensure_command_transition(CommandState.ACCEPTED, CommandState.APPLIED)
                ensure_attempt_transition(
                    AttemptState(str(attempt["state"])),
                    AttemptState.CANCELLED,
                )
                ensure_run_transition(RunState(str(run["state"])), RunState.CANCELLED)
                run_revision = int(run["revision"]) + 1
                connection.execute(
                    "UPDATE attempts SET state = ?, revision = revision + 1, terminal_at = ? WHERE run_id = ? AND attempt_id = ?",
                    (
                        AttemptState.CANCELLED.value,
                        timestamp,
                        self.run_id,
                        str(attempt["attempt_id"]),
                    ),
                )
                connection.execute(
                    "UPDATE runs SET state = ?, revision = ?, updated_at = ?, terminal_at = ? WHERE run_id = ?",
                    (
                        RunState.CANCELLED.value,
                        run_revision,
                        timestamp,
                        timestamp,
                        self.run_id,
                    ),
                )
                applied_event = self._insert_event(
                    connection,
                    attempt_id=str(attempt["attempt_id"]),
                    lease_nonce=lease_nonce,
                    run_revision=run_revision,
                    event_type="command_acknowledged",
                    payload={
                        "kind": "command_acknowledged",
                        "command_id": command_id,
                        "command_sequence": int(command["sequence"]),
                        "command_state": CommandState.APPLIED.value,
                        "failure_code": None,
                    },
                    occurred_at=timestamp,
                )
                connection.execute(
                    "UPDATE commands SET state = 'applied', acknowledged_at = ?, ack_event_id = ? WHERE run_id = ? AND command_id = ?",
                    (
                        timestamp,
                        str(applied_event["event_id"]),
                        self.run_id,
                        command_id,
                    ),
                )
                self._insert_event(
                    connection,
                    attempt_id=str(attempt["attempt_id"]),
                    lease_nonce=lease_nonce,
                    run_revision=run_revision,
                    event_type="run_cancelled",
                    payload={"kind": "run_cancelled", "command_id": command_id},
                    occurred_at=timestamp,
                )
                self._release_lease(
                    connection,
                    lease_nonce=lease_nonce,
                    timestamp=timestamp,
                    reason="cancelled",
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return self.snapshot()

    def complete(
        self,
        reservation: FinalizationReservation,
        *,
        output_manifest_ref: str,
        output_manifest_digest: str,
    ) -> RunControlSnapshot:
        output_manifest_ref = _required_text(
            output_manifest_ref,
            field_name="output_manifest_ref",
            maximum=512,
        )
        output_manifest_digest = validate_sha256_digest(output_manifest_digest)
        timestamp = _utc_text(_utc_now())
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                run, attempt = self._current_rows(connection)
                self._require_reservation(connection, attempt, reservation, {FinalizationKind.COMPLETED})
                lease_nonce = reservation.lease_nonce
                attempt_state = AttemptState(str(attempt["state"]))
                ensure_attempt_transition(attempt_state, AttemptState.COMPLETED)
                run_state = RunState(str(run["state"]))
                ensure_run_transition(run_state, RunState.EXPORTING)
                ensure_run_transition(RunState.EXPORTING, RunState.COMPLETED)
                run_revision = int(run["revision"]) + 2
                connection.execute(
                    "UPDATE attempts SET state = ?, revision = revision + 1, terminal_at = ? WHERE run_id = ? AND attempt_id = ?",
                    (
                        AttemptState.COMPLETED.value,
                        timestamp,
                        self.run_id,
                        str(attempt["attempt_id"]),
                    ),
                )
                connection.execute(
                    "UPDATE runs SET state = ?, revision = ?, updated_at = ?, terminal_at = ? WHERE run_id = ?",
                    (
                        RunState.COMPLETED.value,
                        run_revision,
                        timestamp,
                        timestamp,
                        self.run_id,
                    ),
                )
                self._insert_event(
                    connection,
                    attempt_id=str(attempt["attempt_id"]),
                    lease_nonce=lease_nonce,
                    run_revision=run_revision,
                    event_type="run_completed",
                    payload={
                        "kind": "run_completed",
                        "output_manifest_ref": output_manifest_ref,
                        "output_manifest_digest": output_manifest_digest,
                    },
                    occurred_at=timestamp,
                )
                self._release_lease(
                    connection,
                    lease_nonce=lease_nonce,
                    timestamp=timestamp,
                    reason="completed",
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return self.snapshot()

    def fail(
        self,
        reservation: FinalizationReservation,
        *,
        failure_code: str,
        diagnostic_ref: str | None = None,
        diagnostic_digest: str | None = None,
    ) -> RunControlSnapshot:
        failure_code = validate_stable_identifier(
            failure_code,
            field_name="failure_code",
        )
        if (diagnostic_ref is None) != (diagnostic_digest is None):
            raise ValueError("diagnostic ref and digest must be paired")
        if diagnostic_ref is not None:
            diagnostic_ref = validate_artifact_ref(diagnostic_ref)
            diagnostic_digest = validate_sha256_digest(diagnostic_digest)
        timestamp = _utc_text(_utc_now())
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                run, attempt = self._current_rows(connection)
                self._require_reservation(connection, attempt, reservation, {FinalizationKind.FAILED, FinalizationKind.COMPLETED})
                lease_nonce = reservation.lease_nonce
                ownership = connection.execute(
                    "SELECT reservation_failure_code FROM execution_ownership WHERE run_id = ? AND attempt_id = ?",
                    (self.run_id, str(attempt["attempt_id"])),
                ).fetchone()
                if ownership["reservation_failure_code"] not in {None, failure_code}:
                    raise RunControlPrimaryFailureError(str(ownership["reservation_failure_code"]))
                connection.execute(
                    "UPDATE execution_ownership SET reservation_failure_code = ? WHERE run_id = ? AND attempt_id = ?",
                    (failure_code, self.run_id, str(attempt["attempt_id"])),
                )
                ensure_attempt_transition(
                    AttemptState(str(attempt["state"])),
                    AttemptState.FAILED,
                )
                ensure_run_transition(RunState(str(run["state"])), RunState.FAILED)
                run_revision = int(run["revision"]) + 1
                connection.execute(
                    "UPDATE attempts SET state = ?, revision = revision + 1, terminal_at = ?, terminal_failure_code = ? WHERE run_id = ? AND attempt_id = ?",
                    (
                        AttemptState.FAILED.value,
                        timestamp,
                        failure_code,
                        self.run_id,
                        str(attempt["attempt_id"]),
                    ),
                )
                connection.execute(
                    "UPDATE runs SET state = ?, revision = ?, updated_at = ?, terminal_at = ? WHERE run_id = ?",
                    (
                        RunState.FAILED.value,
                        run_revision,
                        timestamp,
                        timestamp,
                        self.run_id,
                    ),
                )
                self._insert_event(
                    connection,
                    attempt_id=str(attempt["attempt_id"]),
                    lease_nonce=lease_nonce,
                    run_revision=run_revision,
                    event_type="run_failed",
                    payload={
                        "kind": "run_failed",
                        "failure_code": failure_code,
                        "diagnostic_ref": diagnostic_ref,
                        "diagnostic_digest": diagnostic_digest,
                    },
                    occurred_at=timestamp,
                )
                self._release_lease(
                    connection,
                    lease_nonce=lease_nonce,
                    timestamp=timestamp,
                    reason="failed",
                )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return self.snapshot()

    def events_since(self, sequence: int = 0) -> tuple[dict[str, object], ...]:
        if isinstance(sequence, bool) or int(sequence) < 0:
            raise ValueError("sequence must be non-negative")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT event_id, attempt_id, lease_nonce, sequence, run_revision,
                       event_type, canonical_payload, payload_sha256, occurred_at
                FROM events
                WHERE run_id = ? AND sequence > ?
                ORDER BY sequence
                """,
                (self.run_id, int(sequence)),
            ).fetchall()
        return tuple(self._decode_event_row(row) for row in rows)

    def events_page(
        self,
        *,
        after_sequence: int = 0,
        limit: int = 200,
    ) -> tuple[dict[str, object], ...]:
        """Read one bounded, ordered page without exposing SQLite internals."""

        if isinstance(after_sequence, bool) or int(after_sequence) < 0:
            raise ValueError("after_sequence must be non-negative")
        if isinstance(limit, bool) or not 1 <= int(limit) <= 1_000:
            raise ValueError("limit must be in 1..1000")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT event_id, attempt_id, lease_nonce, sequence, run_revision,
                       event_type, canonical_payload, payload_sha256, occurred_at
                FROM events
                WHERE run_id = ? AND sequence > ?
                ORDER BY sequence
                LIMIT ?
                """,
                (self.run_id, int(after_sequence), int(limit)),
            ).fetchall()
        return tuple(self._decode_event_row(row) for row in rows)

    def latest_events(
        self,
        *,
        limit: int = 200,
    ) -> tuple[dict[str, object], ...]:
        """Read the bounded latest event window in chronological order."""

        if isinstance(limit, bool) or not 1 <= int(limit) <= 1_000:
            raise ValueError("limit must be in 1..1000")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT event_id, attempt_id, lease_nonce, sequence, run_revision,
                       event_type, canonical_payload, payload_sha256, occurred_at
                FROM events
                WHERE run_id = ?
                ORDER BY sequence DESC
                LIMIT ?
                """,
                (self.run_id, int(limit)),
            ).fetchall()
        rows.reverse()
        return tuple(self._decode_event_row(row) for row in rows)

    def _current_rows(
        self,
        connection: sqlite3.Connection,
    ) -> tuple[sqlite3.Row, sqlite3.Row]:
        run = connection.execute(
            "SELECT * FROM runs WHERE run_id = ?",
            (self.run_id,),
        ).fetchone()
        if run is None or run["active_attempt_id"] is None:
            raise RunControlStoreError("Run has no active attempt")
        attempt = connection.execute(
            "SELECT * FROM attempts WHERE run_id = ? AND attempt_id = ?",
            (self.run_id, str(run["active_attempt_id"])),
        ).fetchone()
        if attempt is None:
            raise RunControlStoreError("Active attempt record is missing")
        _validate_attempt_identities(attempt)
        self._execution_snapshot(connection, attempt)
        return run, attempt

    @staticmethod
    def _primary_execution_failure(execution: ExecutionOwnershipSnapshot) -> str | None:
        return execution.primary_failure_code

    def _pending_cancel_row(self, connection: sqlite3.Connection, attempt_id: str):
        return connection.execute(
            "SELECT * FROM commands WHERE run_id = ? AND attempt_id = ? AND command_type = 'cancel' AND state IN ('pending', 'accepted') ORDER BY sequence DESC LIMIT 1",
            (self.run_id, attempt_id),
        ).fetchone()

    def _persist_reservation(
        self, connection: sqlite3.Connection, attempt: sqlite3.Row,
        execution: ExecutionOwnershipSnapshot, kind: FinalizationKind,
        lease_nonce: str, failure_code: str | None = None,
    ) -> FinalizationReservation:
        reservation = FinalizationReservation(
            str(self.path), self.run_id, str(attempt["attempt_id"]), f"finalization:{uuid4().hex}",
            kind, lease_nonce, execution.containment_digest,
            execution.recovery_digest or execution.cleanup_digest,
        )
        encoded, digest = _encode_execution(reservation.to_document())
        self._write_execution_payload(connection, attempt, "reservation", encoded, digest)
        connection.execute(
            "UPDATE execution_ownership SET reservation_failure_code = ? WHERE run_id = ? AND attempt_id = ?",
            (failure_code, self.run_id, str(attempt["attempt_id"])),
        )
        return reservation

    def _require_reservation(
        self, connection: sqlite3.Connection, attempt: sqlite3.Row,
        reservation: FinalizationReservation, kinds: set[FinalizationKind],
    ) -> ExecutionOwnershipSnapshot:
        """Validate the original current permit; elapsed TTL does not revoke it."""
        if type(reservation) is not FinalizationReservation:
            raise TypeError("reservation must be FinalizationReservation")
        execution = self._execution_snapshot(connection, attempt)
        if (reservation.database_path != str(self.path) or reservation.run_id != self.run_id
                or reservation.attempt_id != attempt["attempt_id"] or reservation.kind not in kinds
                or execution.reservation != reservation):
            raise RunControlConflictError("Finalization permit does not bind the current attempt")
        self._require_active_lease(connection, attempt_id=reservation.attempt_id, lease_nonce=reservation.lease_nonce)
        if not execution.cleanup_proven:
            raise RunControlConflictError("Finalization lacks original-tree cleanup proof")
        if reservation.kind in {FinalizationKind.COMPLETED, FinalizationKind.CANCELLED, FinalizationKind.INTERRUPTED}:
            primary = self._primary_execution_failure(execution)
            if primary is not None:
                raise RunControlPrimaryFailureError(primary)
        if reservation.kind is FinalizationKind.COMPLETED:
            cleanup = execution.cleanup
            if (execution.activation is None or cleanup is None or cleanup.target_exit is None
                    or cleanup.target_exit.returncode != 0 or cleanup.target_status_error_code is not None):
                raise RunControlConflictError("Completion permit lacks exact successful target evidence")
        return execution

    def _write_execution_payload(
        self, connection: sqlite3.Connection, attempt: sqlite3.Row,
        prefix: str, encoded: bytes, digest: str,
    ) -> None:
        if prefix not in {"containment", "activation", "cleanup", "recovery", "reservation"}:
            raise ValueError("Invalid execution evidence column")
        connection.execute(
            f"UPDATE execution_ownership SET {prefix}_payload = ?, {prefix}_sha256 = ?, revision = revision + 1 WHERE run_id = ? AND attempt_id = ?",
            (sqlite3.Binary(encoded), digest, self.run_id, str(attempt["attempt_id"])),
        )
        connection.execute(
            "UPDATE attempts SET revision = revision + 1 WHERE run_id = ? AND attempt_id = ?",
            (self.run_id, str(attempt["attempt_id"])),
        )

    def _execution_snapshot(
        self, connection: sqlite3.Connection, attempt: sqlite3.Row,
    ) -> ExecutionOwnershipSnapshot:
        row = connection.execute(
            "SELECT * FROM execution_ownership WHERE run_id = ? AND attempt_id = ?",
            (self.run_id, str(attempt["attempt_id"])),
        ).fetchone()
        if row is None:
            raise RunControlStoreError("Attempt lacks its execution ownership record")
        try:
            execution = ExecutionOwnershipSnapshot(
                attempt_id=str(row["attempt_id"]), revision=row["revision"],
                containment=_decode_execution_payload(row, "containment", containment_from_document),
                containment_digest=row["containment_sha256"],
                activation=_decode_execution_payload(row, "activation", ExecutionActivation.from_document),
                activation_digest=row["activation_sha256"],
                cleanup=_decode_execution_payload(row, "cleanup", ExecutionCleanupEvidence.from_document),
                cleanup_digest=row["cleanup_sha256"],
                recovery=_decode_execution_payload(row, "recovery", ExecutionRecoveryEvidence.from_document),
                recovery_digest=row["recovery_sha256"],
                finalization_failure_code=row["reservation_failure_code"],
                reservation=_decode_execution_payload(row, "reservation", FinalizationReservation.from_document),
            )
            _validate_execution_binding(execution, attempt)
            failure_code = row["reservation_failure_code"]
            if failure_code is not None:
                validate_stable_identifier(failure_code, field_name="reservation_failure_code")
                if (execution.reservation is None and execution.recovery is None) or (
                    execution.reservation is not None and execution.reservation.kind not in {
                    FinalizationKind.FAILED, FinalizationKind.COMPLETED,
                }):
                    raise ValueError("Reserved failure is not bound to a failure-capable permit")
            if execution.reservation is not None and execution.reservation.kind is FinalizationKind.FAILED and failure_code is None:
                raise ValueError("Failed finalization lacks its bound failure code")
            if execution.cleanup is not None and execution.cleanup.primary_failure_code is not None and failure_code is not None:
                if execution.cleanup.primary_failure_code != failure_code:
                    raise ValueError("Reserved failure changed the primary execution failure")
            return execution
        except RunControlStoreError:
            raise
        except Exception as error:
            raise RunControlStoreError("Stored ownership evidence does not bind its attempt") from error

    def _require_snapshot(
        self, connection: sqlite3.Connection, expected: RunControlSnapshot,
    ) -> RunControlSnapshot:
        if type(expected) is not RunControlSnapshot:
            raise TypeError("expected_snapshot must be RunControlSnapshot")
        actual = self._snapshot(connection)
        if (
            expected.database_path != str(self.path) or expected.run_id != self.run_id
            or type(expected.run_revision) is not int or type(expected.attempt_revision) is not int
            or (expected.lease_revision is not None and type(expected.lease_revision) is not int)
            or (
                expected.attempt_id, expected.run_revision, expected.attempt_revision,
                expected.run_state, expected.attempt_state, expected.process_identity,
                expected.worker_identity, expected.lease_nonce, expected.lease_revision,
                expected.lease_expires_at, expected.execution,
            ) != (
                actual.attempt_id, actual.run_revision, actual.attempt_revision,
                actual.run_state, actual.attempt_state, actual.process_identity,
                actual.worker_identity, actual.lease_nonce, actual.lease_revision,
                actual.lease_expires_at, actual.execution,
            )
        ):
            raise RunControlConflictError("Observed attempt, ownership or lease changed before admission")
        return actual

    def _require_execution_open(
        self, connection: sqlite3.Connection, attempt: sqlite3.Row,
    ) -> ExecutionOwnershipSnapshot:
        execution = self._execution_snapshot(connection, attempt)
        if execution.reservation is not None or execution.cleanup is not None or execution.recovery is not None:
            raise RunControlConflictError("Execution is already cleaned up or reserved for finalization")
        return execution

    def _require_unactivated_snapshot(
        self,
        connection: sqlite3.Connection,
        run: sqlite3.Row,
        attempt: sqlite3.Row,
        expected: RunControlSnapshot,
        *,
        run_state: RunState,
    ) -> None:
        if type(expected) is not RunControlSnapshot:
            raise TypeError("expected_snapshot must be RunControlSnapshot")
        self._require_snapshot(connection, expected)
        execution = self._require_execution_open(connection, attempt)
        actual = (
            str(run["run_id"]), str(attempt["attempt_id"]),
            int(run["revision"]), int(attempt["revision"]),
            RunState(str(run["state"])), AttemptState(str(attempt["state"])),
            _decode_process_identity(attempt),
        )
        observed = (
            expected.run_id, expected.attempt_id, expected.run_revision,
            expected.attempt_revision, expected.run_state, expected.attempt_state,
            expected.process_identity,
        )
        active_lease = connection.execute(
            "SELECT 1 FROM leases WHERE run_id = ? AND released_at IS NULL", (self.run_id,)
        ).fetchone()
        if (
            expected.database_path != str(self.path)
            or expected.run_id != self.run_id
            or type(expected.run_revision) is not int
            or type(expected.attempt_revision) is not int
            or expected.run_state is not run_state
            or expected.attempt_state is not AttemptState.CREATED
            or expected.lease_nonce is not None
            or expected.lease_revision is not None
            or expected.lease_expires_at is not None
            or execution.containment is not None or execution.activation is not None
            or expected.worker_identity is not None
            or observed != actual
            or active_lease is not None
        ):
            raise RunControlConflictError("Unactivated attempt changed before reconciliation")

    def _require_active_lease(
        self,
        connection: sqlite3.Connection,
        *,
        attempt_id: str,
        lease_nonce: str,
    ) -> sqlite3.Row:
        row = connection.execute(
            """
            SELECT * FROM leases
            WHERE run_id = ? AND attempt_id = ? AND nonce = ? AND released_at IS NULL
            """,
            (self.run_id, attempt_id, lease_nonce),
        ).fetchone()
        if row is None:
            raise RunControlConflictError("Supervisor lease is no longer active")
        return row

    def _insert_event(
        self,
        connection: sqlite3.Connection,
        *,
        attempt_id: str,
        lease_nonce: str,
        run_revision: int,
        event_type: str,
        payload: Mapping[str, object],
        occurred_at: str,
    ) -> dict[str, object]:
        sequence = int(
            connection.execute(
                "SELECT COALESCE(MAX(sequence), 0) + 1 FROM events WHERE run_id = ?",
                (self.run_id,),
            ).fetchone()[0]
        )
        event_id = f"event:{uuid4().hex}"
        document = {
            "$schema": RUN_EVENT_SCHEMA_ID,
            "json_role": "training_run_event",
            "schema_version": "2.0.0",
            "canonical_profile": "screph.canonical-json.v1",
            "event_id": event_id,
            "run_id": self.run_id,
            "attempt_id": attempt_id,
            "lease_nonce": lease_nonce,
            "sequence": sequence,
            "run_revision": int(run_revision),
            "event_type": event_type,
            "payload": dict(payload),
            "occurred_at": occurred_at,
        }
        require_valid_run_event(document)
        encoded = canonical_json_bytes(document)
        connection.execute(
            """
            INSERT INTO events(
                event_id, run_id, attempt_id, lease_nonce, sequence,
                run_revision, event_type, canonical_payload, payload_sha256,
                occurred_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                self.run_id,
                attempt_id,
                lease_nonce,
                sequence,
                int(run_revision),
                event_type,
                sqlite3.Binary(encoded),
                sha256_bytes(encoded),
                occurred_at,
            ),
        )
        return document

    def _decode_event_row(self, row: sqlite3.Row) -> dict[str, object]:
        encoded = bytes(row["canonical_payload"])
        if sha256_bytes(encoded) != str(row["payload_sha256"]):
            raise RunControlStoreError("Run event digest does not match its bytes")
        payload = parse_canonical_json_bytes(encoded, max_bytes=MAX_RUN_EVENT_BYTES)
        if not isinstance(payload, dict):
            raise RunControlStoreError("Run event payload is not an object")
        require_valid_run_event(payload)
        expected = (
            self.run_id,
            str(row["event_id"]),
            str(row["attempt_id"]),
            str(row["lease_nonce"]),
            int(row["sequence"]),
            int(row["run_revision"]),
            str(row["event_type"]),
            str(row["occurred_at"]),
        )
        actual = (
            str(payload["run_id"]),
            str(payload["event_id"]),
            str(payload["attempt_id"]),
            str(payload["lease_nonce"]),
            int(payload["sequence"]),
            int(payload["run_revision"]),
            str(payload["event_type"]),
            str(payload["occurred_at"]),
        )
        if actual != expected:
            raise RunControlStoreError("Run event row disagrees with canonical payload")
        return dict(payload)

    def _decode_command_row(self, row: sqlite3.Row) -> RunControlCommand:
        encoded = bytes(row["canonical_payload"])
        if "payload_sha256" in row.keys() and sha256_bytes(encoded) != str(
            row["payload_sha256"]
        ):
            raise RunControlStoreError("Run command digest does not match its bytes")
        payload = parse_canonical_json_bytes(encoded, max_bytes=MAX_RUN_COMMAND_BYTES)
        if not isinstance(payload, dict):
            raise RunControlStoreError("Run command payload is not an object")
        require_valid_run_command(payload)
        if (
            str(payload["run_id"]) != self.run_id
            or str(payload["command_id"]) != str(row["command_id"])
            or int(payload["sequence"]) != int(row["sequence"])
            or str(payload["command_type"]) != str(row["command_type"])
        ):
            raise RunControlStoreError(
                "Run command row disagrees with canonical payload"
            )
        return RunControlCommand(
            command_id=str(row["command_id"]),
            sequence=int(row["sequence"]),
            command_type=str(row["command_type"]),
            state=CommandState(str(row["state"])),
            payload=dict(payload),
        )

    def _release_lease(
        self,
        connection: sqlite3.Connection,
        *,
        lease_nonce: str,
        timestamp: str,
        reason: str,
    ) -> None:
        changed = connection.execute(
            """
            UPDATE leases
            SET released_at = ?, release_reason = ?, revision = revision + 1
            WHERE run_id = ? AND nonce = ? AND released_at IS NULL
            """,
            (timestamp, reason, self.run_id, lease_nonce),
        ).rowcount
        if changed != 1:
            raise RunControlConflictError("Supervisor lease release lost its owner")


__all__ = [
    "DEFAULT_LEASE_SECONDS",
    "RUN_CONTROL_SUPERVISOR_VERSION",
    "RunControlCommand",
    "RunControlConflictError",
    "RunControlCancelPendingError",
    "RunControlPrimaryFailureError",
    "RunControlSnapshot",
    "RunControlStore",
    "RunControlStoreError",
]
