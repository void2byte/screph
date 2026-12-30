"""Session-local Canvas view. Commands always go back to the existing owners."""

from __future__ import annotations

from collections import Counter, OrderedDict
from collections.abc import Mapping
from contextlib import nullcontext
from dataclasses import dataclass, replace
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal, Slot
from shiboken6 import isValid

from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService
from screen_selector.selector.application.canvas.project_map.build import (
    authored_image, image_key, with_frame_window, with_opened_frames,
)
from screen_selector.selector.application.canvas.project_map.decks import deck_scene
from screen_selector.selector.application.canvas.project_map.model import ProjectMap, Proposal, Ref, Scene, View
from screen_selector.selector.application.canvas.project_map.timeline import frame_key, nearest_placement, placement_page
from screen_selector.selector.application.canvas.project_map.whole import whole_scene
from screen_selector.selector.application.temporal_markup_service import TemporalMarkupRevisionConflict
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.adapters.source_navigation import open_object_source

from .indexing import IndexJobs, capture_rows

_OPENED_LIMIT = 64   # frames without markup that stay on the whole map after they were opened


@dataclass(frozen=True)
class _Stamp:
    project: tuple[int, str]
    timeline: tuple[str, int, int, int]
    source: int
    playhead: int


class CanvasProjectMap(QObject):
    TIMELINE_SETTLE_MS = 300

    changed = Signal()
    proposals_changed = Signal()
    _tracks_changed = Signal()

    def __init__(self, canvas, capture, *, learning=None, temporal_owner=None, temporal_service=None,
                 history=None):
        super().__init__(canvas)
        self.canvas = canvas
        self.capture = capture
        self.frames = capture.controller.model.frame_manager
        self._learning = learning
        self._temporal_service = temporal_service
        self._jobs = IndexJobs(self)
        self._jobs.ready.connect(self._publish)
        self._jobs.failed.connect(self._failed)
        self._cache = {}
        self._training = None
        self._state = "idle"
        self._user = View()
        self._widening = 0
        self.pending_source: Ref | None = None
        self._overlay: tuple[str, View] | None = None
        self._proposals: dict[str, tuple[Proposal, ...]] = {}
        self._base: ProjectMap | None = None
        self._mapping = None
        self._window_focus = None
        self._graph: ProjectMap | None = None
        self._opened: OrderedDict[Ref, None] = OrderedDict()   # frames without markup, the last one opened last
        self._whole: tuple | None = None   # (what it was built from, its nodes, scene) of the whole map
        self._whole_centre: Ref | None = None
        self._revision = uuid4().hex
        self.viewport: frozenset[Ref] | None = None
        self._stamp = self._identity()
        self._connections = []
        self._unsubscribe = None
        if temporal_owner is not None:
            self._connections.append(self._tracks_changed.connect(self._markup_changed))
            self._unsubscribe = temporal_owner.subscribe(lambda snapshot: self._tracks_changed.emit())
        if learning is not None:
            self._connections.append(learning.project_map_lineage_changed.connect(self.invalidate))
        for signal in (canvas.elements_changed_signal, canvas.features_changed_signal,
                       canvas.edges_changed_signal, canvas.markup_groups_changed_signal,
                       self.frames.frames_cleared):
            self._connections.append(signal.connect(self._markup_changed))
        # A recording appends frames faster than an index is built: every frame used to cancel
        # the build in progress, so the map stayed empty until the recording ended while the
        # GUI kept copying snapshots that were thrown away. The next build now starts when the
        # timeline has been still for a moment; the view keeps its last scene meanwhile.
        self._settling = False
        self._timeline_settle = QTimer(self)
        self._timeline_settle.setSingleShot(True)
        self._timeline_settle.setInterval(self.TIMELINE_SETTLE_MS)
        self._timeline_settle.timeout.connect(self._timeline_settled)
        for signal in (self.frames.timeline_revision_changed, self.frames.frame_count_changed):
            self._connections.append(signal.connect(self._timeline_changed))
        for signal in (canvas.source_image_changed, canvas.document_tool_handler_changed,
                       self.frames.current_frame_changed):
            self._connections.append(signal.connect(self._position_changed))
        self._connections.append(canvas.project_data_loaded.connect(self.reset))
        # Drawing an element, nudging it with the arrows or editing its description is a
        # recorded project change but sends none of the signals above: the project history
        # (Undo) reports every one. Only a moved history position counts (state_changed also
        # reports saves and clean marks). A run of nudges rebuilds the index once.
        self._history_settle = QTimer(self)
        self._history_settle.setSingleShot(True)
        self._history_settle.setInterval(250)
        self._history_settle.timeout.connect(self._markup_changed)
        self._history = history
        self._history_position = self._read_history_position()
        if history is not None:
            self._connections.append(history.state_changed.connect(self._history_changed))
        created = getattr(getattr(canvas, "element_controller", None), "element_created", None)
        if created is not None:
            self._connections.append(created.connect(self._history_settle.start))

    def _read_history_position(self):
        stack = getattr(self._history, "stack", None)
        if stack is None or not isValid(stack):
            return None
        # Not the stack's index and count: at its limit (200 steps) every new command drops
        # the oldest one, and both numbers stand still while the project keeps changing.
        return id(stack), int(self._history.navigation_revision)

    def _history_changed(self):
        position = self._read_history_position()
        if position is None or position == self._history_position:
            return
        self._history_position = position
        self._history_settle.start()

    @Slot()
    def _timeline_changed(self, *_):
        if self._state == "closed":
            return
        self._settling = True
        self._timeline_settle.start()
        self._markup_changed()

    @Slot()
    def _timeline_settled(self):
        self._settling = False
        if self._state == "idle":
            self._changed()  # the view asks for the scene again, and that starts the build

    def cleanup(self):
        self._history_settle.stop()
        self._timeline_settle.stop()
        self._settling = False
        self._jobs.invalidate()
        self._cache = {}
        self._training = None
        self._state = "closed"
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None
        for connection in self._connections:
            QObject.disconnect(connection)
        self._connections.clear()
        self._base = self._mapping = self._graph = self._overlay = self._whole = None
        self._opened.clear()
        self._proposals = {}
        self._revision = ""

    def _identity(self):
        f = self.frames
        timeline = (f.timeline_id, f.timeline_revision, f.external_source_generation, f.get_frame_count())
        project = (self.canvas._project_generation, str(self.canvas.current_project_file_path or ""))
        return _Stamp(project, timeline, self.canvas.source_revision, f.current_frame)

    def _changed(self):
        self.viewport = None
        self._revision = uuid4().hex
        # A proposal is bound to the revision it was previewed on.
        self._proposals = {}
        self.changed.emit()

    @Slot()
    def invalidate(self, *_):
        """A Learning change or explicit refresh also revokes verified disk evidence."""
        self._training = None
        self._markup_changed()

    @Slot()
    def _markup_changed(self, *_):
        if self._state == "closed":
            return
        self._discard()
        self._position_changed()

    def _discard(self):
        self._jobs.invalidate()
        self._state = "idle"
        self.pending_source = None
        self._base = self._mapping = self._whole = None
        self._user = replace(self._user, offset=0)
        if self._overlay:
            self._overlay = self._overlay[0], replace(self._overlay[1], offset=0)

    def _position_changed(self, *_):
        stamp = self._identity()
        if stamp.project != self._stamp.project or stamp.timeline != self._stamp.timeline:
            self._discard()
        if stamp.project != self._stamp.project:
            self._cache = {}
            self._training = None
            self._overlay = None
            self._widening = 0
            self._user = replace(self._user, focus=None)
            self._opened.clear()
            self._whole_centre = None
        if (stamp.source, stamp.playhead) != (self._stamp.source, self._stamp.playhead):
            if self._user.focus is None or self._widening:   # a widened map is around the current frame
                self._user = replace(self._user, offset=0)
            if self._overlay and self._overlay[1].focus is None:
                self._overlay = self._overlay[0], replace(self._overlay[1], offset=0)
        self._stamp = stamp
        self._graph = None
        self._changed()

    def reset(self):
        self._cache = {}
        self._overlay = None
        self._widening = 0
        self._user = replace(self._user, focus=None)
        self._opened.clear()
        self._whole_centre = None
        self.invalidate()

    @property
    def revision(self) -> str:
        self._sync()
        return self._revision

    def _sync(self):
        if not self._revision:
            raise ValueError("map_closed")
        if self._identity() != self._stamp:
            self._position_changed()

    def _check(self, expected: str):
        if self.revision != expected:
            raise ValueError("stale_map")

    @property
    def current(self) -> Ref | None:
        source = self.canvas.image_source
        if source is None:
            return None
        return image_key(source.frame_ref, source.source_ref, source.context.source_image_sha256)

    def timeline_frame(self, index: int) -> Ref:
        """Resolve an explicit pick even while the displayed map's index is being rebuilt."""
        mapping = self.frames.timeline_mapping_service()
        return frame_key(mapping.resolve_placement(index).source_frame_ref)

    @property
    def entry_source(self) -> tuple:
        """A seek and its publication change the map revision, but not the source of the request."""
        stamp = self._identity()
        return stamp.project, stamp.timeline

    def at_placement(self, index: int) -> bool:
        """The playhead can already be at a second occurrence of the image still on Canvas."""
        source = self.canvas.image_source
        if source is None or index != self.frames.current_frame:
            return False
        place = source.context.metadata.get("capture_timeline_placement")
        return (isinstance(place, Mapping) and place.get("timeline_frame_index") == index
                and place.get("timeline_id") == self.frames.timeline_id
                and place.get("timeline_revision") == self.frames.timeline_revision)

    @property
    def view(self) -> View:
        """What the scene is built from: an agent's view, or the user's one as wide as it was zoomed out."""
        return self._overlay[1] if self._overlay else self._user.widened(self._widening)

    @property
    def widening(self) -> int:
        """Steps the overview was widened past the user's own reach. Not a setting."""
        return self._widening

    def widen(self, steps: int, expected: str) -> bool:
        """Show a larger part of the project for now, ``0`` returns to the user's own reach.

        The view the user has chosen stays as it is. False means there is nothing more to show.
        """
        self._check(expected)
        if steps == self._widening or self._overlay and steps:
            return False
        own = replace(self._user, offset=0)
        if steps > self._widening:
            wider = own.widened(steps)
            shown = {row.node.ref for row in self.scene().nodes}
            if wider == self.view or shown == {row.node.ref for row in self.preview(wider, expected).nodes}:
                return False
        self._user, self._widening = own, steps
        if self._overlay is None:   # else the agent's view stays on screen
            self._changed()
        return True

    @property
    def presenting(self) -> bool:
        return self._overlay is not None

    @property
    def user_view(self) -> View:
        """The user's own view, also while an agent presents another one."""
        return self._user

    def cv_states(self, processing: Ref) -> dict[str, int]:
        """How many elements of a processing are in each CV state right now.

        The owner of CV decides: it knows of a moved box or a changed image before any of that
        is written to the project, so the map and the Canvas name the same state.
        """
        owner = getattr(getattr(self.canvas, "main_window_logic", None), "deferred_cv_binding", None)
        if owner is None or processing.kind != "cv_binding" or self._base is None:
            return {}
        context_pass = getattr(owner, "selection_context_pass", nullcontext)
        with context_pass():
            states = (owner.state_for(link.source.id) for link in self._base.links(processing, View())
                      if link.kind == "bound_to" and link.source.kind == "element")
            return dict(Counter(str(state.state) if state else "assigned" for state in states))

    @property
    def proposals(self) -> tuple[Proposal, ...]:
        return tuple(row for rows in self._proposals.values() for row in rows)

    def propose(self, origin: str, proposal: Proposal):
        """Show a previewed agent change on the map until confirmation, a new revision or release."""
        if not origin or proposal.revision != self._revision:
            return
        self._proposals[origin] = (*self._proposals.get(origin, ()), proposal)[-8:]
        self.proposals_changed.emit()

    def retract(self, origin: str, proposal: Proposal):
        """Two review cards can propose identical edits. Remove only this instance."""
        rows = self._proposals.get(origin, ())
        remaining = tuple(row for row in rows if row is not proposal)
        if len(remaining) == len(rows):
            return
        if remaining:
            self._proposals[origin] = remaining
        else:
            del self._proposals[origin]
        self.proposals_changed.emit()

    @property
    def index_state(self) -> str:
        # A build that waits for the timeline to settle is a build in progress for the view.
        return "building" if self._state == "idle" and self._settling else self._state

    def _ensure_index(self) -> bool:
        self._sync()
        if self._state == "idle" and not self._settling:
            scope = self._learning.project_map_scope() if self._learning is not None else None
            self._state = "building"
            self._jobs.request(capture_rows(self.canvas, self.frames, scope, self._training), self._cache)
        return self._state == "ready"

    @Slot(int, object)
    def _publish(self, epoch, result):
        if self._state == "closed":
            return
        self._sync()
        if self._jobs.epoch != epoch:
            return
        self._state = "ready"
        self._base, self._mapping, self._cache = result.graph, result.mapping, result.cache
        self._training = result.training
        self._graph = None
        self._changed()

    @Slot(int, str)
    def _failed(self, epoch, error):
        if self._jobs.epoch == epoch and self._state != "closed":
            self._state = "failed"
            self._changed()

    def _index(self, view: View | None = None) -> ProjectMap:
        if not self._ensure_index():
            raise ValueError("map_index_unavailable")
        frames = self.frames
        focus = (view or self.view).focus
        if self._graph is None or self._window_focus != focus:
            self._graph = with_frame_window(
                self._base, mapping=self._mapping, current=self.current, focus=focus,
                playhead=frames.current_frame, frame_count=frames.get_frame_count(),
            )
            self._window_focus = focus
        return self._graph

    def prepare(self):
        """Start the index if it is out of date. For a map that nobody looks at right now."""
        self._ensure_index()

    def _no_scene(self) -> Scene:
        return Scene(None, (), (), False, ("index_failed" if self._state == "failed" else "index_pending",))

    def whole_scene(self, *, decks: bool = False) -> Scene:
        """The whole project with the filters of the user's view, for the map on Canvas.

        ``decks``: every frame is a node, the frames of a clip or a section lie in one deck.

        The same object is returned until the project or a filter changes: opening another frame
        is no reason to build the map again. Only a frame without markup joins it, and stays.
        """
        if not self._ensure_index():
            return self._no_scene()
        base, current, view = self._base, self.current, self._user
        shown = self._whole is not None and self._whole[0][-1] == decks and current in self._whole[1]
        if current is not None and current not in base.nodes and current not in self._opened and not shown:
            self._opened[current] = None
            while len(self._opened) > _OPENED_LIMIT:
                self._opened.popitem(last=False)
        if self._whole is None:   # a new index: frames may have got markup or left the timeline
            for frame in [*self._opened]:
                gone = not frame.scope and not placement_page(self._mapping, frame, limit=1).indices
                if frame in base.nodes or gone and frame != current:
                    del self._opened[frame]
        built_from = view.hidden_nodes, view.hidden_links, tuple(self._opened), decks
        if self._whole is None or self._whole[0] != built_from:
            build = deck_scene if decks else whole_scene
            scene = build(with_opened_frames(base, self._opened), view, self._whole_centre)
            self._whole_centre = scene.focus
            self._whole = built_from, frozenset(row.node.ref for row in scene.nodes), scene
        return self._whole[2]

    def scene(self) -> Scene:
        if not self._ensure_index():
            return self._no_scene()
        graph = self._index()
        if self._overlay and self.view.focus and self.view.focus not in graph.nodes:
            self._overlay = None   # only the show ends, the user's own view stays
            graph = self._index()
        # A frame without markup is in the index only while the map is built around it.
        focus = self._user.focus
        if focus and focus not in graph.nodes and (focus.kind != "frame" or focus == self.view.focus):
            self._user = replace(self._user, focus=None, offset=0)
            graph = self._index()
        return graph.scene(self.view, self.current)

    def preview(self, view: View, expected: str) -> Scene:
        self._check(expected)
        scene = self._index(view).scene(view, self.current)
        if view.offset and not scene.links:
            raise ValueError("map_page_unavailable")
        return scene

    def present(self, view: View, expected: str, *, origin: str = "", widening: int = 0):
        """Take a view as the user's own, or show it for ``origin`` until that ends."""
        self._check(expected)
        if origin or view.focus or view.offset:
            self.preview(view if origin else view.widened(widening), expected)
        if origin:
            self.pending_source = None
            self._overlay = (origin, view)
        else:
            self._user, self._widening = view, widening
            self._overlay = None
        self._changed()

    def release(self, origin: str):
        if self._proposals.pop(origin, None) is not None:
            self.proposals_changed.emit()
        if self._overlay and self._overlay[0] == origin:
            self._overlay = None
            self._changed()

    def restore_user_view(self, expected: str):
        self._check(expected)
        if self._overlay:
            self.release(self._overlay[0])

    def placements(self, frame: Ref, expected: str, *, start=0, stop=None, limit=32):
        self._check(expected)
        on_map = self._whole is not None and frame in self._whole[1]   # also a frame known only by its clip
        if not on_map and frame not in self._opened and frame not in self._index().nodes:
            raise ValueError("map_target_unavailable")
        return placement_page(self._mapping, frame, start=start, stop=stop, limit=limit)

    def clip_cover(self, clip: Ref, expected: str) -> Ref:
        """Resolve the actual entry picture for a placed clip outside the frame window."""
        self._check(expected)
        node = self._index().nodes.get(clip)
        if clip.kind != "clip" or node is None or node.entry is None:
            raise ValueError("map_target_unavailable")
        place = self._mapping.resolve_placement(node.entry)
        if place.clip_id != clip.id:
            raise ValueError("stale_map")
        return frame_key(place.source_frame_ref)

    def clip_spans(self) -> dict[str, tuple[int, int]]:
        """The first and the last frame of every clip on the timeline."""
        return {row["clip_id"]: (row["start_frame"], row["end_frame"]) for row in self.frames.iter_placement_clips()}

    def _require_visible(self, expected, *refs):
        self._check(expected)
        if self.canvas.document_tool_handler is not None:
            raise ValueError("another_document_active")
        if self._whole is not None and self._whole[1].issuperset(refs):
            return
        if not set(refs) <= {row.node.ref for row in self.scene().nodes}:
            raise ValueError("map_target_unavailable")

    def plan_membership(self, observation: Ref, element: Ref | None, expected: str):
        """None removes the exact stored membership, including one whose element was deleted."""
        self._require_visible(expected, observation)
        target = self._index().nodes[observation].observation
        if target is None or self._temporal_service is None:
            raise ValueError("observation_unavailable")
        if element is not None:
            self._require_visible(expected, element)
            if target.element_id or element.kind != "element":
                raise ValueError("membership_conflict")
            item = self.canvas.elements_cache.get(element.id)
            if (not item or authored_image(item) != frame_key(target.source)
                    or self._cache[item.id].item.uuid_val != item.uuid_val):
                raise ValueError("element_source_mismatch")
            target = replace(target, element_id=item.id, element_uuid=item.uuid_val)
        elif not target.element_id:
            raise ValueError("membership_missing")
        item = self.canvas.elements_cache.get(target.element_id)
        if item and item.uuid_val == target.element_uuid:
            block = self.canvas.frame_document.availability(
                (SelectionSubject.element(item.id),), geometry=False, source_bound=False)
            if block:
                raise ValueError(block.value)
        return target

    def set_membership(self, observation: Ref, element: Ref | None, expected: str) -> int:
        target = self.plan_membership(observation, element, expected)
        service = self._temporal_service()
        command = (service.confirm_element_membership if element is not None
                   else service.remove_element_membership)
        self._check(expected)
        try:
            result = command(target.track_id, target.source, element_id=target.element_id,
                             element_uuid=target.element_uuid, expected_revision=target.revision)
        except TemporalMarkupRevisionConflict as exc:
            self.invalidate()
            raise ValueError("stale_map") from exc
        return result.revision

    def navigate(self, ref: Ref, expected: str, *, index: int | None = None, nearest: bool = False) -> str:
        """Return dispatch status. Capture publishes asynchronously via source_image_changed."""
        self._require_visible(expected, ref)
        if ref.kind == "observation":
            target = self._index().nodes[ref].observation
            ref = frame_key(target.source)
        if ref.kind in {"element", "feature"} or ref.scope == "material":
            subject = ref
            if ref.kind == "frame":
                subject = next((edge.source for edge in self._index().links(ref, View())
                                if edge.kind == "on_frame"), None)
                if subject is None:
                    raise ValueError("source_unavailable")
            cache = self.canvas.elements_cache if subject.kind == "element" else self.canvas.features_cache
            item = cache.get(subject.id)
            frame = authored_image(item) if item else None
            if not frame or (ref.kind == "frame" and frame != ref):
                raise ValueError("source_unavailable")
            if frame.scope and frame != self.current:
                generation = self.canvas._project_generation
                if not open_object_source(self.canvas, item, exact_material=True):
                    raise ValueError("source_unavailable")
                if (generation != self.canvas._project_generation or cache.get(subject.id) is not item
                        or authored_image(item) != frame or self.current != frame):
                    raise ValueError("stale_map")
            if ref.kind == "frame":
                return "frame_requested"
            if ref.kind == "element":
                self.canvas.update_view_for_selection(ref.id)
            else:
                self.canvas.select_feature_on_canvas(ref.id)
            return "selection_requested"
        if ref.kind == "frame":
            if index is None:
                indices = self.placements(ref, expected, limit=2).indices
                if nearest and len(indices) > 1:
                    indices = (nearest_placement(self._mapping, ref, self.frames.current_frame),)
            elif type(index) is int and 0 <= index < self.frames.get_frame_count():
                indices = self.placements(ref, expected, start=index, stop=index + 1).indices
            else:
                raise ValueError("wrong_placement")
        elif ref.kind in {"clip", "clip_group"}:
            entry = self._index().nodes[ref].entry
            indices = () if entry is None else (entry,)
        else:
            raise ValueError("not_navigable")
        if index is None:
            if len(indices) != 1:
                raise ValueError("choose_placement" if indices else "source_unavailable")
            index = indices[0]
        if type(index) is not int or index not in indices:
            raise ValueError("wrong_placement")
        capture = self.capture
        source = CaptureTemporalSourceService(self.frames).revision_snapshot()
        place = self._mapping.resolve_placement(index)
        if ref.kind == "frame" and frame_key(place.source_frame_ref) != ref:
            raise ValueError("stale_map")
        if ref.kind == "clip" and place.clip_id != ref.id:
            raise ValueError("stale_map")
        self._check(expected)
        same = index == self.frames.current_frame
        capture.controller.seek_frame(index, expected_source=source, apply=not same)
        if same and not capture.show_current_frame():
            raise ValueError("source_unavailable")
        return "frame_requested"

    def start_connection(self, source: Ref | None, expected: str):
        """A human may pan, focus or seek between picking the two endpoints."""
        self._check(expected)
        if source is not None:
            self._require_visible(expected, source)
            if source.kind != "element":
                raise ValueError("invalid_endpoints")
        self.pending_source = source

    def connect_elements(self, source: Ref, target: Ref, expected: str):
        self._require_visible(expected, target)
        if source != self.pending_source:
            self._require_visible(expected, source)
        self.pending_source = None
        if source.kind != "element" or target.kind != "element" or source == target:
            raise ValueError("invalid_endpoints")
        subjects = (SelectionSubject.element(source.id), SelectionSubject.element(target.id))
        block = self.canvas.frame_document.availability(subjects, geometry=False, source_bound=False)
        if block:
            raise ValueError(block.value)
        return self.canvas.create_subject_relation(*subjects)
