from __future__ import annotations

import json
import mimetypes
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QImage

from screen_selector.cv.methods.core.output_modes import (
    output_mode_to_kind,
    resolve_selected_output_modes,
)
from screen_selector.selector.domain.models import ImageAnnotationEntry
from screen_selector.selector.domain.result_models import ResultManifest

from .artifact_refs import join_artifact_ref, normalize_artifact_ref, sanitize_artifact_part
from .artifact_store import ArtifactStore


ARTIFACT_DIR_SUFFIX = "_artifacts"
RESULT_MANIFEST_FILENAME = "result_manifest.json"


@dataclass(frozen=True)
class ManifestIndex:
    manifest: ResultManifest
    selections_by_id: dict[str, Any]
    runs_by_id: dict[str, Any]


_STANDARD_OUTPUT_KIND_ORDER = ("mask", "grayscale", "cutout")


def get_artifact_storage(json_path: str) -> tuple[str, str]:
    base_path = Path(json_path)
    dir_name = f"{base_path.stem}{ARTIFACT_DIR_SUFFIX}"
    return dir_name, str(base_path.parent / dir_name)


def build_project_artifact_rel_path(artifact_dir_name: str, artifact_ref: str) -> str:
    return join_artifact_ref(artifact_dir_name, normalize_artifact_ref(artifact_ref))


def extract_artifact_ref_from_project_rel_path(
    artifact_dir_name: str,
    rel_path: str,
) -> str:
    normalized = normalize_artifact_ref(rel_path)
    root = normalize_artifact_ref(artifact_dir_name)
    prefix = f"{root}/"
    if normalized == root:
        return ""
    if normalized.startswith(prefix):
        return normalized[len(prefix) :]
    return normalized


def build_base_screenshot_artifact_ref() -> str:
    return join_artifact_ref("context", "base", "base_screenshot.png")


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
    return str(media_type or "")


