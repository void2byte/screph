"""Bounded topology and reviewed presentation on the attached Selector Canvas."""

from dataclasses import replace
import re

from jsonschema import Draft202012Validator
from PySide6.QtCore import QCoreApplication

from screen_selector.selector.application.canvas.project_map.model import LINK_KINDS, NODE_KINDS, Proposal

from ..contracts import ActionResult, ActionRiskLevel, ActionSpec, ActionStatus
from .platform_action_previews import PlatformActionPreviewOwner


def _kinds(values):
    return {"type": "array", "uniqueItems": True, "maxItems": len(values),
            "items": {"enum": sorted(values)}}


def canvas_project_map_specs():
    revision = {"type": "string", "pattern": "^[a-f0-9]{32}$"}
    number = {"type": "integer", "minimum": 0, "maximum": 255}
    settings = {
        "focus": {"type": ["integer", "null"], "minimum": 0, "maximum": 255},
        "hidden_nodes": _kinds(NODE_KINDS),
        "hidden_links": _kinds(LINK_KINDS),
        "hops": {"type": "integer", "minimum": 0, "maximum": 8},
        "limit": {"type": "integer", "minimum": 1, "maximum": 256},
        "offset": {"type": "integer", "minimum": 0, "maximum": 2147483647},
        "depth": {"enum": ["distance", "connectivity"]},
        "display": {"enum": ["auto", "show", "hide"]},
    }
    return (
        ActionSpec(kind="canvas.inspect_project_map", competence="canvas", adapter_key="canvas_project_map",
            title=QCoreApplication.translate("AgentCanvasMap", "Прочитать карту на холсте"),
            summary="Inspect a filtered neighbourhood. Node numbers belong to this revision. "
                    "If index_state is building, read again after publication. "
                    "On-screen numbers are in viewport, null while rendering. Links are [from, kind, to, "
                    "reason, zero-based timeline index or null]. A cv_binding is the CV of one frame: elements "
                    "counts its boxes, states says how many are in each state. For a method, class or dataset "
                    "frames counts where it is used, focus it to list them. "
                    "No pixels, paths, labels or CV parameters.",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False}),
        ActionSpec(kind="canvas.inspect_frame_placements", competence="canvas", adapter_key="canvas_project_map",
            title=QCoreApplication.translate("AgentCanvasMap", "Прочитать вхождения кадра"),
            summary="Read only the occurrences of a visible frame number in [start, stop). "
                    "Use next_start to request the next page, zero-based indices.",
            input_schema={"type": "object", "additionalProperties": False,
                          "required": ["expected_revision", "frame"],
                          "properties": {"expected_revision": revision, "frame": number,
                                         "start": {"type": "integer", "minimum": 0},
                                         "stop": {"type": "integer", "minimum": 0},
                                         "limit": {"type": "integer", "minimum": 1, "maximum": 128}}}),
        ActionSpec(kind="canvas.set_track_membership", competence="canvas", adapter_key="canvas_project_map",
            title=QCoreApplication.translate("AgentCanvasMap", "Изменить подтверждение элемента трека"),
            summary="Confirm an exact observation and matching element on the same frame, or remove "
                    "its confirmed membership. Use node numbers from inspect_project_map this turn. "
                    "One undoable project edit. Never infer identity from overlapping boxes.",
            risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
            input_schema={"type": "object", "additionalProperties": False,
                          "required": ["expected_revision", "observation", "operation"],
                          "properties": {"expected_revision": revision, "observation": number,
                                         "operation": {"enum": ["confirm", "remove"]}, "element": number},
                          "if": {"properties": {"operation": {"const": "confirm"}}},
                          "then": {"required": ["element"]}, "else": {"not": {"required": ["element"]}}}),
        ActionSpec(kind="canvas.present_project_map", competence="canvas", adapter_key="canvas_project_map",
            title=QCoreApplication.translate("AgentCanvasMap", "Изменить вид карты на холсте"),
            summary="Temporarily change only the map view. First inspect_project_map this turn. "
                    "Focus by zero-based node number, null follows Canvas. No seek, selection or project edit. "
                    "Use next_offset for another page of the focus or zero for the first. "
                    "Use display=show to present at the current zoom.",
            risk_level=ActionRiskLevel.LOW, permission_required=True,
            input_schema={"type": "object", "additionalProperties": False,
                          "required": ["expected_revision"], "minProperties": 2,
                          "properties": {"expected_revision": revision, **settings}}),
    )


