from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Iterable, Mapping

from screen_selector.selector.persistence.artifact_refs import sanitize_artifact_part

from .domain.inputs import _image_content_hash
from .execution.runner import IndustrialCvPlanRunResult


def _relative(path: Path, root: Path) -> str:
    return Path(os.path.relpath(path, root)).as_posix()


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text + "\n", encoding="utf-8")
    temporary.replace(path)


def _persist_source_input_artifacts(
    result: IndustrialCvPlanRunResult,
    *,
    artifacts_dir: Path,
    run_root: Path,
) -> dict[str, str]:
    import cv2
    import numpy as np

    used_refs = {
        str(item.get("source_ref") or "").strip()
        for item in result.run.inputs
        if str(item.get("source_ref") or "").strip()
    }
    if not used_refs:
        return {}
    sources_dir = artifacts_dir / "sources"
    sources_dir.mkdir(parents=False, exist_ok=False)
    refs: dict[str, str] = {}
    for index, frame in enumerate(result.inputs.frames, start=1):
        if frame.source_ref not in used_refs:
            continue
        target = sources_dir / _evidence_filename(
            f"{index:03d}_{frame.source_ref}",
            suffix="png",
        )
        ok, encoded = cv2.imencode(".png", frame.image)
        if not ok:
            raise OSError(
                "Industrial source image could not be encoded as PNG: "
                f"{frame.source_ref!r}."
            )
        # PNG encoding may succeed after a lossy dtype or shape conversion.
        decoded = cv2.imdecode(encoded, cv2.IMREAD_UNCHANGED)
        if (
            decoded is None
            or decoded.dtype != frame.image.dtype
            or decoded.shape != frame.image.shape
            or not np.array_equal(decoded, frame.image)
        ):
            raise ValueError(
                "Industrial source image cannot be preserved exactly as PNG: "
                f"{frame.source_ref!r} ({frame.image.dtype}, {frame.image.shape})."
            )
        # The lossless PNG must also describe the source actually used by this run.
        content_hash = _image_content_hash(decoded)
        for record in result.run.inputs:
            if str(record.get("source_ref") or "").strip() != frame.source_ref:
                continue
            if (
                record.get("content_hash") != content_hash
                or tuple(record.get("shape") or ()) != decoded.shape
                or record.get("dtype") != str(decoded.dtype)
            ):
                raise ValueError(
                    "Industrial source image does not match run provenance: "
                    f"{frame.source_ref!r}."
                )
        temporary = target.with_suffix(".png.tmp")
        temporary.write_bytes(encoded.tobytes())
        temporary.replace(target)
        refs[frame.source_ref] = _relative(target, run_root)
    missing = sorted(used_refs.difference(refs))
    if missing:
        raise ValueError(
            "Industrial run source artifacts are missing input frames: "
            + ", ".join(missing)
        )
    return refs


def _run_inputs_with_source_artifacts(
    inputs: Iterable[Mapping[str, Any]], source_artifact_refs: Mapping[str, str]
) -> list[dict[str, Any]]:
    """Attach persisted source evidence to the run's input provenance."""
    rows: list[dict[str, Any]] = []
    for item in inputs:
        row = dict(item)
        artifact_ref = source_artifact_refs.get(str(item.get("source_ref") or ""))
        if artifact_ref:
            row.update(
                artifact_ref=artifact_ref,
                artifact_kind="source_image",
                artifact_format="png",
            )
        rows.append(row)
    return rows


