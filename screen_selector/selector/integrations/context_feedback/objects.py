"""What an agent learns of the Canvas objects, timeline frames and images a person shows to it.

Names, descriptions and paths leave here for agents only; what support may receive is in ``snapshot``.
"""

from __future__ import annotations

from dataclasses import replace
import json
import logging
from pathlib import Path
import weakref

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QImage

from screen_selector.selector.application.authoring.availability import (
    canvas_source_affinity, frame_geometry, source_affinity)
from screen_selector.selector.application.authoring.frame_scope import parse_source_frame_ref
from screen_selector.selector.application.canvas_object_inventory import (
    DESCRIPTION_LIMIT, capture_manager, feature_data, frame_places, object_facts, object_item, object_key,
    object_numbers, object_rows, resolve_object)
from screen_selector.selector.application.image_series_annotation_targets import (
    find_image_series_annotation_target, iter_image_series_annotation_targets)
from screen_selector.selector.domain.canvas_image_history import ImageDisplay, image_display_key
from screen_selector.selector.domain.selection_area import is_selection_area
from screen_selector.selector.domain.selection_subject import SelectionSubject, SelectionSubjectKind
from screen_selector.selector.ui.canvas.actions.navigation import navigate_selection_locator_into_view
from screen_selector.selector.ui.canvas.adapters.source_navigation import (
    navigate_object_source, open_object_source, scroll_to_point)
from screen_selector.selector.ui.canvas.embedded.place import CanvasPlace, one_per_frame, places_of_objects
from ui_common.application_surfaces import bring_forward, live_window
from ui_common.context_picker.objects import UNAVAILABLE, ObjectFacts, ObjectPicture, fingerprint

from .snapshot import image_id, object_ref, place_ref

logger = logging.getLogger(__name__)

CANVAS_KINDS = ("element", "feature", "edge", "group")
# What belongs to a feature or to a frame and is shown with it.
PART_KINDS = ("match", "image_series_entry")
MAX_NESTED = 500  # numbers of nested frames in the facts of an area; their count is always whole
MAX_NAME = 80


