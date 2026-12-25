"""Indexed mutable draft store for axis-aligned object detection datasets."""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
import sqlite3
from typing import Iterator

from project_core import validate_artifact_ref
from project_core.validation import validate_sha256_digest
from visual_authoring import GeometryBounds

from .correction_lineage import CorrectionDraftLineage
from ._sqlite import draft_write_transaction, new_draft_database
from .image_draft import (
    ImageClass,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
    normalize_dataset_description,
    require_display_name,
    require_stable_id,
)
from .split_groups import source_split_group_id
from .source_evidence import require_import_source_ref

DETECTION_DRAFT_SCHEMA_VERSION = 3
DETECTION_TASK_REF = "detection.axis_aligned_boxes.v1"
MAX_DETECTION_PAGE_SIZE = 500


class DetectionDraftError(RuntimeError):
    pass


class DetectionDraftSchemaError(DetectionDraftError):
    pass


class DetectionDraftRevisionConflict(DetectionDraftError):
    pass


class DetectionContentConflict(DetectionDraftError):
    pass


class SceneDisposition(StrEnum):
    UNANNOTATED = "unannotated"
    ANNOTATED = "annotated"
    EMPTY = "empty"
    NOT_APPLICABLE = "not_applicable"


class DetectionReviewState(StrEnum):
    UNREVIEWED = "unreviewed"
    NEEDS_REVIEW = "needs_review"
    APPROVED = "approved"


class AnnotationSourceKind(StrEnum):
    HUMAN = "human"
    IMPORT = "import"
    ASSISTANT = "agent"
    SYSTEM = "system"


@dataclass(frozen=True, slots=True)
class DetectionSampleState:
    disposition: SceneDisposition
    review_state: DetectionReviewState
    excluded: bool
    object_count: int


@dataclass(frozen=True, slots=True)
class DetectionSample:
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
    state: DetectionSampleState


@dataclass(frozen=True, slots=True)
class NewDetectionObject:
    object_id: str
    sample_id: str
    class_id: str
    bounds: GeometryBounds
    source_kind: AnnotationSourceKind = AnnotationSourceKind.HUMAN
    source_ref: str | None = None

    def __post_init__(self) -> None:
        require_stable_id(self.object_id, "object_id")
        require_stable_id(self.sample_id, "sample_id")
        require_stable_id(self.class_id, "class_id")
        if not isinstance(self.bounds, GeometryBounds):
            raise TypeError("bounds must be GeometryBounds")
        if self.bounds.width <= 0.0 or self.bounds.height <= 0.0:
            raise ValueError("detection rectangle must have positive area")
        source_kind = AnnotationSourceKind(self.source_kind)
        object.__setattr__(self, "source_kind", source_kind)
        if source_kind is AnnotationSourceKind.HUMAN and self.source_ref is not None:
            raise ValueError("human annotations cannot claim an external source")
        if source_kind is not AnnotationSourceKind.HUMAN:
            require_import_source_ref(self.source_ref)


@dataclass(frozen=True, slots=True)
class DetectionObject:
    object_id: str
    sample_id: str
    class_id: str
    ordinal: int
    bounds: GeometryBounds
    geometry_revision: int
    source_kind: AnnotationSourceKind
    source_ref: str | None
    created_at: str
    updated_at: str

    def as_new(self) -> NewDetectionObject:
        return NewDetectionObject(
            object_id=self.object_id,
            sample_id=self.sample_id,
            class_id=self.class_id,
            bounds=self.bounds,
            source_kind=self.source_kind,
            source_ref=self.source_ref,
        )


@dataclass(frozen=True, slots=True)
class DetectionObjectChange:
    before: DetectionObject
    after: DetectionObject
    revision_before: int
    revision_after: int

    @property
    def changed(self) -> bool:
        return self.before != self.after


@dataclass(frozen=True, slots=True)
class DetectionSampleStateChange:
    sample_id: str
    before: DetectionSampleState
    after: DetectionSampleState
    revision_before: int
    revision_after: int

    @property
    def changed(self) -> bool:
        return self.before != self.after


@dataclass(frozen=True, slots=True)
class DetectionDraftSummary:
    draft_id: str
    name: str
    description: str
    task_ref: str
    revision: int
    sample_count: int
    active_sample_count: int
    annotated_sample_count: int
    empty_sample_count: int
    unannotated_sample_count: int
    excluded_sample_count: int
    object_count: int
    needs_review_sample_count: int
    approved_sample_count: int