def write_file_to_store(
    store: ArtifactStore,
    artifact_ref: str,
    source_path: str,
    *,
    producer: str,
    metadata: dict[str, Any] | None = None,
) -> str:
    src = Path(source_path)
    record = store.write_bytes(
        artifact_ref,
        src.read_bytes(),
        media_type=_guess_media_type(str(src)),
        file_ext=src.suffix.lstrip("."),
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
) -> str:
    record = store.write_bytes(
        artifact_ref,
        qimage_to_png_bytes(qimage, png_quality=png_quality),
        media_type="image/png",
        file_ext="png",
        producer=producer,
        metadata=metadata,
    )
    return record.artifact_ref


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
        return str(Path(project_dir) / normalize_artifact_ref(artifact_ref))
    return str(base / normalize_artifact_ref(artifact_ref))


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

    standard_outputs: dict[str, dict[str, str]] = {}
    for kind, ref in (
        ("mask", run.outputs.standard.mask_ref),
        ("grayscale", run.outputs.standard.grayscale_ref),
        ("cutout", run.outputs.standard.cutout_ref),
    ):
        if not ref:
            continue
        standard_outputs[kind] = {
            "artifact_ref": ref,
            "path": resolve_manifest_artifact_path(project_dir, artifact_root_rel, ref),
        }

    extra_outputs: list[dict[str, Any]] = []
    for entry in run.outputs.extra:
        extra_outputs.append(
            {
                "kind": entry.kind,
                "artifact_ref": entry.artifact_ref,
                "path": resolve_manifest_artifact_path(
                    project_dir, artifact_root_rel, entry.artifact_ref
                ),
                "mime": entry.mime,
                "role": entry.role,
                "label": entry.label,
                "metadata": dict(entry.metadata or {}),
            }
        )

    config_snapshot = _load_json(run.config_snapshot_ref) if run.config_snapshot_ref else {}
    metrics = _load_json(run.metrics_ref) if run.metrics_ref else {}

    primary_output_kind = (
        str(run.outputs.primary_output_kind or "").strip()
        or str(fallback_output_kind or "").strip()
        or "cutout"
    )
    primary_output_artifact_ref = ""
    primary_output_path = ""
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
    if not primary_output_artifact_ref and standard_outputs:
        primary_output_kind = next(iter(standard_outputs.keys()))
        primary_output_artifact_ref = str(
            standard_outputs[primary_output_kind].get("artifact_ref") or ""
        )
        primary_output_path = str(
            standard_outputs[primary_output_kind].get("path") or ""
        )
    if not primary_output_artifact_ref and extra_outputs:
        primary_output_kind = str(extra_outputs[0].get("kind") or "").strip()
        primary_output_artifact_ref = str(extra_outputs[0].get("artifact_ref") or "")
        primary_output_path = str(extra_outputs[0].get("path") or "")

    metadata: dict[str, Any] = {
        "run_id": run.run_id,
        "selection_id": run.selection_id,
        "run_kind": run.run_kind,
        "method_key": run.method_key,
        "runtime": run.runtime,
        "config_snapshot_ref": run.config_snapshot_ref,
        "metrics_ref": run.metrics_ref,
        "config_snapshot": config_snapshot,
        "metrics": metrics,
        "standard_outputs": standard_outputs,
        "extra_outputs": extra_outputs,
        "primary_output_kind": primary_output_kind,
        "primary_output_artifact_ref": primary_output_artifact_ref,
        "primary_output_path": primary_output_path,
        "status": run.status,
        "metadata": dict(run.metadata or {}),
    }
    selected_output_modes = list(
        dict(run.metadata or {}).get("selected_output_modes") or []
    )
    if selected_output_modes:
        metadata["selected_output_modes"] = selected_output_modes
    if selection is not None:
        metadata["source_selection"] = selection.to_dict()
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
        image_path=str(metadata.get("primary_output_path") or ""),
        annotation=annotation_summary,
        region_id=str(metadata.get("region_id") or "").strip(),
        timestamp=str(getattr(run, "created_at", "") or ""),
        cv_metadata=metadata,
        cv_metadata_path=config_snapshot_path,
        cv_run_id=str(getattr(run, "run_id", "") or ""),
        artifact_ref=str(metadata.get("primary_output_artifact_ref") or ""),
        output_kind=str(metadata.get("primary_output_kind") or ""),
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
        return payload, {
            "removed_path": "",
            "removed_artifact_ref": "",
            "has_outputs": bool(payload),
            "primary_output_kind": str(payload.get("primary_output_kind") or ""),
            "primary_output_path": str(payload.get("primary_output_path") or ""),
            "primary_output_artifact_ref": str(
                payload.get("primary_output_artifact_ref")
                or payload.get("primary_artifact_ref")
                or ""
            ),
        }

    standard_outputs = payload.get("standard_outputs")
    if not isinstance(standard_outputs, dict):
        standard_outputs = {}
    extra_outputs = payload.get("extra_outputs")
    if not isinstance(extra_outputs, list):
        extra_outputs = []

    removed_path = ""
    removed_artifact_ref = ""
    if target_kind in standard_outputs and isinstance(standard_outputs.get(target_kind), dict):
        removed_payload = dict(standard_outputs.get(target_kind) or {})
        removed_path = str(removed_payload.get("path") or "").strip()
        removed_artifact_ref = str(removed_payload.get("artifact_ref") or "").strip()
        standard_outputs.pop(target_kind, None)
    else:
        remaining_extra: list[dict[str, Any]] = []
        for item in extra_outputs:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("kind") or "").strip().lower()
            if kind == target_kind and not removed_artifact_ref:
                removed_path = str(item.get("path") or "").strip()
                removed_artifact_ref = str(item.get("artifact_ref") or "").strip()
                continue
            remaining_extra.append(dict(item))
        extra_outputs = remaining_extra

    payload["standard_outputs"] = standard_outputs
    payload["extra_outputs"] = extra_outputs

    remaining_selected_modes = [
        mode
        for mode in resolve_selected_output_modes(payload)
        if output_mode_to_kind(mode) != target_kind
    ]
    if remaining_selected_modes:
        payload["selected_output_modes"] = remaining_selected_modes
    else:
        payload.pop("selected_output_modes", None)

    primary_kind = ""
    primary_path = ""
    primary_artifact_ref = ""
    for candidate in _STANDARD_OUTPUT_KIND_ORDER:
        candidate_payload = standard_outputs.get(candidate)
        if isinstance(candidate_payload, dict):
            primary_kind = candidate
            primary_path = str(candidate_payload.get("path") or "").strip()
            primary_artifact_ref = str(
                candidate_payload.get("artifact_ref") or ""
            ).strip()
            break
    if not primary_artifact_ref:
        for item in extra_outputs:
            if not isinstance(item, dict):
                continue
            primary_kind = str(item.get("kind") or "").strip()
            primary_path = str(item.get("path") or "").strip()
            primary_artifact_ref = str(item.get("artifact_ref") or "").strip()
            if primary_artifact_ref:
                break

    if primary_artifact_ref:
        payload["primary_output_kind"] = primary_kind
        payload["primary_output_path"] = primary_path
        payload["primary_output_artifact_ref"] = primary_artifact_ref
        payload["primary_artifact_ref"] = primary_artifact_ref
    else:
        payload.pop("primary_output_kind", None)
        payload.pop("primary_output_path", None)
        payload.pop("primary_output_artifact_ref", None)
        payload.pop("primary_artifact_ref", None)

    return payload, {
        "removed_path": removed_path,
        "removed_artifact_ref": removed_artifact_ref,
        "has_outputs": bool(primary_artifact_ref),
        "primary_output_kind": primary_kind,
        "primary_output_path": primary_path,
        "primary_output_artifact_ref": primary_artifact_ref,
    }