class SelectorObjects:
    """Reads for the owners ``selector`` and ``capture``. GUI thread only; the window keeps it alive."""

    def __init__(self, window):
        self._window = weakref.ref(window)

    def project_id(self):
        window = live_window(self._window())
        return str(window.canvas_controller.data_manager.current_project_id or "") if window is not None else ""

    def find(self, reference):
        return find_object(self._window(), reference)

    def read(self, targets):
        window = self._window()
        named = self._named(window, targets)
        facts = _facts(window, dict.fromkeys(item for item in named if isinstance(item, tuple)))
        return [facts[item] if isinstance(item, tuple) else item for item in named]

    def pictures(self, targets):
        window = self._window()
        canvas = window.canvas_controller
        named = self._named(window, targets)
        found = [item for item in named if isinstance(item, tuple)]
        parts = {item: [object_item(canvas, *part) for part in _parts(canvas, *item)]
                 for item in found if item[0] in CANVAS_KINDS + PART_KINDS}
        images = _Images(window, [_image_address(*item) for item in found if item not in parts]
                         + [_frame_ref(part) for items in parts.values() for part in items])
        result = []
        for item in named:
            if item in parts:
                picture = _picture(images, parts[item])
                if item[0] in PART_KINDS:
                    picture = _part_picture(window, *item, picture)
                result.append(picture)
                continue
            shown = images.at(_image_address(*item)) if isinstance(item, tuple) else None
            result.append(None if shown is None else ObjectPicture(
                shown[0], item[1][1] if item[0] == "place" else None, shown[1]))
        return result

    def reveal(self, target):
        window = self._window()
        ((kind, identity),) = self._named(window, [target])
        if kind in CANVAS_KINDS + PART_KINDS:
            _reveal_object(window, kind, identity)
        else:
            _reveal_image(window, kind, identity)

    @staticmethod
    def _named(window, targets):
        """``(kind, its number, image or place)`` of each target, or the answer when there is none."""
        canvas = window.canvas_controller
        keys = [_kind_and_key(target) for target in targets]
        kinds = {kind for kind, _key in keys}
        numbers = {kind: object_numbers(canvas, kind) for kind in CANVAS_KINDS if kind in kinds}
        addresses = {"frame": lambda key: [key], "place": lambda key: key[:1], "range": lambda key: key[:2]}
        places = frame_places(canvas, [address for kind, key in keys if kind in addresses
                                       for address in addresses[kind](key)])
        restored = _timeline_restored(window)
        images = _standalone(window) if kinds & {"image", "place"} else {}
        entries = {item.id for item in iter_image_series_annotation_targets(
            canvas.elements_cache.values())} if "image_series_entry" in kinds else set()
        result = []
        for kind, key in keys:
            if kind in numbers:
                found = numbers[kind].get(key, ())
                # A repeated key names no single object; which of them was meant is unknown.
                result.append((kind, found[0]) if len(found) == 1 else UNAVAILABLE if found else None)
            elif kind == "match":
                match = canvas.feature_matches_map.get(key)
                result.append((kind, key) if match is not None and match.feature_id in canvas.features_cache else None)
            elif kind == "image_series_entry":
                result.append((kind, key) if key in entries else None)
            elif not restored and (kind in ("frame", "range") or kind == "place" and key[0] not in images):
                result.append(UNAVAILABLE)
            elif kind == "frame" or kind == "place" and parse_source_frame_ref(key[0]) is not None:
                address = key if kind == "frame" else key[0]
                result.append((kind, key) if places[address]["frame_index"] is not None else None)
            elif kind == "range":
                first, last, count = key
                bounds = _range_bounds(places[first], places[last], count)
                result.append((kind, (first, last, *bounds)) if bounds is not None else None)
            else:
                result.append((kind, key) if (key[0] if kind == "place" else key) in images else UNAVAILABLE)
        return result


def find_object(window, reference):
    """The address of the object which a menu or an agent names; None when there is no such object now."""
    canvas = window.canvas_controller
    kind, named = reference.get("object_kind"), reference.get("id")
    try:
        if kind == "place":
            return _find_place(window, reference)
        if not isinstance(named, str):
            return None
        if kind in CANVAS_KINDS:
            return object_ref(canvas, kind, object_key(kind, object_item(
                canvas, kind, resolve_object(canvas, kind, named))))
        if (kind == "match" and named in canvas.feature_matches_map or kind == "image_series_entry"
                and find_image_series_annotation_target(canvas.elements_cache.values(), named) is not None):
            return object_ref(canvas, kind, named)
    except ValueError:
        pass
    return None


def canvas_places(window, messages):
    """For each list of targets the frames with them, for a small Canvas.

    What is gone or cannot be read now is left out.
    """
    named = iter(SelectorObjects._named(window, [target for targets in messages for target in targets]))
    return [_canvas_places(window, [next(named) for _target in targets]) for targets in messages]


def _canvas_places(window, named):
    canvas, found = window.canvas_controller, []
    for item in named:
        if not isinstance(item, tuple):
            continue
        kind, identity = item
        if kind in CANVAS_KINDS + PART_KINDS:
            found.extend(places_of_objects(canvas, _parts(canvas, kind, identity)))
            continue
        address, boxes = _image_address(kind, identity), (identity[1],) if kind == "place" else ()
        image = _standalone(window).get(address) if kind in ("image", "place") else None
        found.append(CanvasPlace(address, boxes=boxes) if image is None else CanvasPlace(
            digest=image.context.source_image_sha256.removeprefix("sha256:"), boxes=boxes))
    return one_per_frame(found)


