"""Reviewed Canvas feature commands; Selector remains the state and history owner."""

from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import uuid

from jsonschema import Draft202012Validator
from PySide6.QtGui import QImage

from screen_selector.selector.application.authoring.availability import canvas_source_affinity
from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.application.canvas_object_inventory import feature_data, object_facts, resolve_object
from screen_selector.selector.application.element_commands import ElementCommandError
from screen_selector.selector.application.mode_feature_profiles import feature_profile_for_owner
from screen_selector.selector.application.selector_mode import SelectorCapability
from screen_selector.selector.domain.feature_geometry import target_offset
from screen_selector.selector.domain.feature_sampling import sample_pixel_color, summarize_grid, summarize_region
from screen_selector.selector.domain.features import FeatureGeometry, FeatureKind, FeaturePoint, ImagePrimitiveFeature
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from screen_selector.selector.persistence.serialization.features import feature_assets_from_feature
from utils.qt_threading import require_qt_gui_thread
from screph_process.messages import QT_TRANSLATE_NOOP


FEATURE_INPUT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["image_id", "expected_revision", "kind", "name"],
    "properties": {
        "image_id": {"type": "string", "pattern": "^canvas-frame-[a-f0-9]{32}$"},
        "expected_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
        "kind": {"enum": ["pixel", "region", "region_grid", "pattern"]},
        "name": {"type": "string", "minLength": 1, "maxLength": 160},
        "description": {"type": "string", "maxLength": 1000},
        "point": {"type": "object", "additionalProperties": False,
                  "required": ["x", "y"], "properties": {"x": {"type": "integer", "minimum": 0}, "y": {"type": "integer", "minimum": 0}}},
        "box": {"type": "array", "minItems": 4, "maxItems": 4, "items": {"type": "integer"}},
        "target_point": {"type": "object", "additionalProperties": False,
                         "required": ["x", "y"], "properties": {"x": {"type": "integer", "minimum": 0}, "y": {"type": "integer", "minimum": 0}}},
        "rows": {"type": "integer", "minimum": 1, "maximum": 16},
        "columns": {"type": "integer", "minimum": 1, "maximum": 16},
    },
    "oneOf": [
        {"properties": {"kind": {"const": "pixel"}}, "required": ["point"], "not": {"required": ["box"]}},
        {"properties": {"kind": {"enum": ["region", "region_grid", "pattern"]}}, "required": ["box"], "not": {"required": ["point"]}},
    ],
}
UPDATE_INPUT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["feature_id", "expected_revision"],
    "properties": {
        "feature_id": {"type": "string", "minLength": 1, "maxLength": 100},
        "expected_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
        "name": {"type": "string", "minLength": 1, "maxLength": 160},
        "description": {"type": "string", "maxLength": 1000},
        "target_point": {"type": "object", "additionalProperties": False,
                         "required": ["x", "y"], "properties": {"x": {"type": "integer", "minimum": 0}, "y": {"type": "integer", "minimum": 0}}},
    },
    "anyOf": [{"required": ["name"]}, {"required": ["description"]}, {"required": ["target_point"]}],
}


REFRESH_INPUT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["feature_id", "expected_revision", "image_id"],
    "properties": {
        "feature_id": UPDATE_INPUT_SCHEMA["properties"]["feature_id"],
        "expected_revision": UPDATE_INPUT_SCHEMA["properties"]["expected_revision"],
        "image_id": FEATURE_INPUT_SCHEMA["properties"]["image_id"],
    },
}


@dataclass(frozen=True)
class _Plan:
    kind: str
    arguments: str
    revision: object
    frame_ref: dict | None
    expected: dict
    project_path: str = ""


