"""Prepared project data and the explicit receipt of a document replacement."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from screen_selector.selector.domain.canvas_layers import CanvasLayerStack
from screen_selector.selector.domain.canvas_object_state import CanvasObjectProjectState
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from .project_package_reader import ProjectPackageReadResult


PROJECT_PAYLOAD_SECTION_KEYS = (
    "camera_calibration_library", "gui_elements", "image_features", "feature_matches",
    "edges", "tree_modules", "feature_operation_history", "canvas_object_state", "canvas_layer_state", "project_import",
)


@dataclass(frozen=True)
class PreparedProjectDomain:
    graph_manager: GraphManager
    features: dict
    feature_matches: dict
    markup_groups: dict
    elements_data: dict
    uuid_to_numeric_id: dict
    numeric_id_to_uuid: dict
    object_state: CanvasObjectProjectState
    layer_stack: CanvasLayerStack
    tree_modules: list[dict]
    feature_operation_history: list[dict]
    calibration_library: dict | None


@dataclass(frozen=True)
class PreparedProjectMetadata:
    current_project_id: str
    current_project_dir: str
    current_artifact_root_rel: str
    current_cv_result_manifest_path: str
    current_manifest_index: Any
    current_project_payload_snapshot: dict
    current_save_diagnostics: dict
    current_save_profile_payload: dict
    current_platform_target: dict
    current_cv_delivery_profile: dict
    current_capture_context: dict
    current_sequence_experiment_library_state: dict
    current_named_graph_artifact_library_state: dict
    current_cv_variant_library_state: dict


@dataclass(frozen=True)
class PreparedProjectRegion:
    region_id: str
    image_path: str
    kind: str
    rgba: np.ndarray


@dataclass(frozen=True)
class PreparedProjectLoad:
    attempt_id: str
    read_result: ProjectPackageReadResult
    domain: PreparedProjectDomain
    metadata: PreparedProjectMetadata
    source: CanvasImageSource | None
    image_context: CanvasImageContext
    regions: tuple[PreparedProjectRegion, ...]
    timeline_selection: object | None
    report: dict
    elements_loaded: bool
    edges_loaded: bool


@dataclass(frozen=True)
class ProjectLoadReceipt:
    attempt_id: str
    project_id: str
    project_generation: int
    entry_path: str
    canonical_path: str
    source_revision: int
    context_revision: int

    def to_dict(self) -> dict:
        return {"committed": True, **asdict(self)}


@dataclass(frozen=True)
class ProjectLoadResult:
    committed: bool
    elements_loaded: bool
    edges_loaded: bool
    report: dict
    receipt: ProjectLoadReceipt | None = None
