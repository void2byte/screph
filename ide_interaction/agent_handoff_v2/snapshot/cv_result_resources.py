"""Capture the finite, owner-validated dependency closure of saved CV results.

Only CV contract fields introduce dependencies. Diagnostic host paths and arbitrary
JSON strings are never interpreted as files. Validation reads the captured bytes,
so a producer cannot swap a source file between integrity and payload validation.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path, PurePosixPath
import tempfile
from typing import Any, Mapping

from project_core.paths import require_portable_artifact_root, validate_artifact_ref
from project_core.serialization import parse_canonical_json_bytes
from project_core.storage import ArtifactStore
from project_core.validation import validate_sha256_digest

from ..errors import InvalidContractError, ResourceHashMismatchError, ResourceMissingError


# This closure retains all captured bytes for owner validation. Its memory
# budget is independent of disk-backed snapshot and delivery capacity.
MAX_CV_CAPTURE_BYTES = 128 * 1024 * 1024
MAX_CV_CAPTURE_RESOURCES = 4096


@dataclass(frozen=True)
class CapturedCvResource:
    project_ref: str
    data: bytes
    semantic_role: str
    media_type: str | None = None


def verify_envelope_bytes(envelope: Mapping[str, Any], data: bytes) -> None:
    """Enforce integrity fields when a canonical envelope declares them."""
    try:
        refs = [validate_artifact_ref(envelope[key]) for key in ("artifact_ref", "ref") if key in envelope]
    except ValueError as exc:
        raise InvalidContractError("CV artifact has an invalid portable reference") from exc
    if len(set(refs)) > 1:
        raise InvalidContractError("CV artifact reference aliases disagree")
    for key in ("sha256", "content_hash"):
        if key not in envelope:
            continue
        try:
            expected = validate_sha256_digest("sha256:" + envelope[key].removeprefix("sha256:"))
        except (TypeError, ValueError, AttributeError) as exc:
            raise InvalidContractError("CV artifact has an invalid SHA-256") from exc
        if expected != "sha256:" + hashlib.sha256(data).hexdigest():
            raise ResourceHashMismatchError("CV artifact differs from its declared SHA-256")
    if "size_bytes" in envelope:
        size = envelope["size_bytes"]
        if type(size) is not int or size < 0:
            raise InvalidContractError("CV artifact has an invalid declared size")
        if size != len(data):
            raise ResourceHashMismatchError("CV artifact differs from its declared size")


def capture_cv_result_resources(
    payload: Mapping[str, Any], project_dir: Path, *, byte_limit: int,
) -> tuple[CapturedCvResource, ...]:
    run_ids = {
        entry["cv_run_id"]
        for entity in (*payload.get("gui_elements", []), *payload.get("image_features", []))
        for entry in entity.get("image_series", [])
        if isinstance(entry, dict) and entry.get("cv_run_id")
    }
    manifest_ref = payload.get("cv_result_manifest_path")
    if not manifest_ref and not run_ids:
        return ()
    if not manifest_ref:
        raise InvalidContractError("Saved CV results have no result manifest")
    captured: dict[str, CapturedCvResource] = {}
    total = 0
    try:
        project_store = ArtifactStore(project_dir)
        artifact_root = require_portable_artifact_root(payload.get("artifact_root"))
        manifest_ref = validate_artifact_ref(manifest_ref)
        if not manifest_ref.startswith(artifact_root + "/"):
            raise InvalidContractError("CV manifest is outside the declared artifact root")

        def capture(project_ref: str, envelope: Mapping[str, Any] | None = None,
                    *, role: str = "cv_result_artifact") -> bytes:
            nonlocal total
            project_ref = validate_artifact_ref(project_ref)
            existing = captured.get(project_ref)
            if existing is None:
                try:
                    data = project_store.read_bytes(project_ref, max_bytes=byte_limit)
                except FileNotFoundError as exc:
                    raise ResourceMissingError(f"Required CV artifact is unavailable: {project_ref}") from exc
                total += len(data)
                if total > MAX_CV_CAPTURE_BYTES or len(captured) >= MAX_CV_CAPTURE_RESOURCES:
                    raise InvalidContractError("CV artifact closure exceeds the capture limit")
                existing = CapturedCvResource(project_ref, data, role, (envelope or {}).get("mime"))
                captured[project_ref] = existing
            if envelope is not None:
                verify_envelope_bytes(envelope, existing.data)
                if not existing.media_type and envelope.get("mime"):
                    existing = CapturedCvResource(existing.project_ref, existing.data, existing.semantic_role, envelope["mime"])
                    captured[project_ref] = existing
            return existing.data

        def artifact(ref: str, envelope: Mapping[str, Any] | None = None, *, depth: int = 0) -> bytes:
            ref = validate_artifact_ref(ref)
            raw = capture(artifact_root + "/" + ref, envelope)
            # Image-view descriptors contain a closed, sibling-only dependency format.
            if ref.endswith(".image.json"):
                from screen_selector.cv.image_artifacts.contracts import ImageView, MAX_DEPTH
                if depth >= MAX_DEPTH:
                    raise InvalidContractError("CV image dependency closure is too deep")
                view = ImageView.from_dict(parse_canonical_json_bytes(raw, max_bytes=4096))
                if PurePosixPath(ref).name != hashlib.sha256(raw).hexdigest() + ".image.json":
                    raise ResourceHashMismatchError("CV image-view name differs from its bytes")
                for dependency in (view.source, view.alpha):
                    if dependency is not None:
                        child = (PurePosixPath(ref).parent / dependency.file).as_posix()
                        artifact(child, {"sha256": dependency.sha256}, depth=depth + 1)
            return raw

        raw_manifest = capture(manifest_ref, role="cv_result_manifest")
        manifest_payload = parse_canonical_json_bytes(raw_manifest, max_bytes=byte_limit)
        if (not isinstance(manifest_payload, dict)
                or manifest_payload.get("json_role") != "cv_result_manifest"
                or manifest_payload.get("schema_version") != 3
                or manifest_payload.get("schema_version_semver") != "0.1.0"
                or manifest_payload.get("artifact_root") != artifact_root):
            raise InvalidContractError("Saved CV manifest has an invalid contract")
        from screen_selector.cv.result_store.contracts import ResultManifest
        from screen_selector.cv.result_store.execution_recipe import CVExecutionRecipeGraph
        for key, identity in (("cv_runs", "run_id"), ("selections", "selection_id")):
            values = manifest_payload.get(key)
            if (not isinstance(values, list) or any(not isinstance(item, dict) or not item.get(identity) for item in values)
                    or len({item[identity] for item in values}) != len(values)):
                raise InvalidContractError(f"Saved CV manifest has invalid {key} identities")
        manifest = ResultManifest.from_dict(manifest_payload)
        runs = {run.run_id: run for run in manifest.cv_runs}
        raw_runs = {run["run_id"]: run for run in manifest_payload["cv_runs"]}
        selections = {selection.selection_id: selection for selection in manifest.selections}
        if not run_ids.issubset(runs):
            raise InvalidContractError("Canonical CV binding references a missing run")
        for selection in manifest.selections:
            if selection.source_image_artifact_ref:
                artifact(selection.source_image_artifact_ref)
        # The exact manifest is delivered whole; close every run it advertises.
        for run in manifest.cv_runs:
            if run.selection_id not in selections:
                raise InvalidContractError("CV run references a missing source selection")
            if not run.config_snapshot_ref or not run.metrics_ref:
                raise InvalidContractError("CV run is missing required config/metrics references")
            for field in ("config_snapshot_ref", "metrics_ref", "execution_recipe_ref"):
                ref = getattr(run, field)
                if ref:
                    data = artifact(ref)
                    parsed = parse_canonical_json_bytes(data, max_bytes=byte_limit)
                    if not isinstance(parsed, dict):
                        raise InvalidContractError("CV config/metrics/recipe is not an object")
                    if field in {"config_snapshot_ref", "metrics_ref"}:
                        expected_role = "cv_config_snapshot" if field == "config_snapshot_ref" else "cv_run_metrics"
                        if parsed.get("json_role") != expected_role:
                            raise InvalidContractError("CV config/metrics has an invalid role")
                    if field == "config_snapshot_ref":
                        from screen_selector.cv.result_store.recipe_persistence import prepare_config_snapshot_for_persistence
                        prepare_config_snapshot_for_persistence(parsed)
                    if field == "execution_recipe_ref":
                        recipe = CVExecutionRecipeGraph.from_dict(parsed)
                        for resource in (*recipe.resources, *(resource for node in recipe.nodes for step in node.steps for resource in step.resources)):
                            if resource.artifact_ref:
                                artifact(resource.artifact_ref, {"sha256": resource.content_hash})
            raw_assets = raw_runs[run.run_id].get("outputs", {}).get("assets", [])
            if (not isinstance(raw_assets, list) or any(not isinstance(asset, dict) for asset in raw_assets)
                    or len(raw_assets) != len(run.outputs.assets)):
                raise InvalidContractError("CV output assets have an invalid contract")
            for asset, raw_asset in zip(run.outputs.assets, raw_assets):
                if not asset.artifact_ref or not asset.sha256:
                    raise InvalidContractError("CV output artifact requires a reference and SHA-256")
                artifact(asset.artifact_ref, raw_asset)
                coordinate = asset.coordinate_contract
                if coordinate.get("canonical_source_ref"):
                    artifact(coordinate["canonical_source_ref"], {"sha256": coordinate.get("canonical_source_sha256")})
                if coordinate.get("source_image_artifact_ref"):
                    artifact(coordinate["source_image_artifact_ref"])
            for field in ("canonical_source_asset", "roi_source_asset"):
                envelope = run.metadata.get(field)
                if isinstance(envelope, dict) and envelope:
                    artifact(envelope.get("artifact_ref") or envelope.get("ref"), envelope)
            for block in run.metadata.get("structured_results", []):
                if not isinstance(block, dict) or block.get("storage") not in {"inline", "artifact"}:
                    raise InvalidContractError("CV structured result has an invalid storage contract")
                if block["storage"] == "artifact":
                    artifact(block.get("artifact_ref") or block.get("ref"), block)
            # Write-report hashes cover config/metrics whose run fields are plain refs.
            for envelope in run.metadata.get("write_report", {}).get("artifacts_written", []):
                if isinstance(envelope, dict):
                    ref = envelope.get("artifact_ref") or envelope.get("ref")
                    if artifact_root + "/" + str(ref) in captured:
                        artifact(ref, envelope)

        # Reuse the Selector owner's typed result and coordinate validators against
        # frozen files, rather than rereading mutable producer paths or executing CV.
        from screen_selector.selector.persistence.project_cv_store import ManifestIndex, build_cv_metadata_from_manifest_run
        index = ManifestIndex(manifest, selections, runs)
        with tempfile.TemporaryDirectory(prefix="screph-cv-handoff-") as temporary:
            frozen_root = Path(temporary)
            for item in captured.values():
                target = frozen_root.joinpath(*PurePosixPath(item.project_ref).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(item.data)
            for run_id in runs:
                build_cv_metadata_from_manifest_run(project_dir=str(frozen_root), artifact_root_rel=artifact_root,
                                                    manifest_index=index, run_id=run_id)
            from screen_selector.cv.image_artifacts.reader import image_reader
            for item in captured.values():
                if item.project_ref.endswith(".image.json"):
                    image_reader.read(frozen_root / item.project_ref, verify=True)
        return tuple(captured.values())
    except (InvalidContractError, ResourceHashMismatchError, ResourceMissingError):
        raise
    except Exception as exc:
        raise InvalidContractError(f"Cannot capture required CV result artifacts: {exc}") from exc
