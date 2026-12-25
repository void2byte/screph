"""
Base class for SAM-based CV methods.

All three SAM methods (MobileSAM, FastSAM, EfficientSAM) share the same
interface and differ only in ``backend_name``. This mixin provides
common ``run()``, ``run_with_point()``, and ``run_as_step()`` implementations.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Tuple

import cv2
import numpy as np
from PySide6.QtCore import QCoreApplication
from utils.qt_threading import require_qt_gui_thread

from .nodes import PromptSegmentationMethod
from .mixins import ContoursFiltersMixin, MorphologyMixin, OutputModePreviewMixin
from .schema import ParamDef
from .schema_helpers import (
    contour_filter_params,
    defaults_from_schema,
    morphology_params,
    output_mode_param,
)
from .types import CVResult
from ..runtime_dependency_ui import open_runtime_dependency_settings_from_panel
from ...utils.roi import numpy_mask_to_qimage

logger = logging.getLogger(__name__)


class BaseSAMCVMethod(
    PromptSegmentationMethod,
    MorphologyMixin,
    ContoursFiltersMixin,
    OutputModePreviewMixin,
):
    """Common base class for SAM methods.

    Subclasses only set ``name``, ``display_name``, ``step_type``
    and ``backend_name``.
    """

    backend_name: str = ""  # "mobile_sam" | "fast_sam" | "efficient_sam"
    category = "ai"
    presentation_support = "exact_mask"

    # ── Parameters ─────────────────────────────────────────────

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            *morphology_params(),
            *contour_filter_params(),
            output_mode_param("auto"),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    # ── Helpers ─────────────────────────────────────────────────

    def _acquire_backend(self, panel=None):
        from vision.sam.sam_inference import acquire_backend

        settings_manager = getattr(getattr(panel, "mw", None), "settings_manager", None)
        return acquire_backend(self.backend_name, settings_manager=settings_manager,
                               owner_key=getattr(panel, "sam_settings_owner_key", None),
                               cancelled=getattr(panel, "sam_cancelled", None))

    def _post_process(
        self,
        roi_img: np.ndarray,
        mask: np.ndarray,
        params: Dict[str, Any],
    ) -> Tuple[np.ndarray, list, Dict[str, Any]]:
        """Apply morphology + contour extraction."""
        mask = self._apply_morph_ops(params, mask)
        filters = self._get_contour_filters(params, default_area_min=10.0)
        contours, stats = self._extract_contours(mask, filters)
        metrics: Dict[str, Any] = {
            "mask_pixels": int(np.count_nonzero(mask)),
        }
        if isinstance(stats, dict):
            metrics.update(stats)
        return mask, contours, metrics

    def _handle_import_error(self, panel, error: ImportError) -> CVResult:
        """Show user-friendly error when dependencies missing."""
        msg = str(error)
        if panel is not None:
            if require_qt_gui_thread("show SAM dependency error dialog", logger):
                try:
                    from PySide6.QtWidgets import QMessageBox
                    from ui_common.non_blocking_dialogs import show_non_blocking_action_message
                    msg_box = QMessageBox(panel)
                    msg_box.setIcon(QMessageBox.Icon.Warning)
                    msg_box.setWindowTitle(
                        QCoreApplication.translate("BaseSAMCVMethod", "Ошибка")
                    )
                    msg_box.setText(
                        QCoreApplication.translate(
                            "BaseSAMCVMethod",
                            "SAM runtime-зависимость недоступна.",
                        )
                    )
                    msg_box.setInformativeText(
                        QCoreApplication.translate(
                            "BaseSAMCVMethod",
                            "Установите или почините ML runtime через общий "
                            "раздел «Компоненты и среды» Screph.\n\n{}",
                        ).format(msg)
                    )
                    open_btn = msg_box.addButton(
                        QCoreApplication.translate(
                            "BaseSAMCVMethod",
                            "Открыть ML-зависимости",
                        ),
                        QMessageBox.ActionRole,
                    )
                    msg_box.addButton(
                        QCoreApplication.translate("BaseSAMCVMethod", "Закрыть"),
                        QMessageBox.RejectRole,
                    )
                    show_non_blocking_action_message(
                        msg_box,
                        {open_btn: lambda: open_runtime_dependency_settings_from_panel(panel, "ml.runtime")},
                    )
                except Exception:
                    logger.exception("Failed to show SAM dependency error dialog")
        logger.error("SAM import error: %s", msg)
        return CVResult.failure(
            msg,
            code="sam_backend_unavailable",
            source=self.step_type or self.name,
            mask=None,
            contours=None,
            preview_qimg=None,
        )

    # ── UI mode (auto segment ROI) ─────────────────────────────

    def run(
        self,
        panel,
        roi_img: np.ndarray,
        params: Dict[str, Any],
        *,
        force_save: bool = False,
    ) -> CVResult:
        try:
            with self._acquire_backend(panel) as backend:
                raw_mask, raw_contours, raw_metrics = backend.segment_auto(roi_img)
                raw_metrics = {**(raw_metrics or {}), "sam_model": backend.provenance}
        except ImportError as e:
            return self._handle_import_error(panel, e)
        except Exception as e:
            logger.exception("SAM auto segment failed: %s", e)
            return CVResult.failure(
                str(e),
                code="sam_auto_segment_failed",
                source=self.step_type or self.name,
                details={"exception_type": type(e).__name__},
                mask=None,
                contours=None,
                preview_qimg=None,
            )

        if raw_mask is None:
            return CVResult.empty(mask=None, contours=None, preview_qimg=None)

        mask, contours, metrics = self._post_process(roi_img, raw_mask, params)
        if raw_metrics:
            metrics.update(raw_metrics)

        preview = numpy_mask_to_qimage(mask)
        preview = self._finalize_preview(roi_img, mask, preview, params)

        return CVResult(
            mask=mask, contours=contours, metrics=metrics, preview_qimg=preview,
        )

    # ── Point-prompt (click) ───────────────────────────────────

    def run_with_point(
        self,
        panel,
        current_img: np.ndarray,
        point_xy: Tuple[int, int],
        params: Dict[str, Any],
    ) -> CVResult:
        try:
            with self._acquire_backend(panel) as backend:
                raw_mask, raw_metrics = backend.segment_with_point(current_img, point_xy)
                raw_metrics = {**(raw_metrics or {}), "sam_model": backend.provenance}
        except ImportError as e:
            return self._handle_import_error(panel, e)
        except Exception as e:
            logger.exception("SAM point segment failed: %s", e)
            return CVResult.failure(
                str(e),
                code="sam_point_segment_failed",
                source=self.step_type or self.name,
                details={"exception_type": type(e).__name__},
                mask=None,
                contours=None,
                preview_qimg=None,
            )

        if raw_mask is None:
            return CVResult.empty(mask=None, contours=None, preview_qimg=None)

        mask, contours, metrics = self._post_process(current_img, raw_mask, params)
        if raw_metrics:
            metrics.update(raw_metrics)

        preview = numpy_mask_to_qimage(mask)
        preview = self._finalize_preview(current_img, mask, preview, params)

        return CVResult(
            mask=mask, contours=contours, metrics=metrics, preview_qimg=preview,
        )

    # ── Pipeline mode ──────────────────────────────────────────

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        try:
            with self._acquire_backend(panel) as backend:
                raw_mask, raw_contours, raw_metrics = backend.segment_auto(img)
                raw_metrics = {**(raw_metrics or {}), "sam_model": backend.provenance}
        except ImportError as e:
            return CVResult.failure(
                str(e),
                code="sam_backend_unavailable",
                source=self.step_type or self.name,
            )

        except Exception as e:
            return CVResult.failure(
                str(e),
                code="sam_auto_segment_failed",
                source=self.step_type or self.name,
                details={"exception_type": type(e).__name__},
            )

        if raw_mask is None:
            return CVResult.empty()

        mask, contours, metrics = self._post_process(img, raw_mask, params)
        if raw_metrics:
            metrics.update(raw_metrics)
        return CVResult(mask=mask, contours=contours, metrics=metrics)
