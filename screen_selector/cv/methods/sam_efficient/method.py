from __future__ import annotations

from ..core.sam_base import BaseSAMCVMethod


class EfficientSAMCVMethod(BaseSAMCVMethod):
    """EfficientSAM — баланс скорость/качество от Meta."""

    name = "SAM-Efficient"
    display_name = "SAM (Efficient)"
    step_type = "efficient_sam"
    backend_name = "efficient_sam"
