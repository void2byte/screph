"""Strict Agent Handoff v2 helpers for Screph Code mailboxes."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional

from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
from ide_interaction.agent_handoff_v2.control_store import ControlStore
from ide_interaction.agent_handoff_v2.receipts import export_delivery_receipt
from utils.app_paths import get_runtime_file


@dataclass(frozen=True)
class CodegenContextEnvelope:
    context_path: Path
    payload: dict[str, Any]


@dataclass(frozen=True)
class CvRecipeCodegenContextEnvelope:
    payload: dict[str, Any]


def _atomic_write_context(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_temp = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    temporary = Path(raw_temp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def build_cv_recipe_codegen_context(
    *,
    project_json_path: Path,
    cv_run_id: str = "",
) -> CvRecipeCodegenContextEnvelope:
    """Build typed CV codegen IR from canonical result artifacts."""

    from screen_selector.cv.result_store.contracts import ResultManifest
    from screen_selector.cv.result_store.recipe_persistence import (
        load_codegen_recipe_ir_from_run,
    )
    from project_core.storage import ArtifactStore

    project_path = Path(project_json_path).resolve(strict=True)
    project_payload = json.loads(project_path.read_text(encoding="utf-8"))
    artifact_root_rel = str(project_payload.get("artifact_root") or "").strip()
    manifest_rel = str(
        project_payload.get("cv_result_manifest_path") or ""
    ).strip()
    if not artifact_root_rel or not manifest_rel:
        return CvRecipeCodegenContextEnvelope(
            payload={
                "json_role": "cv_codegen_recipe_context",
                "schema_version": 1,
                "recipes": [],
                "unavailable_runs": [],
            }
        )

    project_root = project_path.parent.resolve()
    artifact_root = (project_root / artifact_root_rel).resolve()
    manifest_path = (project_root / manifest_rel).resolve()
    if not artifact_root.is_relative_to(project_root):
        raise ValueError("CV artifact root escapes the project directory")
    if not manifest_path.is_relative_to(project_root):
        raise ValueError("CV result manifest escapes the project directory")
    manifest = ResultManifest.from_dict(
        json.loads(manifest_path.read_text(encoding="utf-8"))
    )
    store = ArtifactStore(artifact_root)
    recipes: list[dict[str, Any]] = []
    unavailable_runs: list[dict[str, Any]] = []
    target_run_id = str(cv_run_id or "").strip()
    found_target = False
    for run in manifest.cv_runs:
        if target_run_id and run.run_id != target_run_id:
            continue
        found_target = found_target or run.run_id == target_run_id
        if str(run.execution_recipe_ref or "").strip():
            recipes.append(
                {
                    "run_id": run.run_id,
                    "execution_recipe_ref": run.execution_recipe_ref,
                    "ir": load_codegen_recipe_ir_from_run(store, run).to_dict(),
                }
            )
        else:
            unavailable_runs.append(
                {
                    "run_id": run.run_id,
                    "status": str(
                        dict(run.metadata or {}).get(
                            "reproducibility_status"
                        )
                        or "lineage_unknown"
                    ),
                    "reason": "execution_recipe_ref_missing",
                }
            )
    if target_run_id and not found_target:
        raise KeyError(f"Unknown CV run_id: {target_run_id}")
    return CvRecipeCodegenContextEnvelope(
        payload={
            "json_role": "cv_codegen_recipe_context",
            "schema_version": 1,
            "recipes": recipes,
            "unavailable_runs": unavailable_runs,
        }
    )


def build_codegen_context_payload(
    *,
    settings_manager: Any = None,
    workspace: Optional[Path] = None,
    project_json_path: Optional[Path] = None,
    guide_path: Optional[Path] = None,
    mode: str = "codegen",
    message: str = "Сгенерируй код для проекта.",
    publish: bool = True,
    control_store: ControlStore | None = None,
) -> CodegenContextEnvelope:
    """Build the only supported Screph Code mailbox contract."""

    context_path = get_runtime_file("settings_modules", "codegen_context.json")
    if project_json_path is None:
        raise ValueError("Agent Handoff v2 requires a canonical project")
    canonical = Path(project_json_path).resolve(strict=True)
    output_dir = Path(workspace or canonical.parent).resolve(strict=True)
    normalized_mode = str(mode or "").strip().lower()
    if normalized_mode != "codegen":
        raise ValueError("Agent Handoff v2 mailbox supports only codegen mode")

    guide_paths: list[Path] = []
    seen: set[str] = set()
    for item in (() if guide_path is None else (Path(guide_path),)):
        path = Path(item).resolve(strict=True)
        key = os.path.normcase(str(path))
        if key not in seen:
            seen.add(key)
            guide_paths.append(path)

    objective = str(message or "").strip() or "Сгенерируй код для проекта."
    preparation = prepare_agent_handoff(
        workspace=output_dir,
        canonical_project_path=canonical,
        guide_paths=guide_paths,
        adapter_profile_id="screph_code",
        objective=objective,
        settings_manager=settings_manager,
        control_store=control_store,
    )
    transport = dict(preparation.bundle.transport)
    guide_refs = {
        str(item["path_ref"])
        for item in transport["resources"]
        if item["semantic_role"] == "authoring_guide"
        and item["availability"] == "startup"
    }
    bundle_root = preparation.bundle.transport_path.parent
    simplified_documents = (
        transport.get("projection_strategy", {}).get("id")
        == "simplified_documents"
    )
    payload = {
        "$schema": "screph.codegen_context.v2",
        "json_role": "codegen_agent_task",
        "schema_version": "2.0.0",
        "project_json": str(preparation.bundle.canonical_path),
        "output_dir": str(output_dir),
        "guide_paths": [
            str(preparation.bundle.resolve_ref(ref))
            for ref in transport["startup_attachment_refs"]
            if ref in guide_refs
        ],
        "attachment_paths": [
            str(path) for path in preparation.bundle.attachment_paths
        ],
        "project_handoff": {
            "schema": "screph.agent_handoff.v2",
            "schema_version": "2.0.0",
            "task": preparation.intent.task.to_dict(),
            "transport": transport,
            "transport_path": str(preparation.bundle.transport_path),
        },
        "include_project_json": not simplified_documents,
        "include_guides": True,
        "auto_generate": True,
        "message": preparation.composer_message,
        "mode": "codegen",
        "context_path": str(context_path),
    }
    if publish:
        claimed = preparation.control_store.claim_delivery(
            preparation.intent.delivery.delivery_id,
            lease_owner="codegen_context_mailbox",
        )
        try:
            _atomic_write_context(context_path, payload)
            preparation.control_store.add_evidence(
                claimed=claimed,
                kind="transport_accepted",
                producer="codegen_context_mailbox",
                strength="transport",
                summary={"context_path": str(context_path)},
            )
            preparation.control_store.complete_attempt(
                claimed,
                delivery_state="adapter_accepted",
            )
            export_delivery_receipt(
                preparation.control_store,
                preparation.intent.delivery.delivery_id,
            )
        except Exception as exc:
            preparation.control_store.fail_attempt(
                claimed,
                error_code="adapter_unavailable",
                error_message=str(exc),
                retryable=False,
            )
            raise
    return CodegenContextEnvelope(context_path=context_path, payload=payload)
