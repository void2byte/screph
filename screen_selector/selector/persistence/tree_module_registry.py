from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
from typing import Any, Dict, Iterable

from screen_selector.selector.persistence.tree_module_builder import TreeModuleBuilder
from screen_selector.selector.persistence.tree_module_models import TreeModuleDefinition
from screen_selector.selector.persistence.tree_module_writer import TreeModuleWriter

logger = logging.getLogger(__name__)


def validate_tree_module_registry(
    *,
    project_dir: str,
    project_payload: Dict[str, Any],
    entries: Iterable[Dict[str, Any]],
) -> tuple[list[Dict[str, Any]], list[Dict[str, Any]]]:
    """Validate tree module registry entries against project state and files.

    This is diagnostics-only. It never recreates missing modules and never mutates
    domain state from module JSON.
    """

    base_dir = Path(str(project_dir or "")).resolve()
    validated: list[Dict[str, Any]] = []
    diagnostics: list[Dict[str, Any]] = []
    seen_module_ids: set[str] = set()
    seen_root_ids: set[str] = set()
    for entry in entries:
        item = dict(entry or {})
        duplicate_diagnostic = _duplicate_diagnostic(
            entry=item,
            seen_module_ids=seen_module_ids,
            seen_root_ids=seen_root_ids,
        )
        if duplicate_diagnostic:
            diagnostics.append(duplicate_diagnostic)
            validated.append(item)
            continue
        diagnostic = _validate_one(
            base_dir=base_dir,
            project_payload=project_payload,
            entry=item,
        )
        if diagnostic:
            diagnostics.append(diagnostic)
        validated.append(item)
    return validated, diagnostics


def _duplicate_diagnostic(
    *,
    entry: Dict[str, Any],
    seen_module_ids: set[str],
    seen_root_ids: set[str],
) -> Dict[str, Any]:
    module_id = str(entry.get("module_id") or "")
    root_id = str(entry.get("root_element_id") or "")
    module_ref = str(entry.get("module_json_ref") or "")
    context = {
        "module_id": module_id,
        "root_element_id": root_id,
        "module_json_ref": module_ref,
    }
    if module_id and module_id in seen_module_ids:
        _set_status(entry, "schema_invalid", "duplicate_module_id")
        logger.error("Duplicate tree module id in registry: %s", context)
        return {"kind": "tree_module_duplicate_module_id", **context}
    if root_id and root_id in seen_root_ids:
        _set_status(entry, "schema_invalid", "duplicate_root_element_id")
        logger.error("Duplicate tree module root binding in registry: %s", context)
        return {"kind": "tree_module_duplicate_root_element_id", **context}
    if module_id:
        seen_module_ids.add(module_id)
    if root_id:
        seen_root_ids.add(root_id)
    return {}


def _validate_one(
    *,
    base_dir: Path,
    project_payload: Dict[str, Any],
    entry: Dict[str, Any],
) -> Dict[str, Any]:
    module_id = str(entry.get("module_id") or "")
    root_id = str(entry.get("root_element_id") or "")
    module_ref = str(entry.get("module_json_ref") or "")
    context = {
        "module_id": module_id,
        "root_element_id": root_id,
        "module_json_ref": module_ref,
    }

    if not _element_exists(project_payload, root_id):
        _set_status(entry, "orphaned", "root_element_missing")
        logger.warning("Tree module root element is missing: %s", context)
        return {"kind": "tree_module_orphaned", **context}

    module_path = _resolve_project_ref(base_dir, module_ref)
    if module_path is None:
        _set_status(entry, "schema_invalid", "module_path_escapes_project")
        logger.error("Tree module path escapes project root: %s", context)
        return {"kind": "tree_module_path_invalid", **context}

    if not module_path.exists():
        _set_status(entry, "missing_file", "module_json_missing")
        logger.warning("Tree module JSON is missing: %s", module_path)
        return {"kind": "tree_module_missing_file", **context}

    try:
        module_payload = json.loads(module_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        _set_status(entry, "invalid_json", str(exc))
        logger.error("Tree module JSON cannot be decoded: %s", module_path)
        return {"kind": "tree_module_invalid_json", "error": str(exc), **context}

    try:
        TreeModuleWriter.validate_payload(module_payload)
    except Exception as exc:
        _set_status(entry, "schema_invalid", str(exc))
        logger.error("Tree module JSON failed schema validation: %s", module_path)
        return {"kind": "tree_module_schema_invalid", "error": str(exc), **context}

    try:
        current_hash = _current_tree_hash(project_payload, entry)
    except Exception as exc:
        _set_status(entry, "schema_invalid", str(exc))
        logger.error("Could not compute tree module freshness: %s", context)
        return {"kind": "tree_module_freshness_failed", "error": str(exc), **context}

    saved_hash = str(entry.get("source_tree_hash") or "")
    module_hash = str(dict(module_payload.get("module") or {}).get("tree_hash") or "")
    expected_hash = saved_hash or module_hash
    if expected_hash and current_hash != expected_hash:
        _set_status(entry, "stale", "source_tree_hash_mismatch")
        entry["current_tree_hash"] = current_hash
        logger.warning(
            "Tree module is stale: module=%s expected=%s current=%s",
            module_id,
            expected_hash,
            current_hash,
        )
        return {
            "kind": "tree_module_stale",
            "current_tree_hash": current_hash,
            "expected_tree_hash": expected_hash,
            **context,
        }

    _set_status(entry, "fresh", None)
    entry.pop("current_tree_hash", None)
    return {}


def _current_tree_hash(
    project_payload: Dict[str, Any],
    entry: Dict[str, Any],
) -> str:
    root_id = str(entry.get("root_element_id") or "")
    definition = TreeModuleDefinition(
        module_id=str(entry.get("module_id") or "module"),
        module_slug=str(entry.get("module_slug") or "module"),
        name=str(entry.get("name") or "Tree module"),
        class_name=str(entry.get("class_name") or "TreeModule"),
        root_element_id=root_id,
        description=str(entry.get("description") or ""),
    )
    result = TreeModuleBuilder().build_from_project_payload(
        payload=copy.deepcopy(project_payload),
        definition=definition,
        project_json_path=str(project_payload.get("_project_json_path") or ""),
        artifact_root_ref=str(project_payload.get("artifact_root") or ""),
    )
    return result.tree_hash


def _element_exists(project_payload: Dict[str, Any], element_id: str) -> bool:
    if not element_id:
        return False
    for element in project_payload.get("gui_elements") or []:
        if isinstance(element, dict) and str(element.get("id") or "") == element_id:
            return True
    return False


def _resolve_project_ref(base_dir: Path, ref: str) -> Path | None:
    if not ref:
        return None
    path = (base_dir / ref).resolve()
    try:
        path.relative_to(base_dir)
    except ValueError:
        return None
    return path


def _set_status(entry: Dict[str, Any], freshness: str, error: object) -> None:
    entry["freshness"] = freshness
    entry["last_error"] = error
