from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import threading
from typing import Any

from screen_selector.selector.persistence.artifact_refs import sanitize_artifact_part
from screen_selector.cv.result_store.paths import get_cv_session_dir

from .candidate_to_markup import require_single_canonical_markup_operation
from .region_correction import (
    RegionCorrectionArtifactV1,
    RegionVectorizationPlan,
    decode_binary_mask_png,
)
from .mode_markup import (
    ModeMarkupRefPackage,
    ModeMarkupReviewDecision,
    map_general_image_candidates_to_markup_refs,
    map_gui_automation_candidates_to_markup_refs,
    promote_mode_markup_ref_to_canonical_target,
)
from .tracking.review import (
    TEMPORAL_TRACKING_CATALOG_ID,
    TemporalTrackCandidateSet,
    TemporalTrackReviewDecision,
)


MODE_MARKUP_SESSION_SCHEMA = "cv-mode-markup-session.v1"
_SCREEN_ELEMENT_CATALOGS = {"general_image", "gui_automation"}
_SUPPORTED_CATALOGS = {
    *_SCREEN_ELEMENT_CATALOGS,
    TEMPORAL_TRACKING_CATALOG_ID,
}
_REVIEW_LEASE_LOCK = threading.Lock()
_REVIEW_LEASE_COUNTS: dict[tuple[str, str], int] = {}


class ModeMarkupSourceNotFoundError(LookupError, ValueError):
    """The current owner has no package for the requested source identity."""


@dataclass(frozen=True)
class StoredModeMarkupPackage:
    source_id: str
    type_catalog_id: str
    markup_refs_ref: str

    def to_dict(self) -> dict[str, str]:
        return {
            "source_id": self.source_id,
            "type_catalog_id": self.type_catalog_id,
            "markup_refs_ref": self.markup_refs_ref,
        }


@dataclass
class ModeMarkupReviewReaderLease:
    root: Path
    source_id: str
    _released: bool = False

    def release(self) -> None:
        if self._released:
            return
        key = (str(self.root.resolve()), self.source_id)
        with _REVIEW_LEASE_LOCK:
            count = _REVIEW_LEASE_COUNTS.get(key, 0)
            if count <= 1:
                _REVIEW_LEASE_COUNTS.pop(key, None)
            else:
                _REVIEW_LEASE_COUNTS[key] = count - 1
        self._released = True

    def __enter__(self) -> "ModeMarkupReviewReaderLease":
        if self._released:
            raise RuntimeError("Mode markup review reader lease is already released.")
        return self

    def __exit__(self, _exc_type, _exc, _traceback) -> None:
        self.release()


