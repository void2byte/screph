"""Indexed mutable draft store for instance-segmentation datasets."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
import sqlite3
from typing import Iterator

from project_core import validate_artifact_ref
from project_core.validation import validate_sha256_digest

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
from .instance_mask import BinaryInstanceMask
from .split_groups import source_split_group_id
from .source_evidence import require_import_source_ref

SEGMENTATION_DRAFT_SCHEMA_VERSION = 2
INSTANCE_SEGMENTATION_TASK_REF = "segmentation.instance_masks.v1"
MAX_SEGMENTATION_PAGE_SIZE = 500


class SegmentationDraftError(RuntimeError):
    pass


class SegmentationDraftSchemaError(SegmentationDraftError):
    pass


class SegmentationDraftRevisionConflict(SegmentationDraftError):
    pass


class SegmentationContentConflict(SegmentationDraftError):
    pass


class SegmentationSceneDisposition(StrEnum):
    UNANNOTATED = "unannotated"
    ANNOTATED = "annotated"
    EMPTY = "empty"
    NOT_APPLICABLE = "not_applicable"


class SegmentationReviewState(StrEnum):
    UNREVIEWED = "unreviewed"
    NEEDS_REVIEW = "needs_review"
    APPROVED = "approved"


class SegmentationSourceKind(StrEnum):
    HUMAN = "human"
    IMPORT = "import"
    ASSISTANT = "agent"
    SYSTEM = "system"


@dataclass(frozen=True, slots=True)
class SegmentationSampleState:
    disposition: SegmentationSceneDisposition
    review_state: SegmentationReviewState
    excluded: bool
    instance_count: int


@dataclass(frozen=True, slots=True)
class SegmentationSample:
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
    state: SegmentationSampleState


@dataclass(frozen=True, slots=True)
class NewSegmentationInstance:
    instance_id: str
    sample_id: str
    class_id: str
    mask: BinaryInstanceMask
    source_kind: SegmentationSourceKind = SegmentationSourceKind.HUMAN
    source_ref: str | None = None

    def __post_init__(self) -> None:
        require_stable_id(self.instance_id, "instance_id")
        require_stable_id(self.sample_id, "sample_id")
        require_stable_id(self.class_id, "class_id")
        if not isinstance(self.mask, BinaryInstanceMask):
            raise TypeError("mask must be BinaryInstanceMask")
        source_kind = SegmentationSourceKind(self.source_kind)
        object.__setattr__(self, "source_kind", source_kind)
        if source_kind is SegmentationSourceKind.HUMAN:
            if self.source_ref is not None:
                raise ValueError("human annotations cannot claim an external source")
        else:
            require_import_source_ref(self.source_ref)


@dataclass(frozen=True, slots=True)
class SegmentationInstance:
    instance_id: str
    sample_id: str
    class_id: str
    ordinal: int
    mask: BinaryInstanceMask
    mask_sha256: str
    mask_revision: int
    source_kind: SegmentationSourceKind
    source_ref: str | None
    created_at: str
    updated_at: str

    def as_new(self) -> NewSegmentationInstance:
        return NewSegmentationInstance(
            instance_id=self.instance_id,
            sample_id=self.sample_id,
            class_id=self.class_id,
            mask=self.mask,
            source_kind=self.source_kind,
            source_ref=self.source_ref,
        )


@dataclass(frozen=True, slots=True)
class SegmentationInstanceChange:
    before: SegmentationInstance
    after: SegmentationInstance
    revision_before: int
    revision_after: int

    @property
    def changed(self) -> bool:
        return self.before != self.after


@dataclass(frozen=True, slots=True)
class SegmentationSampleStateChange:
    sample_id: str
    before: SegmentationSampleState
    after: SegmentationSampleState
    revision_before: int
    revision_after: int

    @property
    def changed(self) -> bool:
        return self.before != self.after


@dataclass(frozen=True, slots=True)
class SegmentationDraftSummary:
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
    instance_count: int
    needs_review_sample_count: int
    approved_sample_count: int


@dataclass(frozen=True, slots=True)
class SegmentationClassStatistics:
    class_id: str
    name: str
    instance_count: int
    active_sample_count: int


_DDL = f"""
CREATE TABLE draft (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    draft_id TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '' CHECK(length(description) <= 4000),
    task_ref TEXT NOT NULL CHECK(task_ref = '{INSTANCE_SEGMENTATION_TASK_REF}'),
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

CREATE TABLE instances (
    instance_id TEXT PRIMARY KEY,
    sample_id TEXT NOT NULL REFERENCES samples(sample_id) ON DELETE CASCADE,
    class_id TEXT NOT NULL REFERENCES classes(class_id) ON DELETE RESTRICT,
    ordinal INTEGER NOT NULL CHECK(ordinal >= 0),
    mask_payload BLOB NOT NULL CHECK(typeof(mask_payload) = 'blob'),
    mask_sha256 TEXT NOT NULL,
    mask_revision INTEGER NOT NULL DEFAULT 1 CHECK(mask_revision >= 1),
    source_kind TEXT NOT NULL,
    source_ref TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(sample_id, ordinal)
);

CREATE INDEX ix_segmentation_samples_queue
    ON samples(excluded, review_state, scene_disposition, ordinal);
CREATE INDEX ix_segmentation_instances_sample
    ON instances(sample_id, ordinal, instance_id);
CREATE INDEX ix_segmentation_instances_class
    ON instances(class_id, sample_id);

CREATE TABLE correction_samples (
    sample_id TEXT PRIMARY KEY REFERENCES samples(sample_id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL UNIQUE CHECK(ordinal >= 0)
);
"""


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _mask_payload(mask: BinaryInstanceMask) -> tuple[bytes, str]:
    payload = mask.to_bytes()
    return payload, f"sha256:{sha256(payload).hexdigest()}"


class SegmentationDraftStore:
    """Single-thread owner of one instance-segmentation draft database."""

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
    ) -> SegmentationDraftStore:
        path = Path(database_path).resolve(strict=False)
        require_stable_id(draft_id, "draft_id")
        resolved_name = require_display_name(name, "draft name")
        resolved_description = normalize_dataset_description(description)
        with new_draft_database(path) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            mode = str(connection.execute("PRAGMA journal_mode = WAL").fetchone()[0])
            if mode.lower() != "wal":
                raise SegmentationDraftSchemaError("SQLite WAL mode is unavailable")
            connection.executescript(_DDL)
            connection.execute(
                f"PRAGMA user_version = {SEGMENTATION_DRAFT_SCHEMA_VERSION}"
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
                    INSTANCE_SEGMENTATION_TASK_REF,
                    now,
                    now,
                ),
            )
            return cls(path, connection)

    @classmethod
    def open(cls, database_path: str | Path) -> SegmentationDraftStore:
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

    def __enter__(self) -> SegmentationDraftStore:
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
        if version != SEGMENTATION_DRAFT_SCHEMA_VERSION:
            raise SegmentationDraftSchemaError(
                f"Unsupported segmentation draft schema version: {version}"
            )
        try:
            row = self._connection.execute(
                "SELECT task_ref FROM draft WHERE singleton = 1"
            ).fetchone()
        except sqlite3.DatabaseError as error:
            raise SegmentationDraftSchemaError(
                "Segmentation draft schema is incomplete"
            ) from error
        if row is None or str(row["task_ref"]) != INSTANCE_SEGMENTATION_TASK_REF:
            raise SegmentationDraftSchemaError(
                "Database is not an instance-segmentation draft"
            )

    def _draft_row(self) -> sqlite3.Row:
        row = self._connection.execute(
            "SELECT * FROM draft WHERE singleton = 1"
        ).fetchone()
        if row is None:
            raise SegmentationDraftSchemaError("Segmentation draft metadata is missing")
        return row

    def _require_revision(self, expected_revision: int) -> None:
        if isinstance(expected_revision, bool) or not isinstance(
            expected_revision, int
        ):
            raise ValueError("expected_revision must be an integer")
        actual = self.revision
        if actual != expected_revision:
            raise SegmentationDraftRevisionConflict(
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

    def summary(self) -> SegmentationDraftSummary:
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
        instance_count = int(
            self._connection.execute("SELECT COUNT(*) FROM instances").fetchone()[0]
        )
        return SegmentationDraftSummary(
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
            instance_count=instance_count,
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

    def class_statistics(self) -> tuple[SegmentationClassStatistics, ...]:
        rows = self._connection.execute("""
            SELECT
                c.class_id,
                c.name,
                COUNT(i.instance_id) AS instance_count,
                COUNT(DISTINCT CASE
                    WHEN s.excluded = 0
                     AND s.scene_disposition != 'not_applicable'
                    THEN s.sample_id
                END) AS active_sample_count
            FROM classes AS c
            LEFT JOIN instances AS i ON i.class_id = c.class_id
            LEFT JOIN samples AS s ON s.sample_id = i.sample_id
            GROUP BY c.class_id, c.name, c.ordinal
            ORDER BY c.ordinal
            """).fetchall()
        return tuple(
            SegmentationClassStatistics(
                class_id=str(row["class_id"]),
                name=str(row["name"]),
                instance_count=int(row["instance_count"] or 0),
                active_sample_count=int(row["active_sample_count"] or 0),
            )
            for row in rows
        )

    def class_source_group_counts(self) -> dict[str, int]:
        rows = self._connection.execute("""
            SELECT DISTINCT s.sample_id, s.source_ref, i.class_id
            FROM samples AS s
            JOIN instances AS i ON i.sample_id = s.sample_id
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

    def import_annotations(
        self,
        *,
        classes: Iterable[ImageClassDefinition],
        instances: Iterable[NewSegmentationInstance],
        sample_dispositions: Mapping[str, SegmentationSceneDisposition] | None = None,
        expected_revision: int,
    ) -> int:
        """Atomically import exact masks into samples without existing instances."""

        class_items = self._validate_classes(classes, allow_empty=True)
        instance_items = tuple(instances)
        if not all(
            isinstance(item, NewSegmentationInstance) for item in instance_items
        ):
            raise TypeError("instances must contain NewSegmentationInstance values")
        instance_ids = tuple(item.instance_id for item in instance_items)
        if len(instance_ids) != len(set(instance_ids)):
            raise SegmentationContentConflict("imported instance IDs must be unique")
        dispositions = {
            str(sample_id): SegmentationSceneDisposition(disposition)
            for sample_id, disposition in (sample_dispositions or {}).items()
        }
        for sample_id in dispositions:
            require_stable_id(sample_id, "sample_id")
        instance_sample_ids = {item.sample_id for item in instance_items}
        incompatible = tuple(
            sorted(
                sample_id
                for sample_id in instance_sample_ids
                if dispositions.get(
                    sample_id, SegmentationSceneDisposition.ANNOTATED
                )
                is not SegmentationSceneDisposition.ANNOTATED
            )
        )
        if incompatible:
            raise SegmentationContentConflict(
                "samples with imported instances must have annotated disposition"
            )
        annotated_without_instances = tuple(
            sorted(
                sample_id
                for sample_id, disposition in dispositions.items()
                if disposition is SegmentationSceneDisposition.ANNOTATED
                and sample_id not in instance_sample_ids
            )
        )
        if annotated_without_instances:
            raise SegmentationContentConflict(
                "annotated imported samples must contain at least one instance"
            )

        with self._write_transaction():
            self._require_revision(expected_revision)
            target_sample_ids = tuple(
                sorted(instance_sample_ids.union(dispositions))
            )
            samples = {
                item.sample_id: item for item in self.get_samples(target_sample_ids)
            }
            if target_sample_ids:
                placeholders = ",".join("?" for _ in target_sample_ids)
                existing = self._connection.execute(
                    f"SELECT 1 FROM instances WHERE sample_id IN ({placeholders}) LIMIT 1",
                    target_sample_ids,
                ).fetchone()
                if existing is not None:
                    raise SegmentationContentConflict(
                        "annotation import requires samples without existing instances"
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
                        raise SegmentationContentConflict(
                            f"imported class conflicts with {definition.class_id}"
                        )
                    continue
                occupied = existing_name_ids.get(definition.name.casefold())
                if occupied is not None:
                    raise SegmentationContentConflict(
                        f"imported class name already belongs to {occupied}"
                    )
                new_classes.append(definition)
                existing_name_ids[definition.name.casefold()] = definition.class_id
            if new_classes:
                self._insert_classes(tuple(new_classes))

            class_ids = {item.class_id for item in self.list_classes()}
            if any(item.class_id not in class_ids for item in instance_items):
                raise SegmentationContentConflict(
                    "imported instance refers to an unknown class"
                )
            for item in instance_items:
                sample = samples.get(item.sample_id)
                if sample is None:
                    raise KeyError(item.sample_id)
                self._require_mask_for_sample(item.mask, sample)
            if instance_ids:
                placeholders = ",".join("?" for _ in instance_ids)
                if self._connection.execute(
                    f"SELECT 1 FROM instances WHERE instance_id IN ({placeholders}) LIMIT 1",
                    instance_ids,
                ).fetchone() is not None:
                    raise SegmentationContentConflict(
                        "imported instance ID already exists"
                    )

            now = _utc_now()
            ordinals: dict[str, int] = {}
            rows = []
            for item in instance_items:
                ordinal = ordinals.get(item.sample_id, 0)
                ordinals[item.sample_id] = ordinal + 1
                payload, digest = _mask_payload(item.mask)
                rows.append(
                    (
                        item.instance_id,
                        item.sample_id,
                        item.class_id,
                        ordinal,
                        sqlite3.Binary(payload),
                        digest,
                        item.source_kind.value,
                        item.source_ref,
                        now,
                        now,
                    )
                )
            if rows:
                self._connection.executemany(
                    """
                    INSERT INTO instances(
                        instance_id, sample_id, class_id, ordinal, mask_payload,
                        mask_sha256, mask_revision, source_kind, source_ref,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                    """,
                    rows,
                )
            final_dispositions = dict(dispositions)
            final_dispositions.update(
                (sample_id, SegmentationSceneDisposition.ANNOTATED)
                for sample_id in instance_sample_ids
            )
            if final_dispositions:
                self._connection.executemany(
                    """
                    UPDATE samples
                    SET scene_disposition = ?, review_state = 'unreviewed',
                        updated_at = ?
                    WHERE sample_id = ?
                    """,
                    (
                        (disposition.value, now, sample_id)
                        for sample_id, disposition in sorted(
                            final_dispositions.items()
                        )
                    ),
                )
            return self._advance_revision(expected_revision)

    def _insert_classes(
        self,
        items: tuple[ImageClassDefinition, ...],
    ) -> None:
        existing = self.list_classes()
        existing_ids = {item.class_id for item in existing}
        existing_names = {item.name.casefold() for item in existing}
        if any(
            item.class_id in existing_ids or item.name.casefold() in existing_names
            for item in items
        ):
            raise SegmentationContentConflict("class ID or name already exists")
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
            raise SegmentationContentConflict(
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

    def get_sample(self, sample_id: str) -> SegmentationSample:
        require_stable_id(sample_id, "sample_id")
        row = self._connection.execute(
            """
            SELECT s.*, COUNT(i.instance_id) AS instance_count
            FROM samples AS s
            LEFT JOIN instances AS i ON i.sample_id = s.sample_id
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
        limit: int = MAX_SEGMENTATION_PAGE_SIZE,
        disposition: SegmentationSceneDisposition | None = None,
        review_state: SegmentationReviewState | None = None,
        excluded: bool | None = None,
    ) -> tuple[SegmentationSample, ...]:
        if after_ordinal < -1 or limit < 1 or limit > MAX_SEGMENTATION_PAGE_SIZE:
            raise ValueError("invalid sample page")
        if excluded is not None and type(excluded) is not bool:
            raise TypeError("excluded filter must be bool or None")
        clauses = ["s.ordinal > ?"]
        parameters: list[object] = [after_ordinal]
        if disposition is not None:
            clauses.append("s.scene_disposition = ?")
            parameters.append(
                SegmentationSceneDisposition(disposition).value
            )
        if review_state is not None:
            clauses.append("s.review_state = ?")
            parameters.append(SegmentationReviewState(review_state).value)
        if excluded is not None:
            clauses.append("s.excluded = ?")
            parameters.append(int(excluded))
        parameters.append(limit)
        rows = self._connection.execute(
            f"""
            SELECT s.*, COUNT(i.instance_id) AS instance_count
            FROM samples AS s
            LEFT JOIN instances AS i ON i.sample_id = s.sample_id
            WHERE {' AND '.join(clauses)}
            GROUP BY s.sample_id
            ORDER BY s.ordinal
            LIMIT ?
            """,
            parameters,
        ).fetchall()
        return tuple(self._sample_from_row(row) for row in rows)

    def get_samples(
        self,
        sample_ids: Iterable[str],
    ) -> tuple[SegmentationSample, ...]:
        requested = tuple(dict.fromkeys(str(item) for item in sample_ids))
        if not requested:
            return ()
        for sample_id in requested:
            require_stable_id(sample_id, "sample_id")
        placeholders = ",".join("?" for _ in requested)
        rows = self._connection.execute(
            f"""
            SELECT s.*, COUNT(i.instance_id) AS instance_count
            FROM samples AS s
            LEFT JOIN instances AS i ON i.sample_id = s.sample_id
            WHERE s.sample_id IN ({placeholders})
            GROUP BY s.sample_id
            """,
            requested,
        ).fetchall()
        by_id = {str(row["sample_id"]): self._sample_from_row(row) for row in rows}
        missing = tuple(sample_id for sample_id in requested if sample_id not in by_id)
        if missing:
            raise KeyError(missing[0])
        return tuple(by_id[sample_id] for sample_id in requested)

    def list_instances(self, sample_id: str) -> tuple[SegmentationInstance, ...]:
        require_stable_id(sample_id, "sample_id")
        rows = self._connection.execute(
            """
            SELECT * FROM instances
            WHERE sample_id = ?
            ORDER BY ordinal, instance_id
            """,
            (sample_id,),
        ).fetchall()
        return tuple(self._instance_from_row(row) for row in rows)

    def get_instance(self, instance_id: str) -> SegmentationInstance:
        require_stable_id(instance_id, "instance_id")
        row = self._connection.execute(
            "SELECT * FROM instances WHERE instance_id = ?",
            (instance_id,),
        ).fetchone()
        if row is None:
            raise KeyError(instance_id)
        return self._instance_from_row(row)

    def add_instance(
        self,
        definition: NewSegmentationInstance,
        *,
        expected_revision: int,
    ) -> SegmentationInstance:
        return self.add_instances(
            (definition,),
            expected_revision=expected_revision,
        )[0]

    def add_instances(
        self,
        definitions: Iterable[NewSegmentationInstance],
        *,
        expected_revision: int,
    ) -> tuple[SegmentationInstance, ...]:
        items = tuple(definitions)
        if not items:
            raise ValueError("at least one segmentation instance is required")
        if not all(isinstance(item, NewSegmentationInstance) for item in items):
            raise TypeError("definitions must contain NewSegmentationInstance values")
        instance_ids = tuple(item.instance_id for item in items)
        if len(instance_ids) != len(set(instance_ids)):
            raise SegmentationContentConflict("instance IDs must be unique")
        with self._write_transaction():
            self._require_revision(expected_revision)
            samples = {
                sample.sample_id: sample
                for sample in self.get_samples(item.sample_id for item in items)
            }
            class_ids = {item.class_id for item in self.list_classes()}
            for item in items:
                if item.class_id not in class_ids:
                    raise KeyError(item.class_id)
                self._require_mask_for_sample(item.mask, samples[item.sample_id])
            placeholders = ",".join("?" for _ in instance_ids)
            if self._connection.execute(
                f"SELECT 1 FROM instances WHERE instance_id IN ({placeholders}) LIMIT 1",
                instance_ids,
            ).fetchone() is not None:
                raise SegmentationContentConflict("instance ID already exists")

            sample_ids = tuple(sorted(samples))
            next_ordinals = {
                sample_id: int(
                    self._connection.execute(
                        """
                        SELECT COALESCE(MAX(ordinal), -1) + 1
                        FROM instances WHERE sample_id = ?
                        """,
                        (sample_id,),
                    ).fetchone()[0]
                )
                for sample_id in sample_ids
            }
            now = _utc_now()
            rows = []
            for item in items:
                ordinal = next_ordinals[item.sample_id]
                next_ordinals[item.sample_id] = ordinal + 1
                payload, digest = _mask_payload(item.mask)
                rows.append(
                    (
                        item.instance_id,
                        item.sample_id,
                        item.class_id,
                        ordinal,
                        sqlite3.Binary(payload),
                        digest,
                        item.source_kind.value,
                        item.source_ref,
                        now,
                        now,
                    )
                )
            self._connection.executemany(
                """
                INSERT INTO instances(
                    instance_id, sample_id, class_id, ordinal, mask_payload,
                    mask_sha256, mask_revision, source_kind, source_ref,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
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
                ((now, sample_id) for sample_id in sample_ids),
            )
            self._advance_revision(expected_revision)
            return tuple(self.get_instance(instance_id) for instance_id in instance_ids)

    def delete_instance(
        self,
        instance_id: str,
        *,
        expected_revision: int,
    ) -> SegmentationInstance:
        return self.delete_instances(
            (instance_id,),
            expected_revision=expected_revision,
        )[0]

    def delete_sample(self, sample_id: str, *, expected_revision: int) -> SegmentationSample:
        """Remove a draft sample and its owned masks in one revision."""
        require_stable_id(sample_id, "sample_id")
        with self._write_transaction():
            self._require_revision(expected_revision)
            sample = self.get_sample(sample_id)
            self._connection.execute("DELETE FROM samples WHERE sample_id = ?", (sample_id,))
            self._advance_revision(expected_revision)
            return sample

    def delete_instances(
        self,
        instance_ids: Iterable[str],
        *,
        expected_revision: int,
    ) -> tuple[SegmentationInstance, ...]:
        requested = tuple(instance_ids)
        if not requested:
            raise ValueError("at least one instance ID is required")
        for instance_id in requested:
            require_stable_id(instance_id, "instance_id")
        if len(requested) != len(set(requested)):
            raise SegmentationContentConflict("instance IDs must be unique")
        with self._write_transaction():
            self._require_revision(expected_revision)
            existing = tuple(self.get_instance(instance_id) for instance_id in requested)
            self._connection.executemany(
                "DELETE FROM instances WHERE instance_id = ?",
                ((instance_id,) for instance_id in requested),
            )
            sample_ids = tuple(sorted({item.sample_id for item in existing}))
            now = _utc_now()
            dispositions = []
            for sample_id in sample_ids:
                remaining = int(
                    self._connection.execute(
                        "SELECT COUNT(*) FROM instances WHERE sample_id = ?",
                        (sample_id,),
                    ).fetchone()[0]
                )
                dispositions.append(
                    (
                        (
                            SegmentationSceneDisposition.ANNOTATED.value
                            if remaining
                            else SegmentationSceneDisposition.UNANNOTATED.value
                        ),
                        now,
                        sample_id,
                    )
                )
            self._connection.executemany(
                """
                UPDATE samples
                SET scene_disposition = ?, review_state = 'unreviewed',
                    updated_at = ?
                WHERE sample_id = ?
                """,
                dispositions,
            )
            self._advance_revision(expected_revision)
            return existing

    def update_instance(
        self,
        instance_id: str,
        *,
        class_id: str | None = None,
        mask: BinaryInstanceMask | None = None,
        expected_revision: int,
    ) -> SegmentationInstanceChange:
        require_stable_id(instance_id, "instance_id")
        if mask is not None and not isinstance(mask, BinaryInstanceMask):
            raise TypeError("mask must be BinaryInstanceMask or None")
        with self._write_transaction():
            self._require_revision(expected_revision)
            before = self.get_instance(instance_id)
            resolved_class = before.class_id if class_id is None else class_id
            self._require_class(resolved_class)
            resolved_mask = before.mask if mask is None else mask
            sample = self.get_sample(before.sample_id)
            self._require_mask_for_sample(resolved_mask, sample)
            if resolved_class == before.class_id and resolved_mask == before.mask:
                return SegmentationInstanceChange(
                    before,
                    before,
                    expected_revision,
                    expected_revision,
                )
            payload, digest = _mask_payload(resolved_mask)
            mask_changed = resolved_mask != before.mask
            now = _utc_now()
            self._connection.execute(
                """
                UPDATE instances
                SET class_id = ?, mask_payload = ?, mask_sha256 = ?,
                    mask_revision = mask_revision + ?, updated_at = ?
                WHERE instance_id = ?
                """,
                (
                    resolved_class,
                    sqlite3.Binary(payload),
                    digest,
                    int(mask_changed),
                    now,
                    instance_id,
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
            return SegmentationInstanceChange(
                before,
                self.get_instance(instance_id),
                expected_revision,
                revision_after,
            )

    def update_sample_workflow(
        self,
        sample_id: str,
        *,
        excluded: bool | None = None,
        review_state: SegmentationReviewState | None = None,
        expected_revision: int,
    ) -> SegmentationSampleStateChange:
        require_stable_id(sample_id, "sample_id")
        if excluded is not None and type(excluded) is not bool:
            raise TypeError("excluded must be bool or None")
        resolved_review = (
            SegmentationReviewState(review_state) if review_state is not None else None
        )
        with self._write_transaction():
            self._require_revision(expected_revision)
            before = self.get_sample(sample_id).state
            next_excluded = before.excluded if excluded is None else excluded
            next_review = (
                before.review_state if resolved_review is None else resolved_review
            )
            if excluded is True and review_state is None:
                next_review = SegmentationReviewState.UNREVIEWED
            if next_review is SegmentationReviewState.APPROVED and (
                next_excluded
                or before.disposition
                not in {
                    SegmentationSceneDisposition.ANNOTATED,
                    SegmentationSceneDisposition.EMPTY,
                }
            ):
                raise SegmentationContentConflict(
                    "only active, fully annotated samples can be approved"
                )
            after = SegmentationSampleState(
                disposition=before.disposition,
                review_state=next_review,
                excluded=next_excluded,
                instance_count=before.instance_count,
            )
            if after == before:
                return SegmentationSampleStateChange(
                    sample_id,
                    before,
                    after,
                    expected_revision,
                    expected_revision,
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
            return SegmentationSampleStateChange(
                sample_id,
                before,
                after,
                expected_revision,
                revision_after,
            )

    def set_scene_disposition(
        self,
        sample_id: str,
        disposition: SegmentationSceneDisposition,
        *,
        expected_revision: int,
    ) -> int:
        resolved = SegmentationSceneDisposition(disposition)
        if resolved is SegmentationSceneDisposition.ANNOTATED:
            raise ValueError("annotated disposition is derived from stored instances")
        with self._write_transaction():
            self._require_revision(expected_revision)
            self.get_sample(sample_id)
            if self.list_instances(sample_id):
                raise SegmentationContentConflict(
                    "a sample with instances cannot be marked empty or not applicable"
                )
            self._connection.execute(
                """
                UPDATE samples
                SET scene_disposition = ?, review_state = 'unreviewed',
                    updated_at = ?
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
    def _require_mask_for_sample(
        mask: BinaryInstanceMask,
        sample: SegmentationSample,
    ) -> None:
        if mask.width != sample.width or mask.height != sample.height:
            raise ValueError("instance mask dimensions do not match the source image")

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
            raise SegmentationContentConflict("class IDs and names must be unique")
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
                "segmentation imports cannot turn folder classes into image labels"
            )
        identities = (
            tuple(item.sample_id for item in items),
            tuple(item.artifact.artifact_ref for item in items),
            tuple(item.artifact.content_sha256 for item in items),
        )
        if any(len(values) != len(set(values)) for values in identities):
            raise SegmentationContentConflict(
                "sample IDs, managed artifact refs, and media digests must be unique"
            )
        return items

    @staticmethod
    def _sample_from_row(row: sqlite3.Row) -> SegmentationSample:
        return SegmentationSample(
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
            state=SegmentationSampleState(
                disposition=SegmentationSceneDisposition(str(row["scene_disposition"])),
                review_state=SegmentationReviewState(str(row["review_state"])),
                excluded=bool(row["excluded"]),
                instance_count=int(row["instance_count"]),
            ),
        )

    @staticmethod
    def _instance_from_row(row: sqlite3.Row) -> SegmentationInstance:
        payload = bytes(row["mask_payload"])
        digest = f"sha256:{sha256(payload).hexdigest()}"
        stored_digest = validate_sha256_digest(str(row["mask_sha256"]))
        if digest != stored_digest:
            raise SegmentationDraftSchemaError(
                f"Stored instance mask digest mismatch: {row['instance_id']}"
            )
        try:
            mask = BinaryInstanceMask.from_bytes(payload)
        except (TypeError, ValueError) as error:
            raise SegmentationDraftSchemaError(
                f"Stored instance mask is invalid: {row['instance_id']}"
            ) from error
        return SegmentationInstance(
            instance_id=str(row["instance_id"]),
            sample_id=str(row["sample_id"]),
            class_id=str(row["class_id"]),
            ordinal=int(row["ordinal"]),
            mask=mask,
            mask_sha256=stored_digest,
            mask_revision=int(row["mask_revision"]),
            source_kind=SegmentationSourceKind(str(row["source_kind"])),
            source_ref=(
                str(row["source_ref"]) if row["source_ref"] is not None else None
            ),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )


__all__ = [
    "INSTANCE_SEGMENTATION_TASK_REF",
    "MAX_SEGMENTATION_PAGE_SIZE",
    "SEGMENTATION_DRAFT_SCHEMA_VERSION",
    "NewSegmentationInstance",
    "SegmentationClassStatistics",
    "SegmentationContentConflict",
    "SegmentationDraftError",
    "SegmentationDraftRevisionConflict",
    "SegmentationDraftSchemaError",
    "SegmentationDraftStore",
    "SegmentationDraftSummary",
    "SegmentationInstance",
    "SegmentationInstanceChange",
    "SegmentationReviewState",
    "SegmentationSample",
    "SegmentationSampleState",
    "SegmentationSampleStateChange",
    "SegmentationSceneDisposition",
    "SegmentationSourceKind",
]
