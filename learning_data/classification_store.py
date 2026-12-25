"""Indexed mutable draft store for single-label image classification.

The SQLite database is the editing draft, not an immutable DatasetVersion.
Label clicks update indexed rows in one transaction; full canonical
materialization happens only when a DatasetVersion is frozen.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
import sqlite3
from typing import Iterator

from project_core import validate_artifact_ref
from project_core.validation import validate_sha256_digest

from .correction_lineage import CorrectionDraftLineage
from ._sqlite import draft_write_transaction, new_draft_database
from .image_draft import (
    CLASSIFICATION_TASK_REF,
    ImageClass,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
    normalize_dataset_description,
    require_display_name,
    require_stable_id,
)
from .split_groups import source_split_group_id

CLASSIFICATION_DRAFT_SCHEMA_VERSION = 4
MAX_PAGE_SIZE = 500


class ClassificationDraftError(RuntimeError):
    """Base error for mutable classification drafts."""


class ClassificationDraftSchemaError(ClassificationDraftError):
    """The database is not the one supported draft schema."""


class DraftRevisionConflictError(ClassificationDraftError):
    """The UI attempted a mutation against a stale draft revision."""


class MissingSampleError(ClassificationDraftError):
    def __init__(self, sample_ids: Sequence[str]) -> None:
        self.sample_ids = tuple(sample_ids)
        super().__init__(f"Unknown sample IDs: {', '.join(self.sample_ids)}")


class MissingClassError(ClassificationDraftError):
    def __init__(self, class_id: str) -> None:
        self.class_id = class_id
        super().__init__(f"Unknown class ID: {class_id}")


class DraftContentConflictError(ClassificationDraftError):
    """A stable ID, artifact ref, digest, or class name is already present."""


class SampleStateConflictError(ClassificationDraftError):
    """Undo/redo or approval expected a different current sample state."""


class ReviewState(StrEnum):
    UNREVIEWED = "unreviewed"
    NEEDS_REVIEW = "needs_review"
    APPROVED = "approved"


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _require_id(value: object, field_name: str) -> str:
    return require_stable_id(value, field_name)


def _require_name(value: object, field_name: str) -> str:
    return require_display_name(value, field_name)


def _ordered_ids(sample_ids: Iterable[str]) -> tuple[str, ...]:
    ordered: list[str] = []
    seen: set[str] = set()
    for value in sample_ids:
        sample_id = _require_id(value, "sample_id")
        if sample_id not in seen:
            seen.add(sample_id)
            ordered.append(sample_id)
    if not ordered:
        raise ValueError("at least one sample_id is required")
    return tuple(ordered)


@dataclass(frozen=True, slots=True)
class SampleLabelState:
    label_id: str | None
    excluded: bool
    review_state: ReviewState

    def __post_init__(self) -> None:
        if self.label_id is not None:
            _require_id(self.label_id, "label_id")
        if type(self.excluded) is not bool:
            raise TypeError("excluded must be bool")
        object.__setattr__(self, "review_state", ReviewState(self.review_state))


@dataclass(frozen=True, slots=True)
class ClassificationSample:
    sample_id: str
    ordinal: int
    artifact_ref: str
    content_sha256: str
    size_bytes: int
    media_type: str
    file_ext: str
    width: int
    height: int
    original_name: str
    source_kind: MediaSourceKind
    source_ref: str
    state: SampleLabelState


@dataclass(frozen=True, slots=True)
class SampleStateDelta:
    sample_id: str
    before: SampleLabelState
    after: SampleLabelState


@dataclass(frozen=True, slots=True)
class BulkSampleStateChange:
    draft_id: str
    revision_before: int
    revision_after: int
    deltas: tuple[SampleStateDelta, ...]

    @property
    def changed_count(self) -> int:
        return len(self.deltas)


@dataclass(frozen=True, slots=True)
class ClassificationDraftSummary:
    draft_id: str
    name: str
    description: str
    task_ref: str
    revision: int
    sample_count: int
    active_sample_count: int
    labeled_sample_count: int
    unlabeled_sample_count: int
    excluded_sample_count: int
    needs_review_sample_count: int
    approved_sample_count: int


@dataclass(frozen=True, slots=True)
class ClassificationClassStatistics:
    class_id: str
    name: str
    color: str
    ordinal: int
    sample_count: int
    active_sample_count: int
    approved_sample_count: int
    needs_review_sample_count: int


_DDL = """
CREATE TABLE draft (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    draft_id TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '' CHECK(length(description) <= 4000),
    task_ref TEXT NOT NULL CHECK(task_ref = 'classification.single_label.v1'),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    sample_count INTEGER NOT NULL DEFAULT 0 CHECK(sample_count >= 0),
    labeled_sample_count INTEGER NOT NULL DEFAULT 0 CHECK(labeled_sample_count >= 0),
    excluded_sample_count INTEGER NOT NULL DEFAULT 0 CHECK(excluded_sample_count >= 0),
    needs_review_sample_count INTEGER NOT NULL DEFAULT 0 CHECK(needs_review_sample_count >= 0),
    approved_sample_count INTEGER NOT NULL DEFAULT 0 CHECK(approved_sample_count >= 0),
    parent_version_ref TEXT,
    parent_version_digest TEXT,
    correction_run_id TEXT,
    correction_metrics_ref TEXT,
    correction_metrics_digest TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (
        (parent_version_ref IS NULL AND parent_version_digest IS NULL
            AND correction_run_id IS NULL AND correction_metrics_ref IS NULL
            AND correction_metrics_digest IS NULL)
        OR
        (parent_version_ref IS NOT NULL AND parent_version_digest IS NOT NULL
            AND correction_run_id IS NOT NULL AND correction_metrics_ref IS NOT NULL
            AND correction_metrics_digest IS NOT NULL)
    )
);

