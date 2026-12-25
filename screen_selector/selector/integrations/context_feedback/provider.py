"""Read-only Canvas/tree picking and SelectionSet snapshots for feedback."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import weakref
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QPersistentModelIndex, QPointF, QRect, Qt

from screen_selector.capture.context_feedback.provider import frame_read
from screen_selector.selector.application.canvas_object_inventory import frame_places
from screen_selector.selector.domain.canvas_image_history import image_display_key
from screen_selector.selector.domain.selection_subject import SelectionSubject, SelectionSubjectKind
from screen_selector.selector.ui.canvas.interaction.frames.picking import subjects_at_point
from ui_common.context_picker.candidates import alive
from ui_common.context_picker.contracts import MAX_SELECTION, Observation, Rect, canonical_bytes
from ui_common.context_picker.owner_capture import OwnerRead, owner_candidate
from ui_common.context_picker.providers import MAX_CANDIDATES, OwnerCandidate

from .projection import canvas_rect, image_rect, widget_rect
from .objects import find_object
from .snapshot import freshness, image_id, metadata, object_ref, owner_ref, owner_value
from .groups import related_candidates


def _label(entity):
    labels = {
        "element": QCoreApplication.translate("SelectorFeedback", "Элемент"),
        "selection_area": QCoreApplication.translate("SelectorFeedback", "Область выбора"),
        "feature": QCoreApplication.translate("SelectorFeedback", "Признак"),
        "relation": QCoreApplication.translate("SelectorFeedback", "Связь"),
        "match": QCoreApplication.translate("SelectorFeedback", "Совпадение"),
        "image_series_entry": QCoreApplication.translate("SelectorFeedback", "Запись серии"),
        "place": QCoreApplication.translate("SelectorFeedback", "Место"),
    }
    return labels[entity]


class SelectorContextProvider:
    def __init__(self, window):
        self._window_ref = weakref.ref(window)

    def _owners(self):
        window = self._window_ref()
        if not alive(window):
            raise ValueError("The Selector window is closed")
        controller = window.canvas_controller
        # The controller's interaction view may be a compatible second pane;
        # window.canvas_view always denotes the primary pane.
        return window, controller, controller.view

    def owns_widget(self, widget):
        window, _, view = self._owners()
        tree = getattr(getattr(window, "info_panel_widget", None), "element_tree", None)
        return any(alive(owner) and (widget is owner or owner.isAncestorOf(widget))
                   for owner in (view, tree))

    def remember_focus(self, widget):
        pass

    def observation_actions(self, observation):
        from .actions import observation_actions
        return observation_actions(self, observation)

    def _candidate(self, subject, surface_id, source, rect_getter):
        _, controller, view = self._owners()
        value = owner_value(controller, subject)
        target = owner_ref(controller, subject, value)
        guard = freshness(controller, view, subject, value)
        label = _label(json.loads(metadata(controller, view, subject, value, source))["entity_kind"])
        initial_rect = rect_getter()

        def capture():
            _, current, current_view = self._owners()
            item = owner_value(current, subject)
            if (item is not value or freshness(current, current_view, subject, item) != guard):
                raise ValueError("The selected object or its source has changed")
            rect = rect_getter()
            properties = metadata(current, current_view, subject, item, source)
            return Observation(
                uuid4().hex, target, surface_id, datetime.now(timezone.utc).isoformat(),
                label, Rect(rect.x(), rect.y(), rect.width(), rect.height()),
                properties, level="domain",
            )

        return OwnerCandidate(f"{surface_id}:{source}:{id(view)}:{target.key}", surface_id, label,
                              initial_rect, target, capture)

    def _image_candidates(self, surface_id, source):
        """The image on Canvas. One of the timeline is Capture's frame and looks the same to support."""
        window, controller, view = self._owners()
        shown = image_display_key(controller.image_source)

        def read():
            _, current, current_view = self._owners()
            image = current.image_source
            if current is not controller or current_view is not view or image_display_key(image) != shown:
                raise ValueError("The image on Canvas has changed")
            rect = image_rect(view, image)
            index = frame_places(current, [image.frame_ref])[image.frame_ref]["frame_index"]
            if index is not None:
                return frame_read(window, index, "selection", rect)
            # No schema: only agents know this kind of object.
            properties = {"source": source, "object_kind": "image", "width": image.width, "height": image.height}
            return OwnerRead(object_ref(current, "image", image_id(image)),
                             QCoreApplication.translate("SelectorFeedback", "Изображение"),
                             canonical_bytes(properties).decode("utf-8"), rect, shown)

        try:
            return (owner_candidate(surface_id, f"canvas-image:{id(view)}:{source}", read),)
        except ValueError:
            return ()  # a recording in progress has no exact frame yet

    def targets_at(self, global_pos, surface_id, widget):
        window, controller, view = self._owners()
        if widget is view or view.isAncestorOf(widget):
            point = view.coordinate_mapper().widget_to_canvas(QPointF(view.mapFromGlobal(global_pos)))
            subjects = tuple(subject for subject in subjects_at_point(controller, point, prune_visibility=False)
                             if subject.kind.value in {"element", "feature", "edge"})
            if len(subjects) > MAX_CANDIDATES:
                raise ValueError("Too many overlapping Selector objects")
            candidates = tuple(self._candidate(
                subject, surface_id, "canvas",
                lambda subject=subject: canvas_rect(
                    view, owner_value(controller, subject), subject.kind.value, global_pos),
            ) for subject in subjects)
            image = controller.image_source
            if (not subjects and image is not None
                    and 0 <= point.x() < image.width and 0 <= point.y() < image.height):
                return self._image_candidates(surface_id, "canvas")
            return candidates + related_candidates(self, subjects, surface_id, "canvas")
        tree = getattr(getattr(window, "info_panel_widget", None), "element_tree", None)
        if not alive(tree) or not (widget is tree.viewport() or tree.isAncestorOf(widget)):
            # The live graph is a separate WebEngine presentation. It has no
            # bounded read-only hit bridge; do not infer a node from rendered text.
            return ()
        index = tree.indexAt(tree.viewport().mapFromGlobal(global_pos))
        if not index.isValid():
            return ()
        index = index.siblingAtColumn(tree.COL_NAME)
        # Canonical element rows omit the type role; feature/dataset rows set it.
        kind = index.data(tree.ROLE_ITEM_TYPE) or "element"
        if kind not in {"element", "feature"}:
            return ()
        identifier = index.data(Qt.ItemDataRole.UserRole)
        if type(identifier) is not str or not identifier:
            return ()
        persistent = QPersistentModelIndex(index)
        subject = (SelectionSubject.element(identifier) if kind == "element"
                   else SelectionSubject.feature(identifier))

        def row_rect():
            if (not alive(tree) or not persistent.isValid()
                    or (persistent.data(tree.ROLE_ITEM_TYPE) or "element") != kind
                    or persistent.data(Qt.ItemDataRole.UserRole) != identifier):
                raise ValueError("The selected tree row is no longer available")
            rect = tree.visualRect(persistent)
            rect = rect.intersected(tree.viewport().rect())
            if rect.isEmpty():
                raise ValueError("The selected tree row is no longer visible")
            return QRect(tree.viewport().mapToGlobal(rect.topLeft()), rect.size())

        return ((self._candidate(subject, surface_id, "tree", row_rect),)
                + related_candidates(self, (subject,), surface_id, "tree"))

    def named_target(self, reference, surface_id):
        kind = reference.get("object_kind")
        if kind in ("element", "feature", "edge"):
            return self._selected(SelectionSubject(SelectionSubjectKind(kind), reference["id"]), surface_id)
        if kind not in ("match", "image_series_entry", "place"):
            return None

        def read():
            window, _, view = self._owners()
            target = find_object(window, reference)
            if target is None:
                raise ValueError("The object of the menu is no longer there")
            # No schema: only agents know these kinds of object. The key of an image may be the path of its file.
            properties = {"source": "selection", **reference}
            properties.pop("image_key", None)
            return OwnerRead(target, _label(kind), canonical_bytes(properties).decode("utf-8"),
                             widget_rect(view), target.key)

        return owner_candidate(surface_id, "named", read)

    def _selected(self, subject, surface_id):
        _, controller, view = self._owners()
        return self._candidate(subject, surface_id, "selection", lambda: canvas_rect(
            view, owner_value(controller, subject), subject.kind.value))

    def current_targets(self, surface_id):
        _, controller, _ = self._owners()
        subjects = tuple(dict.fromkeys((*controller.selection_set, controller.selection_subject)))
        subjects = tuple(subject for subject in subjects
                         if subject.kind.value in {"element", "feature", "edge"})
        if len(subjects) > MAX_SELECTION:
            raise ValueError("The current selection exceeds the feedback limit")
        if not subjects and controller.image_source is not None:
            return self._image_candidates(surface_id, "selection")
        candidates = tuple(self._selected(subject, surface_id) for subject in subjects)
        return candidates + related_candidates(self, subjects, surface_id, "selection")
