"""Qt-free roles and policy vocabulary for CV panel executions."""

from __future__ import annotations

from enum import StrEnum


class CVPanelRole(StrEnum):
    MAIN_ROI = "main_roi"
    PRESENTATION_FULL_IMAGE = "presentation_full_image"


class CVInputPolicy(StrEnum):
    SELECTED_ROI = "selected_roi"
    CANONICAL_FULL_IMAGE = "canonical_full_image"
    PRESENTATION_MATERIAL = "presentation_material"


class CVResultPolicy(StrEnum):
    MAIN_RESULT_HISTORY = "main_result_history"
    PRESENTATION_MATERIAL = "presentation_material"


class CVStatePolicy(StrEnum):
    MAIN_SHARED = "main_shared"
    PRESENTATION_LOCAL = "presentation_local"


class CVSettingsPolicy(StrEnum):
    LIVE_MAIN = "live_main"
    IMMUTABLE_SNAPSHOT = "immutable_snapshot"


class CVMethodCatalogPolicy(StrEnum):
    MAIN_CATALOG = "main_catalog"
    PRESENTATION_ELIGIBLE_ONLY = "presentation_eligible_only"


class CVHistoryPolicy(StrEnum):
    MAIN_UNDO_HISTORY = "main_undo_history"
    PRESENTATION_LOCAL = "presentation_local"
    DISABLED = "disabled"


class CVOverlayPolicy(StrEnum):
    CANONICAL = "canonical"
    PRESENTATION = "presentation"
    DISABLED = "disabled"


class CVJobPolicy(StrEnum):
    MAIN_MANUAL = "main_manual"
    PRESENTATION_MANUAL = "presentation_manual"


class CVExecutionResourceClass(StrEnum):
    CPU = "cpu"
    GPU = "gpu"
    EXTERNAL_PROCESS = "external_process"