CREATE TABLE classes (
    class_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL UNIQUE,
    color TEXT NOT NULL,
    ordinal INTEGER NOT NULL UNIQUE CHECK(ordinal >= 0)
);

CREATE TABLE samples (
    sample_id TEXT PRIMARY KEY,
    ordinal INTEGER NOT NULL UNIQUE CHECK(ordinal >= 0),
    artifact_ref TEXT NOT NULL UNIQUE,
    content_sha256 TEXT NOT NULL UNIQUE,
    size_bytes INTEGER NOT NULL CHECK(size_bytes >= 0),
    media_type TEXT NOT NULL,
    file_ext TEXT NOT NULL,
    width INTEGER NOT NULL CHECK(width > 0),
    height INTEGER NOT NULL CHECK(height > 0),
    original_name TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    label_id TEXT REFERENCES classes(class_id) ON DELETE RESTRICT,
    excluded INTEGER NOT NULL DEFAULT 0 CHECK(excluded IN (0, 1)),
    review_state TEXT NOT NULL DEFAULT 'unreviewed'
        CHECK(review_state IN ('unreviewed', 'needs_review', 'approved')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX ix_samples_queue
    ON samples(excluded, review_state, label_id, ordinal);
CREATE INDEX ix_samples_label
    ON samples(label_id, excluded, ordinal);
CREATE INDEX ix_samples_review
    ON samples(review_state, excluded, ordinal);

CREATE TABLE correction_samples (
    sample_id TEXT PRIMARY KEY REFERENCES samples(sample_id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL UNIQUE CHECK(ordinal >= 0)
);
"""


class ClassificationDraftStore:
    """Single-thread owner of one classification draft database."""

    def __init__(self, database_path: Path, connection: sqlite3.Connection) -> None:
        self.database_path = database_path
        self._connection = connection
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA busy_timeout = 5000")
        self._assert_schema()

    @classmethod
    def create(
        cls,
        database_path: str | Path,
        *,
        draft_id: str,
        name: str,
        description: str = "",
    ) -> "ClassificationDraftStore":
        path = Path(database_path).resolve(strict=False)
        _require_id(draft_id, "draft_id")
        resolved_name = _require_name(name, "draft name")
        resolved_description = normalize_dataset_description(description)
        with new_draft_database(path) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            journal_mode = connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            if str(journal_mode).lower() != "wal":
                raise ClassificationDraftSchemaError("SQLite WAL mode is unavailable")
            connection.executescript(_DDL)
            connection.execute(
                f"PRAGMA user_version = {CLASSIFICATION_DRAFT_SCHEMA_VERSION}"
            )
            now = _utc_now()
            connection.execute(
                """
                INSERT INTO draft(
                    singleton, draft_id, name, description, task_ref, revision,
                    created_at, updated_at
                ) VALUES (1, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    draft_id,
                    resolved_name,
                    resolved_description,
                    CLASSIFICATION_TASK_REF,
                    now,
                    now,
                ),
            )
            return cls(path, connection)

    @classmethod
    def open(cls, database_path: str | Path) -> "ClassificationDraftStore":
        path = Path(database_path).resolve(strict=True)
        uri = f"{path.as_uri()}?mode=rw"
        connection = sqlite3.connect(uri, uri=True, isolation_level=None)
        try:
            return cls(path, connection)
        except Exception:
            connection.close()
            raise

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> "ClassificationDraftStore":
        return self

    def __exit__(self, _exc_type: object, _exc: object, _traceback: object) -> None:
        self.close()

    def _assert_schema(self) -> None:
        version = int(self._connection.execute("PRAGMA user_version").fetchone()[0])
        if version != CLASSIFICATION_DRAFT_SCHEMA_VERSION:
            raise ClassificationDraftSchemaError(
                f"Unsupported classification draft schema version: {version}"
            )
        try:
            row = self._connection.execute(
                "SELECT draft_id, task_ref, revision FROM draft WHERE singleton = 1"
            ).fetchone()
        except sqlite3.DatabaseError as exc:
            raise ClassificationDraftSchemaError(
                "Classification draft schema is incomplete"
            ) from exc
        if row is None:
            raise ClassificationDraftSchemaError(
                "Classification draft metadata is missing"
            )
        if str(row["task_ref"]) != CLASSIFICATION_TASK_REF:
            raise ClassificationDraftSchemaError(
                "Database is not a classification draft"
            )

    @contextmanager
    def _write_transaction(self) -> Iterator[None]:
        with draft_write_transaction(self._connection):
            yield

    @contextmanager
    def atomic_write(self) -> Iterator[None]:
        """Group multiple public mutations into one rollback boundary."""

        if self._connection.in_transaction:
            raise RuntimeError("atomic_write cannot be nested")
        with self._write_transaction():
            yield

    def _draft_row(self) -> sqlite3.Row:
        row = self._connection.execute(
            "SELECT * FROM draft WHERE singleton = 1"
        ).fetchone()
        if row is None:
            raise ClassificationDraftSchemaError(
                "Classification draft metadata is missing"
            )
        return row

    def _require_revision(self, expected_revision: int) -> sqlite3.Row:
        if (
            isinstance(expected_revision, bool)
            or not isinstance(expected_revision, int)
            or expected_revision < 1
        ):
            raise ValueError("expected_revision must be a positive integer")
        row = self._draft_row()
        if int(row["revision"]) != expected_revision:
            raise DraftRevisionConflictError(
                f"Draft revision changed: expected {expected_revision}, "
                f"found {row['revision']}"
            )
        return row

    @property
    def revision(self) -> int:
        return int(self._draft_row()["revision"])

    @property
    def draft_id(self) -> str:
        return str(self._draft_row()["draft_id"])

    def correction_lineage(self) -> CorrectionDraftLineage | None:
        row = self._draft_row()
        if row["parent_version_ref"] is None:
            return None
        sample_ids = tuple(
            str(item["sample_id"])
            for item in self._connection.execute(
                "SELECT sample_id FROM correction_samples ORDER BY ordinal"
            )
        )
        return CorrectionDraftLineage(
            parent_version_ref=str(row["parent_version_ref"]),
            parent_version_digest=str(row["parent_version_digest"]),
            evaluation_run_id=str(row["correction_run_id"]),
            evaluation_metrics_ref=str(row["correction_metrics_ref"]),
            evaluation_metrics_digest=str(row["correction_metrics_digest"]),
            correction_sample_ids=sample_ids,
        )

    def summary(self) -> ClassificationDraftSummary:
        row = self._draft_row()
        sample_count = int(row["sample_count"])
        excluded_count = int(row["excluded_sample_count"])
        labeled_count = int(row["labeled_sample_count"])
        active_count = sample_count - excluded_count
        return ClassificationDraftSummary(
            draft_id=str(row["draft_id"]),
            name=str(row["name"]),
            description=str(row["description"]),
            task_ref=str(row["task_ref"]),
            revision=int(row["revision"]),
            sample_count=sample_count,
            active_sample_count=active_count,
            labeled_sample_count=labeled_count,
            unlabeled_sample_count=active_count - labeled_count,
            excluded_sample_count=excluded_count,
            needs_review_sample_count=int(row["needs_review_sample_count"]),
            approved_sample_count=int(row["approved_sample_count"]),
        )

    def add_classes(
        self,
        definitions: Iterable[ImageClassDefinition],
        *,
        expected_revision: int,
    ) -> int:
        items = self._validated_new_classes(definitions)
        with self._write_transaction():
            self._require_revision(expected_revision)
            self._insert_classes(items)
            return self._advance_revision(expected_revision)

    def list_classes(self) -> tuple[ImageClass, ...]:
        rows = self._connection.execute(
            "SELECT class_id, name, color, ordinal FROM classes ORDER BY ordinal"
        ).fetchall()
        return tuple(
            ImageClass(
                class_id=str(row["class_id"]),
                name=str(row["name"]),
                color=str(row["color"]),
                ordinal=int(row["ordinal"]),
            )
            for row in rows
        )

    def class_statistics(self) -> tuple[ClassificationClassStatistics, ...]:
        rows = self._connection.execute("""
            SELECT
                c.class_id,
                c.name,
                c.color,
                c.ordinal,
                COUNT(s.sample_id) AS sample_count,
                SUM(CASE WHEN s.excluded = 0 THEN 1 ELSE 0 END) AS active_count,
                SUM(
                    CASE
                        WHEN s.excluded = 0 AND s.review_state = 'approved' THEN 1
                        ELSE 0
                    END
                ) AS approved_count,
                SUM(
                    CASE
                        WHEN s.excluded = 0 AND s.review_state = 'needs_review' THEN 1
                        ELSE 0
                    END
                ) AS needs_review_count
            FROM classes AS c
            LEFT JOIN samples AS s ON s.label_id = c.class_id
            GROUP BY c.class_id, c.name, c.color, c.ordinal
            ORDER BY c.ordinal
            """).fetchall()
        return tuple(
            ClassificationClassStatistics(
                class_id=str(row["class_id"]),
                name=str(row["name"]),
                color=str(row["color"]),
                ordinal=int(row["ordinal"]),
                sample_count=int(row["sample_count"]),
                active_sample_count=int(row["active_count"] or 0),
                approved_sample_count=int(row["approved_count"] or 0),
                needs_review_sample_count=int(row["needs_review_count"] or 0),
            )
            for row in rows
        )

    def class_source_group_counts(self) -> dict[str, int]:
        """Count independent split groups per populated class."""

        rows = self._connection.execute(
            "SELECT sample_id, source_ref, label_id FROM samples "
            "WHERE excluded = 0 AND label_id IS NOT NULL"
        ).fetchall()
        groups: dict[str, set[str]] = {}
        for row in rows:
            class_id = str(row["label_id"])
            groups.setdefault(class_id, set()).add(
                source_split_group_id(
                    sample_id=str(row["sample_id"]),
                    source_ref=str(row["source_ref"]),
                )
            )
        return {class_id: len(values) for class_id, values in groups.items()}

    def add_samples(
        self,
        samples: Iterable[ImageSampleImport],
        *,
        expected_revision: int,
    ) -> int:
        items = self._validated_new_samples(samples)
        with self._write_transaction():
            self._require_revision(expected_revision)
            now = _utc_now()
            self._insert_samples(items, now=now)
            return self._advance_revision(expected_revision, now=now)

    def import_batch(
        self,
        *,
        classes: Iterable[ImageClassDefinition],
        samples: Iterable[ImageSampleImport],
        expected_revision: int,
    ) -> int:
        """Commit one folder import as one transaction and one draft revision."""

        class_items = self._validated_new_classes(classes, allow_empty=True)
        sample_items = self._validated_new_samples(samples)
        with self._write_transaction():
            self._require_revision(expected_revision)
            if class_items:
                self._insert_classes(class_items)
            now = _utc_now()
            self._insert_samples(sample_items, now=now)
            return self._advance_revision(expected_revision, now=now)

    @staticmethod
    def _validated_new_classes(
        definitions: Iterable[ImageClassDefinition],
        *,
        allow_empty: bool = False,
    ) -> tuple[ImageClassDefinition, ...]:
        items = tuple(definitions)
        if not items and not allow_empty:
            raise ValueError("at least one class is required")
        if not all(isinstance(item, ImageClassDefinition) for item in items):
            raise TypeError("definitions must contain ImageClassDefinition values")
        ids = tuple(item.class_id for item in items)
        name_keys = tuple(item.name.casefold() for item in items)
        if len(ids) != len(set(ids)) or len(name_keys) != len(set(name_keys)):
            raise DraftContentConflictError("class IDs and names must be unique")
        return items

    @staticmethod
    def _validated_new_samples(
        samples: Iterable[ImageSampleImport],
    ) -> tuple[ImageSampleImport, ...]:
        items = tuple(samples)
        if not items:
            raise ValueError("at least one sample is required")
        if not all(isinstance(item, ImageSampleImport) for item in items):
            raise TypeError("samples must contain ImageSampleImport values")
        sample_ids = tuple(item.sample_id for item in items)
        artifact_refs = tuple(item.artifact.artifact_ref for item in items)
        digests = tuple(item.artifact.content_sha256 for item in items)
        if (
            len(sample_ids) != len(set(sample_ids))
            or len(artifact_refs) != len(set(artifact_refs))
            or len(digests) != len(set(digests))
        ):
            raise DraftContentConflictError(
                "sample IDs, managed artifact refs, and media digests must be unique"
            )
        return items

    def _insert_classes(
        self,
        items: tuple[ImageClassDefinition, ...],
    ) -> None:
        ids = tuple(item.class_id for item in items)
        name_keys = tuple(item.name.casefold() for item in items)
        if self._existing_values("classes", "class_id", ids) or self._existing_values(
            "classes", "name_key", name_keys
        ):
            raise DraftContentConflictError("class ID or name already exists")
        next_ordinal = int(
            self._connection.execute(
                "SELECT COALESCE(MAX(ordinal), -1) + 1 FROM classes"
            ).fetchone()[0]
        )
        self._connection.executemany(
            """
            INSERT INTO classes(class_id, name, name_key, color, ordinal)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                (
                    item.class_id,
                    item.name,
                    item.name.casefold(),
                    item.color,
                    next_ordinal + offset,
                )
                for offset, item in enumerate(items)
            ),
        )

    def _insert_samples(
        self,
        items: tuple[ImageSampleImport, ...],
        *,
        now: str,
    ) -> None:
        initial_class_ids = tuple(
            dict.fromkeys(
                item.initial_class_id
                for item in items
                if item.initial_class_id is not None
            )
        )
        existing_class_ids = set(
            self._existing_values("classes", "class_id", initial_class_ids)
        )
        missing_class_ids = tuple(
            class_id
            for class_id in initial_class_ids
            if class_id not in existing_class_ids
        )
        if missing_class_ids:
            raise MissingClassError(missing_class_ids[0])
        sample_ids = tuple(item.sample_id for item in items)
        artifact_refs = tuple(item.artifact.artifact_ref for item in items)
        digests = tuple(item.artifact.content_sha256 for item in items)
        if (
            self._existing_values("samples", "sample_id", sample_ids)
            or self._existing_values("samples", "artifact_ref", artifact_refs)
            or self._existing_values("samples", "content_sha256", digests)
        ):
            raise DraftContentConflictError(
                "sample ID, managed artifact ref, or media digest already exists"
            )
        next_ordinal = int(
            self._connection.execute(
                "SELECT COALESCE(MAX(ordinal), -1) + 1 FROM samples"
            ).fetchone()[0]
        )
        self._connection.executemany(
            """
            INSERT INTO samples(
                sample_id, ordinal, artifact_ref, content_sha256, size_bytes,
                media_type, file_ext, width, height, original_name,
                source_kind, source_ref, label_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                (
                    item.sample_id,
                    next_ordinal + offset,
                    item.artifact.artifact_ref,
                    item.artifact.content_sha256,
                    item.artifact.size_bytes,
                    item.artifact.media_type,
                    item.artifact.file_ext,
                    item.width,
                    item.height,
                    item.original_name,
                    item.source_kind.value,
                    item.source_ref,
                    item.initial_class_id,
                    now,
                    now,
                )
                for offset, item in enumerate(items)
            ),
        )
        labeled_count = sum(item.initial_class_id is not None for item in items)
        self._connection.execute(
            """
            UPDATE draft
            SET sample_count = sample_count + ?,
                labeled_sample_count = labeled_sample_count + ?
            WHERE singleton = 1
            """,
            (len(items), labeled_count),
        )

    def get_sample(self, sample_id: str) -> ClassificationSample:
        resolved_id = _require_id(sample_id, "sample_id")
        row = self._connection.execute(
            "SELECT * FROM samples WHERE sample_id = ?", (resolved_id,)
        ).fetchone()
        if row is None:
            raise MissingSampleError((resolved_id,))
        return self._sample_from_row(row)

    def delete_sample(self, sample_id: str, *, expected_revision: int) -> ClassificationSample:
        """Remove a draft sample while keeping cached draft counters exact."""
        resolved_id = _require_id(sample_id, "sample_id")
        with self._write_transaction():
            self._require_revision(expected_revision)
            sample = self.get_sample(resolved_id)
            self._connection.execute("DELETE FROM samples WHERE sample_id = ?", (resolved_id,))
            self._connection.execute(
                """
                UPDATE draft SET sample_count = sample_count - 1,
                    labeled_sample_count = labeled_sample_count - ?,
                    excluded_sample_count = excluded_sample_count - ?,
                    needs_review_sample_count = needs_review_sample_count - ?,
                    approved_sample_count = approved_sample_count - ?
                WHERE singleton = 1
                """,
                (int(sample.state.label_id is not None), int(sample.state.excluded),
                 int(sample.state.review_state is ReviewState.NEEDS_REVIEW),
                 int(sample.state.review_state is ReviewState.APPROVED)),
            )
            self._advance_revision(expected_revision)
            return sample

    def get_samples(
        self, sample_ids: Iterable[str]
    ) -> tuple[ClassificationSample, ...]:
        ids = _ordered_ids(sample_ids)
        rows_by_id: dict[str, sqlite3.Row] = {}
        for offset in range(0, len(ids), 500):
            chunk = ids[offset : offset + 500]
            placeholders = ",".join("?" for _ in chunk)
            rows = self._connection.execute(
                f"SELECT * FROM samples WHERE sample_id IN ({placeholders})",
                chunk,
            ).fetchall()
            rows_by_id.update({str(row["sample_id"]): row for row in rows})
        missing = tuple(sample_id for sample_id in ids if sample_id not in rows_by_id)
        if missing:
            raise MissingSampleError(missing)
        return tuple(self._sample_from_row(rows_by_id[sample_id]) for sample_id in ids)

    def existing_media_digests(self, digests: Iterable[str]) -> frozenset[str]:
        values = tuple(
            dict.fromkeys(validate_sha256_digest(value) for value in digests)
        )
        if not values:
            return frozenset()
        return frozenset(self._existing_values("samples", "content_sha256", values))

    def list_samples(
        self,
        *,
        after_ordinal: int = -1,
        limit: int = 200,
        label_id: str | None = None,
        only_unlabeled: bool = False,
        excluded: bool | None = None,
        review_state: ReviewState | None = None,
    ) -> tuple[ClassificationSample, ...]:
        if isinstance(after_ordinal, bool) or not isinstance(after_ordinal, int):
            raise TypeError("after_ordinal must be an integer")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_PAGE_SIZE
        ):
            raise ValueError(f"limit must be in 1..{MAX_PAGE_SIZE}")
        if label_id is not None:
            _require_id(label_id, "label_id")
        if label_id is not None and only_unlabeled:
            raise ValueError("label_id and only_unlabeled are mutually exclusive")
        if excluded is not None and type(excluded) is not bool:
            raise TypeError("excluded filter must be bool or None")

        clauses = ["ordinal > ?"]
        parameters: list[object] = [after_ordinal]
        if label_id is not None:
            clauses.append("label_id = ?")
            parameters.append(label_id)
        elif only_unlabeled:
            clauses.append("label_id IS NULL")
        if excluded is not None:
            clauses.append("excluded = ?")
            parameters.append(int(excluded))
        if review_state is not None:
            clauses.append("review_state = ?")
            parameters.append(ReviewState(review_state).value)
        parameters.append(limit)
        rows = self._connection.execute(
            f"SELECT * FROM samples WHERE {' AND '.join(clauses)} "
            "ORDER BY ordinal LIMIT ?",
            parameters,
        ).fetchall()
        return tuple(self._sample_from_row(row) for row in rows)

    def set_label(
        self,
        sample_ids: Iterable[str],
        label_id: str | None,
        *,
        expected_revision: int,
    ) -> BulkSampleStateChange:
        if label_id is not None:
            _require_id(label_id, "label_id")
        ids = _ordered_ids(sample_ids)

        def transition(_sample_id: str, state: SampleLabelState) -> SampleLabelState:
            return SampleLabelState(
                label_id=label_id,
                excluded=False if label_id is not None else state.excluded,
                review_state=ReviewState.UNREVIEWED,
            )

        return self._change_states(
            ids,
            expected_revision=expected_revision,
            required_class_id=label_id,
            transition=transition,
        )

    def set_excluded(
        self,
        sample_ids: Iterable[str],
        excluded: bool,
        *,
        expected_revision: int,
    ) -> BulkSampleStateChange:
        if type(excluded) is not bool:
            raise TypeError("excluded must be bool")
        ids = _ordered_ids(sample_ids)
        return self._change_states(
            ids,
            expected_revision=expected_revision,
            transition=lambda _sample_id, state: SampleLabelState(
                label_id=state.label_id,
                excluded=excluded,
                review_state=ReviewState.UNREVIEWED,
            ),
        )

    def set_review_state(
        self,
        sample_ids: Iterable[str],
        review_state: ReviewState,
        *,
        expected_revision: int,
    ) -> BulkSampleStateChange:
        resolved_review = ReviewState(review_state)
        ids = _ordered_ids(sample_ids)

        def transition(sample_id: str, state: SampleLabelState) -> SampleLabelState:
            if (
                resolved_review is ReviewState.APPROVED
                and state.label_id is None
                and not state.excluded
            ):
                raise SampleStateConflictError(
                    f"Cannot approve unlabeled sample: {sample_id}"
                )
            return SampleLabelState(
                label_id=state.label_id,
                excluded=state.excluded,
                review_state=resolved_review,
            )

        return self._change_states(
            ids,
            expected_revision=expected_revision,
            transition=transition,
        )

    def restore_change(
        self,
        change: BulkSampleStateChange,
        *,
        undo: bool,
        expected_revision: int,
    ) -> BulkSampleStateChange:
        if not isinstance(change, BulkSampleStateChange):
            raise TypeError("change must be BulkSampleStateChange")
        if change.draft_id != self.draft_id:
            raise SampleStateConflictError("Bulk change belongs to another draft")
        if not change.deltas:
            return BulkSampleStateChange(
                draft_id=self.draft_id,
                revision_before=expected_revision,
                revision_after=expected_revision,
                deltas=(),
            )

        ids = tuple(delta.sample_id for delta in change.deltas)
        expected_states = {
            delta.sample_id: delta.after if undo else delta.before
            for delta in change.deltas
        }
        target_states = {
            delta.sample_id: delta.before if undo else delta.after
            for delta in change.deltas
        }

        def transition(sample_id: str, state: SampleLabelState) -> SampleLabelState:
            if state != expected_states[sample_id]:
                raise SampleStateConflictError(
                    f"Sample state changed since the bulk command: {sample_id}"
                )
            return target_states[sample_id]

        return self._change_states(
            ids,
            expected_revision=expected_revision,
            transition=transition,
        )

    def _change_states(
        self,
        sample_ids: tuple[str, ...],
        *,
        expected_revision: int,
        transition: Callable[[str, SampleLabelState], SampleLabelState],
        required_class_id: str | None = None,
    ) -> BulkSampleStateChange:
        with self._write_transaction():
            draft = self._require_revision(expected_revision)
            if (
                required_class_id is not None
                and self._connection.execute(
                    "SELECT 1 FROM classes WHERE class_id = ?", (required_class_id,)
                ).fetchone()
                is None
            ):
                raise MissingClassError(required_class_id)

            current = self._states_for_ids(sample_ids)
            missing = tuple(
                sample_id for sample_id in sample_ids if sample_id not in current
            )
            if missing:
                raise MissingSampleError(missing)

            pending: list[SampleStateDelta] = []
            for sample_id in sample_ids:
                before = current[sample_id]
                after = transition(sample_id, before)
                if after != before:
                    pending.append(SampleStateDelta(sample_id, before, after))
            deltas = tuple(pending)
            if not deltas:
                return BulkSampleStateChange(
                    draft_id=str(draft["draft_id"]),
                    revision_before=expected_revision,
                    revision_after=expected_revision,
                    deltas=(),
                )

            now = _utc_now()
            self._connection.executemany(
                """
                UPDATE samples
                SET label_id = ?, excluded = ?, review_state = ?, updated_at = ?
                WHERE sample_id = ?
                """,
                (
                    (
                        delta.after.label_id,
                        int(delta.after.excluded),
                        delta.after.review_state.value,
                        now,
                        delta.sample_id,
                    )
                    for delta in deltas
                ),
            )
            counter_delta = self._counter_delta(deltas)
            self._connection.execute(
                """
                UPDATE draft
                SET labeled_sample_count = labeled_sample_count + ?,
                    excluded_sample_count = excluded_sample_count + ?,
                    needs_review_sample_count = needs_review_sample_count + ?,
                    approved_sample_count = approved_sample_count + ?
                WHERE singleton = 1
                """,
                counter_delta,
            )
            revision_after = self._advance_revision(expected_revision, now=now)
            return BulkSampleStateChange(
                draft_id=str(draft["draft_id"]),
                revision_before=expected_revision,
                revision_after=revision_after,
                deltas=deltas,
            )

    def _states_for_ids(self, sample_ids: Sequence[str]) -> dict[str, SampleLabelState]:
        states: dict[str, SampleLabelState] = {}
        for offset in range(0, len(sample_ids), 500):
            chunk = tuple(sample_ids[offset : offset + 500])
            placeholders = ",".join("?" for _ in chunk)
            rows = self._connection.execute(
                f"SELECT sample_id, label_id, excluded, review_state "
                f"FROM samples WHERE sample_id IN ({placeholders})",
                chunk,
            ).fetchall()
            states.update(
                {
                    str(row["sample_id"]): SampleLabelState(
                        label_id=(
                            str(row["label_id"])
                            if row["label_id"] is not None
                            else None
                        ),
                        excluded=bool(row["excluded"]),
                        review_state=ReviewState(str(row["review_state"])),
                    )
                    for row in rows
                }
            )
        return states

    def _existing_values(
        self,
        table: str,
        column: str,
        values: Sequence[str],
    ) -> tuple[str, ...]:
        if table not in {"classes", "samples"} or column not in {
            "class_id",
            "name_key",
            "sample_id",
            "artifact_ref",
            "content_sha256",
        }:
            raise ValueError("unsupported draft lookup")
        existing: list[str] = []
        for offset in range(0, len(values), 500):
            chunk = tuple(values[offset : offset + 500])
            placeholders = ",".join("?" for _ in chunk)
            rows = self._connection.execute(
                f"SELECT {column} FROM {table} WHERE {column} IN ({placeholders})",
                chunk,
            ).fetchall()
            existing.extend(str(row[0]) for row in rows)
        return tuple(existing)

    def _advance_revision(
        self, expected_revision: int, *, now: str | None = None
    ) -> int:
        next_revision = expected_revision + 1
        self._connection.execute(
            "UPDATE draft SET revision = ?, updated_at = ? WHERE singleton = 1",
            (next_revision, now or _utc_now()),
        )
        return next_revision

    @staticmethod
    def _state_counters(state: SampleLabelState) -> tuple[int, int, int, int]:
        active = not state.excluded
        return (
            int(active and state.label_id is not None),
            int(state.excluded),
            int(active and state.review_state is ReviewState.NEEDS_REVIEW),
            int(active and state.review_state is ReviewState.APPROVED),
        )

    @classmethod
    def _counter_delta(
        cls, deltas: Sequence[SampleStateDelta]
    ) -> tuple[int, int, int, int]:
        result = [0, 0, 0, 0]
        for delta in deltas:
            before = cls._state_counters(delta.before)
            after = cls._state_counters(delta.after)
            for index in range(4):
                result[index] += after[index] - before[index]
        return result[0], result[1], result[2], result[3]

    @staticmethod
    def _sample_from_row(row: sqlite3.Row) -> ClassificationSample:
        artifact_ref = validate_artifact_ref(str(row["artifact_ref"]))
        digest = validate_sha256_digest(str(row["content_sha256"]))
        return ClassificationSample(
            sample_id=str(row["sample_id"]),
            ordinal=int(row["ordinal"]),
            artifact_ref=artifact_ref,
            content_sha256=digest,
            size_bytes=int(row["size_bytes"]),
            media_type=str(row["media_type"]),
            file_ext=str(row["file_ext"]),
            width=int(row["width"]),
            height=int(row["height"]),
            original_name=str(row["original_name"]),
            source_kind=MediaSourceKind(str(row["source_kind"])),
            source_ref=str(row["source_ref"]),
            state=SampleLabelState(
                label_id=str(row["label_id"]) if row["label_id"] is not None else None,
                excluded=bool(row["excluded"]),
                review_state=ReviewState(str(row["review_state"])),
            ),
        )


__all__ = [
    "CLASSIFICATION_DRAFT_SCHEMA_VERSION",
    "MAX_PAGE_SIZE",
    "BulkSampleStateChange",
    "ClassificationClassStatistics",
    "ClassificationDraftError",
    "ClassificationDraftSchemaError",
    "ClassificationDraftStore",
    "ClassificationDraftSummary",
    "ClassificationSample",
    "DraftContentConflictError",
    "DraftRevisionConflictError",
    "MissingClassError",
    "MissingSampleError",
    "ReviewState",
    "SampleLabelState",
    "SampleStateConflictError",
    "SampleStateDelta",
]