@dataclass(frozen=True)
class ModeMarkupStore:
    root: Path
    session_id: str
    type_catalog_id: str

    @classmethod
    def at(
        cls,
        root: str | Path,
        *,
        session_id: str,
        type_catalog_id: str,
    ) -> "ModeMarkupStore":
        normalized_session_id = str(session_id or "").strip()
        normalized_catalog = str(type_catalog_id or "").strip()
        if not normalized_session_id:
            raise ValueError("Mode markup store session_id is required.")
        if normalized_catalog not in _SUPPORTED_CATALOGS:
            allowed = ", ".join(sorted(_SUPPORTED_CATALOGS))
            raise ValueError(f"Mode markup store catalog must be one of: {allowed}.")
        return cls(
            root=Path(root),
            session_id=normalized_session_id,
            type_catalog_id=normalized_catalog,
        )
    def acquire_review_reader_lease(
        self,
        *,
        source_id: str,
    ) -> ModeMarkupReviewReaderLease:
        """Protect an open review/correction from owner cleanup."""

        normalized = str(source_id or "").strip()
        self._package_ref_for_source(
            normalized,
            manifest_key="markup_refs_by_source",
        )
        key = (str(self.root.resolve()), normalized)
        with _REVIEW_LEASE_LOCK:
            _REVIEW_LEASE_COUNTS[key] = _REVIEW_LEASE_COUNTS.get(key, 0) + 1
        return ModeMarkupReviewReaderLease(self.root, normalized)

    def cleanup_session(self) -> bool:
        """Remove the mode-review owner and all owned correction artifacts."""

        resolved_root = str(self.root.resolve())
        with _REVIEW_LEASE_LOCK:
            active = tuple(
                source_id
                for (root, source_id), count in _REVIEW_LEASE_COUNTS.items()
                if root == resolved_root and count > 0
            )
        if active:
            raise RuntimeError(
                "Mode markup cleanup is blocked by active review reader leases: "
                + ", ".join(sorted(active))
            )
        if not self.root.exists():
            return False
        shutil.rmtree(self.root)
        return True

    def persist_markup_refs(
        self,
        package: ModeMarkupRefPackage,
    ) -> StoredModeMarkupPackage:
        self._require_screen_element_catalog()
        if not isinstance(package, ModeMarkupRefPackage):
            raise TypeError("Mode markup store requires a ModeMarkupRefPackage.")
        if package.type_catalog_id != self.type_catalog_id:
            raise ValueError("Mode markup package catalog does not match store.")
        self._ensure()
        source_dir = self._source_dir(package.source_id)
        markup_refs_path = source_dir / "artifacts" / "markup_refs.json"
        if markup_refs_path.exists():
            existing = ModeMarkupRefPackage.from_dict(
                _read_json_object(markup_refs_path)
            )
            if existing.to_dict() != package.to_dict():
                raise FileExistsError(
                    "Mode markup refs already exist with different content "
                    f"for source_id {package.source_id!r}."
                )
        else:
            _write_json_atomic(markup_refs_path, package.to_dict())
        markup_refs_ref = _relative(markup_refs_path, self.root)
        self._update_manifest(
            source_id=package.source_id,
            markup_refs_ref=markup_refs_ref,
        )
        return StoredModeMarkupPackage(
            source_id=package.source_id,
            type_catalog_id=package.type_catalog_id,
            markup_refs_ref=markup_refs_ref,
        )

    def persist_candidates(
        self,
        candidates: list[dict[str, Any]] | tuple[dict[str, Any], ...],
        *,
        source_id: str,
        artifact_ref: str = "",
    ) -> StoredModeMarkupPackage:
        self._require_screen_element_catalog()
        if self.type_catalog_id == "general_image":
            package = map_general_image_candidates_to_markup_refs(
                candidates,
                source_id=source_id,
                artifact_ref=artifact_ref,
            )
        elif self.type_catalog_id == "gui_automation":
            package = map_gui_automation_candidates_to_markup_refs(
                candidates,
                source_id=source_id,
                artifact_ref=artifact_ref,
            )
        else:
            raise ValueError(
                f"Unsupported mode markup store catalog: {self.type_catalog_id!r}."
            )
        return self.persist_markup_refs(package)

    def persist_region_vectorization(
        self,
        plan: RegionVectorizationPlan,
        *,
        source_id: str,
        correction: RegionCorrectionArtifactV1,
    ) -> StoredModeMarkupPackage:
        """Persist Geometry V1 components without leaking raster refs to project data."""

        self._require_screen_element_catalog()
        if not isinstance(plan, RegionVectorizationPlan):
            raise TypeError(
                "persist_region_vectorization requires RegionVectorizationPlan."
            )
        if not isinstance(correction, RegionCorrectionArtifactV1):
            raise TypeError(
                "persist_region_vectorization requires RegionCorrectionArtifactV1."
            )
        if plan.source_mask_sha256 != correction.corrected_sha256:
            raise ValueError(
                "Region vectorization mask does not match the corrected artifact."
            )
        return self.persist_candidates(
            plan.to_mode_candidates(type_id="REGION"),
            source_id=source_id,
        )

    def read_markup_refs(self, *, source_id: str) -> ModeMarkupRefPackage:
        self._require_screen_element_catalog()
        package_ref = self._markup_refs_ref_for_source(source_id)
        return ModeMarkupRefPackage.from_dict(_read_json_object(self.root / package_ref))

    def append_review_decision(
        self,
        decision: ModeMarkupReviewDecision,
    ) -> ModeMarkupReviewDecision:
        return self.append_review_decisions((decision,))[0]

    def append_review_decisions(
        self,
        decisions: tuple[ModeMarkupReviewDecision, ...],
    ) -> tuple[ModeMarkupReviewDecision, ...]:
        """Append one selected review batch after validating every row."""

        self._require_screen_element_catalog()
        rows_to_append = tuple(decisions)
        if not rows_to_append:
            raise ValueError("Mode markup review batch requires at least one decision.")
        self._ensure()
        existing_ids = {row.decision_id for row in self.list_review_decisions()}
        batch_ids: set[str] = set()
        for decision in rows_to_append:
            if not isinstance(decision, ModeMarkupReviewDecision):
                raise TypeError(
                    "append_review_decisions requires ModeMarkupReviewDecision rows."
                )
            if decision.type_catalog_id != self.type_catalog_id:
                raise ValueError("Mode markup review catalog does not match store.")
            if decision.region_correction is not None:
                raise ValueError(
                    "Corrected review decisions must be published with "
                    "publish_corrected_review_decision()."
                )
            package = self.read_markup_refs(source_id=decision.source_id)
            known_artifacts = {
                self._markup_refs_ref_for_source(decision.source_id)
            }
            known_artifacts.update(
                ref.source_artifact_ref
                for ref in package.refs
                if str(ref.source_artifact_ref or "").strip()
            )
            if decision.artifact_ref not in known_artifacts:
                raise ValueError(
                    "Mode markup review artifact_ref does not belong to the "
                    "referenced source_id."
                )
            if decision.decision_id in existing_ids or decision.decision_id in batch_ids:
                raise FileExistsError(
                    f"Mode markup review decision {decision.decision_id!r} already exists."
                )
            batch_ids.add(decision.decision_id)
        _append_jsonl_atomic(
            self._review_decisions_path(),
            tuple(decision.to_dict() for decision in rows_to_append),
        )
        return rows_to_append

    def publish_corrected_review_decision(
        self,
        decision: ModeMarkupReviewDecision,
        corrected_mask_png: bytes,
    ) -> ModeMarkupReviewDecision:
        """Failure-atomically add a corrected mask and its immutable decision."""

        self._require_screen_element_catalog()
        if not isinstance(decision, ModeMarkupReviewDecision):
            raise TypeError(
                "publish_corrected_review_decision requires "
                "ModeMarkupReviewDecision."
            )
        correction = decision.region_correction
        if correction is None:
            raise ValueError("Corrected review decision requires region_correction.")
        if decision.type_catalog_id != self.type_catalog_id:
            raise ValueError("Mode markup review catalog does not match store.")
        package = self.read_markup_refs(source_id=decision.source_id)
        known_artifacts = {self._markup_refs_ref_for_source(decision.source_id)}
        known_artifacts.update(
            ref.source_artifact_ref
            for ref in package.refs
            if str(ref.source_artifact_ref or "").strip()
        )
        if decision.artifact_ref not in known_artifacts:
            raise ValueError(
                "Mode markup review artifact_ref does not belong to the "
                "referenced source_id."
            )
        existing_rows = self.list_review_decisions()
        if any(row.decision_id == decision.decision_id for row in existing_rows):
            raise FileExistsError(
                f"Mode markup review decision {decision.decision_id!r} already exists."
            )
        if not isinstance(corrected_mask_png, (bytes, bytearray)):
            raise TypeError("Corrected mask artifact must be PNG bytes.")
        payload = bytes(corrected_mask_png)
        digest = hashlib.sha256(payload).hexdigest()
        if digest != correction.corrected_sha256:
            raise ValueError("Corrected mask artifact hash does not match decision.")
        mask = decode_binary_mask_png(payload)
        if mask.shape != (correction.height, correction.width):
            raise ValueError("Corrected mask dimensions do not match decision.")

        relative = Path(correction.corrected_artifact_ref)
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or tuple(relative.parts[:2]) != ("review", "artifacts")
            or relative.suffix.lower() != ".png"
        ):
            raise ValueError(
                "Corrected mask artifact_ref must be a PNG under review/artifacts."
            )
        self._ensure()
        target = self.root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        created = False
        if target.exists():
            if target.read_bytes() != payload:
                raise FileExistsError(
                    "Corrected mask artifact already exists with different content."
                )
        else:
            temporary = target.with_name(f".{target.name}.tmp")
            try:
                temporary.write_bytes(payload)
                temporary.replace(target)
                created = True
            except Exception:
                temporary.unlink(missing_ok=True)
                raise
        try:
            _append_jsonl_atomic(
                self._review_decisions_path(),
                (decision.to_dict(),),
            )
        except Exception:
            if created:
                target.unlink(missing_ok=True)
            raise
        return decision

    def list_review_decisions(self) -> tuple[ModeMarkupReviewDecision, ...]:
        self._require_screen_element_catalog()
        path = self._review_decisions_path()
        if not path.exists():
            return ()
        rows: list[ModeMarkupReviewDecision] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            payload = json.loads(line)
            if not isinstance(payload, dict):
                raise ValueError("Mode markup review decision row must be an object.")
            decision = ModeMarkupReviewDecision.from_dict(payload)
            if decision.type_catalog_id != self.type_catalog_id:
                raise ValueError("Mode markup review row catalog does not match store.")
            rows.append(decision)
        return tuple(rows)

    def build_markup_promotion_patch(
        self,
        *,
        source_id: str,
        markup_candidate_id: str,
        target_ref: str = "",
        name: str = "",
    ) -> dict[str, Any]:
        self._require_screen_element_catalog()
        package = self.read_markup_refs(source_id=source_id)
        candidate_id = str(markup_candidate_id or "").strip()
        if not candidate_id:
            raise ValueError("Mode markup promotion requires markup_candidate_id.")
        ref = next(
            (
                item
                for item in package.refs
                if item.markup_candidate_id == candidate_id
            ),
            None,
        )
        if ref is None:
            raise ValueError(
                "Mode markup promotion references unknown markup_candidate_id."
            )
        decision = _latest_accepted_review_for_candidate(
            self.list_review_decisions(),
            source_id=package.source_id,
            markup_candidate_id=candidate_id,
        )
        if decision is None:
            raise ValueError(
                "Mode markup promotion requires an accepted review decision "
                "for markup_candidate_id."
            )
        if decision.region_correction is not None and decision.edited_geometry is None:
            raise ValueError(
                "Corrected mask promotion requires explicit Geometry V1 "
                "vectorization in edited_geometry."
            )
        patch = promote_mode_markup_ref_to_canonical_target(
            ref,
            decision,
            target_ref=target_ref,
            name=name,
        ).to_project_patch()
        markup_refs_ref = self._markup_refs_ref_for_source(source_id)
        patch["markup_refs_ref"] = markup_refs_ref
        operation = require_single_canonical_markup_operation(
            patch,
            operation_label="Mode markup promotion",
        )
        target = operation["payload"]
        properties = target.setdefault("properties", {})
        if not isinstance(properties, dict):
            raise ValueError(
                "Mode markup promotion patch target properties must be an object."
            )
        properties["markup_refs_ref"] = markup_refs_ref
        properties["mode_package_ref"] = markup_refs_ref
        return patch

    def build_markup_promotion_patches(
        self,
        *,
        source_id: str,
        markup_candidate_ids: tuple[str, ...],
    ) -> tuple[dict[str, Any], ...]:
        """Prepare selected disconnected components for one batch apply."""

        selected = tuple(str(value or "").strip() for value in markup_candidate_ids)
        if not selected or any(not value for value in selected):
            raise ValueError("Region batch promotion requires selected candidate ids.")
        if len(set(selected)) != len(selected):
            raise ValueError("Region batch promotion candidate ids must be unique.")
        return tuple(
            self.build_markup_promotion_patch(
                source_id=source_id,
                markup_candidate_id=candidate_id,
            )
            for candidate_id in selected
        )

    def persist_temporal_track_candidates(
        self,
        package: TemporalTrackCandidateSet,
    ) -> StoredModeMarkupPackage:
        """Persist immutable temporal refs in the existing Plan 38E owner."""

        self._require_temporal_tracking_catalog()
        if not isinstance(package, TemporalTrackCandidateSet):
            raise TypeError(
                "Temporal tracking store requires a "
                "TemporalTrackCandidateSet."
            )
        self._ensure()
        source_dir = self._source_dir(package.source_id)
        candidate_path = (
            source_dir / "artifacts" / "temporal_track_candidates.json"
        )
        if candidate_path.exists():
            existing = TemporalTrackCandidateSet.from_dict(
                _read_json_object(candidate_path)
            )
            if existing.to_dict() != package.to_dict():
                raise FileExistsError(
                    "Temporal track candidates already exist with different "
                    f"content for source_id {package.source_id!r}."
                )
        else:
            _write_json_atomic(candidate_path, package.to_dict())
        candidate_ref = _relative(candidate_path, self.root)
        self._update_manifest(
            source_id=package.source_id,
            markup_refs_ref=candidate_ref,
            manifest_key="temporal_candidates_by_source",
        )
        return StoredModeMarkupPackage(
            source_id=package.source_id,
            type_catalog_id=self.type_catalog_id,
            markup_refs_ref=candidate_ref,
        )

    def read_temporal_track_candidates(
        self,
        *,
        source_id: str,
    ) -> TemporalTrackCandidateSet:
        self._require_temporal_tracking_catalog()
        candidate_ref = self._package_ref_for_source(
            source_id,
            manifest_key="temporal_candidates_by_source",
        )
        return TemporalTrackCandidateSet.from_dict(
            _read_json_object(self.root / candidate_ref)
        )

    def append_temporal_track_review_decision(
        self,
        decision: TemporalTrackReviewDecision,
    ) -> TemporalTrackReviewDecision:
        return self.append_temporal_track_review_decisions((decision,))[0]

    def append_temporal_track_review_decisions(
        self,
        decisions: tuple[TemporalTrackReviewDecision, ...],
    ) -> tuple[TemporalTrackReviewDecision, ...]:
        """Publish one multi-candidate review command atomically."""

        self._require_temporal_tracking_catalog()
        rows_to_append = tuple(decisions or ())
        if not rows_to_append:
            raise ValueError(
                "Temporal review decision batch must not be empty."
            )
        if any(
            not isinstance(item, TemporalTrackReviewDecision)
            for item in rows_to_append
        ):
            raise TypeError(
                "append_temporal_track_review_decisions requires typed "
                "TemporalTrackReviewDecision values."
            )
        if len({item.decision_id for item in rows_to_append}) != len(
            rows_to_append
        ):
            raise ValueError(
                "Temporal review decision ids must be unique in a batch."
            )
        if len({item.source_id for item in rows_to_append}) != 1:
            raise ValueError(
                "Temporal review decision batch must reference one source."
            )
        self._ensure()
        package = self.read_temporal_track_candidates(
            source_id=rows_to_append[0].source_id,
        )
        for decision in rows_to_append:
            if decision.candidate_set_digest != package.candidate_set_digest:
                raise ValueError(
                    "Temporal review candidate_set_digest does not match the "
                    "persisted package."
                )
            candidate = package.candidate(decision.candidate_id)
            if decision.candidate_digest != candidate.candidate_digest:
                raise ValueError(
                    "Temporal review candidate_digest does not match the "
                    "persisted candidate."
                )
        existing = self.list_temporal_track_review_decisions()
        existing_ids = {item.decision_id for item in existing}
        duplicate_ids = tuple(
            item.decision_id
            for item in rows_to_append
            if item.decision_id in existing_ids
        )
        if duplicate_ids:
            raise FileExistsError(
                "Temporal review decision already exists: "
                + ", ".join(duplicate_ids)
            )
        _append_jsonl_atomic(
            self._review_decisions_path(),
            tuple(item.to_dict() for item in rows_to_append),
        )
        return rows_to_append

    def list_temporal_track_review_decisions(
        self,
        *,
        source_id: str = "",
    ) -> tuple[TemporalTrackReviewDecision, ...]:
        self._require_temporal_tracking_catalog()
        path = self._review_decisions_path()
        if not path.exists():
            return ()
        normalized_source = str(source_id or "").strip()
        rows: list[TemporalTrackReviewDecision] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            payload = json.loads(line)
            if not isinstance(payload, dict):
                raise ValueError(
                    "Temporal review decision row must be an object."
                )
            decision = TemporalTrackReviewDecision.from_dict(payload)
            if normalized_source and decision.source_id != normalized_source:
                continue
            rows.append(decision)
        return tuple(rows)

    def latest_temporal_track_review_by_candidate(
        self,
        *,
        source_id: str,
    ) -> dict[str, TemporalTrackReviewDecision]:
        package = self.read_temporal_track_candidates(source_id=source_id)
        result: dict[str, TemporalTrackReviewDecision] = {}
        for decision in self.list_temporal_track_review_decisions(
            source_id=source_id,
        ):
            if decision.candidate_set_digest != package.candidate_set_digest:
                raise ValueError(
                    "Temporal review row references a stale candidate set."
                )
            candidate = package.candidate(decision.candidate_id)
            if decision.candidate_digest != candidate.candidate_digest:
                raise ValueError(
                    "Temporal review row references a changed candidate."
                )
            result[decision.candidate_id] = decision
        return result

    def read_manifest(self) -> dict[str, Any]:
        path = self._manifest_path()
        if not path.exists():
            return {
                "schema_version": MODE_MARKUP_SESSION_SCHEMA,
                "session_id": self.session_id,
                "cv_mode": _cv_mode_for_catalog(self.type_catalog_id),
                "type_catalog_id": self.type_catalog_id,
                "sources": [],
                "markup_refs_by_source": {},
                "temporal_candidates_by_source": {},
            }
        manifest = _read_json_object(path)
        if str(manifest.get("schema_version") or "") != MODE_MARKUP_SESSION_SCHEMA:
            raise ValueError(
                "Mode markup session manifest has an unsupported schema_version."
            )
        if str(manifest.get("session_id") or "") != self.session_id:
            raise ValueError(
                "Mode markup store session_id does not match the existing manifest."
            )
        if str(manifest.get("type_catalog_id") or "") != self.type_catalog_id:
            raise ValueError(
                "Mode markup store type_catalog_id does not match the manifest."
            )
        return manifest

    def _ensure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "sources").mkdir(exist_ok=True)
        (self.root / "review").mkdir(exist_ok=True)

    def _manifest_path(self) -> Path:
        return self.root / "session_manifest.json"

    def _review_decisions_path(self) -> Path:
        return self.root / "review" / "decisions.jsonl"

    def _source_dir(self, source_id: str) -> Path:
        normalized = str(source_id or "").strip()
        if not normalized:
            raise ValueError("Mode markup source_id is required.")
        return self.root / "sources" / _safe_filename(normalized)

    def _markup_refs_ref_for_source(self, source_id: str) -> str:
        return self._package_ref_for_source(
            source_id,
            manifest_key="markup_refs_by_source",
        )

    def _package_ref_for_source(
        self,
        source_id: str,
        *,
        manifest_key: str,
    ) -> str:
        manifest = self.read_manifest()
        refs = dict(manifest.get(manifest_key, {}) or {})
        normalized = str(source_id or "").strip()
        ref = str(refs.get(normalized) or "").strip()
        if not ref:
            raise ModeMarkupSourceNotFoundError(
                f"Mode markup store references unknown source_id "
                f"{normalized!r} for {manifest_key}."
            )
        return ref

    def _update_manifest(
        self,
        *,
        source_id: str,
        markup_refs_ref: str,
        manifest_key: str = "markup_refs_by_source",
    ) -> None:
        current = self.read_manifest()
        source_ids = list(current.get("sources") or [])
        if source_id not in source_ids:
            source_ids.append(source_id)
        refs = dict(current.get(manifest_key, {}) or {})
        refs[source_id] = markup_refs_ref
        manifest = {
            "schema_version": MODE_MARKUP_SESSION_SCHEMA,
            "session_id": self.session_id,
            "cv_mode": _cv_mode_for_catalog(self.type_catalog_id),
            "type_catalog_id": self.type_catalog_id,
            "sources": source_ids,
            "markup_refs_by_source": dict(
                current.get("markup_refs_by_source", {}) or {}
            ),
            "temporal_candidates_by_source": dict(
                current.get("temporal_candidates_by_source", {}) or {}
            ),
        }
        manifest[manifest_key] = refs
        _write_json_atomic(self._manifest_path(), manifest)

    def _require_screen_element_catalog(self) -> None:
        if self.type_catalog_id not in _SCREEN_ELEMENT_CATALOGS:
            raise ValueError(
                "ScreenElement markup operations are unavailable for "
                f"catalog {self.type_catalog_id!r}."
            )

    def _require_temporal_tracking_catalog(self) -> None:
        if self.type_catalog_id != TEMPORAL_TRACKING_CATALOG_ID:
            raise ValueError(
                "Temporal tracking operations require the "
                f"{TEMPORAL_TRACKING_CATALOG_ID!r} catalog."
            )


