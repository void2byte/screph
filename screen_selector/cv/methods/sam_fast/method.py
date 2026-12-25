from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from ..core.sam_base import BaseSAMCVMethod


class FastSAMCVMethod(BaseSAMCVMethod):
    """FastSAM — fast SAM based on YOLO."""

    name = "SAM-Fast"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "SAM (Fast)")
    step_type = "fast_sam"
    backend_name = "fast_sam"
