"""One replaceable, revision-bound background build per Canvas.

Only the snapshot generator touches live owners. Workers receive strings, tuples,
immutable owner references and a per-project cache of validated contributions.
"""

from __future__ import annotations

from concurrent.futures import CancelledError
from dataclasses import dataclass
from functools import lru_cache
import json
import logging
from pathlib import Path
from threading import Event
from time import perf_counter
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QImageReader

from learning_workspace.canvas_dataset_receipts import RECEIPT_KEY, validate_receipt
from screen_selector.capture.domain.temporal_identity import TimelineMappingService
from screen_selector.cv.deferred_binding import PROPERTY_KEY as CV_BINDING
from screen_selector.selector.application.authoring.cv_state import PROPERTY_KEY as CV_STATE
from screen_selector.selector.application.canvas.project_map.build import build_project_map
from screen_selector.selector.application.frame_layout import FrameLayout
from screen_selector.selector.application.temporal_markup_service import TemporalMarkupService
from screen_selector.selector.domain.dataset_annotations import DATASET_ANNOTATION_KEY
from screen_selector.selector.domain.dataset_relations import DATASET_BINDING_KEY, DATASET_MODEL_RELATION_KEY
from screen_selector.selector.domain.models import Edge
from ui_common.worker_result import WorkerResult

from .contributions import assignment, imported_sample

if TYPE_CHECKING:
    from learning_workspace.canvas_training_lineage import (
        CanvasImportReference, CanvasTrainingLineage, CanvasTrainingScope,
    )


logger = logging.getLogger(__name__)
_SOURCE = ("geometry_source_frame_ref", "geometry_source_ref", "geometry_source_sha256", "geometry_source_revision",
           "geometry_source_size_px")
_ELEMENT = (*_SOURCE, DATASET_BINDING_KEY, DATASET_ANNOTATION_KEY, RECEIPT_KEY, CV_BINDING, CV_STATE)
_CLIP = ("clip_id", "label", "asset_id", "asset_revision_id", "start_frame", "end_frame",
         "source_start_frame", "frame_count", "derived_from_clip_id")


def _encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


@dataclass(frozen=True, slots=True)
class _Subject:
    id: str
    name: str
    uuid_val: str
    owner_element_id: str
    properties: dict


@dataclass(frozen=True, slots=True)
class _Member:
    ref: tuple[str, str]
    role: str


@dataclass(frozen=True, slots=True)
class _Group:
    id: str
    name: str
    members: tuple[_Member, ...]


@dataclass(frozen=True, slots=True)
class _TrainingCache:
    scope: CanvasTrainingScope
    receipts: tuple[CanvasImportReference, ...]
    lineage: CanvasTrainingLineage


@dataclass(frozen=True, slots=True)
class MapInput:
    project_path: str
    timeline_id: str
    timeline_revision: int
    elements: tuple
    features: tuple
    edges: tuple
    groups: tuple
    clips: tuple
    sections: tuple
    training_scope: CanvasTrainingScope | None
    training_cache: _TrainingCache | None


RETAKE_MS = 120  # the project changed under a snapshot: let the change finish first


def _live_stamp(canvas, frames):
    """What must stay the same from the first record of a snapshot to its last.

    Sizes, not identities: a container may be handed out by a property as a new object.
    """
    containers = (canvas.elements_cache, canvas.features_cache, canvas.edges_map, canvas.markup_groups_cache)
    return (tuple(len(rows) for rows in containers),
            frames.timeline_id, frames.timeline_revision, frames.get_frame_count())