def _persist_registration_evidence_artifacts(
    result: IndustrialCvPlanRunResult,
    *,
    artifacts_dir: Path,
    run_root: Path,
) -> dict[str, dict[str, str]]:
    """Persist the exact accepted ECC image; never recompute registration."""

    import cv2

    materials = dict(result.evidence_materials or {})
    if not materials:
        return {}
    target_dir = artifacts_dir / "registration"
    target_dir.mkdir(parents=False, exist_ok=False)
    refs: dict[str, dict[str, str]] = {}
    for action_id, payload in sorted(materials.items()):
        image = dict(payload or {}).get("aligned_image")
        if image is None:
            continue
        target = target_dir / _evidence_filename(
            action_id,
            suffix="aligned.png",
        )
        ok, encoded = cv2.imencode(".png", image)
        if not ok:
            raise OSError(
                "Industrial registered image could not be encoded as PNG: "
                f"{action_id!r}."
            )
        content = encoded.tobytes()
        temporary = target.with_suffix(".png.tmp")
        temporary.write_bytes(content)
        temporary.replace(target)
        refs[str(action_id)] = {
            "artifact_ref": _relative(target, run_root),
            "artifact_sha256": f"sha256:{hashlib.sha256(content).hexdigest()}",
        }
    return refs


def _persist_component_evidence_artifacts(
    result: IndustrialCvPlanRunResult,
    *,
    artifacts_dir: Path,
    run_root: Path,
) -> dict[str, dict[str, str]]:
    """Persist exact component-stage mask/intensity rasters without labels map."""

    import cv2
    import numpy as np

    materials = dict(result.evidence_materials or {})
    candidates = {
        str(action_id): dict(payload or {})
        for action_id, payload in materials.items()
        if dict(payload or {}).get("component_mask") is not None
    }
    if not candidates:
        return {}
    target_dir = artifacts_dir / "components"
    target_dir.mkdir(parents=False, exist_ok=False)
    refs: dict[str, dict[str, str]] = {}
    for action_id, payload in sorted(candidates.items()):
        action_refs: dict[str, str] = {}
        for role, key, suffix in (
            ("mask", "component_mask", "accepted_mask"),
            ("intensity", "component_source_image", "intensity_source"),
        ):
            image = payload.get(key)
            if image is None:
                continue
            array = np.asarray(image)
            target = target_dir / _evidence_filename(
                action_id,
                suffix=f"{suffix}.png",
            )
            ok, encoded = cv2.imencode(".png", array)
            if not ok:
                raise OSError(
                    f"Industrial component {role} could not be encoded: {action_id!r}."
                )
            content = encoded.tobytes()
            temporary = target.with_suffix(".png.tmp")
            temporary.write_bytes(content)
            temporary.replace(target)
            decoded = cv2.imread(str(target), cv2.IMREAD_UNCHANGED)
            if decoded is None or not np.array_equal(decoded, array):
                raise RuntimeError(
                    f"Industrial component {role} changed during PNG write/readback."
                )
            action_refs[f"{role}_artifact_ref"] = _relative(target, run_root)
            action_refs[f"{role}_artifact_sha256"] = (
                f"sha256:{hashlib.sha256(content).hexdigest()}"
            )
        refs[action_id] = action_refs
    return refs


def _safe_artifact_component(value: object) -> str:
    text = str(value or "").strip()
    cleaned = "".join(
        char if char.isalnum() or char in {"-", "_"} else "_" for char in text
    )
    return cleaned.strip("_") or "source"