def _find_place(window, reference):
    """``image_key`` says on which image the menu was opened: another one may be on Canvas by now."""
    canvas, shown = window.canvas_controller, reference["image_key"]
    box = (int(reference["x"]), int(reference["y"]), int(reference.get("width", 1)), int(reference.get("height", 1)))
    if frame_places(canvas, [shown])[shown]["frame_index"] is not None:
        return place_ref(canvas, shown, box)
    image = next((key for key, source in _standalone(window).items() if image_display_key(source) == shown), None)
    return place_ref(canvas, image, box) if image is not None else None


def _kind_and_key(target):
    match target.owner, json.loads(target.key):
        case "selector", [_, ("element" | "feature" | "edge" | "group" | "image" | "match"
                              | "image_series_entry") as kind, str(key), ""]:
            return kind, key
        case "selector", [_, "place", str(image), [int(x), int(y), int(width), int(height)]]:
            return "place", (image, (x, y, width, height))
        case "capture", ["range", str(first), str(last), int(count)]:
            return "range", (first, last, count)
        case "capture", [str(asset), str(revision), int(ordinal), _, _]:
            return "frame", f"{asset}@{revision}:{ordinal}"
    return "", ""  # a track of the timeline has no reader


def _range_bounds(first, last, count):
    """Numbers of the end frames. A range cut or widened in the middle has changed, it is not gone."""
    starts, ends = (place.get("frame_indices") or [place["frame_index"]] for place in (first, last))
    return min(((start, end) for start in starts for end in ends if None not in (start, end) and start <= end),
               key=lambda bounds: abs(bounds[1] - bounds[0] + 1 - count), default=None)


def _image_address(kind, key):
    """The frame or the image which is shown for it: a range is shown by its first frame."""
    return key if kind in ("frame", "image") else key[0]


def _timeline_restored(window):
    """Until then the timeline is empty or not yet the saved one: what is not on it may be in the project."""
    return not window.frame_service.startup_pending and window.screen_capture_widget.is_project_timeline_restored()


def _standalone(window):
    """Images which this window can show and the timeline does not have, by the key of their address."""
    images = (*window.canvas_image_history.standalone_images(), window.canvas_controller.image_source)
    return {image_id(source): source for source in images if source is not None}


def _facts(window, objects):
    canvas = window.canvas_controller
    rows = [item for item in objects if item[0] in ("element", "feature", "edge")]
    groups = [(kind, object_item(canvas, kind, identity)) for kind, identity in objects if kind == "group"]
    places = frame_places(canvas, [_image_address(*item) for item in objects if item[0] in ("frame", "place")])
    images = _standalone(window) if any(kind in ("image", "place") for kind, _identity in objects) else {}
    children = _children(canvas) if any(kind == "element" for kind, _identity in objects) else {}
    restored = _timeline_restored(window)
    result = {item: _object(canvas, row, children, restored) for item, row in zip(rows, object_rows(canvas, rows))}
    for (_kind, group), facts in zip(groups, object_facts(canvas, groups)):
        result["group", group.id] = _group(group, facts)
    for kind, identity in objects:
        match kind:
            case "frame":
                result[kind, identity] = _frame(places[identity])
            case "image":
                result[kind, identity] = _image(images[identity])
            case "place":
                address, box = identity
                result[kind, identity] = _spot(box, places[address], images.get(address))
            case "range":
                result[kind, identity] = _range(*identity)
            case "match":
                result[kind, identity] = _match(canvas, identity, restored)
            case "image_series_entry":
                result[kind, identity] = _entry(canvas, identity)
    return result


