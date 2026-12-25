from __future__ import annotations

import json
import hashlib
import mimetypes
import shutil
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QImage

from project_core.storage import ArtifactRecord, ArtifactStore
from screen_selector.cv.methods.core.output_modes import (
    output_mode_to_kind,
    resolve_selected_output_modes,
)
from screen_selector.selector.domain.models import ImageAnnotationEntry
from screen_selector.cv.result_store.contracts import ResultManifest

from project_core.paths import (
    project_artifact_dir,
    validate_artifact_ref,
    validate_project_artifact_root,
)
from project_core.serialization import MAX_CANONICAL_JSON_BYTES, parse_canonical_json_bytes
from project_core.validation import validate_sha256_digest

from .artifact_refs import join_artifact_ref, sanitize_artifact_part


RESULT_MANIFEST_FILENAME = "result_manifest.json"


@dataclass(frozen=True)
class ManifestIndex:
    manifest: ResultManifest
    selections_by_id: dict[str, Any]
    runs_by_id: dict[str, Any]


@dataclass(frozen=True)
class ElementCvResourcePurgeReport:
    element_id: str
    run_ids: tuple[str, ...] = ()
    selection_ids: tuple[str, ...] = ()
    deleted_paths: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()

    @property
    def success(self) -> bool:
        return not self.errors

    @property
    def changed(self) -> bool:
        return bool(self.run_ids or self.selection_ids or self.deleted_paths)


@dataclass(frozen=True)
class CvMetadataView:
    payload: dict[str, Any]
    run_id: str = ""
    primary_output_kind: str = ""
    primary_output_path: str = ""
    primary_output_artifact_ref: str = ""
    config_snapshot_ref: str = ""
    execution_recipe_ref: str = ""
    region_id: str = ""
    standard_outputs: dict[str, dict[str, Any]] | None = None
    extra_outputs: list[dict[str, Any]] | None = None
    selected_output_modes: tuple[str, ...] = ()

    @classmethod
    def from_mapping(
        cls,
        metadata: dict[str, Any] | None,
        *,
        fallback_output_kind: str = "",
    ) -> "CvMetadataView":
        payload = dict(metadata or {}) if isinstance(metadata, dict) else {}
        standard_outputs, extra_outputs = cls._outputs_from_assets(
            payload.get("assets")
        )
        primary_output_kind = str(
            payload.get("primary_output_kind") or fallback_output_kind or ""
        ).strip().lower()
        primary_output_path = str(payload.get("primary_output_path") or "").strip()
        primary_output_artifact_ref = str(
            payload.get("primary_output_artifact_ref") or ""
        ).strip()

        if primary_output_kind:
            primary_output_path, primary_output_artifact_ref = cls._resolve_output_ref(
                primary_output_kind,
                standard_outputs,
                extra_outputs,
                fallback_path=primary_output_path,
                fallback_ref=primary_output_artifact_ref,
            )
        structured_primary = (
            str(payload.get("primary_output_source") or "").strip().lower()
            == "structured_result"
        )
        if not primary_output_artifact_ref and not structured_primary:
            (
                primary_output_kind,
                primary_output_path,
                primary_output_artifact_ref,
            ) = cls._first_available_output(standard_outputs, extra_outputs)

        return cls(
            payload=payload,
            run_id=str(payload.get("run_id") or "").strip(),
            primary_output_kind=primary_output_kind,
            primary_output_path=primary_output_path,
            primary_output_artifact_ref=primary_output_artifact_ref,
            config_snapshot_ref=str(payload.get("config_snapshot_ref") or "").strip(),
            execution_recipe_ref=str(
                payload.get("execution_recipe_ref") or ""
            ).strip(),
            region_id=str(payload.get("region_id") or "").strip(),
            standard_outputs=standard_outputs,
            extra_outputs=extra_outputs,
            selected_output_modes=cls._selected_output_modes(
                payload.get("selected_output_modes")
            ),
        )

    @staticmethod
    def _outputs_from_assets(
        value: Any,
    ) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
        if not isinstance(value, list):
            return {}, []
        standard_outputs: dict[str, dict[str, Any]] = {}
        extra_outputs: list[dict[str, Any]] = []
        for item in value:
            if not isinstance(item, dict) or not item:
                continue
            output = dict(item)
            kind = str(output.get("kind") or output.get("role") or "").strip().lower()
            ref = str(output.get("artifact_ref") or output.get("ref") or "").strip()
            if not kind or not ref:
                continue
            output["kind"] = kind
            output["artifact_ref"] = ref
            output.setdefault("ref", ref)
            if kind in _STANDARD_OUTPUT_KIND_ORDER:
                standard_outputs.setdefault(kind, output)
            else:
                extra_outputs.append(output)
        return standard_outputs, extra_outputs

    @staticmethod
    def _selected_output_modes(value: Any) -> tuple[str, ...]:
        if not isinstance(value, (list, tuple, set)):
            return ()
        return tuple(
            str(item or "").strip()
            for item in value
            if str(item or "").strip()
        )

    @staticmethod
    def _resolve_output_ref(
        kind: str,
        standard_outputs: dict[str, dict[str, Any]],
        extra_outputs: list[dict[str, Any]],
        *,
        fallback_path: str,
        fallback_ref: str,
    ) -> tuple[str, str]:
        kind_key = str(kind or "").strip().lower()
        payload = standard_outputs.get(kind_key)
        if isinstance(payload, dict) and payload:
            return (
                str(payload.get("path") or fallback_path or "").strip(),
                str(
                    payload.get("artifact_ref")
                    or payload.get("ref")
                    or fallback_ref
                    or ""
                ).strip(),
            )
        for item in extra_outputs:
            if str(item.get("kind") or "").strip().lower() != kind_key:
                continue
            return (
                str(item.get("path") or fallback_path or "").strip(),
                str(
                    item.get("artifact_ref")
                    or item.get("ref")
                    or fallback_ref
                    or ""
                ).strip(),
            )
        return fallback_path, fallback_ref

    @staticmethod
    def _first_available_output(
        standard_outputs: dict[str, dict[str, Any]],
        extra_outputs: list[dict[str, Any]],
    ) -> tuple[str, str, str]:
        for kind in _STANDARD_OUTPUT_KIND_ORDER:
            payload = standard_outputs.get(kind)
            if isinstance(payload, dict) and payload:
                artifact_ref = str(
                    payload.get("artifact_ref") or payload.get("ref") or ""
                ).strip()
                if artifact_ref:
                    return kind, str(payload.get("path") or "").strip(), artifact_ref
        for item in extra_outputs:
            kind = str(item.get("kind") or "").strip().lower()
            artifact_ref = str(
                item.get("artifact_ref") or item.get("ref") or ""
            ).strip()
            if kind and artifact_ref:
                return kind, str(item.get("path") or "").strip(), artifact_ref
        return "", "", ""

    @property
    def has_outputs(self) -> bool:
        return bool(self.primary_output_artifact_ref)

    def primary_output_info(self) -> dict[str, Any]:
        return {
            "has_outputs": self.has_outputs,
            "primary_output_kind": self.primary_output_kind,
            "primary_output_path": self.primary_output_path,
            "primary_output_artifact_ref": self.primary_output_artifact_ref,
        }

    @staticmethod
    def output_artifact_ref(payload: dict[str, Any] | None) -> str:
        data = dict(payload or {}) if isinstance(payload, dict) else {}
        return str(data.get("artifact_ref") or data.get("ref") or "").strip()


