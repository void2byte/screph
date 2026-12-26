"""Agent documents: resources."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Mapping

from .contracts import MAX_RESOURCE_OWNERS, _ProjectionAudit, _SourceDocument
from .io import _normalized_digest, _project_relative_ref
from .sanitizing import _drop_empty, _bounded_value, _sequence


def _collect_resource_catalog(
    sources: Iterable[_SourceDocument],
    *,
    project_dir: Path,
    profile: Mapping[str, Any],
    audit: _ProjectionAudit,
) -> list[dict[str, Any]]:
    catalog: dict[str, dict[str, Any]] = {}

    def visit(value: object, path: str) -> None:
        if isinstance(value, Mapping):
            ref = _preferred_resource_ref(value, project_dir=project_dir)
            if ref:
                digest = _normalized_digest(
                    value.get("sha256_bytes")
                    or value.get("sha256")
                    or value.get("content_sha256")
                )
                key = digest or ref
                entry = catalog.get(key)
                if entry is None:
                    entry = _drop_empty(
                        {
                            "ref": ref,
                            "sha256_bytes": digest,
                            "size_bytes": value.get("size_bytes"),
                            "kind": value.get("kind") or value.get("asset_kind"),
                            "semantic_role": value.get("semantic_role")
                            or value.get("role"),
                            "media_type": value.get("media_type") or value.get("mime"),
                            "owners": [],
                        }
                    )
                    catalog[key] = entry
                else:
                    audit.collapsed_resource_duplicates += 1
                owners = entry.setdefault("owners", [])
                if path not in owners and len(owners) < MAX_RESOURCE_OWNERS:
                    owners.append(path)
            for child_key, child in value.items():
                visit(child, f"{path}.{child_key}" if path else str(child_key))
        elif isinstance(value, (list, tuple)):
            for index, child in enumerate(value):
                visit(child, f"{path}[{index}]")

    for source in sources:
        visit(source.payload, source.source_id)
    ordered = sorted(catalog.values(), key=lambda item: str(item.get("ref") or ""))
    limit = int(profile["max_entities_per_section"])
    if len(ordered) > limit:
        audit.truncate("resources")
    audit.section_counts["resources"] = {
        "source": len(ordered),
        "included": min(len(ordered), limit),
    }
    return ordered[:limit]


def _preferred_resource_ref(
    value: Mapping[str, Any],
    *,
    project_dir: Path,
) -> str:
    for key in ("artifact_ref", "object_ref", "ref", "path"):
        raw = value.get(key)
        if not isinstance(raw, str) or not raw.strip():
            continue
        text = raw.strip().replace("\\", "/")
        if text.lower().endswith(".json") or "://" in text:
            continue
        candidate = Path(raw)
        if candidate.is_absolute():
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            if not resolved.is_relative_to(project_dir.resolve()):
                continue
            return _project_relative_ref(project_dir, resolved)
        if ".." not in candidate.parts:
            return candidate.as_posix()
    return ""


def _resource_refs_from_value(value: object) -> Iterable[str]:
    if isinstance(value, Mapping):
        for key in ("artifact_ref", "object_ref", "ref"):
            raw = value.get(key)
            if isinstance(raw, str) and raw.strip() and "://" not in raw:
                candidate = Path(raw.strip())
                if (
                    not candidate.is_absolute()
                    and not candidate.drive
                    and ".." not in candidate.parts
                ):
                    yield candidate.as_posix()
        for child in value.values():
            yield from _resource_refs_from_value(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from _resource_refs_from_value(child)


def _result_summaries(
    sources: Iterable[_SourceDocument],
    *,
    profile: Mapping[str, Any],
    audit: _ProjectionAudit,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for source in sources:
        payload = source.payload
        if not isinstance(payload, Mapping) or source.json_role == "canonical_project":
            continue
        summary: dict[str, Any] = {
            "source_id": source.source_id,
            "json_role": source.json_role,
            "archive_ref": source.archive_ref,
        }
        for key in ("selections", "cv_runs", "runs", "items", "records"):
            values = payload.get(key)
            if isinstance(values, list):
                summary[f"{key}_count"] = len(values)
        if source.json_role == "cv_result_manifest":
            runs = [
                item
                for item in _sequence(payload.get("cv_runs"))
                if isinstance(item, Mapping)
            ]
            run_limit = min(int(profile["max_entities_per_section"]), 64)
            summary["runs"] = [
                _drop_empty(
                    {
                        key: _bounded_value(
                            run.get(key),
                            path=f"result_summaries.{source.source_id}.runs[{index}].{key}",
                            profile=profile,
                            audit=audit,
                        )
                        for key in (
                            "run_id",
                            "selection_id",
                            "method_key",
                            "runtime",
                            "status",
                            "output_kind",
                            "primary_output_kind",
                        )
                        if key in run
                    }
                )
                for index, run in enumerate(runs[:run_limit])
            ]
            if len(runs) > run_limit:
                audit.truncate(f"result_summaries.{source.source_id}.runs")
        result.append(_drop_empty(summary))
    return result
