"""SQLite task, delivery, attempt, outbox, evidence and result storage."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Mapping

from utils.app_paths import get_runtime_file

from ..contracts import AgentTask
from ..errors import (
    ControlStoreUnavailableError,
    DuplicateSubmissionRiskError,
    InvalidContractError,
)
from ..ids import new_opaque_id

CONTROL_SCHEMA_VERSION = 5
MAX_EVIDENCE_SUMMARY_BYTES = 32 * 1024
MAX_AGENT_RESULT_BYTES = 64 * 1024


class _ScopedConnection(sqlite3.Connection):
    """Commit/rollback like sqlite3.Connection, then release the file handle."""

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


EVIDENCE_KINDS = frozenset(
    {
        "bundle_materialized",
        "transport_accepted",
        "prompt_copied_for_user",
        "composer_focus_verified",
        "composer_content_verified",
        "turn_started",
        "turn_completed",
        "change_observed",
        "verification_observed",
        "result_collected",
        "user_confirmed",
    }
)
EVIDENCE_STRENGTHS = frozenset(
    {"producer", "transport", "host", "runtime", "verifier", "user"}
)
_OBSERVED_STATE_RANK = {
    "materialized": 0,
    "adapter_accepted": 1,
    "prepared_for_user": 2,
    "running": 3,
    "terminal": 4,
}


def derive_observed_delivery_state(kinds: list[str] | tuple[str, ...]) -> str:
    observed = set(kinds)
    if observed & {"turn_completed", "result_collected"}:
        return "terminal"
    if observed & {
        "turn_started",
        "change_observed",
        "verification_observed",
    }:
        return "running"
    if observed & {
        "prompt_copied_for_user",
        "composer_content_verified",
        "user_confirmed",
    }:
        return "prepared_for_user"
    if "transport_accepted" in observed:
        return "adapter_accepted"
    return "materialized"


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _canonical_json(value: Mapping[str, Any]) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _bounded_json(
    value: Mapping[str, Any],
    *,
    label: str,
    maximum_bytes: int,
) -> str:
    serialized = _canonical_json(dict(value))
    size = len(serialized.encode("utf-8"))
    if size > int(maximum_bytes):
        raise InvalidContractError(
            f"{label} exceeds {maximum_bytes} bytes: {size}"
        )
    return serialized


@dataclass(frozen=True)
class DeliveryRecord:
    delivery_id: str
    task_id: str
    adapter_profile_id: str
    adapter_profile_version: str
    state: str
    idempotency_key: str


@dataclass(frozen=True)
class ClaimedDelivery:
    delivery: DeliveryRecord
    attempt_id: str
    attempt_number: int
    task: AgentTask
    lease_owner: str


class ControlStore:
    """One-process writer with transactional outbox semantics."""

    def __init__(self, path: Path | None = None):
        self.path = Path(
            path
            or get_runtime_file(
                "runtime",
                "agent_handoff",
                "v2",
                "control.sqlite3",
            )
        )
        self._lock = threading.RLock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(
                self.path,
                timeout=5.0,
                isolation_level=None,
                factory=_ScopedConnection,
            )
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 5000")
            mode = str(
                connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            ).lower()
            if mode != "wal":
                connection.close()
                raise ControlStoreUnavailableError(
                    f"control store WAL probe returned {mode!r}"
                )
            return connection
        except ControlStoreUnavailableError:
            raise
        except Exception as exc:
            raise ControlStoreUnavailableError(
                f"cannot open handoff control store: {self.path}"
            ) from exc

    def _initialize(self) -> None:
        with self._lock, self._connect() as connection:
            connection.executescript(
                """
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    generation_id TEXT NOT NULL,
                    manifest_sha256_bytes TEXT NOT NULL,
                    task_json TEXT NOT NULL,
                    state TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS deliveries (
                    delivery_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    adapter_profile_id TEXT NOT NULL,
                    adapter_profile_version TEXT NOT NULL,
                    discovered_capabilities_json TEXT NOT NULL,
                    unmet_capabilities_json TEXT NOT NULL,
                    materialization_plan_json TEXT NOT NULL,
                    state TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    intent_key TEXT NOT NULL DEFAULT '',
                    bundle_path TEXT NOT NULL DEFAULT '',
                    materialized_at TEXT,
                    materialization_error_code TEXT NOT NULL DEFAULT '',
                    materialization_error_message TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS delivery_attempts (
                    attempt_id TEXT PRIMARY KEY,
                    delivery_id TEXT NOT NULL REFERENCES deliveries(delivery_id),
                    attempt_number INTEGER NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    state TEXT NOT NULL,
                    transport_request_id TEXT NOT NULL DEFAULT '',
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    error_code TEXT NOT NULL DEFAULT '',
                    error_message TEXT NOT NULL DEFAULT '',
                    UNIQUE(delivery_id, attempt_number)
                );
                CREATE TABLE IF NOT EXISTS outbox (
                    delivery_id TEXT PRIMARY KEY REFERENCES deliveries(delivery_id),
                    state TEXT NOT NULL,
                    available_at TEXT NOT NULL,
                    lease_owner TEXT NOT NULL DEFAULT '',
                    lease_expires_at TEXT,
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    last_error_code TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS evidence (
                    evidence_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    delivery_id TEXT NOT NULL REFERENCES deliveries(delivery_id),
                    attempt_id TEXT REFERENCES delivery_attempts(attempt_id),
                    kind TEXT NOT NULL,
                    producer TEXT NOT NULL,
                    strength TEXT NOT NULL,
                    payload_sha256_bytes TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    observed_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS agent_results (
                    result_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    delivery_id TEXT NOT NULL REFERENCES deliveries(delivery_id),
                    completion_status TEXT NOT NULL,
                    result_observability TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS generation_roots (
                    root_path TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL
                );
                INSERT OR IGNORE INTO schema_migrations(version, applied_at)
                VALUES (1, CURRENT_TIMESTAMP);
                COMMIT;
                """
            )
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(deliveries)")
            }
            migrated_from_v1 = "bundle_path" not in columns
            if migrated_from_v1:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    connection.execute(
                        "ALTER TABLE deliveries "
                        "ADD COLUMN bundle_path TEXT NOT NULL DEFAULT ''"
                    )
                    connection.execute(
                        "ALTER TABLE deliveries ADD COLUMN materialized_at TEXT"
                    )
                    connection.execute(
                        "ALTER TABLE deliveries ADD COLUMN "
                        "materialization_error_code TEXT NOT NULL DEFAULT ''"
                    )
                    connection.execute(
                        "ALTER TABLE deliveries ADD COLUMN "
                        "materialization_error_message TEXT NOT NULL DEFAULT ''"
                    )
                    connection.execute(
                        """
                        UPDATE deliveries
                        SET state='materialization_failed',
                            materialization_error_code=
                                'materialization_state_migration_required',
                            materialization_error_message=
                                'v1 outbox had no proven bundle publication state',
                            updated_at=?
                        WHERE delivery_id IN (
                            SELECT delivery_id FROM outbox
                            WHERE state IN ('pending', 'retry', 'leased')
                        )
                        """,
                        (_utc_now(),),
                    )
                    connection.execute(
                        """
                        UPDATE outbox
                        SET state='failed',
                            last_error_code=
                                'materialization_state_migration_required',
                            lease_owner='',
                            lease_expires_at=NULL,
                            updated_at=?
                        WHERE state IN ('pending', 'retry', 'leased')
                        """,
                        (_utc_now(),),
                    )
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO schema_migrations(version, applied_at)
                        VALUES (2, CURRENT_TIMESTAMP)
                        """
                    )
                    connection.execute("COMMIT")
                except Exception:
                    connection.execute("ROLLBACK")
                    raise
            else:
                connection.execute(
                    """
                    INSERT OR IGNORE INTO schema_migrations(version, applied_at)
                    VALUES (2, CURRENT_TIMESTAMP)
                    """
                )
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(deliveries)")
            }
            if "intent_key" not in columns:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    connection.execute(
                        "ALTER TABLE deliveries "
                        "ADD COLUMN intent_key TEXT NOT NULL DEFAULT ''"
                    )
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO schema_migrations(version, applied_at)
                        VALUES (3, CURRENT_TIMESTAMP)
                        """
                    )
                    connection.execute("COMMIT")
                except Exception:
                    connection.execute("ROLLBACK")
                    raise
            else:
                connection.execute(
                    """
                    INSERT OR IGNORE INTO schema_migrations(version, applied_at)
                    VALUES (3, CURRENT_TIMESTAMP)
                    """
                )
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "DROP INDEX IF EXISTS deliveries_intent_key_unique"
                )
                connection.execute(
                    """
                    CREATE UNIQUE INDEX deliveries_intent_key_unique
                    ON deliveries(intent_key)
                    WHERE intent_key <> ''
                      AND state IN (
                        'reserved',
                        'materializing',
                        'ready_for_dispatch',
                        'leased',
                        'materialized'
                      )
                    """
                )
                connection.execute(
                    """
                    INSERT OR IGNORE INTO schema_migrations(version, applied_at)
                    VALUES (4, CURRENT_TIMESTAMP)
                    """
                )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS generation_roots (
                        root_path TEXT PRIMARY KEY,
                        project_id TEXT NOT NULL,
                        last_seen_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    INSERT OR IGNORE INTO schema_migrations(version, applied_at)
                    VALUES (5, CURRENT_TIMESTAMP)
                    """
                )
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise
            versions = [
                int(row[0])
                for row in connection.execute(
                    "SELECT version FROM schema_migrations ORDER BY version"
                )
            ]
            if versions != list(range(1, CONTROL_SCHEMA_VERSION + 1)):
                raise ControlStoreUnavailableError(
                    f"unsupported control schema migrations: {versions}"
                )

    @staticmethod
    def idempotency_key(
        task_id: str,
        delivery_id: str,
        profile_id: str,
        profile_version: str,
    ) -> str:
        return hashlib.sha256(
            (
                str(task_id)
                + str(delivery_id)
                + str(profile_id)
                + str(profile_version)
            ).encode("utf-8")
        ).hexdigest()

    def create_task_and_delivery(
        self,
        *,
        task: AgentTask,
        adapter_profile_id: str,
        adapter_profile_version: str,
        discovered_capabilities: tuple[str, ...],
        unmet_capabilities: tuple[str, ...],
        materialization_plan: Mapping[str, Any],
        intent_key: str,
        delivery_id: str | None = None,
    ) -> DeliveryRecord:
        AgentTask.from_dict(task.to_dict())
        delivery_id = delivery_id or new_opaque_id()
        idempotency_key = self.idempotency_key(
            task.task_id,
            delivery_id,
            adapter_profile_id,
            adapter_profile_version,
        )
        now = _utc_now()
        plan = dict(materialization_plan)
        generation_root = str(plan.get("generation_root") or "").strip()
        connection: sqlite3.Connection | None = None
        try:
            with self._lock, self._connect() as opened_connection:
                connection = opened_connection
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    """
                    INSERT INTO tasks(
                        task_id, project_id, generation_id,
                        manifest_sha256_bytes, task_json, state, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'committed', ?)
                    """,
                    (
                        task.task_id,
                        task.project_id,
                        task.generation_id,
                        task.manifest_sha256_bytes,
                        _canonical_json(task.to_dict()),
                        now,
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO deliveries(
                        delivery_id, task_id, adapter_profile_id,
                        adapter_profile_version, discovered_capabilities_json,
                        unmet_capabilities_json, materialization_plan_json,
                        state, idempotency_key, intent_key, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'reserved', ?, ?, ?, ?)
                    """,
                    (
                        delivery_id,
                        task.task_id,
                        adapter_profile_id,
                        adapter_profile_version,
                        _canonical_json(
                            {"capabilities": list(discovered_capabilities)}
                        ),
                        _canonical_json(
                            {"capabilities": list(unmet_capabilities)}
                        ),
                        _canonical_json(plan),
                        idempotency_key,
                        str(intent_key),
                        now,
                        now,
                    ),
                )
                if generation_root:
                    connection.execute(
                        """
                        INSERT INTO generation_roots(
                            root_path, project_id, last_seen_at
                        ) VALUES (?, ?, ?)
                        ON CONFLICT(root_path) DO UPDATE SET
                            project_id=excluded.project_id,
                            last_seen_at=excluded.last_seen_at
                        """,
                        (generation_root, task.project_id, now),
                    )
                connection.execute("COMMIT")
        except sqlite3.IntegrityError as exc:
            raise DuplicateSubmissionRiskError(
                "task or delivery identity was already committed"
            ) from exc
        except Exception:
            if connection is not None:
                try:
                    connection.execute("ROLLBACK")
                except Exception:
                    pass
            raise
        return DeliveryRecord(
            delivery_id=delivery_id,
            task_id=task.task_id,
            adapter_profile_id=adapter_profile_id,
            adapter_profile_version=adapter_profile_version,
            state="reserved",
            idempotency_key=idempotency_key,
        )

    def reusable_intent(
        self,
        intent_key: str,
    ) -> tuple[AgentTask, DeliveryRecord, tuple[str, ...]] | None:
        normalized = str(intent_key or "").strip()
        if not normalized:
            return None
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT d.*, t.task_json
                FROM deliveries d
                JOIN tasks t ON t.task_id=d.task_id
                WHERE d.intent_key=?
                  AND d.state IN (
                    'reserved', 'materializing', 'ready_for_dispatch',
                    'leased', 'materialized'
                  )
                ORDER BY d.updated_at DESC
                LIMIT 1
                """,
                (normalized,),
            ).fetchone()
        if row is None:
            return None
        unmet_payload = json.loads(str(row["unmet_capabilities_json"]))
        return (
            AgentTask.from_dict(json.loads(str(row["task_json"]))),
            DeliveryRecord(
                delivery_id=str(row["delivery_id"]),
                task_id=str(row["task_id"]),
                adapter_profile_id=str(row["adapter_profile_id"]),
                adapter_profile_version=str(row["adapter_profile_version"]),
                state=str(row["state"]),
                idempotency_key=str(row["idempotency_key"]),
            ),
            tuple(
                str(item)
                for item in unmet_payload.get("capabilities", [])
            ),
        )

    def begin_materialization(
        self,
        delivery_id: str,
        *,
        workspace: Path | None = None,
    ) -> DeliveryRecord:
        now = _utc_now()
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM deliveries WHERE delivery_id=?",
                (delivery_id,),
            ).fetchone()
            if row is None:
                connection.execute("ROLLBACK")
                raise InvalidContractError(f"unknown delivery: {delivery_id}")
            if str(row["state"]) not in {"reserved", "materializing"}:
                connection.execute("ROLLBACK")
                raise InvalidContractError(
                    "delivery cannot enter materialization from state "
                    f"{row['state']}"
                )
            materialization_plan_json = str(row["materialization_plan_json"])
            if workspace is not None:
                plan = json.loads(materialization_plan_json)
                if not isinstance(plan, dict):
                    connection.execute("ROLLBACK")
                    raise InvalidContractError(
                        "delivery materialization plan is not an object"
                    )
                plan["workspace"] = str(Path(workspace).resolve())
                materialization_plan_json = _canonical_json(plan)
            connection.execute(
                """
                UPDATE deliveries
                SET state='materializing', materialization_plan_json=?,
                    updated_at=?
                WHERE delivery_id=?
                """,
                (materialization_plan_json, now, delivery_id),
            )
            connection.execute("COMMIT")
        return DeliveryRecord(
            delivery_id=str(row["delivery_id"]),
            task_id=str(row["task_id"]),
            adapter_profile_id=str(row["adapter_profile_id"]),
            adapter_profile_version=str(row["adapter_profile_version"]),
            state="materializing",
            idempotency_key=str(row["idempotency_key"]),
        )

    def incomplete_materializations(self) -> tuple[dict[str, Any], ...]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT d.*, t.task_json
                FROM deliveries d
                JOIN tasks t ON t.task_id = d.task_id
                WHERE d.state IN ('reserved', 'materializing')
                ORDER BY d.created_at
                """
            ).fetchall()
        return tuple(dict(row) for row in rows)

    def publish_materialized_delivery(
        self,
        delivery_id: str,
        *,
        bundle_path: Path,
    ) -> DeliveryRecord:
        path = str(Path(bundle_path).resolve())
        if not path:
            raise InvalidContractError("materialized bundle path is required")
        now = _utc_now()
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM deliveries WHERE delivery_id=?",
                (delivery_id,),
            ).fetchone()
            if row is None:
                connection.execute("ROLLBACK")
                raise InvalidContractError(f"unknown delivery: {delivery_id}")
            state = str(row["state"])
            if state == "ready_for_dispatch":
                existing_path = str(row["bundle_path"] or "")
                if Path(existing_path).resolve() != Path(path).resolve():
                    connection.execute("ROLLBACK")
                    raise DuplicateSubmissionRiskError(
                        "ready delivery points to a different materialized bundle"
                    )
                connection.execute("COMMIT")
                return DeliveryRecord(
                    delivery_id=str(row["delivery_id"]),
                    task_id=str(row["task_id"]),
                    adapter_profile_id=str(row["adapter_profile_id"]),
                    adapter_profile_version=str(row["adapter_profile_version"]),
                    state="ready_for_dispatch",
                    idempotency_key=str(row["idempotency_key"]),
                )
            if state != "materializing":
                connection.execute("ROLLBACK")
                raise InvalidContractError(
                    f"delivery is not materializing: {state}"
                )
            connection.execute(
                """
                UPDATE deliveries
                SET state='ready_for_dispatch', bundle_path=?,
                    materialized_at=?, materialization_error_code='',
                    materialization_error_message='', updated_at=?
                WHERE delivery_id=?
                """,
                (path, now, now, delivery_id),
            )
            connection.execute(
                """
                INSERT INTO outbox(
                    delivery_id, state, available_at, updated_at
                ) VALUES (?, 'pending', ?, ?)
                """,
                (delivery_id, now, now),
            )
            connection.execute("COMMIT")
        return DeliveryRecord(
            delivery_id=str(row["delivery_id"]),
            task_id=str(row["task_id"]),
            adapter_profile_id=str(row["adapter_profile_id"]),
            adapter_profile_version=str(row["adapter_profile_version"]),
            state="ready_for_dispatch",
            idempotency_key=str(row["idempotency_key"]),
        )

    def fail_materialization(
        self,
        delivery_id: str,
        *,
        error_code: str,
        error_message: str,
    ) -> None:
        now = _utc_now()
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                UPDATE deliveries
                SET state='materialization_failed',
                    materialization_error_code=?,
                    materialization_error_message=?,
                    updated_at=?
                WHERE delivery_id=?
                  AND state IN ('reserved', 'materializing')
                """,
                (
                    str(error_code or "materialization_failed"),
                    str(error_message or "")[:4096],
                    now,
                    delivery_id,
                ),
            )
            if cursor.rowcount != 1:
                connection.execute("ROLLBACK")
                raise InvalidContractError(
                    f"delivery cannot fail materialization: {delivery_id}"
                )
            connection.execute("COMMIT")

    def invalidate_delivery_bundle(
        self,
        delivery_id: str,
        *,
        error_code: str,
        error_message: str,
    ) -> None:
        """Make a previously published but invalid bundle non-dispatchable."""

        now = _utc_now()
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT state FROM deliveries WHERE delivery_id=?",
                (delivery_id,),
            ).fetchone()
            if row is None:
                connection.execute("ROLLBACK")
                raise InvalidContractError(f"unknown delivery: {delivery_id}")
            state = str(row["state"])
            if state in {"terminal", "failed", "materialization_failed"}:
                connection.execute("COMMIT")
                return
            connection.execute(
                """
                UPDATE deliveries
                SET state='materialization_failed',
                    materialization_error_code=?,
                    materialization_error_message=?,
                    updated_at=?
                WHERE delivery_id=?
                """,
                (
                    str(error_code or "bundle_integrity_failed"),
                    str(error_message or "")[:4096],
                    now,
                    delivery_id,
                ),
            )
            connection.execute(
                """
                UPDATE outbox
                SET state='failed', lease_owner='',
                    lease_expires_at=NULL, updated_at=?
                WHERE delivery_id=?
                """,
                (now, delivery_id),
            )
            connection.execute(
                """
                UPDATE delivery_attempts
                SET state='failed', finished_at=?,
                    error_code=?, error_message=?
                WHERE delivery_id=? AND state='started'
                """,
                (
                    now,
                    str(error_code or "bundle_integrity_failed"),
                    str(error_message or "")[:4096],
                    delivery_id,
                ),
            )
            connection.execute("COMMIT")

    def cancel_pending_delivery(self, delivery_id: str) -> bool:
        """Cancel a local draft only while nobody has claimed its dispatch."""
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT state FROM outbox WHERE delivery_id=?", (delivery_id,)).fetchone()
            if row is None or row["state"] != "pending":
                connection.execute("ROLLBACK")
                return False
            now = _utc_now()
            connection.execute("UPDATE outbox SET state='failed', last_error_code='draft_cancelled', updated_at=? WHERE delivery_id=?", (now, delivery_id))
            connection.execute("UPDATE deliveries SET state='failed', updated_at=? WHERE delivery_id=?", (now, delivery_id))
            connection.execute("COMMIT")
            return True

    def assert_dispatch_lease(self, claimed: ClaimedDelivery) -> None:
        """Admission before an external call requires the same unexpired claim."""
        with self._lock, self._connect() as connection:
            self._assert_current_attempt(connection, claimed)
            row = connection.execute("SELECT lease_expires_at FROM outbox WHERE delivery_id=?", (claimed.delivery.delivery_id,)).fetchone()
            if not row or not row["lease_expires_at"] or row["lease_expires_at"] <= _utc_now():
                raise DuplicateSubmissionRiskError("delivery dispatch lease expired; prepare a new handoff")

    def claim_delivery(
        self,
        delivery_id: str,
        *,
        lease_owner: str,
        lease_seconds: int = 30,
    ) -> ClaimedDelivery:
        validated_bundle_path = self._validate_dispatch_bundle(delivery_id)
        now_dt = datetime.now(UTC)
        now = now_dt.isoformat().replace("+00:00", "Z")
        expires = (now_dt + timedelta(seconds=max(1, lease_seconds))).isoformat(
        ).replace("+00:00", "Z")
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT o.state AS outbox_state, o.lease_expires_at,
                       o.available_at,
                       o.attempt_count, d.*, t.task_json
                FROM deliveries d
                JOIN tasks t ON t.task_id = d.task_id
                LEFT JOIN outbox o ON o.delivery_id = d.delivery_id
                WHERE d.delivery_id = ?
                """,
                (delivery_id,),
            ).fetchone()
            if row is None:
                connection.execute("ROLLBACK")
                raise InvalidContractError(f"unknown delivery: {delivery_id}")
            if row["outbox_state"] is None:
                connection.execute("ROLLBACK")
                raise DuplicateSubmissionRiskError(
                    f"delivery is not ready for dispatch: {row['state']}"
                )
            if Path(str(row["bundle_path"] or "")).resolve() != (
                validated_bundle_path
            ):
                connection.execute("ROLLBACK")
                raise DuplicateSubmissionRiskError(
                    "delivery bundle changed during claim"
                )
            lease_expires_at = str(row["lease_expires_at"] or "")
            if (
                row["outbox_state"] == "leased"
                and lease_expires_at
                and lease_expires_at > now
            ):
                connection.execute("ROLLBACK")
                raise DuplicateSubmissionRiskError(
                    f"delivery is already leased: {delivery_id}"
                )
            if row["outbox_state"] not in {"pending", "retry", "leased"}:
                connection.execute("ROLLBACK")
                raise DuplicateSubmissionRiskError(
                    f"delivery is not dispatchable: {row['outbox_state']}"
                )
            if (
                row["outbox_state"] == "retry"
                and str(row["available_at"] or "") > now
            ):
                connection.execute("ROLLBACK")
                raise DuplicateSubmissionRiskError(
                    f"delivery retry is not available yet: {delivery_id}"
                )
            attempt_number = int(row["attempt_count"]) + 1
            attempt_id = new_opaque_id()
            connection.execute(
                """
                UPDATE outbox
                SET state='leased', lease_owner=?, lease_expires_at=?,
                    attempt_count=?, updated_at=?
                WHERE delivery_id=?
                """,
                (
                    lease_owner,
                    expires,
                    attempt_number,
                    now,
                    delivery_id,
                ),
            )
            connection.execute(
                """
                INSERT INTO delivery_attempts(
                    attempt_id, delivery_id, attempt_number, idempotency_key,
                    state, started_at
                ) VALUES (?, ?, ?, ?, 'started', ?)
                """,
                (
                    attempt_id,
                    delivery_id,
                    attempt_number,
                    str(row["idempotency_key"]),
                    now,
                ),
            )
            connection.execute(
                """
                UPDATE deliveries
                SET state='leased', updated_at=?
                WHERE delivery_id=?
                """,
                (now, delivery_id),
            )
            connection.execute("COMMIT")
        task = AgentTask.from_dict(json.loads(str(row["task_json"])))
        return ClaimedDelivery(
            delivery=DeliveryRecord(
                delivery_id=str(row["delivery_id"]),
                task_id=str(row["task_id"]),
                adapter_profile_id=str(row["adapter_profile_id"]),
                adapter_profile_version=str(row["adapter_profile_version"]),
                state="leased",
                idempotency_key=str(row["idempotency_key"]),
            ),
            attempt_id=attempt_id,
            attempt_number=attempt_number,
            task=task,
            lease_owner=str(lease_owner),
        )

    def _validate_dispatch_bundle(self, delivery_id: str) -> Path:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT d.*, t.task_json
                FROM deliveries d
                JOIN tasks t ON t.task_id=d.task_id
                WHERE d.delivery_id=?
                """,
                (delivery_id,),
            ).fetchone()
        if row is None:
            raise InvalidContractError(f"unknown delivery: {delivery_id}")
        raw_bundle = str(row["bundle_path"] or "").strip()
        if not raw_bundle:
            raise DuplicateSubmissionRiskError(
                f"delivery has no validated bundle: {delivery_id}"
            )
        try:
            bundle = Path(raw_bundle).resolve(strict=True)
            if (
                not bundle.is_dir()
                or bundle.name != delivery_id
                or bundle.parent.name != "deliveries"
                or bundle.parent.parent.name != "v2"
                or bundle.parent.parent.parent.name != "screph_agent_handoff"
            ):
                raise ValueError("bundle path identity is not exact")
            workspace = bundle.parents[3]
            from ..adapters import load_and_validate_delivery_bundle

            transport, task, _attachments = load_and_validate_delivery_bundle(
                transport_path=bundle / "transport.json",
                workspace=workspace,
                expected_task=AgentTask.from_dict(
                    json.loads(str(row["task_json"]))
                ),
            )
            if (
                transport.get("delivery_id") != delivery_id
                or transport.get("adapter_profile", {}).get("id")
                != str(row["adapter_profile_id"])
                or transport.get("adapter_profile", {}).get("version")
                != str(row["adapter_profile_version"])
                or task.task_id != str(row["task_id"])
            ):
                raise ValueError("bundle/control identity mismatch")
            return bundle
        except Exception as exc:
            raise DuplicateSubmissionRiskError(
                f"delivery bundle is unavailable or invalid: {delivery_id}"
            ) from exc

    def complete_attempt(
        self,
        claimed: ClaimedDelivery,
        *,
        delivery_state: str,
        transport_request_id: str = "",
    ) -> None:
        if delivery_state not in {
            "materialized",
            "adapter_accepted",
            "prepared_for_user",
            "submitted",
            "running",
            "terminal",
        }:
            raise InvalidContractError(
                f"invalid completed delivery state: {delivery_state}"
            )
        now = _utc_now()
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._assert_current_attempt(connection, claimed)
            observed_kinds = [
                str(row["kind"])
                for row in connection.execute(
                    "SELECT kind FROM evidence WHERE delivery_id=?",
                    (claimed.delivery.delivery_id,),
                )
            ]
            observed_state = derive_observed_delivery_state(observed_kinds)
            if (
                delivery_state in _OBSERVED_STATE_RANK
                and _OBSERVED_STATE_RANK[delivery_state]
                > _OBSERVED_STATE_RANK[observed_state]
            ):
                connection.execute("ROLLBACK")
                raise InvalidContractError(
                    "completed delivery state is stronger than stored evidence"
                )
            cursor = connection.execute(
                """
                UPDATE delivery_attempts
                SET state=?, transport_request_id=?, finished_at=?
                WHERE attempt_id=? AND state='started'
                """,
                (
                    delivery_state,
                    str(transport_request_id or ""),
                    now,
                    claimed.attempt_id,
                ),
            )
            if cursor.rowcount != 1:
                connection.execute("ROLLBACK")
                raise DuplicateSubmissionRiskError(
                    "delivery attempt is stale or already completed"
                )
            connection.execute(
                """
                UPDATE deliveries SET state=?, updated_at=? WHERE delivery_id=?
                """,
                (delivery_state, now, claimed.delivery.delivery_id),
            )
            connection.execute(
                """
                UPDATE outbox
                SET state='acked', lease_owner='', lease_expires_at=NULL,
                    updated_at=?
                WHERE delivery_id=?
                """,
                (now, claimed.delivery.delivery_id),
            )
            connection.execute("COMMIT")

    def fail_attempt(
        self,
        claimed: ClaimedDelivery,
        *,
        error_code: str,
        error_message: str,
        retryable: bool,
    ) -> None:
        now_dt = datetime.now(UTC)
        now = now_dt.isoformat().replace("+00:00", "Z")
        available = (
            now_dt + timedelta(seconds=min(60, 2 ** claimed.attempt_number))
        ).isoformat().replace("+00:00", "Z")
        outbox_state = "retry" if retryable else "failed"
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._assert_current_attempt(connection, claimed)
            cursor = connection.execute(
                """
                UPDATE delivery_attempts
                SET state='failed', finished_at=?, error_code=?, error_message=?
                WHERE attempt_id=? AND state='started'
                """,
                (
                    now,
                    str(error_code or "adapter_unavailable"),
                    str(error_message or "")[:4096],
                    claimed.attempt_id,
                ),
            )
            if cursor.rowcount != 1:
                connection.execute("ROLLBACK")
                raise DuplicateSubmissionRiskError(
                    "delivery attempt is stale or already completed"
                )
            delivery_state = "ready_for_dispatch" if retryable else "failed"
            connection.execute(
                """
                UPDATE deliveries SET state=?, updated_at=?
                WHERE delivery_id=?
                """,
                (delivery_state, now, claimed.delivery.delivery_id),
            )
            connection.execute(
                """
                UPDATE outbox
                SET state=?, available_at=?, lease_owner='',
                    lease_expires_at=NULL, last_error_code=?, updated_at=?
                WHERE delivery_id=?
                """,
                (
                    outbox_state,
                    available,
                    str(error_code or "adapter_unavailable"),
                    now,
                    claimed.delivery.delivery_id,
                ),
            )
            connection.execute("COMMIT")

    def add_evidence(
        self,
        *,
        claimed: ClaimedDelivery,
        kind: str,
        producer: str,
        strength: str,
        summary: Mapping[str, Any],
    ) -> str:
        if kind not in EVIDENCE_KINDS:
            raise InvalidContractError(f"unknown evidence kind: {kind}")
        if strength not in EVIDENCE_STRENGTHS:
            raise InvalidContractError(f"unknown evidence strength: {strength}")
        evidence_id = new_opaque_id()
        summary_json = _bounded_json(
            summary,
            label="evidence summary",
            maximum_bytes=MAX_EVIDENCE_SUMMARY_BYTES,
        )
        digest = "sha256:" + hashlib.sha256(summary_json.encode("utf-8")).hexdigest()
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._assert_current_attempt(connection, claimed)
            connection.execute(
                """
                INSERT INTO evidence(
                    evidence_id, task_id, delivery_id, attempt_id, kind,
                    producer, strength, payload_sha256_bytes, summary_json,
                    observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    evidence_id,
                    claimed.delivery.task_id,
                    claimed.delivery.delivery_id,
                    claimed.attempt_id,
                    kind,
                    producer,
                    strength,
                    digest,
                    summary_json,
                    _utc_now(),
                ),
            )
            connection.execute("COMMIT")
        return evidence_id

    def reconcile_materialized_transport(
        self,
        *,
        delivery_id: str,
        transport_request_id: str,
        producer: str,
        summary: Mapping[str, Any],
    ) -> str:
        """Atomically anchor an already-durable adapter request.

        The transport artifact is committed outside SQLite.  This operation is
        deliberately idempotent so a restart can finish bookkeeping without
        creating or claiming a second transport request.
        """

        request_id = str(transport_request_id or "").strip()
        if not request_id:
            raise InvalidContractError("transport request id is required")
        summary_json = _bounded_json(
            summary,
            label="transport commit evidence summary",
            maximum_bytes=MAX_EVIDENCE_SUMMARY_BYTES,
        )
        digest = (
            "sha256:"
            + hashlib.sha256(summary_json.encode("utf-8")).hexdigest()
        )
        now = _utc_now()
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT d.task_id, d.state AS delivery_state,
                       o.state AS outbox_state,
                       a.attempt_id, a.state AS attempt_state,
                       a.transport_request_id
                FROM deliveries d
                LEFT JOIN outbox o ON o.delivery_id=d.delivery_id
                LEFT JOIN delivery_attempts a
                  ON a.delivery_id=d.delivery_id
                WHERE d.delivery_id=?
                ORDER BY a.attempt_number DESC
                LIMIT 1
                """,
                (delivery_id,),
            ).fetchone()
            if row is None:
                connection.execute("ROLLBACK")
                raise InvalidContractError(f"unknown delivery: {delivery_id}")
            attempt_id = str(row["attempt_id"] or "")
            existing_request_id = str(row["transport_request_id"] or "")
            if not attempt_id:
                connection.execute("ROLLBACK")
                raise DuplicateSubmissionRiskError(
                    "durable transport has no correlated delivery attempt"
                )
            if existing_request_id and existing_request_id != request_id:
                connection.execute("ROLLBACK")
                raise DuplicateSubmissionRiskError(
                    "delivery attempt is anchored to another transport request"
                )
            already_committed = (
                existing_request_id == request_id
                and str(row["attempt_state"]) in {
                    "materialized",
                    "adapter_accepted",
                    "prepared_for_user",
                    "submitted",
                    "running",
                    "terminal",
                }
            )
            if not already_committed and (
                str(row["attempt_state"]) != "started"
                or str(row["delivery_state"]) != "leased"
                or str(row["outbox_state"]) != "leased"
            ):
                connection.execute("ROLLBACK")
                raise DuplicateSubmissionRiskError(
                    "durable transport is not owned by the active attempt"
                )
            evidence = connection.execute(
                """
                SELECT evidence_id
                FROM evidence
                WHERE delivery_id=? AND attempt_id=?
                  AND kind='bundle_materialized'
                  AND payload_sha256_bytes=?
                ORDER BY observed_at
                LIMIT 1
                """,
                (delivery_id, attempt_id, digest),
            ).fetchone()
            if evidence is None:
                evidence_id = new_opaque_id()
                connection.execute(
                    """
                    INSERT INTO evidence(
                        evidence_id, task_id, delivery_id, attempt_id, kind,
                        producer, strength, payload_sha256_bytes, summary_json,
                        observed_at
                    ) VALUES (?, ?, ?, ?, 'bundle_materialized', ?,
                              'producer', ?, ?, ?)
                    """,
                    (
                        evidence_id,
                        str(row["task_id"]),
                        delivery_id,
                        attempt_id,
                        str(producer or ""),
                        digest,
                        summary_json,
                        now,
                    ),
                )
            else:
                evidence_id = str(evidence["evidence_id"])
            if not already_committed:
                connection.execute(
                    """
                    UPDATE delivery_attempts
                    SET state='materialized', transport_request_id=?,
                        finished_at=?
                    WHERE attempt_id=? AND state='started'
                    """,
                    (request_id, now, attempt_id),
                )
                connection.execute(
                    """
                    UPDATE deliveries
                    SET state='materialized', updated_at=?
                    WHERE delivery_id=?
                    """,
                    (now, delivery_id),
                )
                connection.execute(
                    """
                    UPDATE outbox
                    SET state='acked', lease_owner='',
                        lease_expires_at=NULL, updated_at=?
                    WHERE delivery_id=?
                    """,
                    (now, delivery_id),
                )
            connection.execute("COMMIT")
        return evidence_id

    @staticmethod
    def _assert_current_attempt(
        connection: sqlite3.Connection,
        claimed: ClaimedDelivery,
    ) -> None:
        row = connection.execute(
            """
            SELECT o.state AS outbox_state, o.lease_owner,
                   a.attempt_id, a.state AS attempt_state
            FROM outbox o
            JOIN delivery_attempts a
              ON a.delivery_id=o.delivery_id
            WHERE o.delivery_id=?
            ORDER BY a.attempt_number DESC
            LIMIT 1
            """,
            (claimed.delivery.delivery_id,),
        ).fetchone()
        if (
            row is None
            or str(row["outbox_state"]) != "leased"
            or str(row["lease_owner"]) != claimed.lease_owner
            or str(row["attempt_id"]) != claimed.attempt_id
            or str(row["attempt_state"]) != "started"
        ):
            raise DuplicateSubmissionRiskError(
                "delivery attempt is no longer the active lease"
            )

    def record_external_evidence(
        self,
        *,
        delivery_id: str,
        kind: str,
        producer: str,
        strength: str,
        summary: Mapping[str, Any],
        delivery_state: str | None = None,
        transport_request_id: str | None = None,
    ) -> str:
        """Correlate later host/transport evidence with a committed attempt."""

        if kind not in EVIDENCE_KINDS:
            raise InvalidContractError(f"unknown evidence kind: {kind}")
        if strength not in EVIDENCE_STRENGTHS:
            raise InvalidContractError(f"unknown evidence strength: {strength}")
        evidence_id = new_opaque_id()
        summary_json = _bounded_json(
            summary,
            label="external evidence summary",
            maximum_bytes=MAX_EVIDENCE_SUMMARY_BYTES,
        )
        digest = "sha256:" + hashlib.sha256(summary_json.encode("utf-8")).hexdigest()
        now = _utc_now()
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT d.task_id, a.attempt_id, a.state AS attempt_state,
                       a.transport_request_id
                FROM deliveries d
                LEFT JOIN delivery_attempts a
                  ON a.delivery_id = d.delivery_id
                WHERE d.delivery_id = ?
                ORDER BY a.attempt_number DESC
                LIMIT 1
                """,
                (delivery_id,),
            ).fetchone()
            if row is None:
                connection.execute("ROLLBACK")
                raise InvalidContractError(f"unknown delivery: {delivery_id}")
            expected_request_id = str(transport_request_id or "").strip()
            if expected_request_id and (
                str(row["transport_request_id"] or "") != expected_request_id
                or str(row["attempt_state"] or "") == "started"
            ):
                connection.execute("ROLLBACK")
                raise DuplicateSubmissionRiskError(
                    "external evidence does not match the latest committed "
                    "transport request"
                )
            connection.execute(
                """
                INSERT INTO evidence(
                    evidence_id, task_id, delivery_id, attempt_id, kind,
                    producer, strength, payload_sha256_bytes, summary_json,
                    observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    evidence_id,
                    str(row["task_id"]),
                    delivery_id,
                    row["attempt_id"],
                    kind,
                    producer,
                    strength,
                    digest,
                    summary_json,
                    now,
                ),
            )
            observed_kinds = [
                str(item["kind"])
                for item in connection.execute(
                    "SELECT kind FROM evidence WHERE delivery_id=?",
                    (delivery_id,),
                )
            ]
            observed_state = derive_observed_delivery_state(observed_kinds)
            existing = connection.execute(
                "SELECT state FROM deliveries WHERE delivery_id=?",
                (delivery_id,),
            ).fetchone()
            existing_state = str(existing["state"] if existing else "")
            if (
                delivery_state
                and delivery_state in _OBSERVED_STATE_RANK
                and _OBSERVED_STATE_RANK[delivery_state]
                > _OBSERVED_STATE_RANK[observed_state]
            ):
                connection.execute("ROLLBACK")
                raise InvalidContractError(
                    "requested delivery state is stronger than stored evidence"
                )
            if (
                existing_state not in {"failed", "materialization_failed"}
                and (
                    existing_state not in _OBSERVED_STATE_RANK
                    or _OBSERVED_STATE_RANK[observed_state]
                    >= _OBSERVED_STATE_RANK[existing_state]
                )
            ):
                connection.execute(
                    """
                    UPDATE deliveries SET state=?, updated_at=?
                    WHERE delivery_id=?
                    """,
                    (observed_state, now, delivery_id),
                )
            connection.execute("COMMIT")
        return evidence_id

    def record_agent_result(
        self,
        *,
        delivery_id: str,
        completion_status: str,
        result_observability: str,
        result: Mapping[str, Any],
    ) -> str:
        """Persist one terminal, adapter-correlated agent result."""

        if completion_status not in {
            "completed",
            "failed",
            "cancelled",
            "unknown",
        }:
            raise InvalidContractError(
                f"invalid completion status: {completion_status}"
            )
        if result_observability not in {
            "runtime",
            "host",
            "transport",
            "manual",
            "unobserved",
        }:
            raise InvalidContractError(
                f"invalid result observability: {result_observability}"
            )
        result_id = new_opaque_id()
        now = _utc_now()
        result_json = _bounded_json(
            result,
            label="agent result",
            maximum_bytes=MAX_AGENT_RESULT_BYTES,
        )
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT task_id FROM deliveries WHERE delivery_id=?",
                (delivery_id,),
            ).fetchone()
            if row is None:
                connection.execute("ROLLBACK")
                raise InvalidContractError(f"unknown delivery: {delivery_id}")
            connection.execute(
                """
                INSERT INTO agent_results(
                    result_id, task_id, delivery_id, completion_status,
                    result_observability, result_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result_id,
                    str(row["task_id"]),
                    delivery_id,
                    completion_status,
                    result_observability,
                    result_json,
                    now,
                ),
            )
            connection.execute(
                """
                UPDATE deliveries SET state='terminal', updated_at=?
                WHERE delivery_id=?
                """,
                (now, delivery_id),
            )
            connection.execute("COMMIT")
        return result_id

    def delivery_snapshot(self, delivery_id: str) -> dict[str, Any]:
        with self._connect() as connection:
            delivery = connection.execute(
                "SELECT * FROM deliveries WHERE delivery_id=?",
                (delivery_id,),
            ).fetchone()
            if delivery is None:
                raise InvalidContractError(f"unknown delivery: {delivery_id}")
            attempts = [
                dict(row)
                for row in connection.execute(
                    """
                    SELECT * FROM delivery_attempts
                    WHERE delivery_id=? ORDER BY attempt_number
                    """,
                    (delivery_id,),
                )
            ]
            evidence = [
                dict(row)
                for row in connection.execute(
                    """
                    SELECT * FROM evidence
                    WHERE delivery_id=? ORDER BY observed_at
                    """,
                    (delivery_id,),
                )
            ]
            results = [
                dict(row)
                for row in connection.execute(
                    """
                    SELECT * FROM agent_results
                    WHERE delivery_id=? ORDER BY created_at
                    """,
                    (delivery_id,),
                )
            ]
            outbox = connection.execute(
                "SELECT * FROM outbox WHERE delivery_id=?",
                (delivery_id,),
            ).fetchone()
        observed_state = derive_observed_delivery_state(
            [str(item["kind"]) for item in evidence]
        )
        return {
            "delivery": dict(delivery),
            "observed_state": observed_state,
            "outbox": dict(outbox) if outbox is not None else None,
            "attempts": attempts,
            "evidence": evidence,
            "results": results,
        }

    def task_for_delivery(self, delivery_id: str) -> AgentTask:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT t.task_json
                FROM deliveries d
                JOIN tasks t ON t.task_id = d.task_id
                WHERE d.delivery_id=?
                """,
                (delivery_id,),
            ).fetchone()
        if row is None:
            raise InvalidContractError(f"unknown delivery: {delivery_id}")
        return AgentTask.from_dict(json.loads(str(row["task_json"])))

    def retention_inventory(self) -> dict[str, tuple[dict[str, Any], ...]]:
        """Return the bounded relational roots needed by retention planning."""

        with self._connect() as connection:
            deliveries = tuple(
                dict(row)
                for row in connection.execute(
                    """
                    SELECT d.*, t.project_id, t.generation_id,
                           t.manifest_sha256_bytes, t.created_at AS task_created_at
                    FROM deliveries d
                    JOIN tasks t ON t.task_id=d.task_id
                    ORDER BY d.updated_at DESC, d.delivery_id
                    """
                )
            )
            roots = tuple(
                dict(row)
                for row in connection.execute(
                    """
                    SELECT root_path, project_id, last_seen_at
                    FROM generation_roots
                    ORDER BY root_path
                    """
                )
            )
            transport_evidence = tuple(
                dict(row)
                for row in connection.execute(
                    """
                    SELECT e.delivery_id, e.summary_json, e.observed_at,
                           d.adapter_profile_id,
                           d.materialization_plan_json
                    FROM evidence e
                    JOIN deliveries d ON d.delivery_id=e.delivery_id
                    WHERE e.kind IN (
                        'bundle_materialized',
                        'transport_accepted',
                        'prompt_copied_for_user'
                    )
                    ORDER BY e.observed_at DESC, e.evidence_id
                    """
                )
            )
        return {
            "deliveries": deliveries,
            "generation_roots": roots,
            "transport_evidence": transport_evidence,
        }

    def prune_settled_delivery(
        self,
        *,
        delivery_id: str,
        expected_updated_at: str,
        allowed_states: tuple[str, ...],
    ) -> bool:
        """Delete one unchanged settled history graph transactionally.

        Filesystem retention happens before this call.  The exact state and
        timestamp guard prevents a delivery that became active again from
        being removed by an older dry-run plan.
        """

        if not allowed_states:
            raise InvalidContractError("retention allowed states are empty")
        placeholders = ",".join("?" for _item in allowed_states)
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT task_id, state, updated_at
                FROM deliveries
                WHERE delivery_id=?
                """,
                (delivery_id,),
            ).fetchone()
            if (
                row is None
                or str(row["updated_at"]) != str(expected_updated_at)
                or str(row["state"]) not in set(allowed_states)
            ):
                connection.execute("ROLLBACK")
                return False
            task_id = str(row["task_id"])
            params = (delivery_id, *allowed_states)
            protected = connection.execute(
                f"""
                SELECT 1
                FROM deliveries
                WHERE delivery_id=? AND state NOT IN ({placeholders})
                """,
                params,
            ).fetchone()
            if protected is not None:
                connection.execute("ROLLBACK")
                return False
            connection.execute(
                "DELETE FROM evidence WHERE delivery_id=?",
                (delivery_id,),
            )
            connection.execute(
                "DELETE FROM agent_results WHERE delivery_id=?",
                (delivery_id,),
            )
            connection.execute(
                "DELETE FROM outbox WHERE delivery_id=?",
                (delivery_id,),
            )
            connection.execute(
                "DELETE FROM delivery_attempts WHERE delivery_id=?",
                (delivery_id,),
            )
            deleted = connection.execute(
                "DELETE FROM deliveries WHERE delivery_id=?",
                (delivery_id,),
            ).rowcount
            connection.execute(
                """
                DELETE FROM tasks
                WHERE task_id=?
                  AND NOT EXISTS (
                    SELECT 1 FROM deliveries WHERE task_id=?
                  )
                """,
                (task_id, task_id),
            )
            connection.execute("COMMIT")
        return bool(deleted)

    def forget_generation_root(self, root_path: Path) -> None:
        """Forget a registry entry only after the root is proven absent."""

        candidate = Path(root_path)
        if candidate.exists():
            raise InvalidContractError(
                "cannot forget an existing generation root"
            )
        with self._lock, self._connect() as connection:
            connection.execute(
                "DELETE FROM generation_roots WHERE root_path=?",
                (str(candidate),),
            )
