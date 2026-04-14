from __future__ import annotations

from ..core.sam_base import BaseSAMCVMethod


class FastSAMCVMethod(BaseSAMCVMethod):
    """FastSAM — быстрый SAM на базе YOLO."""

    name = "SAM-Fast"
    display_name = "SAM (Fast)"
    step_type = "fast_sam"
    backend_name = "fast_sam"
