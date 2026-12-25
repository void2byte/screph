"""Explicit frame copies: fresh identities, optional internal relations, no assets."""

from copy import deepcopy
from dataclasses import dataclass, replace

from PySide6.QtCore import QCoreApplication, QPointF
from PySide6.QtGui import QCursor

from screen_selector.selector.domain.models import ScreenElement, EdgeEndpoint
from screen_selector.selector.domain.paste_placement import paste_offset
from screen_selector.selector.domain.features import (
    ImagePrimitiveFeature,
    FeatureGeometry,
)
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.application.canvas.source_identity import (
    source_properties,
)
from screen_selector.selector.ui.canvas.interaction.frames.geometry import (
    frame_geometry,
)
from screen_selector.selector.ui.canvas.interaction.frames.picking import select_subject
from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import (
    report_block,
)
from screen_selector.selector.ui.authoring.frames.context import edit_reason, item_for
from visual_authoring import GeometryBounds


@dataclass(frozen=True)
class FrameClipboard:
    project_generation: int
    items: tuple
    edges: tuple
    source_size: tuple | None
    source_revision: str


def capture_frames(controller, subjects):
    reason = edit_reason(controller, subjects)
    if reason:
        report_block(controller, reason)
        return None
    refs = {(s.kind.value, s.id) for s in subjects}
    edges = tuple(
        deepcopy(edge)
        for edge in controller.edges_map.values()
        if (edge.source.kind.value, edge.source.id) in refs
        and (edge.target.kind.value, edge.target.id) in refs
    )
    source = controller.image_source
    return FrameClipboard(
        controller._project_generation,
        tuple(
            (
                s,
                deepcopy(item_for(controller, s)),
                frame_geometry(item_for(controller, s)),
            )
            for s in subjects
        ),
        edges,
        (source.image.width(), source.image.height()) if source is not None else None,
        controller.geometry_source_revision_token(),
    )


def copy_frames(controller, subjects):
    clipboard = capture_frames(controller, subjects)
    if clipboard is not None:
        controller.frame_action_state.clipboard = clipboard
        report_block(
            controller,
            QCoreApplication.translate(
                "FrameActions",
                "Рамки скопированы. Ctrl+V вставит их у курсора; "
                "«Вставить рамки…» — с выбором координат и связей.",
            ),
        )
    return clipboard is not None


def _copy_properties(item):
    # Authored intent survives; import receipts and derived CV evidence do not.
    props = {
        key: deepcopy(value)
        for key, value in item.properties.items()
        if key
        in {
            "learning_handoff",
            "learning_dataset",
            "learning_annotation",
            "selection_area",
            "geometry_stroke_width_px",
        }
        or key.startswith("type_")
    }
    from screen_selector.selector.domain.selection_area import (
        is_selection_area,
        selection_area_properties,
    )

    if is_selection_area(item):
        props = selection_area_properties(props)
    return props


def _bounds_key(left, top, right, bottom):
    return tuple(round(float(value), 3) for value in (left, top, right, bottom))


def _occupied_bounds(controller):
    """Bounds of the frames the user currently sees on this image."""
    frames = controller.visible_frame_maps(prune=False)
    keys = set()
    for item in (*frames.elements.values(), *frames.features.values()):
        geometry = frame_geometry(item)
        if geometry is not None:
            b = geometry.bounds
            keys.add(_bounds_key(b.left, b.top, b.right, b.bottom))
    return keys


def pointer_anchor(controller):
    """The pointer in image pixels while it is over the shown image, else None."""
    view = controller.view
    source = controller.image_source
    if view is None or source is None:
        return None
    widget_point = view.mapFromGlobal(QCursor.pos())
    if not view.visibleRegion().contains(widget_point):
        return None
    point = view.map_widget_to_canvas(QPointF(widget_point))
    width, height = source.image.width(), source.image.height()
    if not (0 <= point.x() <= width and 0 <= point.y() <= height):
        return None
    return point.x(), point.y()


