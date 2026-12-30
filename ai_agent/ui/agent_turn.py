"""Translate reviewed Canvas geometry and applied Capture receipts into display facts."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import logging
from weakref import ref

from PySide6.QtCore import QCoreApplication
from shiboken6 import isValid

from ai_agent.adapters.canvas_geometry import OPERATIONS
from ai_agent.chat.frame_read import AgentPlace, AgentRegion
from ai_agent.contracts import ActionRequest, ActionResult, ActionStatus, ProposedAction
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.selector.application.authoring.frame_scope import parse_source_frame_ref
from screen_selector.selector.domain.geometry import DEFAULT_COORDINATE_SPACE, GeometryKind, GeometryV1

from .history_frames import frame_placement, turn_frames

logger = logging.getLogger(__name__)


def _outline(key, name, geometry, state="proposed") -> AgentRegion:
    if geometry.coordinate_space != DEFAULT_COORDINATE_SPACE:
        raise ValueError("agent.canvas.invalid_coordinate_space")
    bounds = geometry.bounds
    if geometry.kind in (GeometryKind.POLYGON, GeometryKind.POLYLINE):
        points = geometry.points
        if geometry.kind == GeometryKind.POLYLINE and geometry.closed:
            points = (*points, points[0])
    elif geometry.kind in (GeometryKind.RECT, GeometryKind.ELLIPSE):
        points = ((bounds.left, bounds.top), (bounds.right, bounds.bottom))
    else:
        raise ValueError("agent.canvas.invalid_geometry")
    return AgentRegion(key, name, geometry.kind.value, points, state)


def _region(row, width: int, height: int) -> AgentRegion:
    geometry = GeometryV1.from_payload(row["geometry"])
    bounds = geometry.bounds
    if (geometry.source_size != (width, height) or bounds.left < 0 or bounds.top < 0
            or bounds.right > width or bounds.bottom > height):
        raise ValueError("agent.canvas.invalid_geometry")
    return _outline(row["candidate_id"], row["name"], geometry)


def _same_frame(target, token):
    # Canvas stores a compact frame reference, without optional timestamps.
    ref = target.source_frame_ref
    return parse_source_frame_ref(token) == SourceFrameRef(
        ref.asset_id, ref.asset_revision_id, ref.source_frame_ordinal)


def _changed_geometry(action, frames, runtime):
    owner = runtime.action_router.adapters["canvas_geometry"].commands
    review = owner.review(action.preview_token, OPERATIONS[action.kind])
    if review is None:
        return None
    place = AgentPlace(kind=action.kind, operation_id=action.action_id, phase="proposed")
    target = frame_placement(frames[""]) if frames.get("") else None
    if target is None or not _same_frame(target, review.frame_ref):
        return replace(place, reason=QCoreApplication.translate(
            "AgentPlaces", "Не удалось связать правку с кадром на таймлайне."))
    try:
        return replace(place, target=target, source_size=review.source_size,
                       before_regions=tuple(_outline(c.key, c.name, c.before, "before") for c in review.changes),
                       regions=tuple(_outline(c.key, c.name, c.after) for c in review.changes))
    except ValueError:
        return replace(place, target=target, reason=QCoreApplication.translate(
            "AgentPlaces", "Не все контуры можно показать в пикселях исходного кадра."))


def _proposal(action: ProposedAction, frames) -> AgentPlace | None:
    """Use only the owner's normalized preview and the attachment bound when this turn began."""
    preview = action.preview_payload
    image_id = preview.get("image_id")
    frame = frames.get(image_id)
    if not frame or image_id != action.input_payload.get("image_id"):
        return None
    source = preview["source"]
    target = frame_placement(frame)
    if source.get("kind") != "canvas" or not _same_frame(target, source["pixel_input"].get("frame_ref")):
        return None
    width, height = preview["source_size"]
    if min(width, height) < 1 or not 1 <= len(preview["regions"]) <= 100:
        return None
    return AgentPlace(kind=action.kind, operation_id=action.action_id, phase="proposed", target=target,
                      source_size=(width, height),
                      regions=tuple(_region(row, width, height) for row in preview["regions"]))