def _object(canvas, row, children, restored):
    kind, identity = row["object_kind"], row["id"]
    item = object_item(canvas, kind, identity)
    # What is seen or selected now is not a property of the object.
    facts = {name: value for name, value in row.items() if name not in ("visible", "locked")}
    if kind == "edge":
        return ObjectFacts("relation", _titled(
            QCoreApplication.translate("SelectorFeedback", "Связь"),
            f"{_end(canvas, item.source)} → {_end(canvas, item.target)}"), facts, _page("edge"))
    if facts["geometry"] is not None:
        facts["geometry"] = _geometry(facts["geometry"], frame_geometry(item))
    if (place := facts["placed_frame"]) is not None:
        facts["placed_frame"] = _place(place, restored)
    if kind == "feature":
        facts.update(feature_data(item))
        return ObjectFacts("feature", _label(
            QCoreApplication.translate("SelectorFeedback", "Признак"), item.name, item.display_id or identity),
            facts, _page("feature"))
    area = is_selection_area(item)
    if area or identity in children:
        nested = sorted(_nested(children, identity), key=lambda number: (len(number), number))
        facts.update(nested_count=len(nested), nested_ids=nested[:MAX_NESTED])
    title = (QCoreApplication.translate("SelectorFeedback", "Область") if area
             else QCoreApplication.translate("SelectorFeedback", "Рамка"))
    return ObjectFacts("area" if area else "frame", _label(title, item.name, identity), facts,
                       _elements([identity]), item.ocr_text or "")


def _group(group, facts):
    members = [{"object_kind": member.target_kind.value, "id": member.target_ref} for member in group.members]
    elements = [member["id"] for member in members if member["object_kind"] == "element"]
    return ObjectFacts(
        "group", _label(QCoreApplication.translate("SelectorFeedback", "Группа"), group.name, group.id),
        {"object_kind": "group", "id": group.id, "key": facts["key"], "name": group.name,
         **{name: facts[name] for name in ("description", "description_truncated") if name in facts},
         "group_kind": group.group_kind, "members": members},
        _elements(elements) if elements else _page("feature"))


def _frame(place):
    title = QCoreApplication.translate("SelectorFeedback", "Кадр")
    return ObjectFacts("image", f"{title} {place['frame_index'] + 1}", _place(place), _read_frame(place["frame_ref"]))


def _range(first, last, start, end):
    label = QCoreApplication.translate("SelectorFeedback", "Кадры {first}–{last}").format(first=start + 1, last=end + 1)
    return ObjectFacts("range", label, {
        "start_frame": start, "end_frame": end, "frame_count": end - start + 1,
        "first_frame_ref": first, "last_frame_ref": last}, _read_frame(first))


def frame_spot(canvas, placement, box):
    """Same address as a Canvas selection, at a verified occurrence on the timeline."""
    ref = placement.source_frame_ref
    address = f"{ref.asset_id}@{ref.asset_revision_id}:{ref.source_frame_ordinal}"
    place = {"frame_ref": address, "frame_index": placement.timeline_frame_index}
    return place_ref(canvas, address, box), _spot(box, place, None)


def _spot(box, place, source):
    """A point or an area of a frame, or of an image which the timeline does not have."""
    x, y, width, height = box
    image = _frame(place) if source is None else _image(source)
    facts, size = {"x": x, "y": y}, ""
    if (width, height) != (1, 1):
        facts.update(width=width, height=height)
        size = f", {width}×{height}"
    facts.update({"placed_frame": image.facts} if source is None else {"image_ref": source.source_ref})
    title = QCoreApplication.translate("SelectorFeedback", "Место")
    return ObjectFacts("place", f"{title} {x}, {y}{size} · {image.label}", facts, image.call)


def _match(canvas, identity, restored):
    """An occurrence of a feature. It lies on the frame of its feature."""
    found = canvas.feature_matches_map[identity]
    feature = object_item(canvas, "feature", found.feature_id)
    placed, point = object_facts(canvas, [("feature", feature)])[0]["placed_frame"], found.target_point
    return ObjectFacts("match", _label(
        QCoreApplication.translate("SelectorFeedback", "Совпадение признака"), feature.name,
        feature.display_id or feature.id), {
        "id": identity, "feature_id": feature.id, "match_kind": found.kind, "bbox": dict(found.bbox),
        "score": found.score, "target_point": None if point is None else {"x": point.x, "y": point.y},
        "description": found.description_human[:DESCRIPTION_LIMIT],
        "placed_frame": None if placed is None else _place(placed, restored)}, _page("feature"))