def mode_markup_store_for_panel(
    panel: Any,
    *,
    type_catalog_id: str,
) -> ModeMarkupStore:
    """Resolve the existing mode-review owner for a live CV panel session."""

    catalog = str(type_catalog_id or "").strip()
    if catalog not in _SCREEN_ELEMENT_CATALOGS:
        allowed = ", ".join(sorted(_SCREEN_ELEMENT_CATALOGS))
        raise ValueError(f"Panel mode markup catalog must be one of: {allowed}.")
    prefix = "general_image" if catalog == "general_image" else "gui_automation"
    root = getattr(panel, f"{prefix}_cv_store_root", None) or getattr(
        panel,
        f"{prefix}_store_root",
        None,
    )
    configured_session = str(
        getattr(panel, f"{prefix}_cv_session_id", None)
        or getattr(panel, f"{prefix}_session_id", None)
        or ""
    ).strip()
    if bool(root) != bool(configured_session):
        raise ValueError(
            f"{catalog} persisted markup requires store_root and session_id together."
        )
    if root:
        return ModeMarkupStore.at(
            root,
            session_id=configured_session,
            type_catalog_id=catalog,
        )

    session_editor = getattr(panel, "session_id_edit", None)
    session_text = str(
        session_editor.text() if session_editor is not None else ""
    ).strip()
    if not session_text:
        raise ValueError("CV session_id is required for mode review artifacts.")
    session_id = sanitize_artifact_part(session_text, fallback="cv_session")
    root = get_cv_session_dir(session_id) / "mode_review" / catalog
    return ModeMarkupStore.at(
        root,
        session_id=session_id,
        type_catalog_id=catalog,
    )