def capture_rows(canvas, frames, training_scope, training_cache=None):
    """Yield control between records. Changes discard the generator and its whole partial input.

    A change can reach the project before its signal does: a CV run adds a frame between two
    steps and reports it when it ends. Walking the live dictionary then ended the whole index
    with "dictionary changed size during iteration". Each container is therefore copied in
    one step, and a snapshot whose containers changed meanwhile is taken again after a pause
    (the yielded number of milliseconds) instead of being published half old, half new.
    """
    while True:
        stamp = _live_stamp(canvas, frames)
        elements, features, edges, groups, clips, sections = [], [], [], [], [], []
        path = str(canvas.current_project_file_path or "")
        timeline, revision = frames.timeline_id, frames.timeline_revision
        for item in tuple(canvas.elements_cache.values()):
            props = item.properties
            elements.append((item.id, item.name, item.uuid_val, "",
                             _encode({k: props[k] for k in _ELEMENT if k in props})))
            yield
        for item in tuple(canvas.features_cache.values()):
            props = item.properties
            source = {k: props[k] for k in _SOURCE if k in props}
            size = getattr(item.geometry, "source_size", None)
            if size:
                source["geometry_source_size_px"] = {"w": int(size[0]), "h": int(size[1])}
            features.append((item.id, item.name, "", item.owner_element_id, _encode(source)))
            yield
        for edge in tuple(canvas.edges_map.values()):
            props = edge.properties
            relation = {DATASET_MODEL_RELATION_KEY: props[DATASET_MODEL_RELATION_KEY]} if DATASET_MODEL_RELATION_KEY in props else {}
            edges.append((edge.id, edge.source, edge.target, edge.edge_type, _encode(relation)))
            yield
        for group in tuple(canvas.markup_groups_cache.values()):
            members = []
            for member in tuple(group.members):
                members.append(_Member(member.ref, member.role))
                yield
            groups.append(_Group(group.id, group.name, tuple(members)))
            yield
        for row in frames.iter_placement_clips():
            # The file is only read for the layout of a composite frame, its path stays out of the map.
            clips.append((*(row[key] for key in _CLIP),
                          str(row.get("source_path") or "") if row["frame_count"] == 1 else ""))
            yield
        for row in frames.iter_clip_groups():
            sections.append(_encode(row))
            yield
        if _live_stamp(canvas, frames) == stamp:
            return MapInput(path, timeline, revision, tuple(elements), tuple(features), tuple(edges),
                            tuple(groups), tuple(clips), tuple(sections), training_scope, training_cache)
        yield RETAKE_MS


@dataclass(frozen=True, slots=True)
class _Contribution:
    raw: tuple
    item: _Subject
    assignment: object
    receipt: object
    issues: tuple[str, ...]


def _subject(raw):
    return _Subject(*raw[:-1], json.loads(raw[-1]))


def _contribution(raw):
    item = _subject(raw)
    issues = []
    try:
        binding = assignment(item)
    except (ValueError, TypeError):
        binding = None
        issues.append("invalid_cv_binding")
    try:
        imported = imported_sample(item)
    except (ValueError, TypeError):
        imported = None
        issues.append("invalid_learning_metadata")
    return _Contribution(raw, item, binding, imported, tuple(issues))


@lru_cache(maxsize=4096)
def _read_pieces(path: str, _modified: int) -> tuple:
    try:
        record = json.loads(Path(path).read_text(encoding="utf-8")).get("frame_layout")
        layout = FrameLayout.from_record(record, record["size"]) if record else None
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return ()
    if layout is None or not layout.pieces:
        return ()
    width, height = layout.size
    return tuple((rect.x / width, rect.y / height, rect.w / width, rect.h / height) for rect in layout.rects())


@lru_cache(maxsize=4096)
def _read_size(path: str, _modified: int) -> tuple[int, int] | None:
    size = QImageReader(path).size()   # the header only
    return (size.width(), size.height()) if size.isValid() else None


def _image_facts(image: str) -> dict:
    """Shape of a clip of one image and the images it consists of, from the note beside its file."""
    if not image:
        return {}
    facts = {}
    for name, read, path in (("size", _read_size, Path(image)),
                             ("pieces", _read_pieces, Path(image).with_suffix(".json"))):
        try:
            facts[name] = read(str(path), path.stat().st_mtime_ns)
        except (OSError, ValueError):
            pass
    return facts


@dataclass(frozen=True)
class IndexResult:
    graph: object
    mapping: TimelineMappingService | None
    cache: dict[str, _Contribution]
    training: _TrainingCache | None