def _entry(canvas, identity):
    """An image or a result which was put into the series of a frame."""
    found = find_image_series_annotation_target(canvas.elements_cache.values(), identity)
    element, entry = object_item(canvas, "element", found.element_id), found.entry
    return ObjectFacts("image_series_entry", _label(
        QCoreApplication.translate("SelectorFeedback", "Запись серии рамки"), element.name, element.id), {
        "id": identity, "element_id": element.id, "annotation": entry.annotation[:DESCRIPTION_LIMIT],
        "timestamp": entry.timestamp, "output_kind": entry.output_kind, "cv_run_id": entry.cv_run_id,
        "image_ref": entry.image_path}, _elements([element.id]))


def _image(source):
    title = QCoreApplication.translate("SelectorFeedback", "Изображение")
    path = Path(source.source_ref)
    return ObjectFacts("image", _titled(title, f"«{_clean(path.name)}»") if path.suffix else title,
                       {"image_ref": source.source_ref, "width": source.width, "height": source.height},
                       {"action": "workspace.view", "arguments": {}})


def _geometry(row, geometry):
    """The box does not tell that a vertex inside it has moved."""
    result = {name: row[name] for name in ("type", "bbox", "coordinate_space")}
    if geometry.points:
        saved = geometry.to_payload()
        result.update(point_count=len(saved["points"]), outline=fingerprint([saved["points"], saved["closed"]]))
    return result


def _place(place, restored=True):
    """Where the frame is, whatever the playhead does: of several places it would choose one."""
    if not restored:
        return {"frame_ref": place["frame_ref"], "state": UNAVAILABLE}
    if "frame_indices" not in place:
        return place
    return {"frame_ref": place["frame_ref"], "frame_indices": place["frame_indices"]}


def _read_frame(address):
    return {"action": "capture.read_frame", "arguments": {"frame_ref": address}}


def _elements(identities):
    return {"action": "canvas.query_elements", "arguments": {"element_ids": identities}}


def _page(kind):
    # The catalog has no reading of a feature or a relation by its number.
    return {"action": "canvas.inspect_objects", "arguments": {"object_kind": kind},
            "note": "Lists all objects of the kind in pages: find the row by id, go on from next_offset."}


def _label(title, name, number):
    return _titled(title, f"«{_clean(name)}»" if _clean(name) else number)


def _titled(title, name):
    return f"{title} {name}"


def _clean(name):
    """The name inside a ``[1: …]`` reference of a message: one line, no closing bracket."""
    text = " ".join(str(name or "").split()).replace("[", "(").replace("]", ")")
    return text if len(text) <= MAX_NAME else text[:MAX_NAME].rstrip() + "…"


def _end(canvas, end):
    item = object_item(canvas, end.kind.value, end.id) if end.kind.value in CANVAS_KINDS else None
    name = _clean(getattr(item, "name", ""))
    return f"«{name}»" if name else end.id


def _children(canvas):
    children = {}
    for identity, item in canvas.elements_cache.items():
        if item.parent_id:
            children.setdefault(str(item.parent_id), []).append(identity)
    return children


def _nested(children, identity):
    found, queue = set(), [identity]
    while queue:
        fresh = [child for child in children.get(queue.pop(), ()) if child not in found and child != identity]
        found.update(fresh)
        queue.extend(fresh)
    return found


def _parts(canvas, kind, identity):
    """The frames and features of which the object consists, still present."""
    if kind == "edge":
        edge = object_item(canvas, kind, identity)
        parts = [(end.kind.value, end.id) for end in (edge.source, edge.target)]
    elif kind == "group":
        parts = [member.ref for member in object_item(canvas, kind, identity).members]
    elif kind == "match":
        parts = [("feature", canvas.feature_matches_map[identity].feature_id)]
    elif kind == "image_series_entry":
        parts = [("element", find_image_series_annotation_target(canvas.elements_cache.values(), identity).element_id)]
    else:
        return [(kind, identity)]
    return [part for part in parts if part[0] in CANVAS_KINDS and object_item(canvas, *part) is not None]