@dataclass(frozen=True, slots=True)
class DetectionClassStatistics:
    class_id: str
    name: str
    object_count: int
    active_sample_count: int


_DDL = f"""
CREATE TABLE draft (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    draft_id TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '' CHECK(length(description) <= 4000),
    task_ref TEXT NOT NULL CHECK(task_ref = '{DETECTION_TASK_REF}'),
    revision INTEGER NOT NULL CHECK(revision >= 1),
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
    scene_disposition TEXT NOT NULL DEFAULT 'unannotated'
        CHECK(scene_disposition IN ('unannotated', 'annotated', 'empty', 'not_applicable')),
    review_state TEXT NOT NULL DEFAULT 'unreviewed'
        CHECK(review_state IN ('unreviewed', 'needs_review', 'approved')),
    excluded INTEGER NOT NULL DEFAULT 0 CHECK(excluded IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE objects (
    object_id TEXT PRIMARY KEY,
    sample_id TEXT NOT NULL REFERENCES samples(sample_id) ON DELETE CASCADE,
    class_id TEXT NOT NULL REFERENCES classes(class_id) ON DELETE RESTRICT,
    ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
    x REAL NOT NULL,
    y REAL NOT NULL,
    width REAL NOT NULL CHECK(width > 0),
    height REAL NOT NULL CHECK(height > 0),
    geometry_revision INTEGER NOT NULL DEFAULT 1 CHECK(geometry_revision >= 1),
    source_kind TEXT NOT NULL,
    source_ref TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX ix_detection_samples_queue
    ON samples(excluded, review_state, scene_disposition, ordinal);
CREATE INDEX ix_detection_objects_sample
    ON objects(sample_id, ordinal, object_id);
CREATE INDEX ix_detection_objects_class
    ON objects(class_id, sample_id);

CREATE TABLE correction_samples (
    sample_id TEXT PRIMARY KEY REFERENCES samples(sample_id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL UNIQUE CHECK(ordinal >= 0)
);
"""


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