def paste_frames(
    controller, clipboard, *, mapping="pixels", include_relations=False, anchor=None
):
    """Create the copies centred on ``anchor`` (image pixels) or in place.

    A copy never lands exactly over a visible frame: see ``paste_offset``.
    """
    if clipboard.project_generation != controller._project_generation:
        report_block(
            controller,
            QCoreApplication.translate(
                "FrameActions", "Копия относится к другому проекту"
            ),
        )
        return ()
    token = controller.geometry_source_revision_token()
    source = controller.image_source
    size = (source.image.width(), source.image.height()) if source is not None else None
    if not clipboard.items:
        return ()
    if any(
        controller.view.layer_locked(
            "annotations" if subject.kind.value == "element" else "features"
        )
        for subject, _item, _geometry in clipboard.items
    ):
        report_block(
            controller,
            QCoreApplication.translate(
                "FrameActions", "Объект или его слой заблокирован"
            ),
        )
        return ()
    if mapping == "relative" and (not size or not clipboard.source_size):
        return ()
    mapped = {}
    for subject, _item, geometry in clipboard.items:
        if mapping == "relative":
            sx, sy = (
                size[0] / clipboard.source_size[0],
                size[1] / clipboard.source_size[1],
            )
            b = geometry.bounds
            geometry = geometry.transformed_to_bounds(
                GeometryBounds(b.left * sx, b.top * sy, b.right * sx, b.bottom * sy)
            )
        elif mapping != "pixels":
            raise ValueError("Unknown frame coordinate mapping")
        mapped[subject] = geometry
    copied_bounds = tuple(
        (g.bounds.left, g.bounds.top, g.bounds.right, g.bounds.bottom)
        for g in mapped.values()
    )
    occupied_keys = _occupied_bounds(controller)

    def occupied(dx, dy):
        return any(
            _bounds_key(left + dx, top + dy, right + dx, bottom + dy) in occupied_keys
            for left, top, right, bottom in copied_bounds
        )

    dx, dy = paste_offset(
        copied_bounds, anchor=anchor, image_size=size, occupied=occupied
    )
    plans = {
        subject: replace(
            geometry.translated(dx, dy),
            source_revision=token,
            source_size=size,
            geometry_revision=0,
        )
        for subject, geometry in mapped.items()
    }
    gateway = controller._project_mutation_gateway()
    if gateway is None:
        return ()
    created = {}

    def commit():
        for subject, item, _geometry in clipboard.items:
            geometry = plans[subject]
            props = {
                **_copy_properties(item),
                **source_properties(controller),
                "geometry_source_revision": token,
            }
            name = QCoreApplication.translate("FrameActions", "{name} — копия").format(
                name=item.name or subject.id
            )
            if subject.kind.value == "element":
                b = geometry.bounds
                clone = ScreenElement(
                    round(b.left),
                    round(b.top),
                    round(b.right),
                    round(b.bottom),
                    name=name,
                    element_type=item.element_type,
                    description_human=item.description_human,
                    description_llm_prompt=item.description_llm_prompt,
                    properties=props,
                    type_namespace=item.type_namespace,
                    type_catalog_id=item.type_catalog_id,
                    type_id=item.type_id,
                )
                clone.geometry_v1 = geometry
                controller.create_element(clone, skip_signal=True)
                key = clone.id
                if key not in controller.elements_cache:
                    raise ValueError("Unable to create copied frame")
                created[subject] = SelectionSubject.element(key)
            else:
                clone = ImagePrimitiveFeature(
                    kind=item.kind,
                    name=name,
                    description_human=item.description_human,
                    geometry=FeatureGeometry.from_geometry_v1(geometry),
                    properties=props,
                    pattern=deepcopy(item.pattern),
                    grid=deepcopy(item.grid),
                    tags=list(item.tags),
                )
                if not controller.feature_controller.add_feature_programmatically(
                    clone, select=False
                ):
                    raise ValueError("Unable to create copied feature")
                created[subject] = SelectionSubject.feature(clone.id)
        if include_relations:
            for edge in clipboard.edges:
                start = created[SelectionSubject(edge.source.kind, edge.source.id)]
                end = created[SelectionSubject(edge.target.kind, edge.target.id)]
                result = controller._relation_service().create_edge(
                    EdgeEndpoint(start.kind, start.id),
                    EdgeEndpoint(end.kind, end.id),
                    edge_type=edge.edge_type,
                    description=edge.description,
                    properties=deepcopy(edge.properties),
                )
                if result is None:
                    raise ValueError("Unable to copy an internal relation")
        return True

    with controller.canonical_markup_apply_transaction(
        label=QCoreApplication.translate("FrameActions", "Создать копии областей"),
    ):
        commit()
    controller.frame_action_state.isolated = frozenset()
    controller.set_selection_set(
        subjects=tuple(created.values()), reason="paste_frames"
    )
    select_subject(controller, next(iter(created.values())))
    controller.data_manager.trigger_auto_save()
    controller.update_view()
    return tuple(created.values())
