from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from ..core.sam_base import BaseSAMCVMethod


class MobileSAMCVMethod(BaseSAMCVMethod):
    """MobileSAM — lightweight model (~10 MB), runs on CPU."""

    name = "SAM-Mobile"
    @property
    def display_name(self):
        return QCoreApplication.translate("CVOperationNames", "SAM (Mobile)")
    step_type = "mobile_sam"
    backend_name = "mobile_sam"
