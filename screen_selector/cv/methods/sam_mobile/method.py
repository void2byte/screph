from __future__ import annotations

from ..core.sam_base import BaseSAMCVMethod


class MobileSAMCVMethod(BaseSAMCVMethod):
    """MobileSAM — легковесная модель (~10 MB), работает на CPU."""

    name = "SAM-Mobile"
    display_name = "SAM (Mobile)"
    step_type = "mobile_sam"
    backend_name = "mobile_sam"