_STANDARD_OUTPUT_KIND_ORDER = ("mask", "grayscale", "cutout")


def _run_asset_output_payload(
    asset: Any,
    *,
    project_dir: str,
    artifact_root_rel: str,
) -> dict[str, Any]:
    if hasattr(asset, "to_dict"):
        payload = asset.to_dict()
    elif isinstance(asset, dict):
        payload = dict(asset)
    else:
        return {}
    kind = str(payload.get("kind") or payload.get("role") or "").strip().lower()
    artifact_ref = str(payload.get("artifact_ref") or payload.get("ref") or "").strip()
    if not kind or not artifact_ref:
        return {}
    payload["kind"] = kind
    payload["artifact_ref"] = artifact_ref
    payload.setdefault("ref", artifact_ref)
    if not str(payload.get("path") or "").strip():
        payload["path"] = resolve_manifest_artifact_path(
            project_dir,
            artifact_root_rel,
            artifact_ref,
        )
    return payload


def _run_output_asset_payloads(
    run: Any,
    *,
    project_dir: str,
    artifact_root_rel: str,
) -> list[dict[str, Any]]:
    outputs = getattr(run, "outputs", None)
    return [
        payload
        for payload in (
            _run_asset_output_payload(
                asset,
                project_dir=project_dir,
                artifact_root_rel=artifact_root_rel,
            )
            for asset in list(getattr(outputs, "assets", []) or [])
        )
        if payload
    ]