def build_index(data: MapInput, previous, check_cancelled) -> IndexResult:
    check_cancelled()
    issues = set()
    cache = {}
    for raw in data.elements:
        check_cancelled()
        old = previous.get(raw[0])
        entry = old if old and old.raw == raw else _contribution(raw)
        cache[entry.item.id] = entry
        issues.update(entry.issues)
    features = {}
    for raw in data.features:
        check_cancelled()
        features[raw[0]] = _subject(raw)
    edges = {}
    for key, source, target, kind, props in data.edges:
        check_cancelled()
        edges[key] = Edge(source, target, id=key, edge_type=kind, properties=json.loads(props))
    temporal = training = None
    if data.project_path:
        try:
            temporal = TemporalMarkupService(data.project_path).snapshot()
        except (ValueError, OSError):
            issues.add("temporal_unavailable")
    check_cancelled()
    if data.training_scope:
        from learning_workspace.canvas_training_lineage import CanvasImportReference, read_canvas_training_lineage

        receipts = tuple(CanvasImportReference.from_receipt(validate_receipt(entry.item.properties[RECEIPT_KEY]),
                                                            element_id=entry.item.id)
                         for entry in cache.values() if entry.receipt)
        previous_training = data.training_cache
        if (previous_training and previous_training.scope == data.training_scope
                and previous_training.receipts == receipts):
            training = previous_training
        else:
            lineage = read_canvas_training_lineage(data.training_scope, receipts, check_cancelled=check_cancelled)
            training = _TrainingCache(data.training_scope, receipts, lineage)
    check_cancelled()
    clips = tuple({**dict(zip(_CLIP, row)), **_image_facts(row[-1])} for row in data.clips)
    mapping = (TimelineMappingService(timeline_id=data.timeline_id, timeline_revision=data.timeline_revision,
                                      clips=clips) if clips else None)
    graph = build_project_map(
        elements={key: entry.item for key, entry in cache.items()}, features=features,
        edges=edges, groups={group.id: group for group in data.groups},
        mapping=mapping, clips=clips, sections=map(json.loads, data.sections),
        receipt_for=lambda item: cache[item.id].receipt, assignment_for=lambda item: cache[item.id].assignment,
        temporal=temporal, lineage=training.lineage if training else None,
        issues=issues, check_cancelled=check_cancelled,
    )
    return IndexResult(graph, mapping, cache, training if training and not training.lineage.issues else None)


class _Build(QRunnable):
    def __init__(self, epoch, data, cache, deliver):
        super().__init__()
        self.epoch, self.data, self.cache = epoch, data, cache
        self.cancelled = Event()
        self.result = WorkerResult(deliver)

    def check_cancelled(self):
        if self.cancelled.is_set():
            raise CancelledError()

    def run(self):
        result = error = None
        try:
            result = build_index(self.data, self.cache, self.check_cancelled)
        except CancelledError:
            pass
        except Exception as exc:
            logger.exception("Canvas map index build failed")
            error = type(exc).__name__
        self.result.deliver(self.epoch, result, error)


class IndexJobs(QObject):
    """The GUI copies at most one short slice per event. Only the newest epoch can publish."""

    ready = Signal(int, object)
    failed = Signal(int, str)

    def __init__(self, parent):
        super().__init__(parent)
        self._running = self._pending = None
        self._epoch = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._step)

    def invalidate(self):
        self._epoch += 1
        self._timer.stop()
        self._pending = None
        if self._running:
            self._running.cancelled.set()

    @property
    def epoch(self):
        return self._epoch

    def request(self, rows, cache):
        self._pending = (rows, cache)
        if self._running is None:
            self._timer.start(0)

    @Slot()
    def _step(self):
        if self._pending is None:
            return
        rows, cache = self._pending
        epoch = self._epoch
        deadline = perf_counter() + 0.003
        try:
            while perf_counter() < deadline:
                pause = next(rows)
                if pause:
                    self._timer.start(int(pause))
                    return
        except StopIteration as finished:
            if epoch != self._epoch:
                return
            self._pending = None
            self._running = job = _Build(epoch, finished.value, cache, self._complete)
            QThreadPool.globalInstance().start(job, -1)
        except Exception as error:
            logger.exception("Canvas map snapshot failed")
            self._pending = None
            self.failed.emit(epoch, type(error).__name__)
        else:
            self._timer.start(1)

    @Slot(object)
    def _complete(self, values):
        epoch, result, error = values
        self._running = None
        if epoch == self._epoch:
            if result is not None:
                self.ready.emit(epoch, result)
            else:
                self.failed.emit(epoch, error or "cancelled")
        if self._pending is not None:
            self._timer.start(0)
