"""Paged Qt model and bounded asynchronous thumbnails for image datasets."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import replace

from PySide6.QtCore import (
    QAbstractListModel,
    QCoreApplication,
    QModelIndex,
    QObject,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    Signal,
)
from PySide6.QtGui import QIcon, QImage, QImageReader, QPixmap

from learning_data import (
    BulkSampleStateChange,
)
from project_core import ArtifactStore


THUMBNAIL_SIZE = QSize(112, 84)
THUMBNAIL_CELL_SIZE = QSize(150, 126)
THUMBNAIL_CACHE_LIMIT = 256
SAMPLE_PAGE_SIZE = 200
DATASET_SAMPLE_VIEW_MAX_HEIGHT = 600


class _ThumbnailSignals(QObject):
    ready = Signal(str, object)
    failed = Signal(str, str)


class _ThumbnailTask(QRunnable):
    def __init__(self, cache_key: str, path: str, signals: _ThumbnailSignals) -> None:
        super().__init__()
        self._cache_key = cache_key
        self._path = path
        self._signals = signals

    def run(self) -> None:
        reader = QImageReader(self._path)
        reader.setAutoTransform(True)
        source_size = reader.size()
        if source_size.isValid():
            reader.setScaledSize(
                source_size.scaled(
                    THUMBNAIL_SIZE,
                    Qt.AspectRatioMode.KeepAspectRatio,
                )
            )
        image = reader.read()
        if image.isNull():
            self._signals.failed.emit(
                self._cache_key,
                reader.errorString() or "thumbnail decode failed",
            )
            return
        if image.width() > THUMBNAIL_SIZE.width() or image.height() > THUMBNAIL_SIZE.height():
            image = image.scaled(
                THUMBNAIL_SIZE,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        self._signals.ready.emit(self._cache_key, image)


SampleStatusText = Callable[[object, Mapping[str, str]], str]


def _review_state_text(value: object) -> str:
    return {
        "unreviewed": QCoreApplication.translate(
            "ImageSampleListModel",
            "не проверено",
        ),
        "needs_review": QCoreApplication.translate(
            "ImageSampleListModel",
            "нужна проверка",
        ),
        "approved": QCoreApplication.translate(
            "ImageSampleListModel",
            "подтверждено",
        ),
    }.get(str(value), str(value))


def classification_sample_status(sample: object, class_names: Mapping[str, str]) -> str:
    state = sample.state
    if state.excluded:
        return QCoreApplication.translate("LearningMessages", "Исключено")
    if state.label_id is None:
        return QCoreApplication.translate("LearningMessages", "Без класса")
    return class_names.get(state.label_id, state.label_id)


def detection_sample_status(sample: object, _class_names: Mapping[str, str]) -> str:
    state = sample.state
    if state.excluded:
        return QCoreApplication.translate("LearningMessages", "Исключено")
    if state.disposition.value == "empty":
        return QCoreApplication.translate("LearningMessages", "Объектов нет")
    if state.disposition.value == "not_applicable":
        return QCoreApplication.translate("LearningMessages", "Не применимо")
    if state.object_count:
        return QCoreApplication.translate(
            "LearningMessages",
            "Объектов: {object_count}",
        ).format(object_count=state.object_count)
    return QCoreApplication.translate("LearningMessages", "Не размечено")


def segmentation_sample_status(sample: object, _class_names: Mapping[str, str]) -> str:
    state = sample.state
    if state.excluded:
        return QCoreApplication.translate("LearningMessages", "Исключено")
    if state.disposition.value == "empty":
        return QCoreApplication.translate("LearningMessages", "Объектов нет")
    if state.disposition.value == "not_applicable":
        return QCoreApplication.translate("LearningMessages", "Не применимо")
    if state.instance_count:
        return QCoreApplication.translate(
            "LearningMessages",
            "Масок: {instance_count}",
        ).format(instance_count=state.instance_count)
    return QCoreApplication.translate("LearningMessages", "Не размечено")


class ImageSampleListModel(QAbstractListModel):
    SampleIdRole = int(Qt.ItemDataRole.UserRole) + 1
    DigestRole = SampleIdRole + 1

    def __init__(self, *, status_text: SampleStatusText, parent=None) -> None:
        super().__init__(parent)
        if not callable(status_text):
            raise TypeError("sample status_text resolver is required")
        self._status_text = status_text
        self._store = None
        self._artifacts: ArtifactStore | None = None
        self._items: list[object] = []
        self._feedback_labels = {}
        self._row_by_id: dict[str, int] = {}
        self._sample_query: dict[str, object] = {}
        self._exhausted = True
        self._class_names: dict[str, str] = {}
        self._icons: OrderedDict[str, QIcon] = OrderedDict()
        self._thumbnail_errors: dict[str, str] = {}
        self._queued_thumbnails: set[str] = set()
        self._thumbnail_signals = _ThumbnailSignals(self)
        self._thumbnail_signals.ready.connect(self._on_thumbnail_ready)
        self._thumbnail_signals.failed.connect(self._on_thumbnail_failed)
        self._thumbnail_pool = QThreadPool(self)
        self._thumbnail_pool.setMaxThreadCount(2)
        self._compact_labels = False

    def set_compact_labels(self, compact: bool) -> None:
        resolved = bool(compact)
        if resolved == self._compact_labels:
            return
        self._compact_labels = resolved
        if self._items:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._items) - 1, 0),
                [int(Qt.ItemDataRole.DisplayRole)],
            )

    def bind(
        self,
        store,
        artifacts: ArtifactStore | None,
    ) -> None:
        self.beginResetModel()
        self._store = store
        self._artifacts = artifacts
        self._items.clear()
        self._feedback_labels.clear()
        self._row_by_id.clear()
        self._icons.clear()
        self._thumbnail_errors.clear()
        self._queued_thumbnails.clear()
        self._class_names = (
            {item.class_id: item.name for item in store.list_classes()}
            if store is not None
            else {}
        )
        self._exhausted = store is None
        self.endResetModel()
        if store is not None:
            self.fetchMore()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._items)

    def canFetchMore(self, parent: QModelIndex = QModelIndex()) -> bool:
        return not parent.isValid() and self._store is not None and not self._exhausted

    def fetchMore(self, parent: QModelIndex = QModelIndex()) -> None:
        if parent.isValid() or self._store is None or self._exhausted:
            return
        after = self._items[-1].ordinal if self._items else -1
        summary = self._store.summary()
        page = self._store.list_samples(
            after_ordinal=after,
            limit=SAMPLE_PAGE_SIZE,
            **self._sample_query,
        )
        if not page:
            self._exhausted = True
            return
        if self._store.revision == summary.revision:
            from .context_feedback.cache import annotation_data
            from feedback.learning_entity_policy import TASKS
            if summary.task_ref == TASKS[0]:
                for sample in page:
                    if sample.state.label_id is not None:
                        try:
                            self._feedback_labels[sample.sample_id] = annotation_data(summary.draft_id, summary.revision, sample, TASKS[0])
                        except ValueError:
                            pass
        first = len(self._items)
        last = first + len(page) - 1
        self.beginInsertRows(QModelIndex(), first, last)
        self._items.extend(page)
        self._row_by_id.update(
            (sample.sample_id, row)
            for row, sample in enumerate(self._items[first:], start=first)
        )
        self.endInsertRows()
        self._exhausted = len(page) < SAMPLE_PAGE_SIZE

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self._items):
            return None
        sample = self._items[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            state = self._status_text(sample, self._class_names)
            return state if self._compact_labels else f"{sample.original_name}\n{state}"
        if role in (Qt.ItemDataRole.ToolTipRole, Qt.ItemDataRole.AccessibleTextRole):
            detail = (
                f"{sample.original_name} · {sample.width}×{sample.height} · "
                f"{_review_state_text(sample.state.review_state.value)}"
            )
            error = self._thumbnail_errors.get(sample.content_sha256)
            return f"{detail}\n{error}" if error else detail
        if role == Qt.ItemDataRole.DecorationRole:
            icon = self._icons.get(sample.content_sha256)
            if icon is not None:
                self._icons.move_to_end(sample.content_sha256)
                return icon
            self._request_thumbnail(sample)
            return QIcon()
        if role == Qt.ItemDataRole.SizeHintRole:
            # Icon views cache uniform item sizes before async decoding finishes.
            # Reserve the full cell even while DecorationRole has no image yet.
            return THUMBNAIL_CELL_SIZE
        if role == self.SampleIdRole:
            return sample.sample_id
        if role == self.DigestRole:
            return sample.content_sha256
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def sample_at(self, index: QModelIndex) -> object | None:
        if not index.isValid() or not 0 <= index.row() < len(self._items):
            return None
        return self._items[index.row()]

    def index_for_sample(self, sample_id: str) -> QModelIndex:
        row = self._row_by_id.get(str(sample_id))
        return QModelIndex() if row is None else self.index(row, 0)

    def ensure_sample_loaded(self, sample_id: str) -> QModelIndex:
        index = self.index_for_sample(sample_id)
        while not index.isValid() and self.canFetchMore():
            self.fetchMore()
            index = self.index_for_sample(sample_id)
        return index

    def set_sample_query(self, **query: object) -> None:
        normalized = dict(query)
        if normalized == self._sample_query:
            return
        self.beginResetModel()
        self._sample_query = normalized
        self._items.clear()
        self._feedback_labels.clear()
        self._row_by_id.clear()
        self._exhausted = self._store is None
        self.endResetModel()
        if self._store is not None:
            self.fetchMore()

    def refresh_classes(self) -> None:
        if self._store is None:
            self._class_names = {}
            return
        self._class_names = {
            item.class_id: item.name for item in self._store.list_classes()
        }
        if self._items:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._items) - 1, 0),
                [Qt.ItemDataRole.DisplayRole],
            )

    def apply_change(self, change: BulkSampleStateChange) -> None:
        changed_rows: list[int] = []
        states = {delta.sample_id: delta.after for delta in change.deltas}
        for sample_id, state in states.items():
            row = self._row_by_id.get(sample_id)
            if row is None:
                continue
            self._items[row] = replace(self._items[row], state=state)
            from .context_feedback.cache import annotation_data
            from feedback.learning_entity_policy import TASKS
            self._feedback_labels.pop(sample_id, None)
            if state.label_id is not None:
                try:
                    self._feedback_labels[sample_id] = annotation_data(change.draft_id, change.revision_after, self._items[row], TASKS[0])
                except ValueError:
                    pass
            changed_rows.append(row)
        for row in changed_rows:
            index = self.index(row, 0)
            self.dataChanged.emit(
                index,
                index,
                [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole],
            )

    def refresh_samples(self, sample_ids: tuple[str, ...]) -> None:
        if self._store is None or not sample_ids:
            return
        summary = self._store.summary()
        for sample in self._store.get_samples(sample_ids):
            row = self._row_by_id.get(sample.sample_id)
            if row is None:
                continue
            self._items[row] = sample
            self._feedback_labels.pop(sample.sample_id, None)
            if hasattr(sample.state, "label_id") and sample.state.label_id is not None:
                from .context_feedback.cache import annotation_data
                from feedback.learning_entity_policy import TASKS
                try:
                    self._feedback_labels[sample.sample_id] = annotation_data(summary.draft_id, summary.revision, sample, TASKS[0])
                except ValueError:
                    pass
            index = self.index(row, 0)
            self.dataChanged.emit(index, index)
        if self._store.revision != summary.revision:
            self._feedback_labels.clear()

    def reload(self) -> None:
        self.bind(self._store, self._artifacts)

    def _request_thumbnail(self, sample: object) -> None:
        if self._artifacts is None:
            return
        key = sample.content_sha256
        if key in self._queued_thumbnails or key in self._thumbnail_errors:
            return
        self._queued_thumbnails.add(key)
        path = self._artifacts.resolve_ref(sample.artifact_ref)
        self._thumbnail_pool.start(
            _ThumbnailTask(key, str(path), self._thumbnail_signals)
        )

    def _on_thumbnail_ready(self, cache_key: str, image: QImage) -> None:
        self._queued_thumbnails.discard(cache_key)
        self._icons[cache_key] = QIcon(QPixmap.fromImage(image))
        self._icons.move_to_end(cache_key)
        while len(self._icons) > THUMBNAIL_CACHE_LIMIT:
            self._icons.popitem(last=False)
        self._emit_thumbnail_change(cache_key)

    def _on_thumbnail_failed(self, cache_key: str, error: str) -> None:
        self._queued_thumbnails.discard(cache_key)
        self._thumbnail_errors[cache_key] = error
        self._emit_thumbnail_change(cache_key)

    def _emit_thumbnail_change(self, cache_key: str) -> None:
        roles = [Qt.ItemDataRole.DecorationRole, Qt.ItemDataRole.ToolTipRole]
        for row, sample in enumerate(self._items):
            if sample.content_sha256 == cache_key:
                index = self.index(row, 0)
                self.dataChanged.emit(index, index, roles)