class CanvasFeatureCommandService:
    def __init__(self, canvas, *, frames, element_commands):
        self.canvas = canvas
        self.frames = frames
        self.element_commands = element_commands
        self._prepared: OrderedDict[str, _Plan] = OrderedDict()

    def describe(self):
        self._gui()
        profile = feature_profile_for_owner(self.canvas.main_window_logic, context="AgentCanvasFeatures.describe")
        return {"kinds": ["pixel", "region", "region_grid", "pattern"],
                "coordinates": "original source pixels, top-left origin",
                "mode": profile.mode.value, "allowed_kinds": list(profile.allowed_feature_kinds),
                "can_edit": profile.allows(SelectorCapability.FEATURE_EDIT),
                "pattern_asset": "saved as a real crop in the project artifact store; a saved project is required"}

    def inspect(self, arguments, *, assets=False):
        self._gui()
        if set(arguments) - {"offset", "expected_revision"}:
            raise ElementCommandError("invalid_arguments", "Unexpected feature inspection arguments.")
        offset = arguments.get("offset", 0)
        if type(offset) is not int or offset < 0:
            raise ElementCommandError("invalid_arguments", "Invalid offset.")
        revision = self.element_commands.capture_turn_revision().digest
        if offset and not arguments.get("expected_revision"):
            raise ElementCommandError("invalid_arguments", "Further pages require the first revision.")
        if arguments.get("expected_revision") and arguments["expected_revision"] != revision:
            raise ElementCommandError("stale_query", "The Canvas changed after inspection.")
        ids = sorted(self.canvas.features_cache)
        features = [self.canvas.features_cache[identity] for identity in ids[offset:offset + 50]]
        facts = object_facts(self.canvas, [("feature", feature) for feature in features])
        describe = self._asset_status if assets else self._description
        rows = [{**describe(feature), **fact} for feature, fact in zip(features, facts)]
        end = offset + len(rows)
        return {"revision": revision, "total_count": len(ids), "offset": offset,
                "features": rows, "next_offset": end if end < len(ids) else None,
                "units": "source_image_pixels"}

    def _asset_status(self, feature):
        # Expose only fixed slot names and flags. Imported metadata can include local paths.
        entries = feature_assets_from_feature(feature)
        assets = [{"slot": item["kind"], "referenced": bool(item.get("artifact_ref")),
                   "stale": bool(item.get("lifecycle", {}).get("stale"))} for item in entries]
        return {"id": feature.id, "display_id": feature.display_id, "kind": feature.kind.value,
                "affinity": canvas_source_affinity(self.canvas, feature), "assets": assets,
                "stale": any(item["stale"] for item in assets)}

    def _asset_project(self):
        path = str(getattr(self.canvas, "current_project_file_path", "") or "").strip()
        if not path or not Path(path).is_file():
            raise ElementCommandError("saved_project_required", "Save the project before writing feature assets.")
        save_profile = self.canvas.data_manager.current_save_profile_payload or {}
        if (save_profile.get("feature_output_profile") or {}).get("include_assets", True) is False:
            raise ElementCommandError("pattern_assets_disabled", "The save profile does not include feature assets.")
        return str(Path(path).resolve())

    def _refresh_target(self, identity, frame_ref):
        feature = self._editable(identity)
        status = self._asset_status(feature)
        if not feature.geometry or not status["assets"] or feature.kind == FeatureKind.PIXEL:
            raise ElementCommandError("invalid_arguments", "Choose an existing feature with bitmap assets.")
        address = feature.properties.get("geometry_source_frame_ref")
        if address and address != getattr(self.canvas.image_source, "frame_ref", ""):
            raise ElementCommandError("geometry_source_stale", "Select the exact authored frame.")
        box = feature.geometry.geometry_v1.bounds.to_bbox_payload()
        if (min(box["x"], box["y"]) < 0 or min(box["w"], box["h"]) <= 0 or
                box["x"] + box["w"] > frame_ref["width"] or box["y"] + box["h"] > frame_ref["height"]):
            raise ElementCommandError("invalid_geometry", "The feature must fit entirely inside the source.")
        return feature, {**status, "geometry": box, "image_id": frame_ref["id"]}

    def prepare(self, kind, arguments):
        self._gui()
        schema = {"create": FEATURE_INPUT_SCHEMA, "refresh": REFRESH_INPUT_SCHEMA, "update": UPDATE_INPUT_SCHEMA}[kind]
        self._validate(arguments, schema)
        if self.canvas._project_mutation_gateway() is None:
            raise ElementCommandError("history_unavailable", "Project history is unavailable.")
        revision = self.element_commands.capture_turn_revision()
        if revision.digest != arguments["expected_revision"]:
            raise ElementCommandError("stale_query", "Inspect Canvas objects again before editing.")
        frame_ref = None
        project_path = ""
        if kind == "refresh":
            project_path = self._asset_project()
            frame_ref = self.frames.reference(arguments["image_id"])
            self._frame_image(frame_ref)
            _, expected = self._refresh_target(arguments["feature_id"], frame_ref)
        elif kind == "create":
            frame_ref = self.frames.reference(arguments["image_id"])
            self.frames.source.require_current(frame_ref["source"])
            candidate = self._candidate(arguments, frame_ref)
            expected = self._description(candidate)
            expected["image_id"] = frame_ref["id"]
            if candidate.kind == FeatureKind.PATTERN:
                expected["will_save_crop"] = True
                project_path = self._asset_project()
        else:
            feature = self._editable(arguments["feature_id"])
            expected = self._description(feature)
            if "target_point" in arguments:
                if feature.geometry is None:
                    raise ElementCommandError("invalid_arguments", "A target point requires region geometry.")
                self._inside_box(arguments["target_point"], feature.geometry.geometry_v1.bounds.to_bbox_payload())
            expected["requested_changes"] = {key: deepcopy(value) for key, value in arguments.items()
                                           if key not in {"expected_revision", "feature_id"}}
        encoded = self._encode(arguments)
        token = uuid.uuid4().hex
        self._prepared[token] = _Plan(kind, encoded, revision, deepcopy(frame_ref), expected, project_path)
        while len(self._prepared) > 8:
            self._prepared.popitem(last=False)
        return token, {"operation": kind, "arguments": deepcopy(arguments), "feature": expected,
                       "undo_available": True}

    def apply(self, token, kind, arguments):
        self._gui()
        plan = self._prepared.pop(token, None)
        if plan is None:
            raise ElementCommandError("preview_expired", "Prepare the feature action again.")
        if kind != plan.kind or self._encode(arguments) != plan.arguments:
            raise ElementCommandError("preview_mismatch", "Feature action differs from its preview.")
        self.element_commands.require_turn_revision(plan.revision)
        if self.canvas._project_mutation_gateway() is None:
            raise ElementCommandError("history_unavailable", "Project history is unavailable.")
        if kind in {"create", "refresh"}:
            frame_ref = self.frames.reference(arguments["image_id"])
            if frame_ref != plan.frame_ref:
                raise ElementCommandError("source_unavailable", "The attached image changed.")
            if plan.project_path and self._asset_project() != plan.project_path:
                raise ElementCommandError("stale_query", "The saved project changed since feature preview.")
            if kind == "refresh":
                feature, status = self._refresh_target(arguments["feature_id"], frame_ref)
                if status != plan.expected:
                    raise ElementCommandError("preview_mismatch", "The reviewed feature assets changed.")
                self.canvas.data_manager.write_reviewed_feature_assets(
                    feature, source_image=self._frame_image(frame_ref), source_rgba_sha256=frame_ref["sha256"],
                    create=False,
                )
                return {**self._asset_status(feature), "undo_available": True, "requires_save": True}
            feature = self._candidate(arguments, frame_ref)
            expected_fields = {k: v for k, v in plan.expected.items() if k not in {"id", "image_id", "will_save_crop"}}
            if {k: v for k, v in self._description(feature).items() if k != "id"} != expected_fields:
                raise ElementCommandError("preview_mismatch", "Feature sampling changed since preview.")
            if feature.kind == FeatureKind.PATTERN:
                source_image = self._frame_image(frame_ref)
                self.canvas.data_manager.write_reviewed_feature_assets(
                    feature, source_image=source_image, source_rgba_sha256=frame_ref["sha256"], create=True,
                )
                actual = self.canvas.features_cache.get(feature.id)
                if actual is None or not actual.asset_ref or not actual.asset_meta.get("crop"):
                    raise ElementCommandError("owner_rejected", "Selector did not save the reviewed template crop.")
            else:
                with self.canvas.canonical_markup_apply_transaction(label=QT_TRANSLATE_NOOP(
                    "HistoryEntry",
                    "Создать признак агентом",
                )):
                    self.canvas._add_feature_without_history(feature, select=False)
                    actual = self.canvas.features_cache.get(feature.id)
                    if (actual is None or
                            {k: v for k, v in self._description(actual).items() if k != "id"} != expected_fields):
                        raise ElementCommandError("owner_rejected", "Selector did not create the reviewed feature.")
                    self.canvas.mark_canonical_markup_dirty()
            return {"created_ids": [feature.id], "count": 1, "undo_available": True,
                    "pattern_asset_saved": feature.kind == FeatureKind.PATTERN}
        feature = self._editable(arguments["feature_id"])
        replacement = deepcopy(feature)
        if "name" in arguments:
            replacement.name = arguments["name"].strip()
            if not replacement.name:
                raise ElementCommandError("invalid_name", "Feature name must not be blank.")
        if "description" in arguments:
            replacement.description_human = arguments["description"].strip()
        if "target_point" in arguments:
            self._inside_box(arguments["target_point"], replacement.geometry.geometry_v1.bounds.to_bbox_payload())
            replacement.target_point = FeaturePoint(**arguments["target_point"])
            replacement.target_offset = target_offset(replacement.geometry, replacement.target_point)
            replacement.mark_assets_stale("target_changed")
        with self.canvas.canonical_markup_apply_transaction(label=QT_TRANSLATE_NOOP(
            "HistoryEntry",
            "Изменить признак агентом",
        )):
            self.canvas._update_feature_without_history(replacement, select=False)
            actual = self.canvas.features_cache.get(replacement.id)
            if (actual is None or actual.name != replacement.name or
                    actual.description_human != replacement.description_human or
                    actual.target_point != replacement.target_point or
                    actual.target_offset != replacement.target_offset):
                raise ElementCommandError("owner_rejected", "Selector did not apply the reviewed feature edit.")
            self.canvas.mark_canonical_markup_dirty()
        return {"feature_id": replacement.id, "updated_fields": sorted(set(arguments) - {"feature_id", "expected_revision"}),
                "undo_available": True}

    def discard(self, token):
        self._prepared.pop(token, None)

    def _candidate(self, arguments, frame_ref):
        profile = feature_profile_for_owner(self.canvas.main_window_logic, context="AgentCanvasFeatures.create")
        kind = FeatureKind(arguments["kind"])
        if not profile.allows_feature_kind(kind.value):
            raise ElementCommandError("capability_denied", "The active Selector mode cannot author this feature kind.")
        image = self._frame_image(frame_ref)
        common = {"kind": kind, "name": arguments["name"].strip(),
                  "description_human": arguments.get("description", "").strip(),
                  "source": {"image_id": frame_ref["id"], "source_sha256": frame_ref["sha256"]}}
        if not common["name"]:
            raise ElementCommandError("invalid_name", "Feature name must not be blank.")
        if kind == FeatureKind.PIXEL:
            point = self._point(arguments["point"], image.width(), image.height())
            feature = ImagePrimitiveFeature(**common, point=point,
                                            color=sample_pixel_color(image, point))
        else:
            x, y, w, h = arguments["box"]
            if min(x, y) < 0 or min(w, h) < 2 or x + w > image.width() or y + h > image.height():
                raise ElementCommandError("invalid_geometry", "Feature box must fit the attached source and span two pixels.")
            geometry = FeatureGeometry(type="rect", bbox={"x": x, "y": y, "w": w, "h": h},
                                       source_size=(image.width(), image.height()),
                                       source_revision=self.canvas.geometry_source_revision_token())
            target_data = arguments.get("target_point")
            if target_data is not None:
                self._inside_box(target_data, geometry.bbox)
            target = FeaturePoint(**target_data) if target_data else (geometry.center if kind == FeatureKind.PATTERN else None)
            feature = ImagePrimitiveFeature(**common, geometry=geometry,
                                            summary=summarize_region(image, geometry),
                                            target_point=target, target_offset=target_offset(geometry, target))
            if kind == FeatureKind.REGION_GRID:
                rows, columns = arguments.get("rows", 3), arguments.get("columns", 3)
                if rows * columns > 100:
                    raise ElementCommandError("invalid_arguments", "Feature grid supports at most 100 cells.")
                feature.grid = summarize_grid(image, geometry, rows=rows, cols=columns)
            elif kind == FeatureKind.PATTERN:
                feature.pattern = {"similarity": 0.8, "exact": False,
                                   "resize_factor": 1.0, "has_mask": False}
        feature.properties.update(source_properties(self.canvas))
        feature.properties["geometry_source_revision"] = self.canvas.geometry_source_revision_token()
        feature.properties["geometry_coordinate_space"] = "screenshot_raw_px"
        return feature

    def _frame_image(self, frame_ref):
        self.frames.source.require_current(frame_ref["source"])
        frozen = self.frames.source.freeze()
        if (frozen.width != frame_ref["width"] or frozen.height != frame_ref["height"]
                or sha256(frozen.rgba).hexdigest() != frame_ref["sha256"]):
            raise ElementCommandError("source_unavailable", "The image pixels no longer match the attachment.")
        return QImage(frozen.rgba, frozen.width, frozen.height, frozen.width * 4,
                      QImage.Format.Format_RGBA8888).copy()

    def _editable(self, identity):
        feature = self.canvas.features_cache[resolve_object(self.canvas, "feature", identity)]
        profile = feature_profile_for_owner(self.canvas.main_window_logic, context="AgentCanvasFeatures.update")
        if not profile.allows(SelectorCapability.FEATURE_EDIT):
            raise ElementCommandError("capability_denied", "The active Selector mode cannot edit features.")
        if (SelectionSubjectKind.FEATURE, identity) in self.canvas.locked_canvas_objects:
            raise ElementCommandError("objects_locked", "Unlock the feature before editing.")
        if canvas_source_affinity(self.canvas, feature) != "current":
            raise ElementCommandError("geometry_source_stale", "Feature belongs to another source frame.")
        return feature

    @staticmethod
    def _description(feature):
        def point(value):
            return {"x": value.x, "y": value.y} if value is not None else None
        return {"id": feature.id, "kind": feature.kind.value, "name": feature.name,
                "description": feature.description_human[:1000], "point": point(feature.point),
                "target_point": point(feature.target_point), "geometry": (
                    feature.geometry.geometry_v1.bounds.to_bbox_payload() if feature.geometry else None),
                **feature_data(feature), "owner_element_id": feature.owner_element_id or ""}

    @staticmethod
    def _point(payload, width, height):
        if payload["x"] >= width or payload["y"] >= height:
            raise ElementCommandError("invalid_geometry", "Point is outside the attached source.")
        return FeaturePoint(**payload)

    @staticmethod
    def _inside_box(payload, box):
        if not (box["x"] <= payload["x"] < box["x"] + box["w"] and
                box["y"] <= payload["y"] < box["y"] + box["h"]):
            raise ElementCommandError("invalid_geometry", "Target point must be inside feature geometry.")

    @staticmethod
    def _validate(arguments, schema):
        if not Draft202012Validator(schema).is_valid(arguments):
            raise ElementCommandError("invalid_arguments", "Invalid feature arguments.")

    @staticmethod
    def _encode(arguments):
        try:
            return json.dumps(arguments, sort_keys=True, allow_nan=False, separators=(",", ":"))
        except (TypeError, ValueError) as exc:
            raise ElementCommandError("invalid_arguments", "Invalid feature arguments.") from exc

    @staticmethod
    def _gui():
        if not require_qt_gui_thread("canvas.agent_features"):
            raise ElementCommandError("owner_thread", "Feature commands require the Selector GUI owner.")
