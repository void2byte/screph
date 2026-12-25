"""Worker-side publication of immutable, source-bound selection contexts."""
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from ide_interaction.agent_handoff_v2.adapters import DeliveryResource
from ide_interaction.agent_handoff_v2.contracts import SelectionContext
from ide_interaction.agent_handoff_v2.snapshot import ensure_current_generation
from .selection_handoff_capture import encode_selection


@dataclass(frozen=True)
class SelectionSnapshot:
    element_id: str
    selected_ide: str
    target_workspace: str
    settings_fingerprint: tuple[str, ...]
    task_label: str
    canonical_project_path: str
    task_context: dict[str, Any]
    delivery_resources: tuple[DeliveryResource, ...] = ()
    freshness_fingerprint: tuple[Any, ...] = ()
    project_file_policy: dict = field(default_factory=lambda: {"copy_categories": []})


def prepare_selection_snapshot(snapshot, capture):
    published = ensure_current_generation(Path(snapshot.canonical_project_path), project_file_policy=snapshot.project_file_policy)
    visual, resources = encode_selection(capture, snapshot.element_id)
    context = SelectionContext(
        **snapshot.task_context,
        project_id=published.manifest.project_id,
        base_generation={"generation_id": published.manifest.generation_id,
                         "manifest_sha256_bytes": published.manifest_sha256_bytes},
        visual_evidence=visual,
    )
    return replace(snapshot, task_context=SelectionContext.from_dict(context.to_dict()).to_dict(),
                   delivery_resources=resources)