def _snapshot(owner):
    scene = owner.scene()
    ids = {row.node.ref: i for i, row in enumerate(scene.nodes)}
    nodes = []
    for row in scene.nodes:
        key = row.node.ref
        node = {"kind": key.kind, "hops": row.hops, "depth": round(row.depth, 3)}
        if row.node.state:
            node["state"] = row.node.state
        if row.node.observation:
            node["origin"] = row.node.observation.origin
            node["tracking"] = row.node.observation.tracking_state
        if row.node.entry is not None:
            node["entry"] = row.node.entry
        if row.node.members:
            node["elements"] = row.node.members
        if row.node.frames:
            node["frames"] = row.node.frames
        if key.kind == "cv_binding":
            node["states"] = owner.cv_states(key)
        if (key.kind in {"element", "feature", "method", "clip", "clip_group", "dataset",
                         "class", "sample", "annotation", "track", "dataset_version", "training_run",
                         "trained_model"} and re.fullmatch(r"[\w.:-]{1,160}", key.id)):
            node["id"] = key.id
        nodes.append(node)
    view = owner.view
    viewport = owner.viewport
    return {"revision": owner.revision, "focus": ids.get(scene.focus), "current": ids.get(owner.current),
            "following": view.focus is None, "presenting": owner.presenting,
            "index_state": owner.index_state, "offset": view.offset, "next_offset": scene.next_offset,
            "nodes": nodes, "truncated": scene.truncated, "issues": list(scene.issues),
            "viewport": None if viewport is None else [number for key, number in ids.items() if key in viewport],
            "links": [[ids[link.source], link.kind, ids[link.target], link.reason,
                       link.index if link.index >= 0 else None] for link in scene.links],
            "membership_revisions": [{"link": i, "import": link.revisions[0],
                                      "receipt_annotation": link.revisions[1], "frozen_annotation": link.revisions[2]}
                                     for i, link in enumerate(scene.links) if link.revisions],
            "hidden_nodes": sorted(view.hidden_nodes), "hidden_links": sorted(view.hidden_links),
            "limit": view.limit, "hops": view.hops, "depth": view.depth, "display": view.display}