class AgentTurn:
    """GUI-only observer. Neither its facts nor its callback are part of task memory."""

    def __init__(self, session_id, agent_key, places, publish):
        self.session_id = session_id
        self._key = agent_key
        self._places = ref(places)
        self._publish = publish
        self._pending_id: str | None = None

    def publish(self, event: AgentPlace) -> None:
        self._publish(replace(event, session_id=self.session_id))

    def run_started(self, runtime, result: ActionResult) -> None:
        places = self._places()
        adapter = runtime.action_router.adapters.get("cv")
        if adapter is not None and places is not None and isValid(places) and result.status == ActionStatus.APPLIED:
            places.observe_run(adapter.cv, result.output_payload.get("job_id"), self)

    def apply_edit(self, runtime, request: ActionRequest) -> ActionResult:
        """One confirmed recipe step. Failed actions must never create a draft for display."""
        adapter = runtime.action_router.adapters.get("image_edit")
        controller = getattr(runtime.selector_window, "image_edit_controller", None)
        if controller is None or adapter is None:
            return runtime.apply_action(request)
        session = controller.session
        before = session.working if session is not None else None
        count = len(session.recipe) if session is not None else 0
        result = runtime.apply_action(request)
        if result.status != ActionStatus.APPLIED:
            return result
        try:
            current = controller.session
            if current is None or (session is not None and current is not session):
                return result
            if (len(current.recipe) != count + 1 or result.output_payload.get("steps") != count + 1
                    or current.recipe.operations[-1].to_dict() != result.output_payload.get("operation")):
                return result
            origin = current.origin
            frame = turn_frames(runtime).get("")
            target = frame_placement(frame) if frame else None
            if target is not None and not _same_frame(target, origin.frame_ref):
                target = None
            offset = current.recipe.translation()
            area = result.output_payload["operation"].get("rect")
            focus_rect = None
            if offset is not None:
                if area and current.recipe.operations[-1].kind != "crop":
                    focus_rect = (offset[0] + area["x"], offset[1] + area["y"], area["w"], area["h"])
                else:
                    focus_rect = (*offset, *current.size())
            place = AgentPlace(kind=request.kind, session_id=self.session_id, phase="done",
                               operation_id=request.request_id, target=target, method=adapter.operation_title(request),
                               source_size=(origin.width, origin.height), focus_rect=focus_rect,
                               finished_at=datetime.now(timezone.utc))
            self._publish(place, draft=(controller, current.original if before is None else before))
        except (ValueError, TypeError, LookupError, RuntimeError, AttributeError, MemoryError):
            logger.exception("agent.places.draft_unavailable")
        return result

    def apply_seek(self, runtime, request: ActionRequest) -> ActionResult:
        """Freeze the playhead at dispatch, after review, then require Capture's actual receipt."""
        try:
            capture = runtime.action_router.adapters["capture"].capture_widget
            manager = capture.controller.model.frame_manager
            mapping = manager.timeline_mapping_service()
            current = mapping.resolve_placement(manager.get_current_frame_number())
            target = mapping.resolve_placement(request.input_payload["frame_index"])
            places = self._places()
            origin = places.seek_origin(self._key, current) if places is not None else current
            event = AgentPlace(kind=request.kind, origin=origin if target not in (origin, current) else None,
                               target=target)
        except (ValueError, TypeError, LookupError, RuntimeError, AttributeError):
            logger.debug("agent.places.seek_without_placement", exc_info=True)
            event = None
        result = runtime.apply_action(request)
        if event is None or result.status != ActionStatus.APPLIED:
            return result
        receipt = result.output_payload
        source = receipt.get("source")
        if (receipt.get("state") == "completed" and receipt.get("current_frame") == target.timeline_frame_index
                and receipt.get("frame_index") == target.timeline_frame_index
                and source and source.get("timeline_id") == target.timeline_id
                and source.get("timeline_revision") == target.timeline_revision
                and manager.get_current_frame_number() == target.timeline_frame_index):
            self.publish(replace(event, phase="done", finished_at=datetime.now(timezone.utc)))
        return result

    def propose(self, action: ProposedAction, frames, runtime) -> None:
        if not action.preview_token:
            return
        try:
            if action.kind == "canvas.create_regions":
                proposal = _proposal(action, frames)
            elif action.kind in OPERATIONS:
                proposal = _changed_geometry(action, frames, runtime)
            else:
                return
        except (KeyError, ValueError, TypeError, AttributeError):
            logger.warning("agent.places.invalid_region_preview")
            return
        if proposal is not None:
            self._pending_id = proposal.operation_id
            self.publish(proposal)

    def decide(self, action_id: str, outcome: ActionResult | str) -> None:
        places = self._places()
        if action_id != self._pending_id or places is None or not isValid(places):
            return
        self._pending_id = None
        place = places.current(self._key)
        if (place is None or place.session_id != self.session_id
                or place.operation_id != action_id or place.phase != "proposed"):
            return
        if isinstance(outcome, str):
            phase = outcome
        else:
            phase = "applied" if outcome.status == ActionStatus.APPLIED and outcome.kind == place.kind else "failed"
        if phase == "applied" and place.kind in OPERATIONS:
            # The transaction checks the actual shapes before commit. Bind that receipt
            # to this precise set of objects before displaying the reviewed contours.
            receipt = outcome.output_payload
            changed = tuple(f"{row.get('object_kind')}:{row.get('id')}" for row in receipt.get("changes", ())
                            if isinstance(row, dict))
            if (receipt.get("operation") != OPERATIONS[place.kind]
                    or (place.regions and changed != tuple(r.id for r in place.regions))):
                phase = "unknown"
        regions = tuple(replace(region, state=phase) for region in place.regions) if phase in {
            "applied", "rejected"} else ()
        self.publish(replace(place, phase=phase, regions=regions, finished_at=datetime.now(timezone.utc),
                             before_regions=place.before_regions if phase == "applied" else ()))

    def cancel_pending(self) -> None:
        if self._pending_id is not None:
            self.decide(self._pending_id, "cancelled")