class DetectionDraftStore:
    """Single-thread owner of one detection draft database."""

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
    ) -> "DetectionDraftStore":
        path = Path(database_path).resolve(strict=False)
        require_stable_id(draft_id, "draft_id")
        resolved_name = require_display_name(name, "draft name")
        resolved_description = normalize_dataset_description(description)
        with new_draft_database(path) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            if (
                str(
                    connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
                ).lower()
                != "wal"
            ):
                raise DetectionDraftSchemaError("SQLite WAL mode is unavailable")
            connection.executescript(_DDL)
            connection.execute(
                f"PRAGMA user_version = {DETECTION_DRAFT_SCHEMA_VERSION}"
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
                    DETECTION_TASK_REF,
                    now,
                    now,
                ),
            )
            return cls(path, connection)

    @classmethod
    def open(cls, database_path: str | Path) -> "DetectionDraftStore":
        path = Path(database_path).resolve(strict=True)
        connection = sqlite3.connect(
            f"{path.as_uri()}?mode=rw",
            uri=True,
            isolation_level=None,
        )
        try:
            return cls(path, connection)
        except Exception:
            connection.close()
            raise

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> "DetectionDraftStore":
        return self

    def __exit__(self, _exc_type: object, _exc: object, _traceback: object) -> None:
        self.close()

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

    def _assert_schema(self) -> None:
        version = int(self._connection.execute("PRAGMA user_version").fetchone()[0])
        if version != DETECTION_DRAFT_SCHEMA_VERSION:
            raise DetectionDraftSchemaError(
                f"Unsupported detection draft schema version: {version}"
            )
        try:
            row = self._connection.execute(
                "SELECT task_ref FROM draft WHERE singleton = 1"
            ).fetchone()
        except sqlite3.DatabaseError as exc:
            raise DetectionDraftSchemaError(
                "Detection draft schema is incomplete"
            ) from exc
        if row is None or str(row["task_ref"]) != DETECTION_TASK_REF:
            raise DetectionDraftSchemaError("Database is not a detection draft")

    def _draft_row(self) -> sqlite3.Row:
        row = self._connection.execute(
            "SELECT * FROM draft WHERE singleton = 1"
        ).fetchone()
        if row is None:
            raise DetectionDraftSchemaError("Detection draft metadata is missing")
        return row

    def _require_revision(self, expected_revision: int) -> None:
        if isinstance(expected_revision, bool) or not isinstance(
            expected_revision, int
        ):
            raise ValueError("expected_revision must be an integer")
        actual = self.revision
        if actual != expected_revision:
            raise DetectionDraftRevisionConflict(
                f"Draft revision changed: expected {expected_revision}, found {actual}"
            )

    def _advance_revision(self, expected_revision: int) -> int:
        next_revision = expected_revision + 1
        self._connection.execute(
            "UPDATE draft SET revision = ?, updated_at = ? WHERE singleton = 1",
            (next_revision, _utc_now()),
        )
        return next_revision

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

    def summary(self) -> DetectionDraftSummary:
        draft = self._draft_row()
        counts = self._connection.execute("""
            SELECT
                COUNT(*) AS sample_count,
                SUM(CASE WHEN excluded = 0 THEN 1 ELSE 0 END) AS active_count,
                SUM(CASE WHEN excluded = 0 AND scene_disposition = 'annotated' THEN 1 ELSE 0 END) AS annotated_count,
                SUM(CASE WHEN excluded = 0 AND scene_disposition = 'empty' THEN 1 ELSE 0 END) AS empty_count,
                SUM(CASE WHEN excluded = 0 AND scene_disposition = 'unannotated' THEN 1 ELSE 0 END) AS unannotated_count,
                SUM(CASE WHEN excluded = 1 THEN 1 ELSE 0 END) AS excluded_count,
                SUM(CASE WHEN excluded = 0 AND review_state = 'needs_review' THEN 1 ELSE 0 END) AS needs_review_count,
                SUM(CASE WHEN excluded = 0 AND review_state = 'approved' THEN 1 ELSE 0 END) AS approved_count
            FROM samples
            """).fetchone()
        object_count = int(
            self._connection.execute("SELECT COUNT(*) FROM objects").fetchone()[0]
        )
        return DetectionDraftSummary(
            draft_id=str(draft["draft_id"]),
            name=str(draft["name"]),
            description=str(draft["description"]),
            task_ref=str(draft["task_ref"]),
            revision=int(draft["revision"]),
            sample_count=int(counts["sample_count"] or 0),
            active_sample_count=int(counts["active_count"] or 0),
            annotated_sample_count=int(counts["annotated_count"] or 0),
            empty_sample_count=int(counts["empty_count"] or 0),
            unannotated_sample_count=int(counts["unannotated_count"] or 0),
            excluded_sample_count=int(counts["excluded_count"] or 0),
            object_count=object_count,
            needs_review_sample_count=int(counts["needs_review_count"] or 0),
            approved_sample_count=int(counts["approved_count"] or 0),
        )

    def add_classes(
        self,
        definitions: Iterable[ImageClassDefinition],
        *,
        expected_revision: int,
    ) -> int:
        items = self._validate_classes(definitions)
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

    def class_statistics(self) -> tuple[DetectionClassStatistics, ...]:
        rows = self._connection.execute("""
            SELECT
                c.class_id,
                c.name,
                COUNT(o.object_id) AS object_count,
                COUNT(DISTINCT CASE
                    WHEN s.excluded = 0
                     AND s.scene_disposition != 'not_applicable'
                    THEN s.sample_id
                END) AS active_sample_count
            FROM classes AS c
            LEFT JOIN objects AS o ON o.class_id = c.class_id
            LEFT JOIN samples AS s ON s.sample_id = o.sample_id
            GROUP BY c.class_id, c.name, c.ordinal
            ORDER BY c.ordinal
            """).fetchall()
        return tuple(
            DetectionClassStatistics(
                class_id=str(row["class_id"]),
                name=str(row["name"]),
                object_count=int(row["object_count"] or 0),
                active_sample_count=int(row["active_sample_count"] or 0),
            )
            for row in rows
        )

    def class_source_group_counts(self) -> dict[str, int]:
        """Count independent split groups containing each active object class."""

        rows = self._connection.execute("""
            SELECT DISTINCT s.sample_id, s.source_ref, o.class_id
            FROM samples AS s
            JOIN objects AS o ON o.sample_id = s.sample_id
            WHERE s.excluded = 0
              AND s.scene_disposition != 'not_applicable'
            """).fetchall()
        groups: dict[str, set[str]] = {}
        for row in rows:
            class_id = str(row["class_id"])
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
        items = self._validate_samples(samples)
        with self._write_transaction():
            self._require_revision(expected_revision)
            self._insert_samples(items)
            return self._advance_revision(expected_revision)

    def existing_media_digests(self, digests: Iterable[str]) -> frozenset[str]:
        values = tuple(
            dict.fromkeys(validate_sha256_digest(value) for value in digests)
        )
        if not values:
            return frozenset()
        existing: set[str] = set()
        for offset in range(0, len(values), 500):
            chunk = values[offset : offset + 500]
            placeholders = ",".join("?" for _ in chunk)
            rows = self._connection.execute(
                f"SELECT content_sha256 FROM samples "
                f"WHERE content_sha256 IN ({placeholders})",
                chunk,
            ).fetchall()
            existing.update(str(row[0]) for row in rows)
        return frozenset(existing)

    def import_batch(
        self,
        *,
        classes: Iterable[ImageClassDefinition],
        samples: Iterable[ImageSampleImport],
        expected_revision: int,
    ) -> int:
        class_items = self._validate_classes(classes, allow_empty=True)
        sample_items = self._validate_samples(samples)
        with self._write_transaction():
            self._require_revision(expected_revision)
            if class_items:
                self._insert_classes(class_items)
            self._insert_samples(sample_items)
            return self._advance_revision(expected_revision)

    def _insert_classes(
        self,
        items: tuple[ImageClassDefinition, ...],
    ) -> None:
        existing_ids = {item.class_id for item in self.list_classes()}
        existing_names = {item.name.casefold() for item in self.list_classes()}
        if any(
            item.class_id in existing_ids or item.name.casefold() in existing_names
            for item in items
        ):
            raise DetectionContentConflict("class ID or name already exists")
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

    def _insert_samples(self, items: tuple[ImageSampleImport, ...]) -> None:
        rows = self._connection.execute(
            "SELECT sample_id, artifact_ref, content_sha256 FROM samples"
        ).fetchall()
        existing_ids = {str(row["sample_id"]) for row in rows}
        existing_refs = {str(row["artifact_ref"]) for row in rows}
        existing_digests = {str(row["content_sha256"]) for row in rows}
        if any(
            item.sample_id in existing_ids
            or item.artifact.artifact_ref in existing_refs
            or item.artifact.content_sha256 in existing_digests
            for item in items
        ):
            raise DetectionContentConflict(
                "sample ID, managed artifact ref, or media digest already exists"
            )
        next_ordinal = int(
            self._connection.execute(
                "SELECT COALESCE(MAX(ordinal), -1) + 1 FROM samples"
            ).fetchone()[0]
        )
        now = _utc_now()
        self._connection.executemany(
            """
            INSERT INTO samples(
                sample_id, ordinal, artifact_ref, content_sha256, size_bytes,
                media_type, file_ext, width, height, original_name, source_kind,
                source_ref, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    now,
                    now,
                )
                for offset, item in enumerate(items)
            ),
        )

    def import_annotations(
        self,
        *,
        classes: Iterable[ImageClassDefinition],
        objects: Iterable[NewDetectionObject],
        empty_sample_ids: Iterable[str] = (),
        expected_revision: int,
    ) -> int:
        """Atomically import a validated annotation set into untouched samples."""

        class_items = self._validate_classes(classes, allow_empty=True)
        object_items = tuple(objects)
        if not all(isinstance(item, NewDetectionObject) for item in object_items):
            raise TypeError("objects must contain NewDetectionObject values")
        object_ids = tuple(item.object_id for item in object_items)
        if len(object_ids) != len(set(object_ids)):
            raise DetectionContentConflict("imported object IDs must be unique")
        empty_ids = tuple(dict.fromkeys(str(item) for item in empty_sample_ids))
        for sample_id in empty_ids:
            require_stable_id(sample_id, "sample_id")
        object_sample_ids = {item.sample_id for item in object_items}
        if object_sample_ids.intersection(empty_ids):
            raise DetectionContentConflict(
                "an imported sample cannot contain objects and be marked empty"
            )

        with self._write_transaction():
            self._require_revision(expected_revision)
            target_sample_ids = tuple(sorted(object_sample_ids.union(empty_ids)))
            samples = {
                item.sample_id: item for item in self.get_samples(target_sample_ids)
            }
            existing_objects = (
                self._connection.execute(
                    "SELECT sample_id FROM objects WHERE sample_id IN ({}) LIMIT 1".format(
                        ",".join("?" for _ in target_sample_ids)
                    ),
                    target_sample_ids,
                ).fetchone()
                if target_sample_ids
                else None
            )
            if existing_objects is not None:
                raise DetectionContentConflict(
                    "annotation import requires samples without existing objects"
                )

            existing_classes = {item.class_id: item for item in self.list_classes()}
            existing_name_ids = {
                item.name.casefold(): item.class_id
                for item in existing_classes.values()
            }
            new_classes: list[ImageClassDefinition] = []
            for definition in class_items:
                existing = existing_classes.get(definition.class_id)
                if existing is not None:
                    if (
                        existing.name != definition.name
                        or existing.color != definition.color
                    ):
                        raise DetectionContentConflict(
                            f"imported class conflicts with {definition.class_id}"
                        )
                    continue
                occupied = existing_name_ids.get(definition.name.casefold())
                if occupied is not None:
                    raise DetectionContentConflict(
                        f"imported class name already belongs to {occupied}"
                    )
                new_classes.append(definition)
                existing_name_ids[definition.name.casefold()] = definition.class_id
            if new_classes:
                self._insert_classes(tuple(new_classes))

            class_ids = {item.class_id for item in self.list_classes()}
            if any(item.class_id not in class_ids for item in object_items):
                raise DetectionContentConflict(
                    "imported object refers to an unknown class"
                )
            for item in object_items:
                sample = samples.get(item.sample_id)
                if sample is None:
                    raise KeyError(item.sample_id)
                self._require_bounds_in_sample(item.bounds, sample)
            if object_ids:
                placeholders = ",".join("?" for _ in object_ids)
                if (
                    self._connection.execute(
                        f"SELECT 1 FROM objects WHERE object_id IN ({placeholders}) LIMIT 1",
                        object_ids,
                    ).fetchone()
                    is not None
                ):
                    raise DetectionContentConflict("imported object ID already exists")

            now = _utc_now()
            ordinals: dict[str, int] = {}
            rows = []
            for item in object_items:
                ordinal = ordinals.get(item.sample_id, 0)
                ordinals[item.sample_id] = ordinal + 1
                rows.append(
                    (
                        item.object_id,
                        item.sample_id,
                        item.class_id,
                        ordinal,
                        item.bounds.left,
                        item.bounds.top,
                        item.bounds.width,
                        item.bounds.height,
                        item.source_kind.value,
                        item.source_ref,
                        now,
                        now,
                    )
                )
            if rows:
                self._connection.executemany(
                    """
                    INSERT INTO objects(
                        object_id, sample_id, class_id, ordinal, x, y, width,
                        height, geometry_revision, source_kind, source_ref,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                    """,
                    rows,
                )
                self._connection.executemany(
                    """
                    UPDATE samples
                    SET scene_disposition = 'annotated', review_state = 'unreviewed',
                        updated_at = ?
                    WHERE sample_id = ?
                    """,
                    ((now, sample_id) for sample_id in sorted(object_sample_ids)),
                )
            if empty_ids:
                self._connection.executemany(
                    """
                    UPDATE samples
                    SET scene_disposition = 'empty', review_state = 'unreviewed',
                        updated_at = ?
                    WHERE sample_id = ?
                    """,
                    ((now, sample_id) for sample_id in empty_ids),
                )
            return self._advance_revision(expected_revision)

    def get_sample(self, sample_id: str) -> DetectionSample:
        require_stable_id(sample_id, "sample_id")
        row = self._connection.execute(
            """
            SELECT s.*, COUNT(o.object_id) AS object_count
            FROM samples AS s
            LEFT JOIN objects AS o ON o.sample_id = s.sample_id
            WHERE s.sample_id = ?
            GROUP BY s.sample_id
            """,
            (sample_id,),
        ).fetchone()
        if row is None:
            raise KeyError(sample_id)
        return self._sample_from_row(row)

    def list_samples(
        self,
        *,
        after_ordinal: int = -1,
        limit: int = MAX_DETECTION_PAGE_SIZE,
    ) -> tuple[DetectionSample, ...]:
        if after_ordinal < -1 or limit < 1 or limit > MAX_DETECTION_PAGE_SIZE:
            raise ValueError("invalid sample page")
        rows = self._connection.execute(
            """
            SELECT s.*, COUNT(o.object_id) AS object_count
            FROM samples AS s
            LEFT JOIN objects AS o ON o.sample_id = s.sample_id
            WHERE s.ordinal > ?
            GROUP BY s.sample_id
            ORDER BY s.ordinal
            LIMIT ?
            """,
            (after_ordinal, limit),
        ).fetchall()
        return tuple(self._sample_from_row(row) for row in rows)

    def get_samples(self, sample_ids: Iterable[str]) -> tuple[DetectionSample, ...]:
        requested = tuple(dict.fromkeys(str(item) for item in sample_ids))
        if not requested:
            return ()
        for sample_id in requested:
            require_stable_id(sample_id, "sample_id")
        placeholders = ",".join("?" for _ in requested)
        rows = self._connection.execute(
            f"""
            SELECT s.*, COUNT(o.object_id) AS object_count
            FROM samples AS s
            LEFT JOIN objects AS o ON o.sample_id = s.sample_id
            WHERE s.sample_id IN ({placeholders})
            GROUP BY s.sample_id
            """,
            requested,
        ).fetchall()
        by_id = {str(row["sample_id"]): self._sample_from_row(row) for row in rows}
        missing = tuple(item for item in requested if item not in by_id)
        if missing:
            raise KeyError(missing[0])
        return tuple(by_id[item] for item in requested)

    def list_objects(self, sample_id: str) -> tuple[DetectionObject, ...]:
        require_stable_id(sample_id, "sample_id")
        rows = self._connection.execute(
            "SELECT * FROM objects WHERE sample_id = ? ORDER BY ordinal, object_id",
            (sample_id,),
        ).fetchall()
        return tuple(self._object_from_row(row) for row in rows)

    def update_sample_workflow(
        self,
        sample_id: str,
        *,
        excluded: bool | None = None,
        review_state: DetectionReviewState | None = None,
        expected_revision: int,
    ) -> DetectionSampleStateChange:
        require_stable_id(sample_id, "sample_id")
        if excluded is not None and type(excluded) is not bool:
            raise TypeError("excluded must be bool or None")
        resolved_review = (
            DetectionReviewState(review_state) if review_state is not None else None
        )
        with self._write_transaction():
            self._require_revision(expected_revision)
            before = self.get_sample(sample_id).state
            next_excluded = before.excluded if excluded is None else excluded
            next_review = (
                before.review_state if resolved_review is None else resolved_review
            )
            if excluded is True and review_state is None:
                next_review = DetectionReviewState.UNREVIEWED
            if next_review is DetectionReviewState.APPROVED and (
                next_excluded
                or before.disposition
                not in {SceneDisposition.ANNOTATED, SceneDisposition.EMPTY}
            ):
                raise DetectionContentConflict(
                    "only active, fully annotated samples can be approved"
                )
            after = DetectionSampleState(
                disposition=before.disposition,
                review_state=next_review,
                excluded=next_excluded,
                object_count=before.object_count,
            )
            if after == before:
                return DetectionSampleStateChange(
                    sample_id=sample_id,
                    before=before,
                    after=after,
                    revision_before=expected_revision,
                    revision_after=expected_revision,
                )
            now = _utc_now()
            self._connection.execute(
                """
                UPDATE samples
                SET excluded = ?, review_state = ?, updated_at = ?
                WHERE sample_id = ?
                """,
                (int(after.excluded), after.review_state.value, now, sample_id),
            )
            revision_after = self._advance_revision(expected_revision)
            return DetectionSampleStateChange(
                sample_id=sample_id,
                before=before,
                after=after,
                revision_before=expected_revision,
                revision_after=revision_after,
            )

    def add_object(
        self,
        definition: NewDetectionObject,
        *,
        expected_revision: int,
    ) -> DetectionObject:
        if not isinstance(definition, NewDetectionObject):
            raise TypeError("definition must be NewDetectionObject")
        with self._write_transaction():
            self._require_revision(expected_revision)
            sample = self.get_sample(definition.sample_id)
            self._require_class(definition.class_id)
            self._require_bounds_in_sample(definition.bounds, sample)
            if (
                self._connection.execute(
                    "SELECT 1 FROM objects WHERE object_id = ?",
                    (definition.object_id,),
                ).fetchone()
                is not None
            ):
                raise DetectionContentConflict("object ID already exists")
            ordinal = int(
                self._connection.execute(
                    "SELECT COALESCE(MAX(ordinal), -1) + 1 FROM objects WHERE sample_id = ?",
                    (definition.sample_id,),
                ).fetchone()[0]
            )
            now = _utc_now()
            self._connection.execute(
                """
                INSERT INTO objects(
                    object_id, sample_id, class_id, ordinal, x, y, width, height,
                    geometry_revision, source_kind, source_ref, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                """,
                (
                    definition.object_id,
                    definition.sample_id,
                    definition.class_id,
                    ordinal,
                    definition.bounds.left,
                    definition.bounds.top,
                    definition.bounds.width,
                    definition.bounds.height,
                    definition.source_kind.value,
                    definition.source_ref,
                    now,
                    now,
                ),
            )
            self._connection.execute(
                """
                UPDATE samples
                SET scene_disposition = 'annotated', review_state = 'unreviewed', updated_at = ?
                WHERE sample_id = ?
                """,
                (now, definition.sample_id),
            )
            self._advance_revision(expected_revision)
            return self.get_object(definition.object_id)

    def delete_object(
        self,
        object_id: str,
        *,
        expected_revision: int,
    ) -> DetectionObject:
        require_stable_id(object_id, "object_id")
        with self._write_transaction():
            self._require_revision(expected_revision)
            existing = self.get_object(object_id)
            self._connection.execute(
                "DELETE FROM objects WHERE object_id = ?",
                (object_id,),
            )
            remaining = int(
                self._connection.execute(
                    "SELECT COUNT(*) FROM objects WHERE sample_id = ?",
                    (existing.sample_id,),
                ).fetchone()[0]
            )
            now = _utc_now()
            self._connection.execute(
                """
                UPDATE samples
                SET scene_disposition = ?, review_state = 'unreviewed', updated_at = ?
                WHERE sample_id = ?
                """,
                (
                    (
                        SceneDisposition.ANNOTATED.value
                        if remaining
                        else SceneDisposition.UNANNOTATED.value
                    ),
                    now,
                    existing.sample_id,
                ),
            )
            self._advance_revision(expected_revision)
            return existing

    def delete_sample(self, sample_id: str, *, expected_revision: int) -> DetectionSample:
        """Remove a draft sample and its owned objects in one revision."""
        require_stable_id(sample_id, "sample_id")
        with self._write_transaction():
            self._require_revision(expected_revision)
            sample = self.get_sample(sample_id)
            self._connection.execute("DELETE FROM samples WHERE sample_id = ?", (sample_id,))
            self._advance_revision(expected_revision)
            return sample

    def update_object(
        self,
        object_id: str,
        *,
        class_id: str | None = None,
        bounds: GeometryBounds | None = None,
        expected_revision: int,
    ) -> DetectionObjectChange:
        require_stable_id(object_id, "object_id")
        if bounds is not None and not isinstance(bounds, GeometryBounds):
            raise TypeError("bounds must be GeometryBounds")
        with self._write_transaction():
            self._require_revision(expected_revision)
            before = self.get_object(object_id)
            resolved_class = before.class_id if class_id is None else class_id
            self._require_class(resolved_class)
            resolved_bounds = before.bounds if bounds is None else bounds
            if resolved_bounds.width <= 0.0 or resolved_bounds.height <= 0.0:
                raise ValueError("detection rectangle must have positive area")
            sample = self.get_sample(before.sample_id)
            self._require_bounds_in_sample(resolved_bounds, sample)
            if resolved_class == before.class_id and resolved_bounds == before.bounds:
                return DetectionObjectChange(
                    before,
                    before,
                    expected_revision,
                    expected_revision,
                )
            now = _utc_now()
            self._connection.execute(
                """
                UPDATE objects
                SET class_id = ?, x = ?, y = ?, width = ?, height = ?,
                    geometry_revision = geometry_revision + ?, updated_at = ?
                WHERE object_id = ?
                """,
                (
                    resolved_class,
                    resolved_bounds.left,
                    resolved_bounds.top,
                    resolved_bounds.width,
                    resolved_bounds.height,
                    int(resolved_bounds != before.bounds),
                    now,
                    object_id,
                ),
            )
            self._connection.execute(
                """
                UPDATE samples
                SET review_state = 'unreviewed', updated_at = ?
                WHERE sample_id = ?
                """,
                (now, before.sample_id),
            )
            revision_after = self._advance_revision(expected_revision)
            return DetectionObjectChange(
                before,
                self.get_object(object_id),
                expected_revision,
                revision_after,
            )

    def get_object(self, object_id: str) -> DetectionObject:
        require_stable_id(object_id, "object_id")
        row = self._connection.execute(
            "SELECT * FROM objects WHERE object_id = ?",
            (object_id,),
        ).fetchone()
        if row is None:
            raise KeyError(object_id)
        return self._object_from_row(row)

    def set_scene_disposition(
        self,
        sample_id: str,
        disposition: SceneDisposition,
        *,
        expected_revision: int,
    ) -> int:
        resolved = SceneDisposition(disposition)
        if resolved is SceneDisposition.ANNOTATED:
            raise ValueError("annotated disposition is derived from stored objects")
        with self._write_transaction():
            self._require_revision(expected_revision)
            self.get_sample(sample_id)
            if self.list_objects(sample_id):
                raise DetectionContentConflict(
                    "a sample with objects cannot be marked empty or not applicable"
                )
            self._connection.execute(
                """
                UPDATE samples
                SET scene_disposition = ?, review_state = 'unreviewed', updated_at = ?
                WHERE sample_id = ?
                """,
                (resolved.value, _utc_now(), sample_id),
            )
            return self._advance_revision(expected_revision)

    def _require_class(self, class_id: str) -> None:
        require_stable_id(class_id, "class_id")
        if (
            self._connection.execute(
                "SELECT 1 FROM classes WHERE class_id = ?",
                (class_id,),
            ).fetchone()
            is None
        ):
            raise KeyError(class_id)

    @staticmethod
    def _require_bounds_in_sample(
        bounds: GeometryBounds,
        sample: DetectionSample,
    ) -> None:
        if (
            bounds.left < 0.0
            or bounds.top < 0.0
            or bounds.right > sample.width
            or bounds.bottom > sample.height
        ):
            raise ValueError("detection rectangle exceeds source image bounds")

    @staticmethod
    def _validate_classes(
        definitions: Iterable[ImageClassDefinition],
        *,
        allow_empty: bool = False,
    ) -> tuple[ImageClassDefinition, ...]:
        items = tuple(definitions)
        if not items and not allow_empty:
            raise ValueError("at least one class is required")
        if not all(isinstance(item, ImageClassDefinition) for item in items):
            raise TypeError("definitions must contain ImageClassDefinition values")
        if len({item.class_id for item in items}) != len(items) or len(
            {item.name.casefold() for item in items}
        ) != len(items):
            raise DetectionContentConflict("class IDs and names must be unique")
        return items

    @staticmethod
    def _validate_samples(
        samples: Iterable[ImageSampleImport],
    ) -> tuple[ImageSampleImport, ...]:
        items = tuple(samples)
        if not items:
            raise ValueError("at least one sample is required")
        if not all(isinstance(item, ImageSampleImport) for item in items):
            raise TypeError("samples must contain ImageSampleImport values")
        if any(item.initial_class_id is not None for item in items):
            raise ValueError(
                "detection imports cannot turn folder classes into image labels"
            )
        identities = (
            tuple(item.sample_id for item in items),
            tuple(item.artifact.artifact_ref for item in items),
            tuple(item.artifact.content_sha256 for item in items),
        )
        if any(len(values) != len(set(values)) for values in identities):
            raise DetectionContentConflict(
                "sample IDs, managed artifact refs, and media digests must be unique"
            )
        return items

    @staticmethod
    def _sample_from_row(row: sqlite3.Row) -> DetectionSample:
        return DetectionSample(
            sample_id=str(row["sample_id"]),
            ordinal=int(row["ordinal"]),
            artifact_ref=validate_artifact_ref(str(row["artifact_ref"])),
            content_sha256=validate_sha256_digest(str(row["content_sha256"])),
            size_bytes=int(row["size_bytes"]),
            media_type=str(row["media_type"]),
            file_ext=str(row["file_ext"]),
            width=int(row["width"]),
            height=int(row["height"]),
            original_name=str(row["original_name"]),
            source_kind=MediaSourceKind(str(row["source_kind"])),
            source_ref=str(row["source_ref"]),
            state=DetectionSampleState(
                disposition=SceneDisposition(str(row["scene_disposition"])),
                review_state=DetectionReviewState(str(row["review_state"])),
                excluded=bool(row["excluded"]),
                object_count=int(row["object_count"]),
            ),
        )

    @staticmethod
    def _object_from_row(row: sqlite3.Row) -> DetectionObject:
        return DetectionObject(
            object_id=str(row["object_id"]),
            sample_id=str(row["sample_id"]),
            class_id=str(row["class_id"]),
            ordinal=int(row["ordinal"]),
            bounds=GeometryBounds.from_xywh(
                row["x"], row["y"], row["width"], row["height"]
            ),
            geometry_revision=int(row["geometry_revision"]),
            source_kind=AnnotationSourceKind(str(row["source_kind"])),
            source_ref=(
                str(row["source_ref"]) if row["source_ref"] is not None else None
            ),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )


__all__ = [
    "AnnotationSourceKind",
    "DETECTION_DRAFT_SCHEMA_VERSION",
    "DETECTION_TASK_REF",
    "DetectionContentConflict",
    "DetectionDraftError",
    "DetectionDraftRevisionConflict",
    "DetectionDraftSchemaError",
    "DetectionDraftStore",
    "DetectionDraftSummary",
    "DetectionObject",
    "DetectionObjectChange",
    "DetectionReviewState",
    "DetectionSample",
    "DetectionSampleState",
    "NewDetectionObject",
    "SceneDisposition",
]
