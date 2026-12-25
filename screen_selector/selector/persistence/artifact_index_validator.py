from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable

from jsonschema import Draft202012Validator

from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.feature_schema_validation import (
    validate_feature_payloads_schema,
)
from screen_selector.selector.persistence.project_cv_store import (
    extract_artifact_ref_from_project_rel_path,
)


@dataclass
class ArtifactValidationReport:
    artifacts_checked: int = 0
    hashes_checked: int = 0
    paths_checked: int = 0
    missing_artifacts: list[Dict[str, Any]] = field(default_factory=list)
    hash_mismatches: list[Dict[str, Any]] = field(default_factory=list)
    read_errors: list[Dict[str, Any]] = field(default_factory=list)
    absolute_paths: list[Dict[str, Any]] = field(default_factory=list)
    schema_errors: list[Dict[str, Any]] = field(default_factory=list)
    consistency_errors: list[Dict[str, Any]] = field(default_factory=list)
    coordinate_errors: list[Dict[str, Any]] = field(default_factory=list)
    asset_state_errors: list[Dict[str, Any]] = field(default_factory=list)
    error: str = ""
    status_override: str = ""

    @property
    def status(self) -> str:
        if self.status_override:
            return self.status_override
        if self.error:
            return "error"
        if (
            self.missing_artifacts
            or self.hash_mismatches
            or self.read_errors
            or self.absolute_paths
            or self.schema_errors
            or self.consistency_errors
            or self.coordinate_errors
            or self.asset_state_errors
        ):
            return "partial"
        return "ok"

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "status": self.status,
            "artifacts_checked": int(self.artifacts_checked),
            "hashes_checked": int(self.hashes_checked),
            "paths_checked": int(self.paths_checked),
            "missing_artifacts_count": len(self.missing_artifacts),
            "missing_artifacts": list(self.missing_artifacts),
            "hash_mismatches_count": len(self.hash_mismatches),
            "hash_mismatches": list(self.hash_mismatches),
            "read_errors_count": len(self.read_errors),
            "read_errors": list(self.read_errors),
            "absolute_paths_count": len(self.absolute_paths),
            "absolute_paths": list(self.absolute_paths),
            "schema_errors_count": len(self.schema_errors),
            "schema_errors": list(self.schema_errors),
            "consistency_errors_count": len(self.consistency_errors),
            "consistency_errors": list(self.consistency_errors),
            "coordinate_errors_count": len(self.coordinate_errors),
            "coordinate_errors": list(self.coordinate_errors),
            "asset_state_errors_count": len(self.asset_state_errors),
            "asset_state_errors": list(self.asset_state_errors),
        }
        if self.error:
            payload["error"] = self.error
        return payload


