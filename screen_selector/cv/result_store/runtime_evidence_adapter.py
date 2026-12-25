"""Bounded read-only projection from the owner Temporal Result Store."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any, Mapping

from .runtime_evidence_contracts import (
    TEMPORAL_RESULT_STORE_OWNER_ID,
    TEMPORAL_RUNTIME_CATALOG_PAGE_LIMIT,
    TemporalEvidenceCatalogPage,
    TemporalRunEvidenceRef,
    TemporalRunEvidenceSnapshot,
    TemporalRuntimeEvidenceError,
)
from .temporal_store import TemporalRunQueryService


def build_temporal_run_evidence_ref(
    store_root: str | Path,
    run_id: str,
) -> TemporalRunEvidenceRef:
    """Resolve one committed owner run to an exact semantic commit revision."""

    root = Path(store_root)
    if not root.is_absolute():
        raise TemporalRuntimeEvidenceError("store_root must be absolute")
    root = root.resolve(strict=True)
    normalized_run_id = str(run_id or "").strip()
    query = TemporalRunQueryService(root)
    commit = query.validate_terminal_commit(normalized_run_id)
    return TemporalRunEvidenceRef(
        store_root=str(root),
        run_id=normalized_run_id,
        commit_revision=_document_digest(commit),
    )


def load_temporal_run_evidence(
    evidence_ref: TemporalRunEvidenceRef,
) -> TemporalRunEvidenceSnapshot:
    """Validate and project the exact run without copying its observations."""

    if not isinstance(evidence_ref, TemporalRunEvidenceRef):
        raise TypeError("evidence_ref must be a TemporalRunEvidenceRef")
    if evidence_ref.owner_id != TEMPORAL_RESULT_STORE_OWNER_ID:
        raise TemporalRuntimeEvidenceError(
            f"unsupported temporal result owner: {evidence_ref.owner_id}"
        )
    root = Path(evidence_ref.store_root).resolve(strict=True)
    query = TemporalRunQueryService(root)
    record = query.get_run(evidence_ref.run_id)
    commit = query.validate_terminal_commit(evidence_ref.run_id)
    actual_revision = _document_digest(commit)
    if actual_revision != evidence_ref.commit_revision:
        raise TemporalRuntimeEvidenceError(
            "Temporal Result Store commit changed after the exact reference "
            f"was created: expected {evidence_ref.commit_revision}, "
            f"got {actual_revision}"
        )

    input_snapshot = query.get_run_input_snapshot(evidence_ref.run_id)
    config_snapshot = query.get_run_config(evidence_ref.run_id)
    provenance = query.get_run_provenance(evidence_ref.run_id)
    output_page = query.query_output_channel_page(
        evidence_ref.run_id,
        limit=TEMPORAL_RUNTIME_CATALOG_PAGE_LIMIT,
    )
    entity_page = query.query_entity_inventory_page(
        evidence_ref.run_id,
        limit=TEMPORAL_RUNTIME_CATALOG_PAGE_LIMIT,
    )
    issue_page = query.query_issue_inventory_page(
        evidence_ref.run_id,
        limit=TEMPORAL_RUNTIME_CATALOG_PAGE_LIMIT,
    )

    coverage = asdict(record.coverage)
    summary = {
        "run_id": record.run_id,
        "status": record.status.value,
        "processor_id": record.processor_id,
        "input_snapshot_id": record.input_snapshot_id,
        "input_snapshot_hash": record.input_snapshot_hash,
        "config_hash": record.config_hash,
        "parameter_revision": record.parameter_revision,
        "coverage": coverage,
        "chunk_count": record.next_chunk_sequence,
        "issue_count": len(record.issues),
        "stale": record.stale,
        "stale_reason": record.stale_reason,
        "duration_ms": record.duration_ms,
        "commit_indexes": dict(commit.get("indexes") or {}),
    }
    document_revisions = {
        "commit": actual_revision,
        "input_snapshot": _document_digest(input_snapshot),
        "configuration": _document_digest(config_snapshot),
        "provenance": _document_digest(provenance),
    }
    catalogs = (
        _catalog_page(
            "outputs",
            output_page.items,
            output_page.next_cursor,
            output_page.total_count,
        ),
        _catalog_page(
            "entities",
            entity_page.items,
            entity_page.next_cursor,
            entity_page.total_count,
        ),
        _catalog_page(
            "issues",
            issue_page.items,
            issue_page.next_cursor,
            issue_page.total_count,
        ),
    )
    return TemporalRunEvidenceSnapshot(
        evidence_ref=evidence_ref,
        evidence_revision=actual_revision,
        status=record.status.value,
        summary=summary,
        document_revisions=document_revisions,
        catalogs=catalogs,
    )


def _catalog_page(
    section: str,
    items: tuple,
    next_cursor: str,
    total_count: int,
) -> TemporalEvidenceCatalogPage:
    return TemporalEvidenceCatalogPage(
        section=section,
        items=tuple(asdict(item) for item in items),
        next_cursor=next_cursor,
        total_count=total_count,
    )


def _document_digest(value: Mapping[str, Any]) -> str:
    canonical = json.dumps(
        _mutable_json(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def _mutable_json(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _mutable_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_mutable_json(item) for item in value]
    return value


__all__ = [
    "build_temporal_run_evidence_ref",
    "load_temporal_run_evidence",
]
