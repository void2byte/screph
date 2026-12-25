"""Move authored markup onto another image: an edited frame or another frame.

One mechanism serves two callers. The image editor maps the objects of the
shown frame through its recipe onto the derived frame. The frame transfer
(``markup_frame_transfer``) moves a chosen set of objects onto another
existing frame by a whole-pixel offset.

The plan is pure data made from the current objects. The apply step runs
while the target image is shown on Canvas, binds the moved objects to it and
records the whole move as one project-history entry, so a single Undo returns
every object, its CV intent and its feature data to the original image.
Objects keep their IDs: only geometry and source binding change.
"""

from __future__ import annotations

from copy import copy, deepcopy
from dataclasses import dataclass, field, replace
import math

from PySide6.QtCore import QCoreApplication

from screen_selector.cv.deferred_binding import (
    PROPERTY_KEY as BINDING_KEY,
    binding_recipe_hash,
    validate_binding,
)
from screen_selector.selector.application.authoring.availability import source_affinity
from screen_selector.selector.application.authoring.cv_state import (
    PROPERTY_KEY as LIFECYCLE_KEY,
    validate_lifecycle,
)
from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.application.dataset_area_policy import is_dataset_area
from screen_selector.selector.domain.feature_geometry import target_offset
from screen_selector.selector.domain.features import (
    FeatureGeometry,
    FeaturePoint,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.geometry import GeometryV1
from screen_selector.selector.domain.image_edit import ImageEditRecipe
from screen_selector.selector.domain.image_edit_markup import (
    MarkupTransferDecision,
    Placement,
    Resolution,
    classify,
    map_geometry,
    resolve,
    result_size,
)
from screen_selector.selector.domain.selection_subject import SelectionSubject
from visual_authoring.geometry import GeometryBounds

TRANSFER_PROPERTY = "image_edit_transfer"
FRAME_TRANSFER_PROPERTY = "frame_markup_transfer"
STALE_REASON = "markup_transferred"

# What happened to the CV processing bound to a moved element.
CV_INTENT_NONE = "none"
CV_INTENT_REBOUND = "rebound"  # now names the target image; the result is stale
CV_INTENT_DERIVED = "derived_presentation"  # bound to a processed view: left as is
CV_INTENT_OTHER_SOURCE = "other_source"  # bound to an image other than its frame
CV_INTENT_NO_TARGET_REF = "target_without_source_ref"
CV_INTENT_INVALID = "invalid"


def comparable_token(value: object) -> str:
    token = str(value or "").strip()
    return token[7:] if token.lower().startswith("sha256:") else token


def _object_token(item) -> str:
    properties = getattr(item, "properties", None) or {}
    return comparable_token(
        properties.get("geometry_source_revision")
        or getattr(getattr(item, "geometry", None), "source_revision", "")
    )


def _geometry(item):
    if isinstance(item, ImagePrimitiveFeature):
        return item.geometry.geometry_v1 if item.geometry is not None else None
    return item.geometry_v1


def _name(item) -> str:
    return str(getattr(item, "name", "") or getattr(item, "id", ""))


class RecipeMap:
    """Exact image of a geometry in the result of an image-edit recipe."""

    def __init__(self, recipe: ImageEditRecipe, original_size: tuple[int, int]) -> None:
        self._recipe = recipe
        self._original = (int(original_size[0]), int(original_size[1]))
        self.size = result_size(recipe, self._original)

    def geometry(self, geometry: GeometryV1) -> GeometryV1:
        return map_geometry(self._recipe, geometry, self._original)


class OffsetMap:
    """Whole-pixel shift of a geometry onto an image of the given size."""

    def __init__(self, dx: int, dy: int, size: tuple[int, int]) -> None:
        self.dx, self.dy = int(dx), int(dy)
        self.size = (int(size[0]), int(size[1]))

    def geometry(self, geometry: GeometryV1) -> GeometryV1:
        if geometry.coordinate_space != "screenshot_raw_px":
            # An offset in image pixels says nothing about another space.
            raise ValueError(QCoreApplication.translate(
                "ImageEditMarkupTransfer", "координаты объекта заданы не в пикселях изображения"))
        return replace(geometry.translated(self.dx, self.dy), source_size=self.size)


def _pixel_rect(point: FeaturePoint) -> GeometryV1:
    return GeometryV1.rect(
        GeometryBounds(point.x, point.y, point.x + 1, point.y + 1),
        coordinate_space=point.space.value,
    )


def _map_pixel(mapper, point: FeaturePoint | None) -> tuple[int, int] | None:
    """Pixel that holds ``point`` after the map (its cell, not its corner)."""
    if point is None:
        return None
    bounds = mapper.geometry(_pixel_rect(point)).bounds
    return int(math.floor(bounds.left)), int(math.floor(bounds.top))


@dataclass(frozen=True)
class TransferItem:
    subject: SelectionSubject
    name: str
    mapped: object  # GeometryV1 on the target image
    placement: Placement  # without a visibility threshold
    visible: float
    geometry_revision: int
    source_token: str = ""  # the object's own source token when planned
    point: tuple[int, int] | None = None  # feature pixels on the target image
    target_point: tuple[int, int] | None = None
    point_only: bool = False  # a feature without geometry: ``mapped`` is its pixel

    def placement_for(self, decision: MarkupTransferDecision) -> Placement:
        if self.placement is Placement.PARTIAL and self.visible < decision.min_visible:
            return Placement.OUTSIDE
        return self.placement


@dataclass(frozen=True)
class ExcludedItem:
    subject: SelectionSubject
    name: str
    reason: str


@dataclass(frozen=True)
class MarkupTransferPlan:
    source_token: str
    from_frame_ref: str
    from_source_sha256: str
    result_size: tuple[int, int]
    items: tuple[TransferItem, ...] = ()
    excluded: tuple[ExcludedItem, ...] = ()
    # A move between existing frames names its target; an image edit leaves
    # it empty and is checked by "Canvas no longer shows the original image".
    target_frame_ref: str = ""
    provenance_key: str = TRANSFER_PROPERTY
    provenance: dict = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not self.items and not self.excluded

    def counts(self, decision: MarkupTransferDecision) -> dict[str, int]:
        result = {placement.value: 0 for placement in Placement}
        for item in self.items:
            result[item.placement_for(decision).value] += 1
        result["excluded"] = len(self.excluded)
        return result

    def needs_decision(self) -> bool:
        return any(item.placement is not Placement.INSIDE for item in self.items)


@dataclass
class MarkupTransferResult:
    moved: list[str] = field(default_factory=list)
    clipped: list[str] = field(default_factory=list)
    fitted: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    # Element ID -> one of the CV_INTENT_* values, for elements with a binding.
    cv_intents: dict[str, str] = field(default_factory=dict)

    @property
    def transferred(self) -> int:
        return len(self.moved) + len(self.clipped) + len(self.fitted)


def plan_markup_transfer(canvas, *, source_token: str, recipe: ImageEditRecipe | None = None,
                         original_size: tuple[int, int] | None = None, from_frame_ref: str = "",
                         from_source_sha256: str = "", subjects=None, mapper=None,
                         target_frame_ref: str = "", provenance_key: str = TRANSFER_PROPERTY,
                         provenance: dict | None = None) -> MarkupTransferPlan:
    """Read the markup to move and map it onto the target image.

    Without ``subjects`` the plan takes every object of the source image
    (``source_token`` or ``from_frame_ref``, the one affinity rule). With
    ``subjects`` it takes exactly those, wherever they are bound. ``mapper``
    replaces the recipe map (``geometry(GeometryV1)`` and ``size``).
    """
    token = comparable_token(source_token)
    frame_ref = str(from_frame_ref or "")
    if mapper is None:
        if recipe is None or original_size is None:
            raise ValueError("A recipe with the original size or a mapper is required")
        mapper = RecipeMap(recipe, original_size)
    size = (int(mapper.size[0]), int(mapper.size[1]))
    elements = getattr(canvas, "elements_cache", {})
    features = getattr(canvas, "features_cache", {})
    if subjects is None:
        candidates = [
            (make_subject(str(key)), item)
            for make_subject, store in ((SelectionSubject.element, elements),
                                        (SelectionSubject.feature, features))
            for key, item in store.items()
            if source_affinity(item, token, frame_ref) == "current"
        ]
    else:
        candidates = [
            (subject, (features if subject.kind.value == "feature" else elements).get(subject.id))
            for subject in subjects
        ]
    items, excluded = [], []
    document = getattr(canvas, "frame_document", None)
    for subject, item in candidates:
        if item is None:
            excluded.append(ExcludedItem(subject, subject.id, QCoreApplication.translate(
                "ImageEditMarkupTransfer", "объект больше не существует")))
            continue
        owner = elements.get(getattr(item, "owner_element_id", ""))
        if is_dataset_area(item) or (owner is not None and is_dataset_area(owner)):
            excluded.append(ExcludedItem(subject, _name(item), QCoreApplication.translate(
                "ImageEditMarkupTransfer", "область датасета — её меняет владелец датасета")))
            continue
        # The move itself re-binds the source, so only locks and the mode apply.
        reason = (document.reason((subject,), geometry=False, source_bound=False)
                  if document is not None else "")
        if reason:
            excluded.append(ExcludedItem(subject, _name(item), reason))
            continue
        try:
            geometry = _geometry(item)
            point = getattr(item, "point", None) if isinstance(item, ImagePrimitiveFeature) else None
            target = (getattr(item, "target_point", None)
                      if isinstance(item, ImagePrimitiveFeature) else None)
            if geometry is None and point is None:
                raise ValueError(QCoreApplication.translate(
                    "ImageEditMarkupTransfer", "у объекта нет геометрии"))
            point_only = geometry is None
            mapped = mapper.geometry(_pixel_rect(point) if point_only else geometry)
            mapped_point, mapped_target = _map_pixel(mapper, point), _map_pixel(mapper, target)
        except (TypeError, ValueError, OverflowError) as exc:
            excluded.append(ExcludedItem(subject, _name(item), str(exc)))
            continue
        placement, visible = classify(mapped, size)
        items.append(TransferItem(
            subject, _name(item), mapped, placement, visible,
            0 if point_only else int(geometry.geometry_revision),
            _object_token(item), mapped_point, mapped_target, point_only))
    return MarkupTransferPlan(token, frame_ref, str(from_source_sha256 or ""), size,
                              tuple(items), tuple(excluded), str(target_frame_ref or ""),
                              provenance_key, dict(provenance or {}))


def _item_is_current(plan: MarkupTransferPlan, item: TransferItem, current) -> bool:
    if current is None or _object_token(current) != (item.source_token or plan.source_token):
        return False
    geometry = _geometry(current)
    if item.point_only:
        return geometry is None and getattr(current, "point", None) is not None
    return geometry is not None and int(geometry.geometry_revision) == item.geometry_revision


def _hex(value: object) -> str:
    return comparable_token(value).lower()


def rebind_cv_binding(properties: dict, *, old_sha256: str, old_ref: str, old_frame_ref: str,
                      new_sha256: str, new_ref: str) -> str:
    """Point an element's CV processing at the image the element moved to.

    The recipe (operation, parameters, reference images) is untouched: a
    reference image cut from the previous image stays exactly as authored.
    Only a binding that names the element's own previous image is re-pointed;
    the lifecycle is settled afterwards by :func:`stale_cv_lifecycle`.
    """
    raw = properties.get(BINDING_KEY)
    if raw is None:
        return CV_INTENT_NONE
    try:
        binding = validate_binding(raw)
    except ValueError:
        return CV_INTENT_INVALID
    if binding["presentation_id"] or binding["presentation_recipe_hash"]:
        return CV_INTENT_DERIVED
    lifecycle = properties.get(LIFECYCLE_KEY)
    context = {}
    if isinstance(lifecycle, dict) and isinstance(lifecycle.get("intent"), dict):
        context = lifecycle["intent"].get("selection_context") or {}
    bound_sha = _hex(binding["source_sha256"])
    frame_source = old_frame_ref.rpartition(":")[0] if old_frame_ref else ""
    own_image = (
        (bound_sha and bound_sha == _hex(old_sha256))
        or (old_ref and binding["source_ref"] == old_ref)
        or (frame_source and binding["source_ref"] == frame_source)
        # Save re-points a frame's objects to the saved file, while a binding
        # assigned later names the Capture frame: the frame is the same one.
        or (old_frame_ref and isinstance(context, dict)
            and str(context.get("frame_ref") or "") == old_frame_ref)
    )
    if not own_image:
        return CV_INTENT_OTHER_SOURCE
    if not new_ref or not new_sha256:
        return CV_INTENT_NO_TARGET_REF
    properties[BINDING_KEY] = validate_binding(dict(
        binding, source_ref=new_ref, source_sha256="sha256:" + _hex(new_sha256)))
    return CV_INTENT_REBOUND


def stale_cv_lifecycle(properties: dict, *, selection_context: dict, source_identity: str,
                       rebound: bool) -> bool:
    """Record that a moved element has no CV result for its new image.

    A re-pointed binding gets a lifecycle for the new image and geometry; a
    binding left on another image keeps its intent and only loses the claim
    to a current result. An unreadable lifecycle is dropped: the binding
    alone still restores the processing. Returns whether anything changed.
    """
    raw = properties.get(LIFECYCLE_KEY)
    if raw is None:
        return False
    try:
        lifecycle = validate_lifecycle(raw)
        binding = validate_binding(properties.get(BINDING_KEY))
    except ValueError:
        properties.pop(LIFECYCLE_KEY, None)
        return True
    if rebound:
        lifecycle["intent"] = {
            "binding_recipe_hash": binding_recipe_hash(binding),
            "selection_context": dict(selection_context),
            "source_identity": str(source_identity),
        }
    lifecycle.update(state="stale", result_saved=False, result_applied=False,
                     result=None, message=STALE_REASON)
    updated = validate_lifecycle(lifecycle)
    if updated == raw:
        return False
    properties[LIFECYCLE_KEY] = updated
    return True


def _moved_point(point, planned, mapped: GeometryV1 | None, final: GeometryV1 | None,
                 size: tuple[int, int]):
    """Feature pixel on the target image, kept inside a clipped or fitted box."""
    if point is None or planned is None:
        return point
    x, y = planned
    if mapped is not None and final is not None and mapped.bounds != final.bounds:
        old, new = mapped.bounds, final.bounds
        if old.width > 0 and old.height > 0:
            x = int(round(new.left + (x - old.left) / old.width * new.width))
            y = int(round(new.top + (y - old.top) / old.height * new.height))
        x = min(max(x, math.ceil(new.left)), max(math.ceil(new.left), math.ceil(new.right) - 1))
        y = min(max(y, math.ceil(new.top)), max(math.ceil(new.top), math.ceil(new.bottom) - 1))
    x = min(max(0, x), size[0] - 1)
    y = min(max(0, y), size[1] - 1)
    return FeaturePoint(x, y, point.space)


def _rebind_feature(feature: ImagePrimitiveFeature, item: TransferItem, geometry: GeometryV1,
                    size: tuple[int, int], *, old_sha256: str, old_ref: str, binding: dict) -> None:
    if item.point_only:
        feature.point = _moved_point(feature.point, item.point, None, None, size)
    else:
        feature.geometry = FeatureGeometry.from_geometry_v1(geometry)
        final = feature.geometry.geometry_v1
        feature.point = _moved_point(feature.point, item.point, item.mapped, final, size)
        feature.target_point = _moved_point(
            feature.target_point, item.target_point, item.mapped, final, size)
        if feature.target_point is not None:
            feature.target_offset = target_offset(feature.geometry, feature.target_point)
    source = dict(feature.source or {})
    named_previous_image = (
        (source.get("source_image_sha256")
         and _hex(source["source_image_sha256"]) == _hex(old_sha256))
        or (source.get("source_image_ref") and str(source["source_image_ref"]) == old_ref)
    )
    if named_previous_image:
        # The saved-image record ID belongs to the previous image; Save
        # assigns the new one when it publishes the target image.
        source.pop("source_image_id", None)
        source.update(source_image_ref=binding["geometry_source_ref"],
                      source_image_sha256=binding["geometry_source_sha256"])
        feature.source = source
    # Saved crops and masks show the previous image; Save cuts them again.
    feature.mark_assets_stale(STALE_REASON)


def apply_markup_transfer(canvas, plan: MarkupTransferPlan, decision: MarkupTransferDecision,
                          *, label: str | None = None, strict: bool = False) -> MarkupTransferResult:
    """Bind the planned objects to the target image now shown on Canvas.

    ``strict`` refuses the whole move when any planned object changed after
    the plan, instead of skipping that object.
    """
    source = getattr(canvas, "image_source", None)
    if source is None or (source.width, source.height) != tuple(plan.result_size):
        raise ValueError("The target image is not shown on Canvas")
    token = canvas.geometry_source_revision_token()
    if plan.target_frame_ref:
        if str(source.frame_ref or "") != plan.target_frame_ref:
            raise ValueError("Canvas shows another frame than the planned target")
    elif comparable_token(token) == plan.source_token:
        raise ValueError("Canvas still shows the original frame")
    size = tuple(plan.result_size)
    binding = {**source_properties(canvas), "geometry_source_revision": token}
    result = MarkupTransferResult()
    deletions = []
    updates = []
    for item in plan.items:
        store = canvas.features_cache if item.subject.kind.value == "feature" else canvas.elements_cache
        current = store.get(item.subject.id)
        if not _item_is_current(plan, item, current):
            result.skipped.append(item.subject.id)
            continue
        placement = item.placement_for(decision)
        resolution = decision.resolution_for(placement)
        geometry = resolve(item.mapped, size, placement, resolution or Resolution.KEEP)
        if geometry is None:
            if resolution is Resolution.DELETE:
                deletions.append(item.subject)
                result.deleted.append(item.subject.id)
            else:
                result.kept.append(item.subject.id)
            continue
        if placement is Placement.INSIDE:
            action, bucket = "moved", result.moved
        elif resolution is Resolution.CLIP:
            action, bucket = "clipped", result.clipped
        else:
            action, bucket = "fitted", result.fitted
        updates.append((item, current, replace(geometry, source_revision=token, source_size=size), action))
        bucket.append(item.subject.id)
    if strict and result.skipped:
        raise ValueError("Planned objects changed after the plan: " + ", ".join(result.skipped[:10]))
    if not updates and not deletions:
        return result
    if label is None:
        label = QCoreApplication.translate("ImageEditMarkupTransfer", "Перенести разметку на изменённый кадр")
    with canvas.canonical_markup_apply_transaction(label=label):
        for item, current, geometry, action in updates:
            moved = deepcopy(current)
            previous = current.properties or {}
            old_sha256 = str(previous.get("geometry_source_sha256") or _object_token(current))
            old_ref = str(previous.get("geometry_source_ref") or "")
            old_frame_ref = str(previous.get("geometry_source_frame_ref") or "")
            moved.properties.update(binding)
            moved.properties[plan.provenance_key] = {
                **plan.provenance,
                "from_frame_ref": plan.from_frame_ref,
                "from_source_sha256": plan.from_source_sha256,
                "action": action,
                "visible_percent": round(item.visible * 100.0, 1),
                # VOC-style: the object continues beyond the image edge.
                "truncated": action == "clipped",
                # The frame no longer covers the same pixels as before.
                "relocated": action == "fitted",
            }
            if isinstance(moved, ImagePrimitiveFeature):
                _rebind_feature(moved, item, geometry, size, old_sha256=old_sha256,
                                old_ref=old_ref, binding=binding)
                canvas._update_feature_without_history(moved, select=False, touch=True)
                continue
            moved.geometry_v1 = geometry
            intent = rebind_cv_binding(
                moved.properties, old_sha256=old_sha256, old_ref=old_ref,
                old_frame_ref=old_frame_ref, new_sha256=binding["geometry_source_sha256"],
                new_ref=binding["geometry_source_ref"])
            canvas._update_element_without_history(moved, skip_signal=True)
            if intent == CV_INTENT_NONE:
                continue
            result.cv_intents[item.subject.id] = intent
            if intent == CV_INTENT_INVALID:
                continue
            # The selection context names the committed geometry revision, so
            # the lifecycle is settled after the element itself is published.
            stored = canvas.elements_cache[item.subject.id]
            settled = copy(stored)
            settled.properties = deepcopy(stored.properties)
            if stale_cv_lifecycle(
                    settled.properties,
                    selection_context=canvas.build_selection_context_token(stored.id).to_dict(),
                    source_identity=binding["geometry_source_sha256"],
                    rebound=intent == CV_INTENT_REBOUND):
                canvas._update_element_without_history(settled, skip_signal=True)
        if deletions:
            plan_delete = canvas.subject_delete_plan(tuple(deletions))
            if not canvas._bulk_plan_can_apply(plan_delete, operation="delete"):
                raise ValueError("Objects selected for deletion cannot be deleted")
            for feature_id in plan_delete.feature_ids:
                canvas._remove_feature_without_history(feature_id)
            for element_id in plan_delete.element_ids:
                canvas._remove_element_without_history(element_id)
    canvas.update_view()
    return result
