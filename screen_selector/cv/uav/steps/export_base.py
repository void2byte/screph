from __future__ import annotations

from ...methods.core.nodes import TypedCVMethod


class UavDevExportStep(TypedCVMethod):
    dev_only = True
    dev_feature_env = "SCREPH_UAV_ENABLE_DEV_EXPORT_STEPS"