def _latest_accepted_review_for_candidate(
    decisions: tuple[ModeMarkupReviewDecision, ...],
    *,
    source_id: str,
    markup_candidate_id: str,
) -> ModeMarkupReviewDecision | None:
    candidate_id = str(markup_candidate_id or "").strip()
    for decision in reversed(decisions):
        if decision.source_id != source_id:
            continue
        if decision.markup_candidate_id != candidate_id:
            continue
        if decision.decision != "accepted":
            continue
        return decision
    return None


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text + "\n", encoding="utf-8")
    temporary.replace(path)


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")


def _append_jsonl_atomic(
    path: Path,
    rows: tuple[dict[str, Any], ...],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_bytes() if path.exists() else b""
    suffix = "".join(
        json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n"
        for row in rows
    ).encode("utf-8")
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        temporary.write_bytes(existing + suffix)
        temporary.replace(path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def _read_json_object(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid mode markup JSON artifact: {path}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"Mode markup JSON artifact must be an object: {path}")
    return payload


def _relative(path: Path, root: Path) -> str:
    return Path(os.path.relpath(path, root)).as_posix()


def _safe_filename(value: str) -> str:
    return sanitize_artifact_part(value, fallback="source")


def _cv_mode_for_catalog(type_catalog_id: str) -> str:
    if type_catalog_id == "general_image":
        return "general"
    if type_catalog_id == "gui_automation":
        return "gui_automation"
    if type_catalog_id == TEMPORAL_TRACKING_CATALOG_ID:
        return "tracking"
    raise ValueError(f"Unsupported mode markup catalog: {type_catalog_id!r}.")
