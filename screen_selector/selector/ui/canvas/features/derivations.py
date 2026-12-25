from __future__ import annotations
import copy
import logging
from PySide6.QtCore import QRectF
from PySide6.QtWidgets import QInputDialog
from screen_selector.selector.application.annotation_requirement_policy import (
    ACTION_FEATURE_CONVERTED_TO_PATTERN,
    ACTION_FEATURE_DERIVED_REGION_CREATED,
    ACTION_FEATURE_DUPLICATED,
    ACTION_FEATURE_GRID_CREATED,
    ACTION_FEATURE_STATIC_DIFF_CREATED,
)
from screen_selector.selector.domain.feature_geometry import (
    adjacent_geometry,
    target_offset,
)
from ..geometry_qt_adapter import geometry_from_rect
from screen_selector.selector.domain.feature_sampling import (
    summarize_static_diff,
    summarize_grid,
    summarize_region,
)
from screen_selector.selector.domain.features import (
    FeatureKind,
    ImagePrimitiveFeature,
    new_feature_id,
    utc_now_iso,
)
from PySide6.QtCore import QCoreApplication

logger = logging.getLogger(__name__)

_UNSET = object()


class FeatureDerivations:
    def __init__(self, context, policy, store):
        self.context = context
        self.policy = policy
        self.store = store

    def create_static_diff_feature(
        self, base_feature_id: str, compare_feature_id: str, *, threshold: int = 16
    ) -> str | None:
        base_feature = self.context.features_cache.get(str(base_feature_id or ""))
        compare_feature = self.context.features_cache.get(str(compare_feature_id or ""))
        if not (
            base_feature
            and compare_feature
            and (base_feature.geometry is not None)
            and (compare_feature.geometry is not None)
        ):
            return None
        if not self.policy._ensure_source_image_for_operation("static_diff"):
            return None
        diff = summarize_static_diff(
            self.context._canonical_pixmap(),
            base_feature.geometry,
            compare_feature.geometry,
            threshold=threshold,
        )
        if not diff:
            return None
        geometry = self._combined_geometry(
            base_feature.geometry, compare_feature.geometry
        )
        feature = ImagePrimitiveFeature(
            kind=FeatureKind.STATIC_DIFF,
            name="Static diff",
            geometry=geometry,
            diff=diff,
            base_feature_id=base_feature.id,
            compare_feature_id=compare_feature.id,
            summary={
                "diff_percent": diff.get("diff_percent", 0.0),
                "changed_pixels": diff.get("changed_pixels", 0),
            },
        )
        if self.store._add_feature(feature, action=ACTION_FEATURE_STATIC_DIFF_CREATED):
            return feature.id
        return None

    def duplicate_feature(self, feature_id: str) -> str | None:
        source = self.context.features_cache.get(str(feature_id or ""))
        if source is None:
            return None
        if not self.policy._feature_mutation_allowed(source, "duplicate_feature"):
            return None
        clone = copy.deepcopy(source)
        clone.id = new_feature_id()
        clone.display_id = ""
        clone.name = f"{source.display_name} copy"
        clone.asset_ref = ""
        clone.mask_ref = ""
        clone.preview_ref = ""
        clone.asset_meta = {}
        clone.created_at = utc_now_iso()
        clone.updated_at = clone.created_at
        if self.store._add_feature(clone, action=ACTION_FEATURE_DUPLICATED):
            return clone.id
        return None

    def convert_feature_to_pattern(self, feature_id: str) -> str | None:
        source = self.context.features_cache.get(str(feature_id or ""))
        if source is None or source.geometry is None:
            return None
        if not self.policy._feature_kind_allowed(
            FeatureKind.PATTERN, "convert_feature_to_pattern"
        ):
            return None
        if not self.policy._ensure_source_image_for_operation(
            "convert_feature_to_pattern"
        ):
            return None
        geometry = copy.deepcopy(source.geometry)
        target = geometry.center
        feature = ImagePrimitiveFeature(
            kind=FeatureKind.PATTERN,
            name=f"{source.display_name} pattern",
            description_human=source.description_human,
            geometry=geometry,
            summary=summarize_region(self.context._canonical_pixmap(), geometry),
            target_point=target,
            target_offset=target_offset(geometry, target),
            pattern={
                "similarity": 0.8,
                "exact": False,
                "resize_factor": 1.0,
                "has_mask": False,
            },
            owner_element_id=source.owner_element_id,
        )
        if self.store._add_feature(feature, action=ACTION_FEATURE_CONVERTED_TO_PATTERN):
            return feature.id
        return None

    def create_grid_from_feature(
        self, feature_id: str, *, rows: int = 3, cols: int = 3
    ) -> str | None:
        source = self.context.features_cache.get(str(feature_id or ""))
        if source is None or source.geometry is None:
            return None
        if not self.policy._feature_kind_allowed(
            FeatureKind.REGION_GRID, "create_grid_from_feature"
        ):
            return None
        if not self.policy._ensure_source_image_for_operation("create_region_grid"):
            return None
        geometry = copy.deepcopy(source.geometry)
        feature = ImagePrimitiveFeature(
            kind=FeatureKind.REGION_GRID,
            name=f"{source.display_name} grid",
            description_human=source.description_human,
            geometry=geometry,
            summary=summarize_region(self.context._canonical_pixmap(), geometry),
            grid=summarize_grid(
                self.context._canonical_pixmap(), geometry, rows=rows, cols=cols
            ),
            owner_element_id=source.owner_element_id,
        )
        if self.store._add_feature(feature, action=ACTION_FEATURE_GRID_CREATED):
            return feature.id
        return None

    def create_derived_region_feature(
        self, feature_id: str, *, operation: str, amount: int = 32
    ) -> str | None:
        source = self.context.features_cache.get(str(feature_id or ""))
        if source is None or source.geometry is None:
            return None
        if not self.policy._feature_kind_allowed(
            FeatureKind.REGION, "create_derived_region_feature"
        ):
            return None
        geometry = self._derived_region_geometry(
            source.geometry, operation=operation, amount=amount
        )
        if geometry is None or geometry.w <= 0 or geometry.h <= 0:
            return None
        feature = ImagePrimitiveFeature(
            kind=FeatureKind.REGION,
            name=f"{source.display_name} {self._derived_region_suffix(operation)}",
            geometry=geometry,
            summary=summarize_region(self.context._canonical_pixmap(), geometry),
            owner_element_id=source.owner_element_id,
            properties={
                "derived_from_feature_id": source.id,
                "derived_operation": str(operation or "").strip().lower(),
                "derived_amount_px": int(amount),
            },
        )
        if self.store._add_feature(
            feature, action=ACTION_FEATURE_DERIVED_REGION_CREATED
        ):
            return feature.id
        return None

    def _create_derived_region_with_prompt(
        self, feature_id: str, operation: str
    ) -> None:
        default_amount = 16 if operation in {"grow", "inset"} else 32
        amount, accepted = QInputDialog.getInt(
            self.context.view,
            QCoreApplication.translate("FeatureController", "Производная область"),
            QCoreApplication.translate("FeatureController", "Размер в пикселях:"),
            default_amount,
            1,
            10000,
            1,
        )
        if accepted:
            self.create_derived_region_feature(
                feature_id, operation=operation, amount=amount
            )

    def _derived_region_geometry(self, geometry, *, operation: str, amount: int):
        op = str(operation or "").strip().lower()
        value = max(0, int(amount))
        if value <= 0:
            return None
        if op == "grow":
            derived = geometry_from_rect(
                QRectF(
                    geometry.x - value,
                    geometry.y - value,
                    geometry.w + value * 2,
                    geometry.h + value * 2,
                )
            )
        elif op == "inset":
            next_w = geometry.w - value * 2
            next_h = geometry.h - value * 2
            if next_w <= 0 or next_h <= 0:
                return None
            derived = geometry_from_rect(
                QRectF(geometry.x + value, geometry.y + value, next_w, next_h)
            )
        elif op in {"left", "right", "above", "below"}:
            derived = adjacent_geometry(geometry, op, value)
        else:
            return None
        return self._clamp_geometry_to_image(derived)

    def _clamp_geometry_to_image(self, geometry):
        max_w = max_h = 0
        source = self.context._canonical_pixmap()
        try:
            if source is not None and (not source.isNull()):
                max_w = int(source.width())
                max_h = int(source.height())
        except Exception:
            max_w = max_h = 0
        if max_w <= 0 or max_h <= 0:
            return geometry
        left = max(0, int(geometry.x))
        top = max(0, int(geometry.y))
        right = min(max_w, int(geometry.x + geometry.w))
        bottom = min(max_h, int(geometry.y + geometry.h))
        if right <= left or bottom <= top:
            return None
        return geometry_from_rect(QRectF(left, top, right - left, bottom - top))

    @staticmethod
    def _derived_region_suffix(operation: str) -> str:
        op = str(operation or "").strip().lower()
        return {
            "grow": "grow",
            "inset": "inset",
            "left": "left",
            "right": "right",
            "above": "above",
            "below": "below",
        }.get(op, "derived")

    @staticmethod
    def _combined_geometry(base_geometry, compare_geometry):
        x1 = min(int(base_geometry.x), int(compare_geometry.x))
        y1 = min(int(base_geometry.y), int(compare_geometry.y))
        x2 = max(
            int(base_geometry.x + base_geometry.w),
            int(compare_geometry.x + compare_geometry.w),
        )
        y2 = max(
            int(base_geometry.y + base_geometry.h),
            int(compare_geometry.y + compare_geometry.h),
        )
        return geometry_from_rect(
            QRectF(float(x1), float(y1), float(x2 - x1), float(y2 - y1)),
            geometry_type="rect",
        )
