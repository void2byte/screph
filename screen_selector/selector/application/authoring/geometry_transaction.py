"""One revision-checked preview and commit boundary for frame geometry."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
import math
from typing import Mapping

from screen_selector.selector.application.geometry_edit_session import (
    ElementGeometrySnapshot,
    GeometryEditSession,
)
from screen_selector.selector.domain.features import FeaturePoint, FeatureGeometry
from .frame_document import FrameDocument


@dataclass
class FeatureGeometrySnapshot:
    geometry: object
    point: object
    target: object
    offset: object

    @classmethod
    def capture(cls, feature):
        return cls(
            deepcopy(feature.geometry),
            deepcopy(feature.point),
            deepcopy(feature.target_point),
            deepcopy(feature.target_offset),
        )

    def apply(self, feature, dx=0, dy=0):
        dx, dy = int(round(dx)), int(round(dy))
        feature.geometry = deepcopy(self.geometry)
        if feature.geometry is not None:
            geometry = feature.geometry
            geometry.bbox = {
                "x": geometry.x + dx,
                "y": geometry.y + dy,
                "w": geometry.w,
                "h": geometry.h,
            }
            geometry.points = [(x + dx, y + dy) for x, y in geometry.points]
        feature.point = (
            FeaturePoint(self.point.x + dx, self.point.y + dy, self.point.space)
            if self.point is not None
            else None
        )
        feature.target_point = (
            FeaturePoint(self.target.x + dx, self.target.y + dy, self.target.space)
            if self.target is not None
            else None
        )
        feature.target_offset = deepcopy(self.offset)


def _transform_feature_point(point, before, after):
    """Keep an authored point at the same relative location in a new bbox."""
    if point is None:
        return None
    if point.space.value != before.coordinate_space or after.coordinate_space != before.coordinate_space:
        raise ValueError("Feature point and geometry must share one coordinate space")
    old = before.bounds
    new = after.bounds

    def coordinate(value, old_start, old_size, new_start, new_size):
        relative = (value - old_start) / old_size if old_size else 0.0
        projected = new_start + relative * new_size
        if not math.isfinite(projected):
            raise ValueError("Transformed feature point must be finite")
        return int(round(projected))

    x = coordinate(point.x, old.left, old.width, new.left, new.width)
    y = coordinate(point.y, old.top, old.height, new.top, new.height)
    # A point originally inside the frame remains on an actual pixel after a
    # shrink, even when rounding would land on the exclusive right/bottom edge.
    if old.left <= point.x < old.right and new.width >= 1:
        x = min(max(x, math.ceil(new.left)), math.ceil(new.right) - 1)
    if old.top <= point.y < old.bottom and new.height >= 1:
        y = min(max(y, math.ceil(new.top)), math.ceil(new.bottom) - 1)
    if after.source_size is not None:
        width, height = after.source_size
        x = min(max(0, x), width - 1)
        y = min(max(0, y), height - 1)
    return FeaturePoint(x, y, point.space)


class FrameGeometryTransaction:
    def __init__(self, document: FrameDocument, origin, element_ids, feature_ids):
        self.document = document
        self.origin = tuple(origin)
        self.delta = (0, 0)
        self.geometries = None
        self.token = document.context_token()
        self.elements = {key: document.elements[key] for key in element_ids}
        self.features = {key: document.features[key] for key in feature_ids}
        self.element_snapshots = {
            key: ElementGeometrySnapshot.capture(item)
            for key, item in self.elements.items()
        }
        self.feature_snapshots = {
            key: FeatureGeometrySnapshot.capture(item)
            for key, item in self.features.items()
        }
        self.contexts = {key: document.geometry_context(key) for key in self.elements}
        self._preview_pending = False
        self.feature_versions = {
            key: (
                item.updated_at,
                int(item.properties.get("geometry_revision", 0)),
                getattr(item.geometry, "geometry_revision", 0),
            )
            for key, item in self.features.items()
        }

    def current(self):
        c = self.document
        return (
            self.token == c.context_token()
            and all(
                c.elements.get(key) is item
                and item.geometry_revision
                == self.element_snapshots[key].geometry_revision
                for key, item in self.elements.items()
            )
            and all(
                c.features.get(key) is item
                and self.feature_versions[key]
                == (
                    item.updated_at,
                    int(item.properties.get("geometry_revision", 0)),
                    getattr(item.geometry, "geometry_revision", 0),
                )
                for key, item in self.features.items()
            )
        )

    def apply(self, dx, dy):
        for key, snapshot in self.element_snapshots.items():
            snapshot.apply_translation(self.elements[key], dx, dy)
        for key, snapshot in self.feature_snapshots.items():
            snapshot.apply(self.features[key], dx, dy)
        self._publish_preview()

    def apply_geometries(self, geometries):
        """Preview Geometry V1 plans without publishing a new revision."""
        self.restore()
        self.geometries = dict(geometries)
        for (kind, key), geometry in self.geometries.items():
            if kind == "element":
                self.elements[key].geometry_v1 = replace(
                    geometry,
                    geometry_revision=self.element_snapshots[key].geometry_revision,
                )
            else:
                feature = self.features[key]
                snapshot = self.feature_snapshots[key]
                original = snapshot.geometry.geometry_v1
                feature.geometry = FeatureGeometry.from_geometry_v1(
                    replace(geometry, geometry_revision=original.geometry_revision)
                )
                committed_geometry = feature.geometry.geometry_v1
                feature.point = _transform_feature_point(snapshot.point, original, committed_geometry)
                feature.target_point = _transform_feature_point(snapshot.target, original, committed_geometry)
                if feature.target_point is not None:
                    from screen_selector.selector.domain.feature_geometry import (
                        target_offset,
                    )

                    feature.target_offset = target_offset(
                        feature.geometry, feature.target_point
                    )

        self._publish_preview()

    def restore(self):
        c = self.document
        for key, snapshot in self.element_snapshots.items():
            if (
                c.elements.get(key) is self.elements[key]
                and self.elements[key].geometry_revision == snapshot.geometry_revision
            ):
                snapshot.restore(self.elements[key])
        for key, snapshot in self.feature_snapshots.items():
            item = self.features[key]
            if c.features.get(key) is item and self.feature_versions[key] == (
                item.updated_at,
                int(item.properties.get("geometry_revision", 0)),
                getattr(item.geometry, "geometry_revision", 0),
            ):
                snapshot.apply(self.features[key])

    def allowed(self):
        return self.document.allow_geometry(tuple(self.elements), tuple(self.features))

    def _publish_preview(self):
        changed = any(
            snapshot.differs_from(self.elements[key])
            for key, snapshot in self.element_snapshots.items()
        )
        if changed != self._preview_pending:
            self._preview_pending = changed
            self.document.preview_geometry(self.contexts, pending=changed)

    def cancel(self):
        self.restore()
        if self._preview_pending:
            self._preview_pending = False
            self.document.preview_geometry(self.contexts, pending=False)

    def finish(self, *, label=None, reason="geometry_changed", approved_geometries: Mapping | None = None):
        """Commit a gesture, or an exact plan already reviewed by a trusted host.

        Reviewed plans retain all owner admission/current/postcondition checks.
        They only mark derived results stale; no additional refresh is approved.
        """
        try:
            return self._finish(label=label, reason=reason, approved_geometries=approved_geometries)
        finally:
            if self._preview_pending:
                self._preview_pending = False
                self.document.preview_geometry(self.contexts, pending=False)

    def _finish(self, *, label, reason, approved_geometries):
        c = self.document
        valid = self.current() and self.allowed() and (
            approved_geometries is None or
            (self.geometries is not None and self.geometries == dict(approved_geometries))
        )
        changed_elements = tuple(
            key
            for key, snapshot in self.element_snapshots.items()
            if snapshot.differs_from(self.elements[key])
        )
        changed_features = tuple(
            key
            for key, snapshot in self.feature_snapshots.items()
            if snapshot != FeatureGeometrySnapshot.capture(self.features[key])
        )
        self.restore()
        if not valid or not (changed_elements or changed_features):
            return False
        resolved = None
        context = c.geometry_context(changed_elements[0]) if changed_elements else None
        if changed_elements and approved_geometries is None:
            pending = GeometryEditSession(
                changed_elements[0],
                context,
                snapshots={
                    key: self.element_snapshots[key] for key in changed_elements
                },
                draft_changed=True,
            )
            resolved = c.approve_geometry(pending)
            if not resolved.commit:
                return False
        if not self.current() or not self.allowed():
            return False

        def commit():
            if self.geometries is not None:
                self.apply_geometries(self.geometries)
            else:
                self.apply(*self.delta)
            for key in changed_elements:
                item = self.elements[key]
                item.geometry_revision = (
                    self.element_snapshots[key].geometry_revision + 1
                )
            for key in changed_features:
                item = self.features[key]
                if item.geometry is not None:
                    item.geometry.geometry_revision += 1
                item.properties["geometry_revision"] = (
                    int(item.properties.get("geometry_revision", 0)) + 1
                )
                item.mark_assets_stale(reason)
                item.touch()
            c.refresh_feature_geometry(changed_features)
            c.invalidate_geometry(changed_elements, changed_features, reason=reason)
            return True

        if not c.mutate_geometry(
            commit,
            element_ids=changed_elements,
            feature_ids=changed_features,
            label=label,
        ):
            return False
        c.publish_geometry(changed_elements, changed_features, context, resolved)
        return True
