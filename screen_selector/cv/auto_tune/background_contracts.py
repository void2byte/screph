"""Immutable admission and completion contracts for object-bound CV tuning."""

from dataclasses import dataclass
import json
from typing import Any

from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.shared.selection_context import SelectionContextToken


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True, slots=True)
class BackgroundCVTarget:
    request_id: str
    element_id: str
    element_uuid: str
    project_generation: int
    project_ref: str
    session_path: str
    selection_context_json: str
    geometry_json: str
    source_identity_json: str
    binding_before_json: str
    editor_before_json: str

    @property
    def context(self) -> SelectionContextToken:
        return SelectionContextToken.from_value(json.loads(self.selection_context_json))

    @property
    def owner_id(self) -> str:
        return "background-roi:" + self.request_id


@dataclass(frozen=True, slots=True)
class BackgroundCVInput:
    target: BackgroundCVTarget
    input_snapshot: CVPanelInputSnapshot
    canonical_image: Any
    analysis_image: Any
    request_image: Any
    mode: str
    params_json: str
    settings_json: str
    cv_mode: str
    schemas: Any
    defaults_json: str
    tuner: Any
    config: Any
    sam_settings_owner_key: str = ""
    calibration_source_json: str = ""
    parallel_limit: int = 4


@dataclass(frozen=True, slots=True)
class BackgroundCVReceipt:
    request_id: str
    element_id: str
    element_uuid: str
    accepted: bool
    reason: str
    execution_recipe_hash: str = ""
    run_id: str = ""
    artifact_ref: str = ""


@dataclass(frozen=True, slots=True)
class BackgroundCVStatus:
    request_id: str
    element_id: str
    state: str
    message: str = ""
    recommendation_json: str = ""
    receipt: BackgroundCVReceipt | None = None