class _Images:
    """Images at hand during one read: nothing is decoded, encoded or copied here."""

    def __init__(self, window, frame_refs):
        canvas = window.canvas_controller
        self._manager = capture_manager(canvas)
        self._places = frame_places(canvas, [address for address in frame_refs if address])
        self._kept = window.canvas_image_history.standalone_images()
        self._addressed = _standalone(window)
        self._source = canvas.image_source
        self._token = canvas.geometry_source_revision_token()
        self._recorded = {}

    def shown(self, source):
        address = {"frame_ref": source.frame_ref} if source.frame_ref else {"image_key": image_display_key(source)}
        return source.image, address

    def at(self, address):
        source = self._addressed.get(address)
        return self.shown(source) if source is not None else self.recorded(address)

    def recorded(self, frame_ref):
        """The timeline frame: from Canvas, else from the memory of Capture."""
        if self._source is not None and self._source.frame_ref == frame_ref:
            return self.shown(self._source)
        if frame_ref not in self._recorded:
            index = self._places[frame_ref]["frame_index"]
            try:
                image = self._manager.get_timeline_preview_source(index) if index is not None else None
            except OSError:
                logger.warning("message_objects.frame_unreadable", exc_info=True)
                image = None
            self._recorded[frame_ref] = (image, {"frame_ref": frame_ref}) if isinstance(image, QImage) else None
        return self._recorded[frame_ref]

    def of(self, item):
        """The image on which the object was drawn; an object without one belongs to any."""
        if self._source is not None and source_affinity(item, self._token, self._source.frame_ref) != "other":
            return self.shown(self._source)
        if frame_ref := _frame_ref(item):
            return self.recorded(frame_ref)
        source = _kept_image(self._kept, item)
        return self.shown(source) if source is not None else None


def _frame_ref(item):
    return str((item.properties or {}).get("geometry_source_frame_ref") or "")


def _kept_image(sources, item):
    return next((source for source in sources if source_affinity(
        item, source.context.source_image_sha256, source.frame_ref) == "current"), None)


def _picture(images, items):
    """One picture and the common bounds of what lies on it; a relation may lead to another frame."""
    found = frame = None
    boxes = []
    for item in items:
        image = images.of(item)
        box = _bounds(item)
        if image is None or box is None or frame not in (None, image[1]):
            continue
        found, frame = image[0], image[1]
        boxes.append(box)
    if found is None:
        return None
    left, top = min(box[0] for box in boxes), min(box[1] for box in boxes)
    right, bottom = max(box[0] + box[2] for box in boxes), max(box[1] + box[3] for box in boxes)
    return ObjectPicture(found, (left, top, right - left, bottom - top), frame)


def _part_picture(window, kind, identity, whole):
    """The match or the entry itself, beside it what it was found by or made from."""
    canvas = window.canvas_controller
    if kind == "match":
        return None if whole is None else ObjectPicture(
            whole.image, _match_box(canvas, identity), whole.frame,
            replace(whole, frame={**whole.frame, "shows": "feature"}))
    entry = find_image_series_annotation_target(canvas.elements_cache.values(), identity).entry
    from screen_selector.selector.ui.info_panel.controllers.inspector_actions.series_capture import entry_resolved_path

    path = entry_resolved_path(window.info_panel_controller, entry)
    return None if not path else ObjectPicture(
        Path(path), None, {"image_ref": entry.image_path},
        None if whole is None else replace(whole, frame={**whole.frame, "shows": "element"}))


def _match_box(canvas, identity):
    return tuple(canvas.feature_matches_map[identity].bbox.get(name, 0) for name in "xywh")