class CanvasMapAgentAdapter(PlatformActionPreviewOwner):
    key = "canvas_project_map"
    competence = "canvas"

    def __init__(self, owner):
        self.owner = owner
        self._init_action_previews()
        self._map_previews: dict[str, tuple[str, Proposal]] = {}

    def release_overlays(self, *, origin):
        self.owner.release(origin)

    def _arguments(self, request, spec):
        if not Draft202012Validator(spec.input_schema).is_valid(request.input_payload):
            raise ValueError("Invalid map request")
        patch = dict(request.input_payload)
        expected = patch.pop("expected_revision")
        if expected != self.owner.revision or self.owner.index_state != "ready":
            raise ValueError("Stale map")
        return patch, expected

    def _membership_refs(self, patch):
        nodes = self.owner.scene().nodes
        observation = nodes[patch["observation"]].node.ref
        element = nodes[patch["element"]].node.ref if patch["operation"] == "confirm" else None
        return observation, element

    def _membership(self, request, spec):
        patch, expected = self._arguments(request, spec)
        observation, element = self._membership_refs(patch)
        target = self.owner.plan_membership(observation, element, expected)
        return observation, element, expected, target

    def _plan(self, request, spec):
        patch, expected = self._arguments(request, spec)
        origin = request.context.metadata.get("agent_workspace_origin") if request.context else None
        if not isinstance(origin, str) or not origin:
            raise ValueError("Missing presentation origin")
        if patch.keys() & {"hidden_nodes", "hidden_links", "focus", "limit", "hops"}:
            patch.setdefault("offset", 0)
        if patch.get("focus") is not None:
            number = patch["focus"]
            patch["focus"] = self.owner.scene().nodes[number].node.ref
        for key in ("hidden_nodes", "hidden_links"):
            if key in patch:
                patch[key] = frozenset(patch[key])
        view = replace(self.owner.view, **patch)
        scene = self.owner.preview(view, expected)
        return view, expected, origin, scene

    def _preview_scope(self, request, spec):
        if spec.kind == "canvas.set_track_membership":
            *_, target = self._membership(request, spec)
            return {"revision": self.owner.revision, "track_revision": target.revision,
                    "element_uuid": target.element_uuid}
        return {"revision": self.owner.revision}

    def preview(self, request, spec):
        result = super().preview(request, spec)
        if spec.kind != "canvas.set_track_membership" or result.status != ActionStatus.PREVIEW:
            return result
        # Publish only after both scope checks. The one-use token stays in the adapter.
        origin = request.context.metadata.get("agent_workspace_origin") if request.context else None
        if isinstance(origin, str) and origin:
            observation, element = self._membership_refs(request.input_payload)
            proposal = Proposal("membership", observation, element, request.input_payload["expected_revision"])
            self._map_previews[result.preview_token] = (origin, proposal)
            self.owner.propose(origin, proposal)
        return result

    def discard_preview_token(self, token):
        super().discard_preview_token(token)
        preview = self._map_previews.pop(token, None)
        if preview is not None:
            self.owner.retract(*preview)

    def _preview_action(self, request, spec):
        if spec.risk_level == ActionRiskLevel.READ_ONLY:
            return self._apply_action(request, spec)
        if spec.kind == "canvas.set_track_membership":
            *_, target = self._membership(request, spec)
            return ActionResult(ActionStatus.PREVIEW, spec.kind, self.competence,
                                preview_payload={"operation": request.input_payload["operation"],
                                                 "element_id": target.element_id, "track_id": target.track_id,
                                                 "source_ordinal": target.source.source_frame_ordinal,
                                                 "track_revision": target.revision},
                                requires_confirmation=True)
        _, _, _, scene = self._plan(request, spec)
        return ActionResult(ActionStatus.PREVIEW, spec.kind, self.competence,
                            preview_payload={"view": dict(request.input_payload),
                                             "nodes": len(scene.nodes), "links": len(scene.links)},
                            requires_confirmation=True)

    def _apply_action(self, request, spec):
        if spec.kind == "canvas.inspect_frame_placements":
            try:
                options, revision = self._arguments(request, spec)
                frame = self.owner.scene().nodes[options.pop("frame")].node.ref
                page = self.owner.placements(frame, revision, **options)
            except (ValueError, IndexError, TypeError):
                return self._preview_error(spec, "agent.map.invalid_placement_page")
            return ActionResult(ActionStatus.APPLIED, spec.kind, self.competence, output_payload={
                "indices": list(page.indices), "next_start": page.next_start, "revision": revision})
        if spec.kind == "canvas.set_track_membership":
            observation, element, expected, _ = self._membership(request, spec)
            try:
                revision = self.owner.set_membership(observation, element, expected)
            except (LookupError, ValueError):
                return self._preview_error(spec, "agent.map.membership_conflict")
            return ActionResult(ActionStatus.APPLIED, spec.kind, self.competence,
                                output_payload={"track_revision": revision, "operation": request.input_payload["operation"]})
        if spec.kind == "canvas.present_project_map":
            view, expected, origin, _ = self._plan(request, spec)
            self.owner.present(view, expected, origin=origin)
        return ActionResult(ActionStatus.APPLIED, spec.kind, self.competence,
                            output_payload=_snapshot(self.owner))
