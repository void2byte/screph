from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .domain.manifests import (
    IndustrialCvArtifactLayout,
    IndustrialCvSessionManifest,
)
from .store_artifacts import (
    _write_json_atomic,
    _read_json_object,
)
from .store_helpers import (
    _append_unique,
)


@dataclass(frozen=True)
class IndustrialStoreContext:
    layout: IndustrialCvArtifactLayout
    session_id: str

    def read_manifest(self) -> IndustrialCvSessionManifest:
        if not self.layout.manifest_path.exists():
            return IndustrialCvSessionManifest(session_id=self.session_id)
        manifest = IndustrialCvSessionManifest.from_dict(
            _read_json_object(self.layout.manifest_path)
        )
        if manifest.session_id != self.session_id:
            raise ValueError(
                "Industrial CV store session_id does not match the existing manifest."
            )
        return manifest

    def _review_decisions_path(self) -> Path:
        return self.layout.review_dir / "decisions.jsonl"

    def _review_audits_path(self) -> Path:
        return self.layout.review_dir / "audits.jsonl"

    def _promotion_apply_audits_path(self) -> Path:
        return self.layout.promotion_dir / "apply_audits.jsonl"

    def _export_manifest_path(self) -> Path:
        return self.layout.exports_dir / "export_manifest.json"

    def _collection_manifest_path(self) -> Path:
        return self.layout.collection_dir / "collection_manifest.json"

    def _find_run_payload(self, run_id: str) -> tuple[str, dict[str, Any]]:
        expected = str(run_id or "").strip()
        if not expected:
            raise ValueError("Industrial export manifest run_id is required.")
        for run_ref in self.read_manifest().run_refs:
            payload = _read_json_object(self.layout.root / run_ref)
            if str(payload.get("run_id") or "") == expected:
                return run_ref, payload
        raise ValueError(
            f"Industrial export manifest references unknown run_id {expected!r}."
        )

    def _update_manifest(
        self,
        *,
        source_refs: tuple[str, ...],
        plan_ref: str,
        run_ref: str,
        markup_refs_ref: str,
    ) -> None:
        current = self.read_manifest()
        current_metadata = dict(current.metadata or {})
        markup_refs_by_run = current_metadata.get("markup_refs_by_run", {})
        if not isinstance(markup_refs_by_run, dict):
            raise ValueError(
                "Industrial session manifest metadata.markup_refs_by_run must be an object."
            )
        manifest = IndustrialCvSessionManifest(
            session_id=current.session_id,
            source_refs=_append_unique(current.source_refs, source_refs),
            plan_refs=_append_unique(current.plan_refs, (plan_ref,)),
            run_refs=_append_unique(current.run_refs, (run_ref,)),
            created_at=current.created_at,
            metadata={
                **current_metadata,
                "type_catalog_id": "industrial",
                "markup_refs_by_run": {
                    **dict(markup_refs_by_run),
                    run_ref: markup_refs_ref,
                },
            },
        )
        _write_json_atomic(self.layout.manifest_path, manifest.to_dict())