class ArtifactIndexValidator:
    """Validates project JSON artifact refs against the project artifact root."""

    def __init__(
        self,
        *,
        project_dir: str,
        artifact_dir_name: str,
        artifact_store: ArtifactStore,
    ) -> None:
        self.project_dir = Path(str(project_dir or ""))
        self.artifact_dir_name = str(artifact_dir_name or "").strip()
        self.artifact_store = artifact_store

    def validate_project_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        return self.validate_project_payload_report(payload).to_dict()

    def validate_project_payload_report(
        self,
        payload: Dict[str, Any],
    ) -> ArtifactValidationReport:
        with self.artifact_store.pinned_batch():
            return self._validate_project_payload_report(payload)

    def _validate_project_payload_report(
        self, payload: Dict[str, Any],
    ) -> ArtifactValidationReport:
        checked_refs: set[str] = set()
        ref_exists: dict[str, bool] = {}
        observed_hashes: dict[str, str] = {}
        checked_paths: set[str] = set()
        hash_checked_refs: set[tuple[str, str]] = set()
        verified_image_views: set[str] = set()
        missing: list[Dict[str, Any]] = []
        hash_mismatches: list[Dict[str, Any]] = []
        read_errors: list[Dict[str, Any]] = []
        absolute_paths: list[Dict[str, Any]] = []
        schema_errors: list[Dict[str, Any]] = []
        consistency_errors: list[Dict[str, Any]] = []
        coordinate_errors: list[Dict[str, Any]] = []
        asset_state_errors: list[Dict[str, Any]] = []

        def check_ref(
            kind: str,
            ref: str,
            *,
            owner: str = "",
            expected_sha256: str = "",
        ) -> None:
            artifact_ref = str(ref or "").strip()
            if not artifact_ref:
                return
            expected_hash = str(expected_sha256 or "").strip().lower()
            if artifact_ref not in checked_refs:
                checked_refs.add(artifact_ref)
                try:
                    if expected_hash:
                        # One guarded streaming read proves both existence and
                        # content; do not traverse the same directory twice.
                        digest = self.artifact_store.current_digest(artifact_ref)
                        artifact_exists = digest is not None
                        if digest is not None:
                            observed_hashes[artifact_ref] = digest.removeprefix("sha256:")
                    else:
                        artifact_exists = self.artifact_store.has_artifact(artifact_ref)
                    ref_exists[artifact_ref] = artifact_exists
                except Exception as exc:
                    read_errors.append(
                        {
                            "kind": str(kind or "artifact"),
                            "ref": artifact_ref,
                            "artifact_ref": artifact_ref,
                            "owner": owner,
                            "error": str(exc),
                        }
                    )
                    return
                if not artifact_exists:
                    missing.append(
                        {
                            "kind": str(kind or "artifact"),
                            "ref": artifact_ref,
                            "artifact_ref": artifact_ref,
                            "owner": owner,
                        }
                    )
                    return
            if not ref_exists.get(artifact_ref, False):
                return

            from screen_selector.cv.image_artifacts.reader import image_reader, is_image_view
            from screen_selector.cv.image_artifacts.writer import image_dependency_closure

            if is_image_view(artifact_ref) and artifact_ref not in verified_image_views:
                try:
                    closure = image_dependency_closure(self.artifact_store.resolve_ref(artifact_ref))
                    image_reader.read(self.artifact_store.resolve_ref(artifact_ref), verify=True)
                    verified_image_views.add(artifact_ref)
                    for dependency, digest in closure.items():
                        dependency_ref = dependency.relative_to(self.artifact_store.root_dir).as_posix()
                        if dependency_ref != artifact_ref and dependency_ref not in checked_refs:
                            check_ref("image_dependency", dependency_ref, owner=owner, expected_sha256=digest.removeprefix("sha256:"))
                except (ValueError, OSError) as exc:
                    read_errors.append({"kind": "image_view", "artifact_ref": artifact_ref, "owner": owner, "error": str(exc)})
                    return

            if not expected_hash:
                return
            hash_key = (artifact_ref, expected_hash)
            if hash_key in hash_checked_refs:
                return
            hash_checked_refs.add(hash_key)
            try:
                if artifact_ref not in observed_hashes:
                    digest = self.artifact_store.current_digest(artifact_ref)
                    if digest is None:
                        raise FileNotFoundError(artifact_ref)
                    observed_hashes[artifact_ref] = digest.removeprefix("sha256:")
                actual_hash = observed_hashes[artifact_ref]
            except Exception as exc:
                read_errors.append(
                    {
                        "kind": str(kind or "artifact"),
                        "ref": artifact_ref,
                        "artifact_ref": artifact_ref,
                        "owner": owner,
                        "expected_sha256": expected_hash,
                        "error": str(exc),
                    }
                )
                return
            if actual_hash == expected_hash:
                return
            hash_mismatches.append(
                {
                    "kind": str(kind or "artifact"),
                    "ref": artifact_ref,
                    "artifact_ref": artifact_ref,
                    "owner": owner,
                    "expected_sha256": expected_hash,
                    "actual_sha256": actual_hash,
                }
            )

        def check_project_rel_path(kind: str, rel_path: str, *, owner: str = "") -> None:
            normalized = str(rel_path or "").strip().replace("\\", "/")
            if not normalized or normalized in checked_paths:
                return
            checked_paths.add(normalized)
            if Path(normalized).is_absolute():
                absolute_paths.append(
                    {
                        "kind": str(kind or "artifact_path"),
                        "path": normalized,
                        "owner": owner,
                    }
                )
                return
            path = self.project_dir / normalized
            if path.exists():
                return
            artifact_ref = ""
            try:
                artifact_ref = extract_artifact_ref_from_project_rel_path(
                    self.artifact_dir_name,
                    normalized,
                )
            except Exception as exc:
                read_errors.append(
                    {
                        "kind": str(kind or "artifact_path"),
                        "path": normalized,
                        "owner": owner,
                        "error": str(exc),
                    }
                )
                artifact_ref = ""
            if artifact_ref:
                try:
                    # A now-missing project path invalidates an earlier cached
                    # digest/existence result, including during final validation.
                    if self.artifact_store.has_artifact(artifact_ref):
                        return
                except Exception as exc:
                    read_errors.append(
                        {
                            "kind": str(kind or "artifact_path"),
                            "ref": artifact_ref,
                            "artifact_ref": artifact_ref,
                            "path": normalized,
                            "owner": owner,
                            "error": str(exc),
                        }
                    )
                    return
            missing.append(
                {
                    "kind": str(kind or "artifact_path"),
                    "path": normalized,
                    "owner": owner,
                }
            )

        for ref_payload in self._iter_artifact_refs(payload):
            check_ref(
                str(ref_payload.get("kind") or ""),
                str(ref_payload.get("ref") or ""),
                owner=str(ref_payload.get("owner") or ""),
                expected_sha256=str(ref_payload.get("sha256") or ""),
            )
        for path_payload in self._iter_artifact_paths(payload):
            check_project_rel_path(
                str(path_payload.get("kind") or ""),
                str(path_payload.get("path") or ""),
                owner=str(path_payload.get("owner") or ""),
            )
        for contract_payload in self._iter_coordinate_contracts(payload):
            self._validate_coordinate_contract_payload(
                contract_payload,
                coordinate_errors=coordinate_errors,
            )
        schema_errors.extend(validate_feature_payloads_schema(payload))
        self._validate_feature_asset_envelope_contract(
            payload,
            consistency_errors=consistency_errors,
        )
        self._validate_image_series_asset_envelope_contract(
            payload,
            consistency_errors=consistency_errors,
        )
        self._validate_feature_asset_state(
            payload,
            asset_state_errors=asset_state_errors,
        )

        manifest_rel_path = str(payload.get("cv_result_manifest_path") or "").strip()
        if manifest_rel_path:
            manifest_path = self.project_dir / manifest_rel_path
            manifest_ref = ""
            check_project_rel_path(
                "cv_result_manifest",
                manifest_rel_path,
                owner="root.cv_result_manifest_path",
            )
            try:
                manifest_ref = extract_artifact_ref_from_project_rel_path(
                    self.artifact_dir_name,
                    manifest_rel_path,
                )
                check_ref(
                    "cv_result_manifest",
                    manifest_ref,
                    owner="root.cv_result_manifest_path",
                )
            except Exception as exc:
                read_errors.append(
                    {
                        "kind": "cv_result_manifest",
                        "path": manifest_rel_path,
                        "owner": "root.cv_result_manifest_path",
                        "error": str(exc),
                    }
                )
            manifest_payload = self._load_manifest_payload(
                manifest_path,
                artifact_ref=manifest_ref,
                read_errors=read_errors,
            )
            if manifest_payload is not None:
                self._validate_manifest_payload_schema(
                    manifest_payload,
                    owner="root.cv_result_manifest_path",
                    schema_errors=schema_errors,
                )
                if isinstance(manifest_payload, dict):
                    self._validate_manifest_consistency(
                        manifest_payload,
                        owner="root.cv_result_manifest_path",
                        consistency_errors=consistency_errors,
                    )
                    self._validate_image_series_manifest_links(
                        payload,
                        manifest_payload,
                        consistency_errors=consistency_errors,
                    )
                    for contract_payload in self._iter_manifest_coordinate_contracts(
                        manifest_payload
                    ):
                        self._validate_coordinate_contract_payload(
                            contract_payload,
                            coordinate_errors=coordinate_errors,
                        )
                    for ref_payload in self._iter_manifest_artifact_refs(
                        manifest_payload
                    ):
                        check_ref(
                            str(ref_payload.get("kind") or ""),
                            str(ref_payload.get("ref") or ""),
                            owner=str(ref_payload.get("owner") or ""),
                            expected_sha256=str(ref_payload.get("sha256") or ""),
                        )
                    for path_payload in self._iter_manifest_artifact_paths(
                        manifest_payload
                    ):
                        check_project_rel_path(
                            str(path_payload.get("kind") or ""),
                            str(path_payload.get("path") or ""),
                            owner=str(path_payload.get("owner") or ""),
                        )

        return ArtifactValidationReport(
            artifacts_checked=len(checked_refs),
            hashes_checked=len(hash_checked_refs),
            paths_checked=len(checked_paths),
            missing_artifacts=missing,
            hash_mismatches=hash_mismatches,
            read_errors=read_errors,
            absolute_paths=absolute_paths,
            schema_errors=schema_errors,
            consistency_errors=consistency_errors,
            coordinate_errors=coordinate_errors,
            asset_state_errors=asset_state_errors,
        )

    @staticmethod
    @lru_cache(maxsize=1)
    def _manifest_schema_validator() -> Draft202012Validator:
        schema_path = (
            Path(__file__).resolve().parents[3]
            / "schemas"
            / "screph-cv-result-manifest-0.1.0.schema.json"
        )
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        return Draft202012Validator(schema)

    def _validate_manifest_payload_schema(
        self,
        manifest_payload: Any,
        *,
        owner: str,
        schema_errors: list[Dict[str, Any]],
    ) -> None:
        try:
            validation_errors = sorted(
                self._manifest_schema_validator().iter_errors(manifest_payload),
                key=lambda error: tuple(str(part) for part in error.path),
            )
        except Exception as exc:
            schema_errors.append(
                {
                    "kind": "cv_result_manifest_schema",
                    "owner": owner,
                    "error": str(exc),
                }
            )
            return

        limit = 20
        for error in validation_errors[:limit]:
            schema_errors.append(
                {
                    "kind": "cv_result_manifest_schema",
                    "owner": owner,
                    "path": self._schema_error_path(error.path),
                    "error": str(error.message or error),
                }
            )
        omitted_count = len(validation_errors) - limit
        if omitted_count > 0:
            schema_errors.append(
                {
                    "kind": "cv_result_manifest_schema",
                    "owner": owner,
                    "path": "",
                    "error": f"{omitted_count} schema errors omitted",
                    "omitted_count": omitted_count,
                }
            )

    @staticmethod
    def _schema_error_path(path: Iterable[Any]) -> str:
        parts = []
        for part in path:
            if isinstance(part, int):
                if parts:
                    parts[-1] = f"{parts[-1]}[{part}]"
                else:
                    parts.append(f"[{part}]")
            else:
                parts.append(str(part))
        return ".".join(parts)

    def _validate_manifest_consistency(
        self,
        manifest_payload: Dict[str, Any],
        *,
        owner: str,
        consistency_errors: list[Dict[str, Any]],
    ) -> None:
        selection_ids: set[str] = set()
        for selection_index, selection in enumerate(
            list(manifest_payload.get("selections") or [])
        ):
            if not isinstance(selection, dict):
                continue
            selection_id = str(selection.get("selection_id") or "").strip()
            if not selection_id:
                continue
            selection_owner = f"result_manifest.selections[{selection_index}]"
            if selection_id in selection_ids:
                consistency_errors.append(
                    {
                        "kind": "duplicate_selection_id",
                        "owner": selection_owner,
                        "path": f"selections[{selection_index}].selection_id",
                        "selection_id": selection_id,
                        "error": f"Duplicate selection_id: {selection_id}",
                    }
                )
                continue
            selection_ids.add(selection_id)

        run_ids: set[str] = set()
        for run_index, run in enumerate(list(manifest_payload.get("cv_runs") or [])):
            if not isinstance(run, dict):
                continue
            run_id = str(run.get("run_id") or "").strip()
            run_owner = (
                f"result_manifest.cv_runs[{run_id}]"
                if run_id
                else f"result_manifest.cv_runs[{run_index}]"
            )
            if run_id:
                if run_id in run_ids:
                    consistency_errors.append(
                        {
                            "kind": "duplicate_run_id",
                            "owner": run_owner,
                            "path": f"cv_runs[{run_index}].run_id",
                            "run_id": run_id,
                            "error": f"Duplicate run_id: {run_id}",
                        }
                    )
                else:
                    run_ids.add(run_id)
            selection_id = str(run.get("selection_id") or "").strip()
            if not selection_id:
                consistency_errors.append(
                    {
                        "kind": "missing_run_selection_id",
                        "owner": run_owner,
                        "path": f"cv_runs[{run_index}].selection_id",
                        "run_id": run_id,
                        "error": "CV run has no selection_id",
                    }
                )
                continue
            if selection_id not in selection_ids:
                consistency_errors.append(
                    {
                        "kind": "dangling_run_selection_id",
                        "owner": run_owner,
                        "path": f"cv_runs[{run_index}].selection_id",
                        "run_id": run_id,
                        "selection_id": selection_id,
                        "error": (
                            f"CV run selection_id is not present in selections: "
                            f"{selection_id}"
                        ),
                    }
                )
            self._validate_manifest_output_asset_contract(
                run,
                run_index=run_index,
                run_owner=run_owner,
                consistency_errors=consistency_errors,
            )

    @staticmethod
    def _validate_manifest_output_asset_contract(
        run: Dict[str, Any],
        *,
        run_index: int,
        run_owner: str,
        consistency_errors: list[Dict[str, Any]],
    ) -> None:
        outputs = run.get("outputs") if isinstance(run.get("outputs"), dict) else {}
        if not outputs:
            return
        asset_refs_by_kind: dict[str, set[str]] = {}
        for asset_index, asset in enumerate(list(outputs.get("assets") or [])):
            if not isinstance(asset, dict):
                continue
            kind = str(asset.get("kind") or asset.get("role") or "").strip().lower()
            ref = str(asset.get("artifact_ref") or asset.get("ref") or "").strip()
            owner = f"{run_owner}.outputs.assets[{asset_index}]"
            if not ref:
                consistency_errors.append(
                    {
                        "kind": "cv_output_asset_ref_missing",
                        "owner": owner,
                        "path": f"cv_runs[{run_index}].outputs.assets[{asset_index}]",
                        "error": "CV output asset envelope is missing ref",
                    }
                )
                continue
            if kind:
                asset_refs_by_kind.setdefault(kind, set()).add(ref)

        standard = (
            outputs.get("standard") if isinstance(outputs.get("standard"), dict) else {}
        )
        for kind, key in (
            ("mask", "mask_ref"),
            ("grayscale", "grayscale_ref"),
            ("cutout", "cutout_ref"),
        ):
            ref = str(standard.get(key) or "").strip()
            if not ref:
                continue
            consistency_errors.append(
                {
                    "kind": "legacy_cv_standard_output_fields",
                    "owner": f"{run_owner}.outputs.standard.{key}",
                    "path": f"cv_runs[{run_index}].outputs.standard.{key}",
                    "output_kind": kind,
                    "artifact_ref": ref,
                    "error": (
                        "CV standard output aliases are no longer canonical; "
                        "use outputs.assets[] envelopes"
                    ),
                }
            )
            if ref not in asset_refs_by_kind.get(kind, set()):
                consistency_errors.append(
                    {
                        "kind": "cv_standard_output_asset_missing",
                        "owner": f"{run_owner}.outputs.standard.{key}",
                        "path": f"cv_runs[{run_index}].outputs.standard.{key}",
                        "output_kind": kind,
                        "artifact_ref": ref,
                        "error": (
                            "CV standard output alias must have a matching "
                            "outputs.assets[] envelope"
                        ),
                    }
                )

        for extra_index, extra in enumerate(list(outputs.get("extra") or [])):
            if not isinstance(extra, dict):
                continue
            kind = str(extra.get("kind") or extra.get("role") or "").strip().lower()
            ref = str(extra.get("artifact_ref") or extra.get("ref") or "").strip()
            if not kind or not ref:
                continue
            consistency_errors.append(
                {
                    "kind": "legacy_cv_extra_output_aliases",
                    "owner": f"{run_owner}.outputs.extra[{extra_index}]",
                    "path": f"cv_runs[{run_index}].outputs.extra[{extra_index}]",
                    "output_kind": kind,
                    "artifact_ref": ref,
                    "error": (
                        "CV extra output aliases are no longer canonical; "
                        "use outputs.assets[] envelopes"
                    ),
                }
            )
            if ref not in asset_refs_by_kind.get(kind, set()):
                consistency_errors.append(
                    {
                        "kind": "cv_extra_output_asset_missing",
                        "owner": f"{run_owner}.outputs.extra[{extra_index}]",
                        "path": f"cv_runs[{run_index}].outputs.extra[{extra_index}]",
                        "output_kind": kind,
                        "artifact_ref": ref,
                        "error": (
                            "CV extra output alias must have a matching "
                            "outputs.assets[] envelope"
                        ),
                    }
                )

    def _validate_image_series_manifest_links(
        self,
        project_payload: Dict[str, Any],
        manifest_payload: Dict[str, Any],
        *,
        consistency_errors: list[Dict[str, Any]],
    ) -> None:
        runs_by_id: dict[str, Dict[str, Any]] = {}
        output_refs_by_run: dict[str, dict[str, set[str]]] = {}
        all_output_refs_by_run: dict[str, set[str]] = {}

        for run in list(manifest_payload.get("cv_runs") or []):
            if not isinstance(run, dict):
                continue
            run_id = str(run.get("run_id") or "").strip()
            if not run_id:
                continue
            runs_by_id[run_id] = run
            by_kind = self._manifest_output_refs_by_kind(run)
            output_refs_by_run[run_id] = by_kind
            all_refs: set[str] = set()
            for refs in by_kind.values():
                all_refs.update(refs)
            all_output_refs_by_run[run_id] = all_refs

        for element_index, element in enumerate(
            list(project_payload.get("gui_elements") or [])
        ):
            if not isinstance(element, dict):
                continue
            element_id = str(element.get("id") or element_index)
            for entry_index, entry in enumerate(list(element.get("image_series") or [])):
                if not isinstance(entry, dict):
                    continue
                run_id = str(entry.get("cv_run_id") or "").strip()
                if not run_id:
                    continue
                owner = f"gui_elements[{element_id}].image_series[{entry_index}]"
                if run_id not in runs_by_id:
                    consistency_errors.append(
                        {
                            "kind": "dangling_image_series_cv_run_id",
                            "owner": owner,
                            "path": (
                                f"gui_elements[{element_index}].image_series"
                                f"[{entry_index}].cv_run_id"
                            ),
                            "cv_run_id": run_id,
                            "error": (
                                "Image series CV entry references a missing "
                                f"manifest run: {run_id}"
                            ),
                        }
                    )
                    continue

                output_kind = str(entry.get("output_kind") or "").strip().lower()
                if output_kind and output_kind not in output_refs_by_run.get(run_id, {}):
                    consistency_errors.append(
                        {
                            "kind": "dangling_image_series_output_kind",
                            "owner": owner,
                            "path": (
                                f"gui_elements[{element_index}].image_series"
                                f"[{entry_index}].output_kind"
                            ),
                            "cv_run_id": run_id,
                            "output_kind": output_kind,
                            "error": (
                                "Image series CV entry references an output_kind "
                                f"not present in manifest run {run_id}: {output_kind}"
                            ),
                        }
                    )

                artifact_ref = str(
                    entry.get("artifact_ref") or entry.get("ref") or ""
                ).strip()
                if not artifact_ref:
                    continue
                expected_refs = output_refs_by_run.get(run_id, {}).get(output_kind)
                if not expected_refs:
                    expected_refs = all_output_refs_by_run.get(run_id, set())
                if expected_refs and artifact_ref not in expected_refs:
                    consistency_errors.append(
                        {
                            "kind": "dangling_image_series_artifact_ref",
                            "owner": owner,
                            "path": (
                                f"gui_elements[{element_index}].image_series"
                                f"[{entry_index}].artifact_ref"
                            ),
                            "cv_run_id": run_id,
                            "output_kind": output_kind,
                            "artifact_ref": artifact_ref,
                            "expected_refs": sorted(expected_refs),
                            "error": (
                                "Image series CV entry artifact_ref is not present "
                                f"in manifest run {run_id}: {artifact_ref}"
                            ),
                        }
                    )

    @staticmethod
    def _manifest_output_refs_by_kind(
        run: Dict[str, Any],
    ) -> dict[str, set[str]]:
        outputs = run.get("outputs") if isinstance(run.get("outputs"), dict) else {}
        by_kind: dict[str, set[str]] = {}

        for collection_name in ("assets",):
            for item in list(outputs.get(collection_name) or []):
                if not isinstance(item, dict):
                    continue
                kind = str(item.get("kind") or item.get("role") or "").strip().lower()
                ref = str(item.get("artifact_ref") or item.get("ref") or "").strip()
                if kind and ref:
                    by_kind.setdefault(kind, set()).add(ref)
        return by_kind

    def _validate_coordinate_contract_payload(
        self,
        payload: Dict[str, Any],
        *,
        coordinate_errors: list[Dict[str, Any]],
    ) -> None:
        owner = str(payload.get("owner") or "")
        kind = str(payload.get("kind") or "coordinate_contract")
        contract = payload.get("coordinate_contract")
        if not isinstance(contract, dict):
            coordinate_errors.append(
                {
                    "kind": "invalid_coordinate_contract",
                    "owner": owner,
                    "path": str(payload.get("path") or ""),
                    "contract_kind": kind,
                    "error": "coordinate_contract must be an object",
                }
            )
            return

        missing_fields = [
            field_name
            for field_name in ("space", "units", "origin")
            if not str(contract.get(field_name) or "").strip()
        ]
        if missing_fields:
            coordinate_errors.append(
                {
                    "kind": "missing_coordinate_contract_fields",
                    "owner": owner,
                    "path": str(payload.get("path") or ""),
                    "contract_kind": kind,
                    "missing_fields": missing_fields,
                    "error": (
                        "coordinate_contract is missing required fields: "
                        + ", ".join(missing_fields)
                    ),
                }
            )

    def _iter_coordinate_contracts(
        self,
        payload: Dict[str, Any],
    ) -> Iterable[Dict[str, Any]]:
        if "coordinate_contract" in payload:
            yield {
                "kind": "project",
                "owner": "root.coordinate_contract",
                "path": "coordinate_contract",
                "coordinate_contract": payload.get("coordinate_contract"),
            }

        for index, source in enumerate(list(payload.get("source_images") or [])):
            if isinstance(source, dict) and "coordinate_contract" in source:
                yield {
                    "kind": str(source.get("kind") or "full_source_image"),
                    "owner": f"source_images[{index}].coordinate_contract",
                    "path": f"source_images[{index}].coordinate_contract",
                    "coordinate_contract": source.get("coordinate_contract"),
                }

        for index, match in enumerate(list(payload.get("feature_matches") or [])):
            if isinstance(match, dict) and "coordinate_contract" in match:
                match_id = str(match.get("id") or index)
                yield {
                    "kind": str(match.get("kind") or "feature_match"),
                    "owner": f"feature_matches[{match_id}].coordinate_contract",
                    "path": f"feature_matches[{index}].coordinate_contract",
                    "coordinate_contract": match.get("coordinate_contract"),
                }

        for index, feature in enumerate(list(payload.get("image_features") or [])):
            if not isinstance(feature, dict):
                continue
            feature_id = str(feature.get("id") or index)
            geometry = feature.get("geometry")
            if isinstance(geometry, dict) and "coordinate_contract" in geometry:
                yield {
                    "kind": str(feature.get("kind") or "image_feature_geometry"),
                    "owner": (
                        f"image_features[{feature_id}]"
                        ".geometry.coordinate_contract"
                    ),
                    "path": f"image_features[{index}].geometry.coordinate_contract",
                    "coordinate_contract": geometry.get("coordinate_contract"),
                }
            for asset_index, asset in enumerate(list(feature.get("assets") or [])):
                if isinstance(asset, dict) and "coordinate_contract" in asset:
                    yield {
                        "kind": str(
                            asset.get("kind")
                            or asset.get("role")
                            or "feature_asset"
                        ),
                        "owner": (
                            f"image_features[{feature_id}].assets"
                            f"[{asset_index}].coordinate_contract"
                        ),
                        "path": (
                            f"image_features[{index}].assets"
                            f"[{asset_index}].coordinate_contract"
                        ),
                        "coordinate_contract": asset.get("coordinate_contract"),
                    }

        for element_index, element in enumerate(list(payload.get("gui_elements") or [])):
            if not isinstance(element, dict):
                continue
            element_id = str(element.get("id") or element_index)
            for entry_index, entry in enumerate(list(element.get("image_series") or [])):
                if not isinstance(entry, dict):
                    continue
                for asset_index, asset in enumerate(list(entry.get("assets") or [])):
                    if isinstance(asset, dict) and "coordinate_contract" in asset:
                        yield {
                            "kind": str(
                                asset.get("kind")
                                or asset.get("role")
                                or "image_series_asset"
                            ),
                            "owner": (
                                f"gui_elements[{element_id}].image_series"
                                f"[{entry_index}].assets"
                                f"[{asset_index}].coordinate_contract"
                            ),
                            "path": (
                                f"gui_elements[{element_index}].image_series"
                                f"[{entry_index}].assets"
                                f"[{asset_index}].coordinate_contract"
                            ),
                            "coordinate_contract": asset.get("coordinate_contract"),
                        }

        regions = (
            payload.get("regions") if isinstance(payload.get("regions"), dict) else {}
        )
        for region_id, region in regions.items():
            if isinstance(region, dict) and "coordinate_contract" in region:
                yield {
                    "kind": str(region.get("kind") or "region"),
                    "owner": f"regions[{region_id}].coordinate_contract",
                    "path": f"regions[{region_id}].coordinate_contract",
                    "coordinate_contract": region.get("coordinate_contract"),
                }

    def _iter_manifest_coordinate_contracts(
        self,
        manifest_payload: Dict[str, Any],
    ) -> Iterable[Dict[str, Any]]:
        for selection_index, selection in enumerate(
            list(manifest_payload.get("selections") or [])
        ):
            if isinstance(selection, dict) and "coordinate_contract" in selection:
                selection_id = str(selection.get("selection_id") or selection_index)
                yield {
                    "kind": "cv_source_selection",
                    "owner": (
                        f"result_manifest.selections[{selection_id}]"
                        ".coordinate_contract"
                    ),
                    "path": f"selections[{selection_index}].coordinate_contract",
                    "coordinate_contract": selection.get("coordinate_contract"),
                }

        for run_index, run in enumerate(list(manifest_payload.get("cv_runs") or [])):
            if not isinstance(run, dict):
                continue
            run_id = str(run.get("run_id") or run_index)
            outputs = run.get("outputs") if isinstance(run.get("outputs"), dict) else {}
            for asset_index, asset in enumerate(list(outputs.get("assets") or [])):
                if isinstance(asset, dict) and "coordinate_contract" in asset:
                    yield {
                        "kind": str(
                            asset.get("kind") or asset.get("role") or "cv_artifact"
                        ),
                        "owner": (
                            f"result_manifest.cv_runs[{run_id}]"
                            f".outputs.assets[{asset_index}]"
                            ".coordinate_contract"
                        ),
                        "path": (
                            f"cv_runs[{run_index}].outputs.assets"
                            f"[{asset_index}].coordinate_contract"
                        ),
                        "coordinate_contract": asset.get("coordinate_contract"),
                    }

    def _validate_feature_asset_state(
        self,
        payload: Dict[str, Any],
        *,
        asset_state_errors: list[Dict[str, Any]],
    ) -> None:
        for feature_index, feature in enumerate(
            list(payload.get("image_features") or [])
        ):
            if not isinstance(feature, dict):
                continue
            feature_id = str(feature.get("id") or feature_index)
            current_source_hash = self._current_project_source_hash(payload)
            source = feature.get("source") or {}
            if source.get("source_image_id"):
                matches = [row for row in payload.get("source_images", [])
                           if row.get("id") == source["source_image_id"]]
                if (len(matches) != 1
                        or source.get("source_image_sha256") != matches[0].get("sha256")
                        or source.get("source_image_ref") != matches[0].get("path")):
                    asset_state_errors.append({"kind": "feature_source_declaration_mismatch",
                        "owner": f"image_features[{feature_id}].source",
                        "error": "Feature source does not identify one exact declared material"})
                    continue
                properties = feature.get("properties") or {}
                frame = matches[0].get("source_frame_ref") or matches[0].get("source_frame_origin")
                if properties.get("geometry_source_frame_ref"):
                    frame_token = (f"{frame['asset_id']}@{frame['asset_revision_id']}:{frame.get('source_frame_ordinal')}"
                                   if isinstance(frame, dict) else "")
                    if (properties["geometry_source_frame_ref"] != frame_token
                            or properties.get("geometry_source_sha256") not in {
                                matches[0].get("sha256"), matches[0].get("preview_image_sha256")}):
                        asset_state_errors.append({"kind": "feature_source_frame_mismatch",
                            "owner": f"image_features[{feature_id}].source",
                            "error": "Feature authoring source differs from its declared source frame"})
                        continue
                current_source_hash = str(matches[0]["sha256"])
            feature_bbox = self._feature_bbox(feature)
            for asset_index, asset in enumerate(list(feature.get("assets") or [])):
                if not isinstance(asset, dict):
                    continue
                owner = f"image_features[{feature_id}].assets[{asset_index}]"
                lifecycle = (
                    asset.get("lifecycle")
                    if isinstance(asset.get("lifecycle"), dict)
                    else {}
                )
                stale = bool(asset.get("stale", lifecycle.get("stale", False)))
                if stale:
                    asset_state_errors.append(
                        {
                            "kind": "stale_feature_asset",
                            "owner": owner,
                            "asset_kind": str(
                                asset.get("kind") or asset.get("role") or ""
                            ),
                            "stale_reason": str(
                                asset.get("stale_reason")
                                or lifecycle.get("stale_reason")
                                or ""
                            ),
                            "error": "Feature asset is marked stale",
                        }
                    )
                    continue

                asset_source = (
                    asset.get("source") if isinstance(asset.get("source"), dict) else {}
                )
                asset_kind = str(asset.get("kind") or asset.get("role") or "").strip()
                asset_kind_normalized = asset_kind.lower()
                asset_bbox = self._normalized_bbox(
                    asset.get("bbox_at_capture")
                    or asset_source.get("bbox_at_capture")
                )
                if (
                    feature_bbox is not None
                    and self._is_feature_visual_asset_kind(asset_kind_normalized)
                    and asset_bbox is None
                ):
                    asset_state_errors.append(
                        {
                            "kind": "feature_asset_source_bbox_missing",
                            "owner": owner,
                            "asset_kind": asset_kind,
                            "feature_bbox": feature_bbox,
                            "error": (
                                "Feature visual asset is missing source "
                                "bbox_at_capture"
                            ),
                        }
                    )
                if feature_bbox is not None and asset_bbox is not None:
                    if asset_bbox != feature_bbox:
                        asset_state_errors.append(
                            {
                                "kind": "feature_asset_geometry_mismatch",
                                "owner": owner,
                                "asset_kind": asset_kind,
                                "feature_bbox": feature_bbox,
                                "asset_bbox": asset_bbox,
                                "error": (
                                    "Feature asset bbox_at_capture does not match "
                                    "current feature geometry"
                                ),
                            }
                        )

                created_from_hash = str(
                    asset.get("created_from_screenshot_sha256")
                    or asset.get("created_from_source_image_hash")
                    or asset_source.get("created_from_screenshot_sha256")
                    or asset_source.get("created_from_source_image_hash")
                    or ""
                ).strip()
                if (
                    current_source_hash
                    and self._is_feature_visual_asset_kind(asset_kind_normalized)
                    and not created_from_hash
                ):
                    asset_state_errors.append(
                        {
                            "kind": "feature_asset_source_hash_missing",
                            "owner": owner,
                            "asset_kind": asset_kind,
                            "expected_source_sha256": current_source_hash,
                            "error": (
                                "Feature visual asset is missing source image "
                                "hash provenance"
                            ),
                        }
                    )
                if current_source_hash and created_from_hash:
                    if created_from_hash != current_source_hash:
                        asset_state_errors.append(
                            {
                                "kind": "feature_asset_source_hash_mismatch",
                                "owner": owner,
                                "asset_kind": asset_kind,
                                "expected_source_sha256": current_source_hash,
                                "created_from_source_sha256": created_from_hash,
                                "error": (
                                    "Feature asset source hash does not match "
                                    "current project source image"
                                ),
                            }
                        )

    @staticmethod
    def _is_feature_visual_asset_kind(asset_kind: str) -> bool:
        return str(asset_kind or "").strip().lower() in {
            "crop",
            "source_crop",
            "mask",
            "preview",
            "pattern_crop",
        }

    @staticmethod
    def _validate_feature_asset_envelope_contract(
        payload: Dict[str, Any],
        *,
        consistency_errors: list[Dict[str, Any]],
    ) -> None:
        legacy_keys = (
            "asset_ref",
            "asset_path",
            "mask_ref",
            "mask_path",
            "preview_ref",
            "preview_path",
            "asset_meta",
        )
        for feature_index, feature in enumerate(
            list(payload.get("image_features") or [])
        ):
            if not isinstance(feature, dict):
                continue
            feature_id = str(feature.get("id") or feature_index)
            owner = f"image_features[{feature_id}]"
            legacy_present = [
                key
                for key in legacy_keys
                if feature.get(key) not in (None, "", {}, [])
            ]
            assets = [
                asset
                for asset in list(feature.get("assets") or [])
                if isinstance(asset, dict)
            ]
            if legacy_present:
                consistency_errors.append(
                    {
                        "kind": "legacy_feature_asset_fields",
                        "owner": owner,
                        "fields": legacy_present,
                        "error": (
                            "Feature artifacts must be described via assets[] "
                            "instead of legacy flat fields"
                        ),
                    }
                )
                if not assets:
                    consistency_errors.append(
                        {
                            "kind": "feature_assets_envelope_missing",
                            "owner": owner,
                            "error": (
                                "Feature has legacy artifact refs but no assets[] "
                                "envelope"
                            ),
                        }
                    )
            for asset_index, asset in enumerate(assets):
                asset_owner = f"{owner}.assets[{asset_index}]"
                if not str(asset.get("artifact_ref") or asset.get("ref") or "").strip():
                    consistency_errors.append(
                        {
                            "kind": "feature_asset_ref_missing",
                            "owner": asset_owner,
                            "error": "Feature asset envelope is missing ref",
                        }
                    )
            kind = str(feature.get("kind") or "").strip().lower()
            if kind == "pattern":
                has_crop_asset = any(
                    str(asset.get("kind") or asset.get("role") or "")
                    .strip()
                    .lower()
                    in {"crop", "source_crop", "pattern_crop"}
                    for asset in assets
                )
                if not has_crop_asset:
                    consistency_errors.append(
                        {
                            "kind": "feature_pattern_crop_asset_missing",
                            "owner": owner,
                            "error": (
                                "Pattern feature must have a crop/source_crop "
                                "asset envelope"
                            ),
                        }
                    )

    def _validate_image_series_asset_envelope_contract(
        self,
        payload: Dict[str, Any],
        *,
        consistency_errors: list[Dict[str, Any]],
    ) -> None:
        artifact_root = str(
            payload.get("artifact_root") or self.artifact_dir_name or ""
        ).strip()
        normalized_root = artifact_root.replace("\\", "/").strip("/")
        for element_index, element in enumerate(list(payload.get("gui_elements") or [])):
            if not isinstance(element, dict):
                continue
            element_id = str(element.get("id") or element_index)
            for entry_index, entry in enumerate(list(element.get("image_series") or [])):
                if not isinstance(entry, dict):
                    continue
                owner = f"gui_elements[{element_id}].image_series[{entry_index}]"
                legacy_ref = str(
                    entry.get("artifact_ref") or entry.get("ref") or ""
                ).strip()
                if legacy_ref:
                    legacy_field = (
                        "artifact_ref"
                        if str(entry.get("artifact_ref") or "").strip()
                        else "ref"
                    )
                    consistency_errors.append(
                        {
                            "kind": "legacy_image_series_artifact_ref",
                            "owner": f"{owner}.{legacy_field}",
                            "path": (
                                f"gui_elements[{element_index}].image_series"
                                f"[{entry_index}].{legacy_field}"
                            ),
                            "artifact_ref": legacy_ref,
                            "error": (
                                "Image series top-level artifact refs are no "
                                "longer canonical; use assets[] envelopes for "
                                "regular entries or cv_run_id/output_kind for "
                                "CV entries"
                            ),
                        }
                    )
                if str(entry.get("cv_run_id") or "").strip():
                    continue
                asset_ref = ""
                image_path = str(
                    entry.get("image_path") or entry.get("path") or ""
                ).strip()
                if not asset_ref and normalized_root and image_path:
                    normalized_path = image_path.replace("\\", "/").strip("/")
                    if (
                        normalized_path == normalized_root
                        or normalized_path.startswith(f"{normalized_root}/")
                    ):
                        asset_ref = extract_artifact_ref_from_project_rel_path(
                            normalized_root,
                            normalized_path,
                        )
                assets = [
                    asset
                    for asset in list(entry.get("assets") or [])
                    if isinstance(asset, dict)
                ]
                asset_refs = {
                    str(asset.get("artifact_ref") or asset.get("ref") or "").strip()
                    for asset in assets
                    if str(asset.get("artifact_ref") or asset.get("ref") or "").strip()
                }
                for asset_index, asset in enumerate(assets):
                    if str(asset.get("artifact_ref") or asset.get("ref") or "").strip():
                        continue
                    consistency_errors.append(
                        {
                            "kind": "image_series_asset_ref_missing",
                            "owner": f"{owner}.assets[{asset_index}]",
                            "path": (
                                f"gui_elements[{element_index}].image_series"
                                f"[{entry_index}].assets[{asset_index}]"
                            ),
                            "error": "Image series asset envelope is missing ref",
                        }
                    )
                if not asset_ref:
                    continue
                if not assets:
                    consistency_errors.append(
                        {
                            "kind": "image_series_assets_envelope_missing",
                            "owner": owner,
                            "path": (
                                f"gui_elements[{element_index}].image_series"
                                f"[{entry_index}].assets"
                            ),
                            "artifact_ref": asset_ref,
                            "error": (
                                "Non-CV image series visual output must have "
                                "an assets[] envelope"
                            ),
                        }
                    )
                    continue
                if asset_ref not in asset_refs:
                    consistency_errors.append(
                        {
                            "kind": "image_series_artifact_asset_missing",
                            "owner": owner,
                            "path": (
                                f"gui_elements[{element_index}].image_series"
                                f"[{entry_index}].image_path"
                            ),
                            "artifact_ref": asset_ref,
                            "asset_refs": sorted(asset_refs),
                            "error": (
                                "Image series artifact path must match one of "
                                "the entry assets[] refs"
                            ),
                        }
                    )

    @staticmethod
    def _current_project_source_hash(payload: Dict[str, Any]) -> str:
        contract = (
            payload.get("coordinate_contract")
            if isinstance(payload.get("coordinate_contract"), dict)
            else {}
        )
        source_hash = str(contract.get("source_image_sha256") or "").strip()
        if source_hash:
            return source_hash
        source_images = [
            source
            for source in list(payload.get("source_images") or [])
            if isinstance(source, dict)
        ]
        primary = next(
            (source for source in source_images if bool(source.get("is_primary"))),
            None,
        )
        if primary is None and source_images:
            primary = source_images[0]
        if not isinstance(primary, dict):
            return ""
        return str(
            primary.get("sha256")
            or primary.get("content_hash")
            or primary.get("source_image_sha256")
            or ""
        ).strip()

    @classmethod
    def _feature_bbox(cls, feature: Dict[str, Any]) -> Dict[str, int] | None:
        geometry = feature.get("geometry")
        raw_bbox = {}
        if isinstance(geometry, dict):
            raw_bbox = (
                geometry.get("bbox")
                if isinstance(geometry.get("bbox"), dict)
                else {}
            )
        if not raw_bbox and isinstance(feature.get("bbox"), dict):
            raw_bbox = feature.get("bbox")
        return cls._normalized_bbox(raw_bbox)

    @staticmethod
    def _normalized_bbox(value: Any) -> Dict[str, int] | None:
        if not isinstance(value, dict):
            return None
        bbox_keys = ("x", "y", "x1", "y1", "w", "h", "width", "height")
        if not any(key in value for key in bbox_keys):
            return None
        try:
            return {
                "x": int(value.get("x", value.get("x1", 0)) or 0),
                "y": int(value.get("y", value.get("y1", 0)) or 0),
                "w": int(value.get("w", value.get("width", 0)) or 0),
                "h": int(value.get("h", value.get("height", 0)) or 0),
            }
        except Exception:
            return None

    def _iter_artifact_refs(
        self,
        payload: Dict[str, Any],
    ) -> Iterable[Dict[str, str]]:
        for index, source in enumerate(list(payload.get("source_images") or [])):
            if not isinstance(source, dict):
                continue
            ref = source.get("artifact_ref") or source.get("ref")
            if ref:
                yield {
                    "kind": str(source.get("kind") or "full_source_image"),
                    "ref": str(ref),
                    "sha256": str(
                        source.get("sha256") or source.get("content_hash") or ""
                    ),
                    "owner": f"source_images[{index}]",
                }

        for index, feature in enumerate(list(payload.get("image_features") or [])):
            if not isinstance(feature, dict):
                continue
            feature_id = str(feature.get("id") or index)
            for asset_index, asset in enumerate(list(feature.get("assets") or [])):
                if not isinstance(asset, dict):
                    continue
                ref = asset.get("artifact_ref") or asset.get("ref")
                if ref:
                    yield {
                        "kind": str(asset.get("kind") or asset.get("role") or "asset"),
                        "ref": str(ref),
                        "sha256": str(
                            asset.get("sha256") or asset.get("content_hash") or ""
                        ),
                        "owner": (
                            f"image_features[{feature_id}].assets[{asset_index}]"
                        ),
                    }

        for element_index, element in enumerate(list(payload.get("gui_elements") or [])):
            if not isinstance(element, dict):
                continue
            element_id = str(element.get("id") or element_index)
            for entry_index, entry in enumerate(list(element.get("image_series") or [])):
                if not isinstance(entry, dict):
                    continue
                for asset_index, asset in enumerate(list(entry.get("assets") or [])):
                    if not isinstance(asset, dict):
                        continue
                    asset_ref = asset.get("artifact_ref") or asset.get("ref")
                    if not asset_ref:
                        continue
                    yield {
                        "kind": str(asset.get("kind") or asset.get("role") or "asset"),
                        "ref": str(asset_ref),
                        "sha256": str(
                            asset.get("sha256") or asset.get("content_hash") or ""
                        ),
                        "owner": (
                            f"gui_elements[{element_id}].image_series[{entry_index}]"
                            f".assets[{asset_index}]"
                        ),
                    }

    def _iter_artifact_paths(
        self,
        payload: Dict[str, Any],
    ) -> Iterable[Dict[str, str]]:
        context = payload.get("context") if isinstance(payload.get("context"), dict) else {}
        base_path = str(context.get("base_screenshot_path") or "").strip()
        if base_path:
            yield {
                "kind": "base_screenshot",
                "path": base_path,
                "owner": "context.base_screenshot_path",
            }

        for index, source in enumerate(list(payload.get("source_images") or [])):
            if not isinstance(source, dict):
                continue
            path = str(source.get("path") or "").strip()
            if path:
                yield {
                    "kind": str(source.get("kind") or "full_source_image"),
                    "path": path,
                    "owner": f"source_images[{index}].path",
                }

        for index, feature in enumerate(list(payload.get("image_features") or [])):
            if not isinstance(feature, dict):
                continue
            feature_id = str(feature.get("id") or index)
            for asset_index, asset in enumerate(list(feature.get("assets") or [])):
                if not isinstance(asset, dict):
                    continue
                path = str(asset.get("path") or "").strip()
                if path:
                    yield {
                        "kind": str(asset.get("kind") or asset.get("role") or "asset"),
                        "path": path,
                        "owner": (
                            f"image_features[{feature_id}].assets[{asset_index}].path"
                        ),
                    }

        for element_index, element in enumerate(list(payload.get("gui_elements") or [])):
            if not isinstance(element, dict):
                continue
            element_id = str(element.get("id") or element_index)
            for entry_index, entry in enumerate(list(element.get("image_series") or [])):
                if not isinstance(entry, dict):
                    continue
                for key, kind in (
                    ("image_path", str(entry.get("output_kind") or "image_series")),
                    ("cv_metadata_path", "cv_metadata"),
                ):
                    path = str(entry.get(key) or "").strip()
                    if path:
                        yield {
                            "kind": kind,
                            "path": path,
                            "owner": (
                                f"gui_elements[{element_id}].image_series"
                                f"[{entry_index}].{key}"
                            ),
                        }
                for asset_index, asset in enumerate(list(entry.get("assets") or [])):
                    if not isinstance(asset, dict):
                        continue
                    path = str(asset.get("path") or "").strip()
                    if path:
                        yield {
                            "kind": str(
                                asset.get("kind") or asset.get("role") or "asset"
                            ),
                            "path": path,
                            "owner": (
                                f"gui_elements[{element_id}].image_series"
                                f"[{entry_index}].assets[{asset_index}].path"
                            ),
                        }

        regions = payload.get("regions") if isinstance(payload.get("regions"), dict) else {}
        for region_id, region in regions.items():
            if not isinstance(region, dict):
                continue
            for key, kind in (
                ("image_path", str(region.get("kind") or "region_image")),
                ("path", str(region.get("kind") or "region_image")),
                ("cv_metadata_path", "cv_metadata"),
            ):
                path = str(region.get(key) or "").strip()
                if path:
                    yield {
                        "kind": kind,
                        "path": path,
                        "owner": f"regions[{region_id}].{key}",
                    }

    def _load_manifest_payload(
        self,
        manifest_path: Path,
        *,
        artifact_ref: str = "",
        read_errors: list[Dict[str, Any]] | None = None,
    ) -> Any | None:
        errors = read_errors if isinstance(read_errors, list) else []
        try:
            if manifest_path.exists():
                return json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append(
                {
                    "kind": "cv_result_manifest",
                    "path": str(manifest_path),
                    "owner": "root.cv_result_manifest_path",
                    "error": str(exc),
                }
            )
            return None
        if not artifact_ref:
            return None
        try:
            if not self.artifact_store.has_artifact(str(artifact_ref or "")):
                return None
            payload = self.artifact_store.load_json(str(artifact_ref or ""))
        except Exception as exc:
            if artifact_ref:
                errors.append(
                    {
                        "kind": "cv_result_manifest",
                        "ref": str(artifact_ref or ""),
                        "artifact_ref": str(artifact_ref or ""),
                        "owner": "root.cv_result_manifest_path",
                        "error": str(exc),
                    }
                )
            return None
        return payload

    def _iter_manifest_artifact_refs(
        self,
        manifest_payload: Dict[str, Any],
    ) -> Iterable[Dict[str, str]]:
        for selection_index, selection in enumerate(
            list(manifest_payload.get("selections") or [])
        ):
            if not isinstance(selection, dict):
                continue
            ref = str(selection.get("source_image_artifact_ref") or "").strip()
            if ref:
                selection_id = str(selection.get("selection_id") or selection_index)
                yield {
                    "kind": "cv_source_selection",
                    "ref": ref,
                    "sha256": "",
                    "owner": f"result_manifest.selections[{selection_id}]",
                }

        for run_index, run in enumerate(list(manifest_payload.get("cv_runs") or [])):
            if not isinstance(run, dict):
                continue
            run_id = str(run.get("run_id") or run_index)
            for key, kind in (
                ("config_snapshot_ref", "cv_config_snapshot"),
                ("execution_recipe_ref", "cv_execution_recipe"),
                ("metrics_ref", "cv_metrics"),
            ):
                ref = str(run.get(key) or "").strip()
                if ref:
                    yield {
                        "kind": kind,
                        "ref": ref,
                        "sha256": "",
                        "owner": f"result_manifest.cv_runs[{run_id}].{key}",
                    }

            outputs = run.get("outputs") if isinstance(run.get("outputs"), dict) else {}
            for asset_index, asset in enumerate(list(outputs.get("assets") or [])):
                if isinstance(asset, dict):
                    yield from self._iter_manifest_asset_payload(
                        asset,
                        owner=(
                            f"result_manifest.cv_runs[{run_id}]"
                            f".outputs.assets[{asset_index}]"
                        ),
                    )

            metadata = run.get("metadata") if isinstance(run.get("metadata"), dict) else {}
            for block_index, block in enumerate(
                list(metadata.get("structured_results") or [])
            ):
                if isinstance(block, dict):
                    yield from self._iter_manifest_asset_payload(
                        block,
                        owner=(
                            f"result_manifest.cv_runs[{run_id}]"
                            f".metadata.structured_results[{block_index}]"
                        ),
                        default_kind="cv_structured_result",
                    )

    def _iter_manifest_artifact_paths(
        self,
        manifest_payload: Dict[str, Any],
    ) -> Iterable[Dict[str, str]]:
        for run_index, run in enumerate(list(manifest_payload.get("cv_runs") or [])):
            if not isinstance(run, dict):
                continue
            run_id = str(run.get("run_id") or run_index)
            outputs = run.get("outputs") if isinstance(run.get("outputs"), dict) else {}
            for asset_index, asset in enumerate(list(outputs.get("assets") or [])):
                if isinstance(asset, dict):
                    yield from self._iter_manifest_asset_path_payload(
                        asset,
                        owner=(
                            f"result_manifest.cv_runs[{run_id}]"
                            f".outputs.assets[{asset_index}]"
                        ),
                    )
            metadata = run.get("metadata") if isinstance(run.get("metadata"), dict) else {}
            for block_index, block in enumerate(
                list(metadata.get("structured_results") or [])
            ):
                if isinstance(block, dict):
                    yield from self._iter_manifest_asset_path_payload(
                        block,
                        owner=(
                            f"result_manifest.cv_runs[{run_id}]"
                            f".metadata.structured_results[{block_index}]"
                        ),
                        default_kind="cv_structured_result",
                    )

    def _iter_manifest_asset_path_payload(
        self,
        payload: Dict[str, Any],
        *,
        owner: str,
        default_kind: str = "cv_artifact",
    ) -> Iterable[Dict[str, str]]:
        path = str(payload.get("path") or "").strip()
        if not path:
            return
        yield {
            "kind": str(payload.get("kind") or payload.get("role") or default_kind),
            "path": path,
            "owner": f"{owner}.path",
        }

    def _iter_manifest_asset_payload(
        self,
        payload: Dict[str, Any],
        *,
        owner: str,
        default_kind: str = "cv_artifact",
    ) -> Iterable[Dict[str, str]]:
        ref = str(payload.get("artifact_ref") or payload.get("ref") or "").strip()
        if not ref:
            return
        yield {
            "kind": str(payload.get("kind") or payload.get("role") or default_kind),
            "ref": ref,
            "sha256": str(payload.get("sha256") or payload.get("content_hash") or ""),
            "owner": owner,
        }