def _write_jsonl_atomic(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(
        json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n" for row in rows
    )
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def _export_artifacts(
    run_payload: dict[str, Any],
    artifact_keys: tuple[str, ...] | list[str],
) -> list[dict[str, Any]]:
    requested = {str(item) for item in artifact_keys if str(item or "").strip()}
    artifacts: list[dict[str, Any]] = []
    artifact_refs = dict(run_payload.get("artifact_refs", {}) or {})
    for key, ref in artifact_refs.items():
        if requested and str(key) not in requested:
            continue
        artifacts.append(
            {
                "artifact_key": str(key),
                "artifact_ref": str(ref),
                "artifact_role": _artifact_role_for_key(str(key)),
                "format": str(key),
                "media_type": _media_type_for_key(str(key)),
            }
        )
    for action_id, output in dict(run_payload.get("outputs", {}) or {}).items():
        for key, artifact in dict(
            dict(output or {}).get("artifacts", {}) or {}
        ).items():
            if requested and str(key) not in requested:
                continue
            if not isinstance(artifact, dict):
                continue
            artifact_ref = str(artifact.get("path") or key)
            artifacts.append(
                {
                    "action_id": str(action_id),
                    "artifact_key": str(key),
                    "artifact_ref": artifact_ref,
                    "ref": artifact_ref,
                    "artifact_role": str(artifact.get("artifact_role") or ""),
                    "format": str(artifact.get("format") or ""),
                    "media_type": str(artifact.get("media_type") or ""),
                    "units": str(artifact.get("units") or ""),
                    "contour_count": artifact.get("contour_count"),
                }
            )
    return artifacts


def _materialize_output_artifacts(
    outputs: Any,
    *,
    artifacts_dir: Path,
    run_root: Path,
) -> dict[str, Any]:
    payload = json.loads(json.dumps(outputs, ensure_ascii=False, default=str))
    for action_id, output in dict(payload or {}).items():
        artifacts = dict(dict(output or {}).get("artifacts", {}) or {})
        for key, artifact in artifacts.items():
            if not isinstance(artifact, dict):
                continue
            content = artifact.get("content")
            if content in (None, ""):
                continue
            path = artifacts_dir / _artifact_filename(
                action_id=str(action_id),
                artifact_key=str(key),
                artifact=artifact,
            )
            path.write_text(str(content), encoding="utf-8")
            artifact["path"] = _relative(path, run_root)
    return payload


def _artifact_filename(
    *,
    action_id: str,
    artifact_key: str,
    artifact: dict[str, Any],
) -> str:
    extension = _artifact_extension(
        str(artifact.get("format") or ""),
        str(artifact.get("media_type") or ""),
    )
    return sanitize_artifact_part(
        f"{_safe_filename(action_id)}__{_safe_filename(artifact_key)}{extension}",
        fallback="artifact",
    )


def _artifact_extension(vector_format: str, media_type: str) -> str:
    fmt = vector_format.strip().lower()
    media = media_type.strip().lower()
    if fmt == "svg" or media == "image/svg+xml":
        return ".svg"
    if fmt == "dxf" or media in {"application/dxf", "image/vnd.dxf"}:
        return ".dxf"
    if fmt == "gcode" or media in {"text/plain", "text/x-gcode"}:
        return ".gcode"
    if media == "application/json":
        return ".json"
    return ".txt"


def _safe_filename(value: str) -> str:
    return sanitize_artifact_part(value, fallback="artifact")


def _evidence_filename(value: str, *, suffix: str) -> str:
    suffix_token = str(suffix or "").strip().lstrip("._")
    return sanitize_artifact_part(
        f"{_safe_artifact_component(value)}__{suffix_token}",
        fallback="evidence.bin",
    )


def _artifact_role_for_key(key: str) -> str:
    if key == "report":
        return "industrial_report_json"
    if key == "markup_refs":
        return "industrial_markup_refs_json"
    if key == "trace":
        return "industrial_trace"
    if key == "diagnostics":
        return "industrial_diagnostics"
    return f"industrial_{key}"


def _media_type_for_key(key: str) -> str:
    if key in {"report", "trace", "markup_refs"}:
        return "application/json"
    if key == "diagnostics":
        return "application/x-ndjson"
    return ""


def _run_artifact_refs(run_payload: dict[str, Any]) -> list[str]:
    refs = [
        str(value)
        for value in dict(run_payload.get("artifact_refs", {}) or {}).values()
    ]
    for output in dict(run_payload.get("outputs", {}) or {}).values():
        for artifact in dict(dict(output or {}).get("artifacts", {}) or {}).values():
            if isinstance(artifact, dict) and artifact.get("path"):
                refs.append(str(artifact.get("path")))
    return refs


def _read_json_object(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid industrial CV JSON artifact: {path}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"Industrial CV JSON artifact must be an object: {path}")
    return payload
