"""Reviewed, source-bound region batches through the canonical Canvas owner."""

from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
import json
import uuid

from jsonschema import Draft202012Validator

from screen_selector.cv.markup_types import active_markup_type_catalog_for_owner, quick_create_markup_type_ref, resolve_markup_type_ref
from screen_selector.selector.application.creation_tools import CreationSpec, learning_handoff_properties_for_creation_mode
from screen_selector.selector.application.element_commands import ElementCommandError
from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.domain.geometry import GeometryBounds, GeometryKind, GeometryV1
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_area import mark_as_selection_area
from screen_selector.selector.persistence.serializers import screen_element_from_dict, screen_element_to_dict
from utils.qt_threading import require_qt_gui_thread


from .region_proposal_schema import MAX_REGIONS, REGIONS_SCHEMA


class MarkupTypeUnavailable(ValueError):
    """A region's markup type is not in the catalog of the current program mode."""

    def __init__(self, message, catalog):
        super().__init__(message)
        self.catalog_id = catalog.catalog_id
        self.type_ids = tuple(catalog.type_ids)


@dataclass(frozen=True)
class _PreparedRegions:
    frame_ref: dict
    revision: object
    arguments: str
    elements: tuple[dict, ...]


class CanvasRegionProposalService:
    def __init__(self, canvas, *, source, element_commands):
        self.canvas = canvas
        self.source = source
        self.element_commands = element_commands
        self._prepared = OrderedDict()

    def describe(self):
        self._require_gui()
        catalog = active_markup_type_catalog_for_owner(self.canvas.main_window_logic)
        return {
            "purposes": ["element", "selection_area", "dataset_area"],
            "shapes": ["rect", "ellipse", "polygon"],
            "markup_catalog": catalog.to_dict(),
            "description": "Write what each region is and what it is for in description; "
                           "markup_type is only a structural kind (default REGION for elements).",
            "coordinates": "original source pixels, top-left origin",
            "limit": MAX_REGIONS,
            "dataset_behavior": "dataset_area marks a region for explicit Learning import; it does not add a sample or approve labels.",
        }

    def prepare(self, frame_ref, regions):
        self._require_gui()
        if self.canvas._project_mutation_gateway() is None:
            raise ElementCommandError("history_unavailable", "Project history is unavailable.")
        self.source.require_current(frame_ref["source"])
        # JSON is both the immutable request comparison and the finite-number gate.
        arguments = json.dumps(regions, sort_keys=True, allow_nan=False, separators=(",", ":"))
        if not Draft202012Validator(REGIONS_SCHEMA).is_valid(regions):
            raise ElementCommandError("invalid_arguments", "Invalid region batch.")
        revision = self.element_commands.capture_turn_revision()
        elements = tuple(self._element(row, frame_ref) for row in regions)
        token = uuid.uuid4().hex
        self._prepared[token] = _PreparedRegions(deepcopy(frame_ref), revision, arguments, elements)
        while len(self._prepared) > 8:
            self._prepared.popitem(last=False)
        return token, {"count": len(elements), "image_id": frame_ref["id"],
            "source": deepcopy(frame_ref["source"]), "source_size": [frame_ref["width"], frame_ref["height"]],
            "regions": [{"candidate_id": row["uuid_val"], "name": row["name"], "geometry": row["geometry"],
                         "properties": deepcopy(row["properties"])} for row in elements],
            "undo_available": True, "dataset_imported": False}

    def apply(self, token, image_id, regions):
        self._require_gui()
        plan = self._prepared.pop(token, None)
        if plan is None:
            raise ElementCommandError("preview_expired", "Prepare the region batch again.")
        if image_id != plan.frame_ref["id"] or plan.arguments != json.dumps(regions, sort_keys=True, allow_nan=False, separators=(",", ":")):
            raise ElementCommandError("preview_mismatch", "The region batch changed after review.")
        self.source.require_current(plan.frame_ref["source"])
        self.element_commands.require_turn_revision(plan.revision)
        if self.canvas._project_mutation_gateway() is None:
            raise ElementCommandError("history_unavailable", "Project history is unavailable.")
        created = []
        with self.canvas.canonical_markup_apply_transaction():
            for row in plan.elements:
                created.append(self.canvas.create_element(screen_element_from_dict(deepcopy(row)), skip_signal=True))
            for identity, expected in zip(created, plan.elements):
                element = self.canvas.elements_cache.get(identity)
                actual = screen_element_to_dict(element) if element is not None else {}
                if (any(actual.get(key) != expected.get(key) for key in ("uuid_val", "name", "geometry", "element_type", "type_namespace", "type_catalog_id", "type_id"))
                    or any(actual.get("properties", {}).get(key) != value for key, value in expected["properties"].items())):
                    raise ElementCommandError("owner_rejected", "Created geometry or type did not match the reviewed batch.")
            self.canvas.mark_canonical_markup_dirty()
        return {"created_ids": created, "count": len(plan.elements),
                "image_id": image_id, "undo_available": True, "dataset_imported": False}

    def discard(self, token):
        self._prepared.pop(token, None)

    @staticmethod
    def _markup_type(catalog, type_value):
        try:
            return resolve_markup_type_ref(catalog_id=catalog.catalog_id, type_value=type_value)
        except ValueError as exc:
            raise MarkupTypeUnavailable(str(exc), catalog) from exc

    def _element(self, row, frame):
        spec = CreationSpec(row["purpose"], row["shape"])
        catalog = active_markup_type_catalog_for_owner(self.canvas.main_window_logic)
        purpose = "selection_area" if spec.purpose == "selection_area" else "element"
        type_value = str(row.get("markup_type") or "")
        if purpose == "selection_area":
            structural_type = quick_create_markup_type_ref(catalog_id=catalog.catalog_id, purpose=purpose)
            if type_value and self._markup_type(catalog, type_value).type_id != structural_type.type_id:
                raise ElementCommandError("invalid_arguments", "Selection areas require the structural area type.")
            markup_type = structural_type
        else:
            if not type_value and "REGION" not in catalog.type_ids:
                raise MarkupTypeUnavailable(f"markup_type is required for the {catalog.catalog_id} catalog.",
                                            catalog)
            markup_type = self._markup_type(catalog, type_value or "REGION")
        width, height = frame["width"], frame["height"]
        common = dict(source_size=(width, height), source_revision=self.canvas.geometry_source_revision_token())
        if row["shape"] == "polygon":
            geometry = GeometryV1(GeometryKind.POLYGON, points=tuple(tuple(p) for p in row["points"]), **common)
        else:
            geometry = GeometryV1(GeometryKind(row["shape"]), box=GeometryBounds.from_xywh(*row["box"]), **common)
        bounds = geometry.bounds
        if bounds.left < 0 or bounds.top < 0 or bounds.right > width or bounds.bottom > height or min(bounds.width, bounds.height) < 1:
            raise ElementCommandError("invalid_geometry", "Regions must fit inside the original source image and span at least one pixel.")
        props = learning_handoff_properties_for_creation_mode(spec.mode)
        props.update(source_properties(self.canvas))
        props.update(markup_type.to_dict())
        props["agent_region"] = {
            "schema": "screph.agent-region.v1", "purpose": row["purpose"],
            "class_label": row.get("class_label", ""), "source": deepcopy(frame["source"]),
            "source_sha256": frame["sha256"], "image_id": frame["id"], "review_state": "candidate",
        }
        element = ScreenElement(0, 0, 1, 1,
            name=row["name"], description_human=row.get("description", ""),
            element_type=markup_type.legacy_element_type,
            type_namespace=markup_type.type_namespace, type_catalog_id=markup_type.type_catalog_id,
            type_id=markup_type.type_id, properties=props)
        element.geometry_v1 = geometry
        if purpose == "selection_area":
            mark_as_selection_area(element)
        return screen_element_to_dict(element)

    @staticmethod
    def _require_gui():
        if not require_qt_gui_thread("canvas.region_proposals"):
            raise RuntimeError("Region proposals require the GUI owner.")