def _run_output_views(
    run: Any,
    *,
    project_dir: str,
    artifact_root_rel: str,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    asset_outputs = _run_output_asset_payloads(
        run,
        project_dir=project_dir,
        artifact_root_rel=artifact_root_rel,
    )
    asset_standard_outputs: dict[str, dict[str, Any]] = {}
    asset_extra_outputs: list[dict[str, Any]] = []
    for output in asset_outputs:
        kind = str(output.get("kind") or "").strip().lower()
        if kind in _STANDARD_OUTPUT_KIND_ORDER:
            asset_standard_outputs.setdefault(kind, dict(output))
        else:
            asset_extra_outputs.append(dict(output))

    return asset_standard_outputs, asset_extra_outputs, asset_outputs


def get_artifact_storage(json_path: str) -> tuple[str, str]:
    """Name and path of the folder that holds the materials of a saved project."""
    path = project_artifact_dir(json_path)
    return path.name, str(path)


def build_project_artifact_rel_path(artifact_dir_name: str, artifact_ref: str) -> str:
    root = validate_project_artifact_root(artifact_dir_name)
    return f"{root}/{validate_artifact_ref(artifact_ref)}"


def extract_artifact_ref_from_project_rel_path(
    artifact_dir_name: str,
    rel_path: str,
) -> str:
    root = validate_project_artifact_root(artifact_dir_name)
    if rel_path == root:
        return ""
    return validate_artifact_ref(rel_path.removeprefix(f"{root}/"))


def build_base_screenshot_artifact_ref() -> str:
    return join_artifact_ref("context", "base", "base_screenshot.png")


def build_source_context_image_artifact_ref(
    source_image_id: str,
    *,
    file_ext: str = "png",
) -> str:
    source_part = sanitize_artifact_part(str(source_image_id or ""), fallback="source")
    ext = str(file_ext or "png").strip().lstrip(".") or "png"
    return join_artifact_ref(
        "context",
        "source_images",
        source_part,
        f"full_image.{ext}",
    )


def build_element_view_artifact_ref(
    element_id: str,
    annotation: str,
    entry_index: int,
    source_path: str,
) -> str:
    ext = Path(str(source_path or "")).suffix or ".png"
    element_part = sanitize_artifact_part(str(element_id or ""), fallback="element")
    annotation_part = sanitize_artifact_part(str(annotation or ""), fallback="view")
    file_name = f"entry_{int(entry_index):03d}__{annotation_part}{ext}"
    return join_artifact_ref(
        "elements",
        f"element_{element_part}",
        "views",
        file_name,
    )


def _guess_media_type(path: str) -> str:
    media_type, _ = mimetypes.guess_type(str(path or ""))
    return str(media_type or "application/octet-stream")


def write_file_record_to_store(
    store: ArtifactStore,
    artifact_ref: str,
    source_path: str,
    *,
    producer: str,
    metadata: dict[str, Any] | None = None,
) -> ArtifactRecord:
    src = Path(source_path).expanduser().resolve(strict=True)
    return store.write_file(
        artifact_ref,
        src,
        media_type=_guess_media_type(str(src)),
        file_ext=src.suffix.lstrip("."),
        producer=producer,
        metadata=metadata,
    )


def write_file_to_store(
    store: ArtifactStore,
    artifact_ref: str,
    source_path: str,
    *,
    producer: str,
    metadata: dict[str, Any] | None = None,
) -> str:
    record = write_file_record_to_store(
        store,
        artifact_ref,
        source_path,
        producer=producer,
        metadata=metadata,
    )
    return record.artifact_ref


def qimage_to_png_bytes(qimage: QImage, png_quality: int = 0) -> bytes:
    image = qimage if isinstance(qimage, QImage) else QImage()
    if image.isNull():
        raise ValueError("Cannot encode null QImage")
    data = QByteArray()
    buffer = QBuffer(data)
    if not buffer.open(QIODevice.WriteOnly):
        raise ValueError("Failed to open QBuffer for image encoding")
    quality = int(png_quality or 0)
    ok = image.save(buffer, "PNG", quality)
    buffer.close()
    if not ok:
        raise ValueError("Failed to encode QImage as PNG")
    return bytes(data)


def write_qimage_png_to_store(
    store: ArtifactStore,
    artifact_ref: str,
    qimage: QImage,
    *,
    producer: str,
    png_quality: int = 0,
    metadata: dict[str, Any] | None = None,
) -> ArtifactRecord:
    return store.write_bytes(
        artifact_ref,
        qimage_to_png_bytes(qimage, png_quality=png_quality),
        media_type="image/png",
        file_ext="png",
        producer=producer,
        metadata=metadata,
    )


def load_result_manifest(project_dir: str, manifest_rel_path: str) -> ManifestIndex | None:
    path = resolve_project_path(project_dir, manifest_rel_path)
    if path is None or not path.exists():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    manifest = ResultManifest.from_dict(payload)
    return ManifestIndex(
        manifest=manifest,
        selections_by_id={entry.selection_id: entry for entry in manifest.selections},
        runs_by_id={entry.run_id: entry for entry in manifest.cv_runs},
    )


def resolve_project_path(project_dir: str, rel_or_abs_path: str) -> Path | None:
    text = str(rel_or_abs_path or "").strip()
    if not text:
        return None
    path = Path(text)
    if path.is_absolute():
        return path
    return Path(project_dir) / text


def resolve_manifest_artifact_path(
    project_dir: str,
    artifact_root_rel: str,
    artifact_ref: str,
) -> str:
    base = resolve_project_path(project_dir, artifact_root_rel)
    if base is None:
        return str(Path(project_dir) / validate_artifact_ref(artifact_ref))
    return str(base / validate_artifact_ref(artifact_ref))


def build_cv_metadata_from_manifest_run(
    *,
    project_dir: str,
    artifact_root_rel: str,
    manifest_index: ManifestIndex | None,
    run_id: str,
    fallback_output_kind: str = "",
) -> dict[str, Any]:
    if manifest_index is None:
        return {}
    run = manifest_index.runs_by_id.get(str(run_id or "").strip())
    if run is None:
        return {}
    selection = manifest_index.selections_by_id.get(run.selection_id)

    def _load_json(artifact_ref: str) -> dict[str, Any]:
        path = resolve_manifest_artifact_path(project_dir, artifact_root_rel, artifact_ref)
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception:
            return {}

    standard_outputs, extra_outputs, output_assets = _run_output_views(
        run,
        project_dir=project_dir,
        artifact_root_rel=artifact_root_rel,
    )

    config_snapshot = _load_json(run.config_snapshot_ref) if run.config_snapshot_ref else {}
    metrics = _load_json(run.metrics_ref) if run.metrics_ref else {}
    execution_recipe: dict[str, Any] = {}
    if str(getattr(run, "execution_recipe_ref", "") or "").strip():
        artifact_root = resolve_project_path(project_dir, artifact_root_rel)
        if artifact_root is None:
            raise ValueError("CV execution recipe artifact root is unavailable")
        from screen_selector.cv.result_store.recipe_persistence import (
            load_verified_recipe_for_run,
        )

        recipe = load_verified_recipe_for_run(ArtifactStore(artifact_root), run)
        execution_recipe = recipe.to_dict()
    elif str(
        dict(getattr(run, "metadata", {}) or {}).get("reproducibility_status")
        or ""
    ) == "reproducible":
        raise ValueError("Reproducible CV run is missing execution_recipe_ref")

    primary_output_kind = (
        str(run.outputs.primary_output_kind or "").strip()
        or str(fallback_output_kind or "").strip()
        or "cutout"
    )
    primary_output_artifact_ref = ""
    primary_output_path = ""
    run_metadata = dict(run.metadata or {})
    structured_primary = (
        str(run_metadata.get("primary_output_source") or "").strip().lower()
        == "structured_result"
    )

    def _load_verified_output_json(artifact_ref: str, expected_hash: str) -> dict:
        artifact_root = resolve_project_path(project_dir, artifact_root_rel)
        if artifact_root is None:
            raise ValueError("CV result artifact root is unavailable")
        expected = validate_sha256_digest("sha256:" + str(expected_hash).removeprefix("sha256:"))
        raw = ArtifactStore(artifact_root).read_bytes(artifact_ref, max_bytes=MAX_CANONICAL_JSON_BYTES)
        if "sha256:" + hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError("CV result artifact hash mismatch")
        payload = parse_canonical_json_bytes(raw)
        if not isinstance(payload, dict) or payload.get("schema_version") != 1:
            raise ValueError("CV result artifact has an invalid schema")
        return payload

    def _validate_result_coordinates(contract: object) -> None:
        from screen_selector.cv.result_store.contracts import cv_output_coordinate_contract
        if not isinstance(contract, dict) or contract.get("space") != "cv_output_px" or contract.get("units") != "px" or contract.get("origin") != "top_left" or not contract.get("output_to_source_transform"):
            raise ValueError("CV result has an invalid coordinate contract")
        cv_output_coordinate_contract(**{
            key: contract[key]
            for key in ("output_kind", "source_image_artifact_ref", "image_size_px",
                        "source_window_px", "roi_window_px", "output_to_source_transform",
                        "canonical_source_ref", "canonical_source_sha256", "canonical_source_size_px",
                        "selection_geometry", "selection_context")
            if key in contract
        })
    if primary_output_kind in standard_outputs:
        primary_output_artifact_ref = str(
            standard_outputs[primary_output_kind].get("artifact_ref") or ""
        )
        primary_output_path = str(
            standard_outputs[primary_output_kind].get("path") or ""
        )
    else:
        for item in extra_outputs:
            if str(item.get("kind") or "").strip() != primary_output_kind:
                continue
            primary_output_artifact_ref = str(item.get("artifact_ref") or "")
            primary_output_path = str(item.get("path") or "")
            break
    if not primary_output_artifact_ref and standard_outputs and not structured_primary:
        primary_output_kind = next(iter(standard_outputs.keys()))
        primary_output_artifact_ref = str(
            standard_outputs[primary_output_kind].get("artifact_ref") or ""
        )
        primary_output_path = str(
            standard_outputs[primary_output_kind].get("path") or ""
        )
    if not primary_output_artifact_ref and extra_outputs and not structured_primary:
        primary_output_kind = str(extra_outputs[0].get("kind") or "").strip()
        primary_output_artifact_ref = str(extra_outputs[0].get("artifact_ref") or "")
        primary_output_path = str(extra_outputs[0].get("path") or "")

    metadata: dict[str, Any] = {
        "artifact_root": str(resolve_project_path(project_dir, artifact_root_rel) or ""),
        "run_id": run.run_id,
        "selection_id": run.selection_id,
        "run_kind": run.run_kind,
        "method_key": run.method_key,
        "runtime": run.runtime,
        "config_snapshot_ref": run.config_snapshot_ref,
        "execution_recipe_ref": str(
            getattr(run, "execution_recipe_ref", "") or ""
        ),
        "metrics_ref": run.metrics_ref,
        "config_snapshot": config_snapshot,
        "metrics": metrics,
        "primary_output_kind": primary_output_kind,
        "primary_output_artifact_ref": primary_output_artifact_ref,
        "primary_output_path": primary_output_path,
        "status": run.status,
        "human_note": str(getattr(run, "human_note", "") or ""),
        "metadata": dict(run.metadata or {}),
    }
    for key in ("canonical_source_asset", "roi_source_asset"):
        source_asset = deepcopy(dict(run.metadata or {}).get(key) or {})
        if source_asset:
            source_asset["path"] = resolve_manifest_artifact_path(
                project_dir, artifact_root_rel, str(source_asset.get("artifact_ref") or source_asset.get("ref") or ""),
            )
            metadata[key] = source_asset
    if dict(run.metadata or {}).get("spatial_provenance"):
        metadata["spatial_provenance"] = deepcopy(run.metadata["spatial_provenance"])
    if execution_recipe:
        metadata["execution_recipe"] = execution_recipe
        metadata["execution_recipe_hash"] = execution_recipe["recipe_hash"]
        metadata["execution_recipe_path"] = resolve_manifest_artifact_path(
            project_dir,
            artifact_root_rel,
            str(run.execution_recipe_ref),
        )
    if output_assets:
        metadata["assets"] = output_assets
    structured_results = dict(run.metadata or {}).get("structured_results")
    if isinstance(structured_results, list):
        structured_blocks = [
            dict(entry) for entry in structured_results if isinstance(entry, dict)
        ]
        metadata["structured_results"] = structured_blocks
        returned_blocks = [
            block
            for block in structured_blocks
            if str(block.get("kind") or "") == "returned_data"
        ]
        if len(returned_blocks) > 1:
            raise ValueError("CV run has duplicate returned_data blocks")
        if returned_blocks:
            block = returned_blocks[0]
            storage = str(block.get("storage") or "")
            if storage == "inline":
                returned_data = block.get("value")
            elif storage == "artifact":
                artifact_ref = str(
                    block.get("artifact_ref") or block.get("ref") or ""
                )
                matching_asset = next((asset for asset in output_assets if asset.get("artifact_ref") == artifact_ref), {})
                if block.get("sha256") and matching_asset.get("sha256") and str(block["sha256"]).removeprefix("sha256:") != str(matching_asset["sha256"]).removeprefix("sha256:"):
                    raise ValueError("CV returned_data descriptor/asset hash mismatch")
                artifact_payload = _load_verified_output_json(artifact_ref, str(block.get("sha256") or matching_asset.get("sha256") or ""))
                if (
                    artifact_payload.get("json_role")
                    != "cv_structured_result"
                    or artifact_payload.get("kind") != "returned_data"
                ):
                    raise ValueError(
                        "CV returned_data artifact has an invalid contract"
                    )
                returned_data = artifact_payload.get("payload")
            else:
                raise ValueError("CV returned_data block has unknown storage")
            if not isinstance(returned_data, dict):
                raise ValueError("CV returned_data payload is not an object")
            metadata["returned_data"] = dict(returned_data)
            canonical_keys = returned_data.get("canonical_payload_keys")
            if canonical_keys is not None:
                if not isinstance(canonical_keys, list):
                    raise ValueError(
                        "CV returned_data canonical payload keys are invalid"
                    )
                if any(
                    not isinstance(key, str) or key not in returned_data
                    for key in canonical_keys
                ):
                    raise ValueError(
                        "CV returned_data canonical payload keys are invalid"
                    )
                metadata["result_payloads"] = {
                    key: returned_data[key] for key in canonical_keys
                }
                if "values" in metadata["result_payloads"]:
                    from screen_selector.cv.programmable.values import CVValuePayload
                    CVValuePayload.from_data(metadata["result_payloads"]["values"])
                if "spatial_mapping" in metadata["result_payloads"]:
                    _validate_result_coordinates(metadata["result_payloads"]["spatial_mapping"])
    contours_assets = [asset for asset in output_assets if asset.get("kind") == "contours_json" and asset.get("role") == "geometry"]
    if len(contours_assets) > 1:
        raise ValueError("CV run has duplicate contours geometry assets")
    if contours_assets:
        asset = contours_assets[0]
        geometry = _load_verified_output_json(asset["artifact_ref"], str(asset.get("sha256") or ""))
        contract = geometry.get("coordinate_contract")
        if geometry.get("json_role") != "cv_contours_json" or geometry.get("coordinate_space") != "cv_result_current_px" or not isinstance(contract, dict) or contract != asset.get("coordinate_contract"):
            raise ValueError("CV contours artifact has an invalid coordinate contract")
        _validate_result_coordinates(contract)
        import numpy as np
        contours = geometry.get("contours")
        if not isinstance(contours, list):
            raise ValueError("CV contours artifact requires explicit points")
        for contour in contours:
            array = np.asarray(contour)
            if array.dtype.kind not in "iuf" or array.ndim != 2 or array.shape[1] != 2 or not np.isfinite(array).all():
                raise ValueError("CV contours artifact has invalid points")
        payloads = metadata.setdefault("result_payloads", {})
        payloads["contours"] = contours
        # These points remain in the saved current output frame, never canonical_px.
        payloads.setdefault("spatial_mapping", deepcopy(contract))
        payloads["contours_coordinate_contract"] = deepcopy(contract)
    write_report = dict(run.metadata or {}).get("write_report")
    if isinstance(write_report, dict):
        metadata["write_report"] = dict(write_report)
    source_write_report = dict(run.metadata or {}).get("source_write_report")
    if isinstance(source_write_report, dict) and source_write_report:
        metadata["source_write_report"] = dict(source_write_report)
    selected_output_modes = list(
        run_metadata.get("selected_output_modes") or []
    )
    if selected_output_modes:
        metadata["selected_output_modes"] = selected_output_modes
    for key in (
        "declared_output_kinds",
        "primary_output_source",
        "primary_output_role",
        "output_mode_resolution",
    ):
        value = deepcopy(run_metadata.get(key))
        if value not in (None, "", []):
            metadata[key] = value
    if selection is not None:
        metadata["source_selection"] = selection.to_dict()
        metadata["source_kind"] = selection.source_kind
        if selection.source_image_artifact_ref:
            metadata["source_image_ref"] = selection.source_image_artifact_ref
            metadata["source_image_path"] = resolve_manifest_artifact_path(
                project_dir,
                artifact_root_rel,
                selection.source_image_artifact_ref,
            )
        if selection.region_id:
            metadata["region_id"] = selection.region_id
    if config_snapshot:
        metadata["mode"] = str(config_snapshot.get("method_key", "") or "")
    return metadata


def _manifest_run_element_id(
    manifest_index: ManifestIndex | None,
    run: Any,
) -> str:
    if manifest_index is None or run is None:
        return ""
    selection = manifest_index.selections_by_id.get(str(run.selection_id or "").strip())
    if selection is not None:
        text = str(getattr(selection, "element_id", "") or "").strip()
        if text:
            return text
    metadata = dict(getattr(run, "metadata", {}) or {})
    return str(metadata.get("element_id") or "").strip()


def purge_cv_resources_for_element(
    *,
    project_dir: str,
    artifact_root_rel: str,
    manifest_index: ManifestIndex | None,
    element_id: str,
    retained_artifact_refs: tuple[str, ...] = (),
) -> tuple[ManifestIndex | None, ElementCvResourcePurgeReport]:
    """Remove manifest records and all unshared artifacts owned by an element."""
    target_id = str(element_id or "").strip()
    if not target_id or manifest_index is None:
        return manifest_index, ElementCvResourcePurgeReport(element_id=target_id)

    manifest = manifest_index.manifest
    owned_selection_ids = {
        str(selection.selection_id or "")
        for selection in manifest.selections
        if str(getattr(selection, "element_id", "") or "").strip() == target_id
    }
    owned_runs = [
        run
        for run in manifest.cv_runs
        if _manifest_run_element_id(manifest_index, run) == target_id
        or str(getattr(run, "selection_id", "") or "") in owned_selection_ids
    ]
    owned_run_ids = {str(getattr(run, "run_id", "") or "") for run in owned_runs}
    owned_selection_ids.update(
        str(getattr(run, "selection_id", "") or "") for run in owned_runs
    )
    owned_selections = [
        selection
        for selection in manifest.selections
        if str(selection.selection_id or "") in owned_selection_ids
    ]
    if not owned_runs and not owned_selections:
        return manifest_index, ElementCvResourcePurgeReport(element_id=target_id)

    retained_runs = [
        run
        for run in manifest.cv_runs
        if str(getattr(run, "run_id", "") or "") not in owned_run_ids
    ]
    retained_selection_ids = {
        str(getattr(run, "selection_id", "") or "") for run in retained_runs
    }
    retained_selections = [
        selection
        for selection in manifest.selections
        if str(selection.selection_id or "") not in owned_selection_ids
        or str(selection.selection_id or "") in retained_selection_ids
    ]

    owned_refs = _collect_manifest_resource_refs([*owned_selections, *owned_runs])
    retained_refs = _collect_manifest_resource_refs(
        [*retained_selections, *retained_runs]
    )
    retained_refs.update(retained_artifact_refs)

    updated_manifest = ResultManifest(
        schema_version=manifest.schema_version,
        selections=retained_selections,
        cv_runs=retained_runs,
        metadata=deepcopy(manifest.metadata),
    )
    artifact_root = resolve_project_path(project_dir, artifact_root_rel)
    errors: list[str] = []
    deleted_paths: list[str] = []
    if artifact_root is None:
        errors.append("artifact_root_unavailable")
        return manifest_index, ElementCvResourcePurgeReport(
            element_id=target_id,
            run_ids=tuple(sorted(owned_run_ids)),
            selection_ids=tuple(sorted(owned_selection_ids)),
            errors=tuple(errors),
        )

    store = ArtifactStore(artifact_root)
    try:
        from screen_selector.cv.image_artifacts.writer import expand_image_refs

        owned_refs = expand_image_refs(store, owned_refs)
        retained_refs = expand_image_refs(store, retained_refs)
    except (ValueError, OSError) as exc:
        return manifest_index, ElementCvResourcePurgeReport(
            element_id=target_id, errors=(f"image_dependency_validation_failed: {exc}",),
        )
    deletable_refs = sorted(owned_refs - retained_refs)
    try:
        manifest_ref = store.manifest_path("result_manifest").relative_to(
            store.root_dir
        ).as_posix()
        store.write_manifest(
            "result_manifest",
            updated_manifest.to_dict(),
            expected_current_digest=store.current_digest(manifest_ref),
        )
    except Exception as exc:
        errors.append(f"manifest_write_failed: {exc}")
        return manifest_index, ElementCvResourcePurgeReport(
            element_id=target_id,
            run_ids=tuple(sorted(owned_run_ids)),
            selection_ids=tuple(sorted(owned_selection_ids)),
            errors=tuple(errors),
        )

    # Whole selection directories are the aggregate boundary. This removes
    # current and future resources without teaching deletion about each kind.
    retained_selection_roots = {
        root for ref in retained_refs if (root := _selection_root_ref(ref))
    }
    selection_roots = {
        root
        for ref in deletable_refs
        if (root := _selection_root_ref(ref))
        and root not in retained_selection_roots
    }
    covered_prefixes = tuple(f"{root}/" for root in selection_roots)
    for artifact_ref in [*sorted(selection_roots), *deletable_refs]:
        if artifact_ref not in selection_roots and any(
            artifact_ref.startswith(prefix) for prefix in covered_prefixes
        ):
            continue
        try:
            target = store.resolve_ref(artifact_ref)
            root_resolved = Path(artifact_root).resolve()
            target_resolved = target.resolve()
            if not target_resolved.is_relative_to(root_resolved):
                raise ValueError(f"resource path escapes artifact root: {artifact_ref}")
            if target.is_dir():
                shutil.rmtree(target)
                deleted_paths.append(str(target))
            elif target.exists():
                target.unlink()
                deleted_paths.append(str(target))
        except Exception as exc:
            errors.append(f"resource_delete_failed[{artifact_ref}]: {exc}")

    updated_index = ManifestIndex(
        manifest=updated_manifest,
        selections_by_id={
            entry.selection_id: entry for entry in updated_manifest.selections
        },
        runs_by_id={entry.run_id: entry for entry in updated_manifest.cv_runs},
    )
    return updated_index, ElementCvResourcePurgeReport(
        element_id=target_id,
        run_ids=tuple(sorted(owned_run_ids)),
        selection_ids=tuple(sorted(owned_selection_ids)),
        deleted_paths=tuple(deleted_paths),
        errors=tuple(errors),
    )


def _collect_manifest_resource_refs(records: list[Any]) -> set[str]:
    refs: set[str] = set()

    def visit(value: Any, key: str = "") -> None:
        if hasattr(value, "to_dict"):
            visit(value.to_dict(), key)
            return
        if isinstance(value, dict):
            for child_key, child in value.items():
                visit(child, str(child_key or ""))
            return
        if isinstance(value, (list, tuple)):
            for child in value:
                visit(child, key)
            return
        if not isinstance(value, str):
            return
        key_text = str(key or "").lower()
        if key_text not in {"ref", "artifact_ref"} and not key_text.endswith("_ref"):
            return
        text = value.strip()
        if not text or text.startswith(("http://", "https://")):
            return
        try:
            normalized = validate_artifact_ref(text)
        except Exception:
            return
        if normalized and not normalized.startswith("manifests/"):
            refs.add(normalized)

    for record in records:
        visit(record)
    return refs


def _selection_root_ref(artifact_ref: str) -> str:
    try:
        parts = validate_artifact_ref(artifact_ref).split("/")
    except Exception:
        return ""
    if len(parts) >= 2 and parts[0] == "selections":
        return "/".join(parts[:2])
    return ""


def build_cv_entry_projection_from_manifest_run(
    *,
    project_dir: str,
    artifact_root_rel: str,
    manifest_index: ManifestIndex | None,
    run_id: str,
    fallback_output_kind: str = "",
) -> ImageAnnotationEntry | None:
    if manifest_index is None:
        return None
    run = manifest_index.runs_by_id.get(str(run_id or "").strip())
    if run is None:
        return None
    metadata = build_cv_metadata_from_manifest_run(
        project_dir=project_dir,
        artifact_root_rel=artifact_root_rel,
        manifest_index=manifest_index,
        run_id=run_id,
        fallback_output_kind=fallback_output_kind,
    )
    if not metadata:
        return None
    metadata_view = CvMetadataView.from_mapping(
        metadata,
        fallback_output_kind=fallback_output_kind,
    )
    annotation_summary = str(
        dict(getattr(run, "metadata", {}) or {}).get("annotation_summary") or ""
    ).strip()
    config_snapshot_path = ""
    if str(getattr(run, "config_snapshot_ref", "") or "").strip():
        config_snapshot_path = build_project_artifact_rel_path(
            artifact_root_rel,
            str(run.config_snapshot_ref or ""),
        )
    return ImageAnnotationEntry(
        image_path=metadata_view.primary_output_path,
        annotation=annotation_summary,
        region_id=metadata_view.region_id,
        timestamp=str(getattr(run, "created_at", "") or ""),
        cv_metadata=metadata,
        cv_metadata_path=config_snapshot_path,
        cv_run_id=str(getattr(run, "run_id", "") or ""),
        artifact_ref=metadata_view.primary_output_artifact_ref,
        output_kind=metadata_view.primary_output_kind,
        assets=[
            dict(asset)
            for asset in list(metadata.get("assets") or [])
            if isinstance(asset, dict)
        ],
    )


def build_cv_entry_projections_for_element(
    *,
    project_dir: str,
    artifact_root_rel: str,
    manifest_index: ManifestIndex | None,
    element_id: str,
) -> list[ImageAnnotationEntry]:
    if manifest_index is None:
        return []
    target_element_id = str(element_id or "").strip()
    if not target_element_id:
        return []
    entries: list[ImageAnnotationEntry] = []
    for run in manifest_index.manifest.cv_runs:
        if _manifest_run_element_id(manifest_index, run) != target_element_id:
            continue
        entry = build_cv_entry_projection_from_manifest_run(
            project_dir=project_dir,
            artifact_root_rel=artifact_root_rel,
            manifest_index=manifest_index,
            run_id=str(getattr(run, "run_id", "") or ""),
        )
        if entry is not None:
            entries.append(entry)
    entries.sort(key=lambda item: str(getattr(item, "timestamp", "") or ""))
    return entries


def remove_output_from_cv_metadata(
    metadata: dict[str, Any] | None,
    output_kind: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    payload = deepcopy(metadata) if isinstance(metadata, dict) else {}
    target_kind = str(output_kind or "").strip().lower()
    if not target_kind:
        payload.pop("standard_outputs", None)
        payload.pop("extra_outputs", None)
        payload.pop("primary_artifact_ref", None)
        metadata_view = CvMetadataView.from_mapping(payload)
        return payload, {
            "removed_path": "",
            "removed_artifact_ref": "",
            **metadata_view.primary_output_info(),
        }

    payload.pop("standard_outputs", None)
    payload.pop("extra_outputs", None)
    payload.pop("primary_artifact_ref", None)
    metadata_view = CvMetadataView.from_mapping(payload)
    standard_outputs = dict(metadata_view.standard_outputs or {})
    extra_outputs = list(metadata_view.extra_outputs or [])
    assets = [
        dict(item)
        for item in list(payload.get("assets") or [])
        if isinstance(item, dict)
    ]

    removed_path = ""
    removed_artifact_ref = ""
    if target_kind in standard_outputs and isinstance(standard_outputs.get(target_kind), dict):
        removed_payload = dict(standard_outputs.get(target_kind) or {})
        removed_path = str(removed_payload.get("path") or "").strip()
        removed_artifact_ref = CvMetadataView.output_artifact_ref(removed_payload)
        standard_outputs.pop(target_kind, None)
    else:
        remaining_extra: list[dict[str, Any]] = []
        for item in extra_outputs:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("kind") or "").strip().lower()
            if kind == target_kind and not removed_artifact_ref:
                removed_path = str(item.get("path") or "").strip()
                removed_artifact_ref = CvMetadataView.output_artifact_ref(item)
                continue
            remaining_extra.append(dict(item))
        extra_outputs = remaining_extra

    remaining_assets: list[dict[str, Any]] = []
    for item in assets:
        kind = str(item.get("kind") or item.get("role") or "").strip().lower()
        if kind != target_kind:
            remaining_assets.append(item)
            continue
        if not removed_path:
            removed_path = str(item.get("path") or "").strip()
        if not removed_artifact_ref:
            removed_artifact_ref = CvMetadataView.output_artifact_ref(item)
    assets = remaining_assets

    if assets:
        payload["assets"] = assets
    else:
        payload.pop("assets", None)

    remaining_selected_modes = [
        mode
        for mode in resolve_selected_output_modes(payload)
        if output_mode_to_kind(mode) != target_kind
    ]
    if remaining_selected_modes:
        payload["selected_output_modes"] = remaining_selected_modes
    else:
        payload.pop("selected_output_modes", None)

    payload.pop("primary_output_kind", None)
    payload.pop("primary_output_path", None)
    payload.pop("primary_output_artifact_ref", None)
    remaining_view = CvMetadataView.from_mapping(payload)
    primary_kind = remaining_view.primary_output_kind
    primary_path = remaining_view.primary_output_path
    primary_artifact_ref = remaining_view.primary_output_artifact_ref

    if primary_artifact_ref:
        payload["primary_output_kind"] = primary_kind
        payload["primary_output_path"] = primary_path
        payload["primary_output_artifact_ref"] = primary_artifact_ref
    else:
        payload.pop("primary_output_kind", None)
        payload.pop("primary_output_path", None)
        payload.pop("primary_output_artifact_ref", None)
        payload.pop("primary_artifact_ref", None)

    metadata_view = CvMetadataView.from_mapping(payload)
    return payload, {
        "removed_path": removed_path,
        "removed_artifact_ref": removed_artifact_ref,
        **metadata_view.primary_output_info(),
    }


def select_primary_output_in_cv_metadata(
    metadata: dict[str, Any] | None,
    output_kind: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    payload = deepcopy(metadata) if isinstance(metadata, dict) else {}
    target_kind = str(output_kind or "").strip().lower()
    if not target_kind:
        payload.pop("standard_outputs", None)
        payload.pop("extra_outputs", None)
        payload.pop("primary_artifact_ref", None)
        return payload, CvMetadataView.from_mapping(payload).primary_output_info()

    payload.pop("standard_outputs", None)
    payload.pop("extra_outputs", None)
    payload.pop("primary_artifact_ref", None)
    metadata_view = CvMetadataView.from_mapping(payload)
    standard_outputs = dict(metadata_view.standard_outputs or {})
    extra_outputs = list(metadata_view.extra_outputs or [])

    primary_path = ""
    primary_artifact_ref = ""
    if target_kind in standard_outputs and isinstance(standard_outputs.get(target_kind), dict):
        primary_payload = dict(standard_outputs.get(target_kind) or {})
        primary_path = str(primary_payload.get("path") or "").strip()
        primary_artifact_ref = CvMetadataView.output_artifact_ref(primary_payload)
    else:
        for item in extra_outputs:
            if not isinstance(item, dict):
                continue
            if str(item.get("kind") or "").strip().lower() != target_kind:
                continue
            primary_path = str(item.get("path") or "").strip()
            primary_artifact_ref = CvMetadataView.output_artifact_ref(item)
            break

    if primary_artifact_ref:
        payload["primary_output_kind"] = target_kind
        payload["primary_output_path"] = primary_path
        payload["primary_output_artifact_ref"] = primary_artifact_ref

    return payload, CvMetadataView.from_mapping(payload).primary_output_info()
