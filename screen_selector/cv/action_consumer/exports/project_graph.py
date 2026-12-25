"""Project graph patch/export helpers for Action CV targets."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.persistence.serializers import screen_element_from_dict

from ..domain.manifests import ActionCvArtifactLayout
from .revision import validate_project_graph_export
from screph_process.messages import QT_TRANSLATE_NOOP

ACTION_CV_PROJECT_GRAPH_PATCH_JSON = "project_graph_patch.json"


@dataclass(frozen=True)
class ActionCvProjectGraphPatchResult:
    accepted_total: int
    patch_path: Path

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted_total": self.accepted_total,
            "patch_path": str(self.patch_path),
        }


@dataclass(frozen=True)
class ActionCvProjectGraphImportResult:
    imported_total: int
    added_total: int
    updated_total: int
    skipped_total: int
    element_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "imported_total": self.imported_total,
            "added_total": self.added_total,
            "updated_total": self.updated_total,
            "skipped_total": self.skipped_total,
            "element_ids": list(self.element_ids),
        }


@dataclass(frozen=True)
class ActionCvProjectGraphPatchExporter:
    layout: ActionCvArtifactLayout

    def export(
        self,
        *,
        screen_elements: list[dict[str, Any]],
        targets_path: Path,
        export_manifest_path: Path,
        review_revision: str,
    ) -> ActionCvProjectGraphPatchResult:
        patch_path = self.layout.exports_dir / ACTION_CV_PROJECT_GRAPH_PATCH_JSON
        payload = {
            "json_role": "action_cv_project_graph_patch",
            "schema_version": 1,
            "mode": "upsert_by_action_cv_candidate",
            "accepted_total": len(screen_elements),
            "review_revision": str(review_revision or ""),
            "source_artifacts": {
                "screen_elements": "screen_elements.jsonl",
                "targets": targets_path.name,
                "export_manifest": export_manifest_path.name,
            },
            "gui_elements": screen_elements,
            "edges": [],
        }
        _write_json(patch_path, payload)
        return ActionCvProjectGraphPatchResult(
            accepted_total=len(screen_elements),
            patch_path=patch_path,
        )


@dataclass(frozen=True)
class ActionCvProjectGraphImporter:
    layout: ActionCvArtifactLayout

    @classmethod
    def for_recording(
        cls,
        recording_dir: str | Path,
    ) -> "ActionCvProjectGraphImporter":
        return cls(ActionCvArtifactLayout.for_recording(recording_dir))

    def import_into_canvas_controller(
        self,
        canvas_controller: object,
        *,
        patch_path: Path | None = None,
    ) -> ActionCvProjectGraphImportResult:
        def operation() -> ActionCvProjectGraphImportResult:
            graph_manager = getattr(canvas_controller, "graph_manager", None)
            elements_map = getattr(canvas_controller, "elements_map", None)
            result = self.import_into_graph_manager(
                graph_manager,
                elements_map=elements_map if isinstance(elements_map, dict) else None,
                patch_path=patch_path,
            )
            refresher = getattr(
                canvas_controller,
                "refresh_elements_from_graph_manager",
                None,
            )
            if callable(refresher):
                refresher()
            else:
                updater = getattr(canvas_controller, "update_view", None)
                if callable(updater):
                    updater()
            return result

        gateway = getattr(
            canvas_controller,
            "_project_mutation_gateway",
            lambda: None,
        )()
        if gateway is None:
            return operation()
        return gateway.run(operation, label=QT_TRANSLATE_NOOP(
            "HistoryEntry",
            "Импортировать CV-элементы",
        ))

    def import_into_graph_manager(
        self,
        graph_manager: object,
        *,
        elements_map: dict[str, ScreenElement] | None = None,
        patch_path: Path | None = None,
    ) -> ActionCvProjectGraphImportResult:
        payload, _review_revision = validate_project_graph_export(
            self.layout,
            patch_path=patch_path,
        )
        raw_elements = payload.get("gui_elements")
        if not isinstance(raw_elements, list):
            raise ValueError("Action CV project graph patch has no gui_elements array")

        imported = 0
        added = 0
        updated = 0
        skipped = 0
        element_ids: list[str] = []
        for element_payload in raw_elements:
            if not isinstance(element_payload, dict):
                skipped += 1
                continue
            try:
                incoming = screen_element_from_dict(element_payload)
            except Exception:
                skipped += 1
                continue
            candidate_id = _candidate_id(incoming)
            if not candidate_id:
                skipped += 1
                continue
            existing = _find_existing_action_cv_element(
                candidate_id,
                graph_manager=graph_manager,
                elements_map=elements_map,
            )
            if existing is not None:
                _update_screen_element(existing, incoming)
                _sync_graph_node(graph_manager, existing)
                if elements_map is not None and existing.id:
                    elements_map[str(existing.id)] = existing
                imported += 1
                updated += 1
                element_ids.append(str(existing.id or ""))
                continue
            added_id = _add_screen_element(
                incoming,
                graph_manager=graph_manager,
                elements_map=elements_map,
            )
            if not added_id:
                skipped += 1
                continue
            imported += 1
            added += 1
            element_ids.append(str(added_id))

        return ActionCvProjectGraphImportResult(
            imported_total=imported,
            added_total=added,
            updated_total=updated,
            skipped_total=skipped,
            element_ids=tuple(element_ids),
        )


def _candidate_id(element: ScreenElement) -> str:
    properties = getattr(element, "properties", {}) or {}
    return str(properties.get("candidate_id") or "").strip()


def _find_existing_action_cv_element(
    candidate_id: str,
    *,
    graph_manager: object,
    elements_map: dict[str, ScreenElement] | None,
) -> ScreenElement | None:
    for element in _iter_screen_elements(getattr(graph_manager, "elements", None)):
        if _candidate_id(element) == candidate_id:
            return element
    for element in _iter_screen_elements(elements_map):
        if _candidate_id(element) == candidate_id:
            return element
    return None


def _iter_screen_elements(source: object) -> tuple[ScreenElement, ...]:
    if not isinstance(source, dict):
        return ()
    return tuple(
        element for element in source.values() if isinstance(element, ScreenElement)
    )


def _update_screen_element(existing: ScreenElement, incoming: ScreenElement) -> None:
    existing.x1 = incoming.x1
    existing.y1 = incoming.y1
    existing.x2 = incoming.x2
    existing.y2 = incoming.y2
    existing.name = incoming.name
    existing.element_type = incoming.element_type
    existing.description_human = incoming.description_human
    existing.description_llm_prompt = incoming.description_llm_prompt
    existing.ocr_text = incoming.ocr_text
    existing.ocr_confidence = incoming.ocr_confidence
    existing.properties = dict(incoming.properties)
    existing.image_series = list(incoming.image_series)


def _add_screen_element(
    element: ScreenElement,
    *,
    graph_manager: object,
    elements_map: dict[str, ScreenElement] | None,
) -> str:
    add_element = getattr(graph_manager, "add_element", None)
    if callable(add_element):
        element_id = add_element(element)
        if element_id:
            if elements_map is not None:
                elements_map[str(element_id)] = element
            return str(element_id)
    if elements_map is None:
        return ""
    element_id = str(element.id or element.uuid_val or "")
    if not element_id:
        return ""
    elements_map[element_id] = element
    return element_id


def _sync_graph_node(graph_manager: object, element: ScreenElement) -> None:
    graph = getattr(graph_manager, "graph", None)
    element_id = str(getattr(element, "id", "") or "")
    if not element_id or not hasattr(graph, "has_node"):
        return
    try:
        if not graph.has_node(element_id):
            return
        graph.nodes[element_id]["label"] = element.name or f"Element {element_id}"
        graph.nodes[element_id]["uuid_val"] = element.uuid_val
        graph.nodes[element_id]["data"] = element
    except Exception:
        return


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    fd, temporary_text = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    temporary = Path(temporary_text)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
