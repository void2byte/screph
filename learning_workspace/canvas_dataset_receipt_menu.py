"""Learning contribution to a Selector-owned Canvas context menu."""

from __future__ import annotations

import json

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QMessageBox

from learning_data import BinaryInstanceMask, DetectionDraftStore, SegmentationDraftStore
from screen_selector.cv.artifacts_2d import FrameTransform2D
from visual_authoring import GeometryBounds

from .canvas_dataset_receipts import RECEIPT_KEY, validate_receipt


def _element(coordinator, element_id: str):
    return coordinator._main_window.selection_manager.get_element_by_id(element_id)


def _frame_bounds_in_sample(coordinator, canvas, element_id: str):
    """Map source geometry through evidence; never assume Canvas == sample pixels."""
    element = _element(coordinator, element_id)
    if element is None or getattr(element, "geometry_v1", None) is None:
        raise ValueError(QCoreApplication.translate("CanvasDatasetReceipt", "Canvas frame has no committed Geometry V1"))
    receipt = validate_receipt(element.properties[RECEIPT_KEY])
    source = getattr(canvas, "image_source", None)
    context = getattr(source, "context", None)
    source_digest = str(getattr(context, "source_image_sha256", "") or "")
    source_ref = str(getattr(source, "source_ref", "") or getattr(context, "source_image_ref", "") or "")
    frame_digest = str(getattr(element.geometry_v1, "source_revision", "") or "")
    digest_matches = source_digest.removeprefix("sha256:") == str(receipt["source_digest"]).removeprefix("sha256:")
    frame_matches = not frame_digest or frame_digest.removeprefix("sha256:") == str(receipt["source_digest"]).removeprefix("sha256:")
    if not digest_matches or not frame_matches or (receipt["source_ref"] and source_ref and source_ref != receipt["source_ref"]):
        raise ValueError(QCoreApplication.translate("CanvasDatasetReceipt", "Open the receipt's source image before updating Learning annotation"))
    artifacts = coordinator._artifacts
    if artifacts is None or artifacts.current_digest(receipt["evidence_ref"]) != receipt["evidence_digest"]:
        raise ValueError(QCoreApplication.translate("CanvasDatasetReceipt", "Learning import evidence is unavailable or has changed"))
    evidence = json.loads(artifacts.read_bytes(receipt["evidence_ref"], max_bytes=512 * 1024))
    transform = FrameTransform2D.from_data(evidence["output_to_source_transform"])
    if not transform.valid:
        raise ValueError(QCoreApplication.translate("CanvasDatasetReceipt", "Learning import evidence has no valid coordinate mapping"))
    geometry = element.geometry_v1
    corners = ((geometry.bounds.left, geometry.bounds.top), (geometry.bounds.right, geometry.bounds.top), (geometry.bounds.right, geometry.bounds.bottom), (geometry.bounds.left, geometry.bounds.bottom))
    mapped = transform.inverse().map_points(corners)
    xs, ys = zip(*mapped)
    store = coordinator.canvas_dataset_receipts.store_for(receipt["dataset_id"])
    if store is None:
        raise ValueError("Frozen Learning dataset is unavailable")
    sample = store.get_sample(receipt["sample_id"])
    bounds = GeometryBounds(min(xs), min(ys), max(xs), max(ys))
    if bounds.width <= 0 or bounds.height <= 0:
        raise ValueError(QCoreApplication.translate("CanvasDatasetReceipt", "Canvas frame has no area in the imported Learning sample"))
    if bounds.left < 0 or bounds.top < 0 or bounds.right > sample.width or bounds.bottom > sample.height:
        raise ValueError(QCoreApplication.translate("CanvasDatasetReceipt", "Canvas frame extends outside the imported Learning sample"))
    return receipt, transform, sample, bounds


def _mask_from_frame_geometry(coordinator, canvas, element_id: str) -> BinaryInstanceMask:
    receipt, transform, sample, _bounds = _frame_bounds_in_sample(coordinator, canvas, element_id)
    element = _element(coordinator, element_id)
    # Map one bounded row at a time; never allocate a full-image point list.
    source_rows = element.geometry_v1.rasterize(*transform.source_size)
    rows = []
    for y in range(sample.height):
        mapped = transform.map_points(tuple((x + .5, y + .5) for x in range(sample.width)))
        row = []
        for x in range(sample.width):
            sx, sy = mapped[x]
            ix, iy = int(sx), int(sy)
            row.append(0 <= iy < len(source_rows) and 0 <= ix < len(source_rows[iy]) and bool(source_rows[iy][ix]))
        rows.append(tuple(row))
    mask = BinaryInstanceMask.from_rows(tuple(rows))
    if not mask.area:
        raise ValueError(QCoreApplication.translate("CanvasDatasetReceipt", "Mapped Canvas geometry has no pixels in the imported sample"))
    return mask