def select_primary_output_in_cv_metadata(
    metadata: dict[str, Any] | None,
    output_kind: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    payload = deepcopy(metadata) if isinstance(metadata, dict) else {}
    target_kind = str(output_kind or "").strip().lower()
    if not target_kind:
        return payload, {
            "primary_output_kind": str(payload.get("primary_output_kind") or ""),
            "primary_output_path": str(payload.get("primary_output_path") or ""),
            "primary_output_artifact_ref": str(
                payload.get("primary_output_artifact_ref")
                or payload.get("primary_artifact_ref")
                or ""
            ),
        }

    standard_outputs = payload.get("standard_outputs")
    if not isinstance(standard_outputs, dict):
        standard_outputs = {}
    extra_outputs = payload.get("extra_outputs")
    if not isinstance(extra_outputs, list):
        extra_outputs = []

    primary_path = ""
    primary_artifact_ref = ""
    if target_kind in standard_outputs and isinstance(standard_outputs.get(target_kind), dict):
        primary_payload = dict(standard_outputs.get(target_kind) or {})
        primary_path = str(primary_payload.get("path") or "").strip()
        primary_artifact_ref = str(primary_payload.get("artifact_ref") or "").strip()
    else:
        for item in extra_outputs:
            if not isinstance(item, dict):
                continue
            if str(item.get("kind") or "").strip().lower() != target_kind:
                continue
            primary_path = str(item.get("path") or "").strip()
            primary_artifact_ref = str(item.get("artifact_ref") or "").strip()
            break

    if primary_artifact_ref:
        payload["primary_output_kind"] = target_kind
        payload["primary_output_path"] = primary_path
        payload["primary_output_artifact_ref"] = primary_artifact_ref
        payload["primary_artifact_ref"] = primary_artifact_ref

    return payload, {
        "primary_output_kind": str(payload.get("primary_output_kind") or ""),
        "primary_output_path": str(payload.get("primary_output_path") or ""),
        "primary_output_artifact_ref": str(
            payload.get("primary_output_artifact_ref")
            or payload.get("primary_artifact_ref")
            or ""
        ),
    }
