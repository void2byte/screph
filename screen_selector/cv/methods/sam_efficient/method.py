from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from ..core.sam_base import BaseSAMCVMethod


class EfficientSAMCVMethod(BaseSAMCVMethod):
    """EfficientSAM — a speed/quality balance from Meta."""

    name = "SAM-Efficient"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "SAM (Efficient)")
    step_type = "efficient_sam"
    backend_name = "efficient_sam"