def _confirm(parent, title: str, text: str) -> bool:
    return QMessageBox.question(parent, title, text, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Yes


def add_receipt_actions(menu, coordinator, canvas, element_id: str):
    """Append receipt state and explicit Learning commands to a common menu.

    Returns the created actions, allowing the Selector owner to retain normal
    menu lifetime/ordering.  No Canvas undo command is pushed: these actions
    mutate the independent Learning draft revision.
    """
    element = _element(coordinator, element_id)
    if element is None:
        return ()
    adapter = coordinator.canvas_dataset_receipts
    geometry = getattr(element, "geometry_v1", None)
    projection = adapter.projection(element.properties, geometry=geometry.to_payload() if geometry is not None else None)
    titles = {
        "imported": QCoreApplication.translate("CanvasDatasetReceipt", "Learning: imported"),
        "frame_changed": QCoreApplication.translate("CanvasDatasetReceipt", "Learning: frame changed"),
        "dataset_changed": QCoreApplication.translate("CanvasDatasetReceipt", "Learning: dataset changed"),
        "annotation_missing": QCoreApplication.translate("CanvasDatasetReceipt", "Learning: annotation missing"),
        "sample_missing": QCoreApplication.translate("CanvasDatasetReceipt", "Learning: sample missing"),
        "target_missing": QCoreApplication.translate("CanvasDatasetReceipt", "Learning: target missing"),
    }
    title = menu.addAction(
        titles.get(
            projection.state,
            QCoreApplication.translate("CanvasDatasetReceipt", "Learning: no import receipt"),
        )
    )
    title.setEnabled(False)
    actions = [title]
    if projection.state in {"none", "invalid", "target_missing"}:
        return tuple(actions)

    open_action = menu.addAction(
        QCoreApplication.translate("CanvasDatasetReceipt", "Open Learning annotation")
    )
    open_action.triggered.connect(lambda: adapter.open_annotation(element_id, _element(coordinator, element_id).properties))
    actions.append(open_action)
    store = adapter.store_for(projection.dataset_id)
    if isinstance(store, (DetectionDraftStore, SegmentationDraftStore)) and projection.annotation_id:
        update_action = menu.addAction(
            QCoreApplication.translate(
                "CanvasDatasetReceipt", "Update Learning annotation from this frame"
            )
        )
        def update():
            try:
                if isinstance(store, DetectionDraftStore):
                    _receipt, _transform, _sample, bounds = _frame_bounds_in_sample(coordinator, canvas, element_id)
                    if adapter.update_annotation_from_frame(element_id, _element(coordinator, element_id).properties, bounds=bounds): adapter.refresh_receipt(element_id, _element(coordinator, element_id).properties, geometry=_element(coordinator, element_id).geometry_v1.to_payload())
                else:
                    mask = _mask_from_frame_geometry(coordinator, canvas, element_id)
                    if adapter.update_annotation_from_frame(element_id, _element(coordinator, element_id).properties, mask=mask): adapter.refresh_receipt(element_id, _element(coordinator, element_id).properties, geometry=_element(coordinator, element_id).geometry_v1.to_payload())
            except (ValueError, RuntimeError) as error:
                adapter.action_refused.emit(element_id, str(error))
        update_action.triggered.connect(update)
        actions.append(update_action)
        delete_annotation = menu.addAction(
            QCoreApplication.translate("CanvasDatasetReceipt", "Delete Learning annotation")
        )
        delete_annotation.triggered.connect(
            lambda: adapter.delete_annotation(element_id, _element(coordinator, element_id).properties)
            if _confirm(
                menu,
                QCoreApplication.translate("CanvasDatasetReceipt", "Delete Learning annotation?"),
                QCoreApplication.translate(
                    "CanvasDatasetReceipt",
                    "This changes the Learning dataset revision. Canvas geometry and Canvas undo history are unchanged.",
                ),
            )
            else None
        )
        actions.append(delete_annotation)
    delete_sample = menu.addAction(
        QCoreApplication.translate("CanvasDatasetReceipt", "Delete Learning sample")
    )
    delete_sample.triggered.connect(
        lambda: adapter.delete_sample(element_id, _element(coordinator, element_id).properties)
        if _confirm(
            menu,
            QCoreApplication.translate("CanvasDatasetReceipt", "Delete Learning sample?"),
            QCoreApplication.translate(
                "CanvasDatasetReceipt",
                "This removes the sample and its Learning annotations. Canvas geometry, receipt evidence, and Canvas undo history are unchanged.",
            ),
        )
        else None
    )
    actions.append(delete_sample)
    return tuple(actions)


__all__ = ["add_receipt_actions"]