def _bounds(item):
    geometry = frame_geometry(item)
    if geometry is not None:
        bounds = geometry.bounds
        return bounds.left, bounds.top, bounds.width, bounds.height
    point = item.point or item.target_point
    return (point.x, point.y, 1, 1) if point is not None else None


def _reveal_image(window, kind, identity):
    canvas, address = window.canvas_controller, _image_address(kind, identity)
    kept = _standalone(window).get(address)
    if kept is not None:
        display = ImageDisplay(image_display_key(kept))
    else:
        manager = capture_manager(canvas)
        # Of several places of the frame the one under the playhead is meant, of a range its own beginning.
        display = ImageDisplay(address, frame_ref=address, timeline_id=manager.timeline_id,
                               frame_index=identity[2] if kind == "range" else manager.current_frame)
    if reason := window.canvas_image_history.show_image(display):
        raise ValueError(reason)
    bring_forward(window)
    if kind != "place":
        return
    x, y, width, height = identity[1]

    def scroll():
        scroll_to_point(canvas, x + width / 2, y + height / 2)

    def scroll_when_shown(source):
        canvas.source_image_changed.disconnect(scroll_when_shown)
        if image_display_key(source) == display.image_key:  # the person may have gone elsewhere meanwhile
            scroll()

    if image_display_key(canvas.image_source) == display.image_key:
        scroll()
    else:
        canvas.source_image_changed.connect(scroll_when_shown)


def _reveal_object(window, kind, identity):
    """Frame, selection and scroll, as when an agent activates an object. The selection is not markup."""
    canvas, coordinator = window.canvas_controller, window.selection_coordinator
    parts = _parts(canvas, kind, identity)
    hidden = {"element": canvas.hidden_element_ids, "feature": canvas.hidden_feature_ids,
              "edge": canvas.hidden_edge_ids}
    parts = [(part, number) for part, number in parts if number not in hidden[part]]
    if not parts or identity in hidden.get(kind, ()):
        raise ValueError("The object is hidden on Canvas")
    if reason := coordinator.draft_activation_block_reason():
        raise ValueError(reason)
    first_kind, first = parts[0]
    item = object_item(canvas, first_kind, first)
    selected = []

    def select():
        selected.append(True)
        if reason := coordinator.draft_activation_block_reason():  # again: the frame may have loaded for long
            raise ValueError(reason)
        subject = SelectionSubject(SelectionSubjectKind(first_kind), first)
        if kind == "edge":
            canvas.set_selection_subject(SelectionSubject.edge(identity))
        else:
            if kind == "group":
                canvas.set_selection_set(reason="message_object", subjects=tuple(
                    SelectionSubject(SelectionSubjectKind(part), number) for part, number in parts))
            coordinator.activate_object(subject, preserve_cv_draft=True)
        canvas.update_view()
        if kind != "edge" and first_kind == "element":
            navigate_selection_locator_into_view(canvas, first)
        elif canvas_source_affinity(canvas, item) == "current":
            open_object_source(canvas, item)  # the image is there already: this only scrolls to the object
        if kind == "match":
            window.info_panel_controller.on_feature_match_selected(identity)
            x, y, width, height = _match_box(canvas, identity)
            scroll_to_point(canvas, x + width / 2, y + height / 2)

    def select_when_shown():
        try:
            select()
        except (RuntimeError, ValueError):  # the person has begun something else while the frame was loading
            logger.warning("message_objects.reveal_interrupted kind=%s", kind, exc_info=True)

    bring_forward(window)
    if not navigate_object_source(canvas, first_kind, first, select_when_shown):
        if canvas_source_affinity(canvas, item) == "other":
            kept = _kept_image(window.canvas_image_history.standalone_images(), item)
            if kept is not None:
                canvas.set_image_source(kept)
            elif not open_object_source(canvas, item, exact_material=True):
                raise ValueError("The image of the object is unavailable")
        select()
    elif not selected and canvas._object_source_navigation.pending is None:
        raise ValueError("The frame of the object is unavailable")  # the status bar says why
