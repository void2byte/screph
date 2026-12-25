from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
from typing import Any, Mapping


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def inspect_uav_store_folder(path: str | Path) -> tuple[Path, str]:
    """Select an empty directory or read an existing store; never create files."""
    from .domain.manifests import UavCvArtifactLayout, UavCvSessionManifest

    if not str(path).strip():
        raise ValueError("uav_store_folder_missing")
    root = Path(path).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("uav_store_folder_not_directory")
    manifest_path = UavCvArtifactLayout(root).manifest_path
    if manifest_path.exists():
        manifest = UavCvSessionManifest.from_dict(
            json.loads(manifest_path.read_text(encoding="utf-8"))
        )
        return root, manifest.session_id
    if next(root.iterdir(), None) is not None:
        raise ValueError("uav_store_folder_nonempty_without_manifest")
    return root, "uav_session"


def read_run_json_artifact(
    root: Path,
    run_ref: str,
    run_payload: Mapping[str, Any],
    key: str,
) -> dict[str, Any]:
    ref = str(dict(run_payload.get("artifact_refs", {}) or {}).get(key) or "").strip()
    if not ref:
        return {}
    path = resolve_stored_run_artifact_path(root, run_ref, ref)
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Stored UAV artifact must be a JSON object: {path}")
    return payload


def read_run_jsonl_artifact(
    root: Path,
    run_ref: str,
    run_payload: Mapping[str, Any],
    key: str,
) -> list[dict[str, Any]]:
    ref = str(dict(run_payload.get("artifact_refs", {}) or {}).get(key) or "").strip()
    if not ref:
        return []
    path = resolve_stored_run_artifact_path(root, run_ref, ref)
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            continue
        payload = json.loads(line)
        if not isinstance(payload, dict):
            raise ValueError(
                f"Stored UAV JSONL artifact row must be an object at line {line_no}: {path}"
            )
        rows.append(payload)
    return rows


def resolve_stored_run_artifact_path(
    root: Path, run_ref: str, artifact_ref: str
) -> Path:
    run_relative = _root_relative_path(run_ref)
    artifact_relative = _root_relative_path(artifact_ref, parent=run_relative.parent)
    root_path = root.resolve()
    run_path = (root_path / _relative_path(run_ref)).resolve()
    path = (run_path.parent / _relative_path(artifact_ref)).resolve()
    projected_path = (root_path / artifact_relative).resolve()
    if any(
        not candidate.is_relative_to(root_path)
        for candidate in (run_path, path, projected_path)
    ):
        raise ValueError("Stored UAV run/artifact ref escapes artifact root.")
    if path != projected_path:
        raise ValueError("Stored UAV artifact ref is ambiguous through symlinks.")
    if not path.is_file():
        raise FileNotFoundError(f"Stored UAV artifact is missing: {path}")
    return path


def _relative_path(ref: str) -> PurePosixPath:
    normalized = str(ref or "").replace("\\", "/").strip()
    path = PurePosixPath(normalized)
    if (
        not normalized
        or path.is_absolute()
        or "\0" in normalized
        or any(":" in part for part in path.parts)
    ):
        raise ValueError("Stored UAV ref must be a portable relative path.")
    return path


def _root_relative_path(
    ref: str, *, parent: PurePosixPath = PurePosixPath()
) -> PurePosixPath:
    # Store artifacts may use ../../inputs or ../../telemetry from runs/<id>.
    # Collapse those links without ever walking above the explicit store root.
    parts = list(parent.parts)
    for part in _relative_path(ref).parts:
        if part == "..":
            if not parts:
                raise ValueError("Stored UAV ref escapes artifact root.")
            parts.pop()
        else:
            parts.append(part)
    if not parts:
        raise ValueError("Stored UAV ref must name a file, not the artifact root.")
    return PurePosixPath(*parts)


def restored_telemetry_summary(payload: Mapping[str, Any]) -> dict[str, Any]:
    if str(payload.get("schema_version") or "") == "uav-telemetry-bundle.v1":
        return dict(payload)
    frames = [
        dict(item)
        for item in list(payload.get("frames") or [])
        if isinstance(item, Mapping)
    ]
    inline = _mapping(payload.get("source_bundle_inline"))
    samples = list(inline.get("samples") or [])
    sample_count = int(inline.get("sample_count") or len(samples) or len(frames) or 0)
    return {
        "schema_version": str(payload.get("schema_version") or ""),
        "telemetry_id": str(
            inline.get("telemetry_id")
            or payload.get("source_bundle_telemetry_ref")
            or payload.get("run_id")
            or ""
        ),
        "source_ref": str(
            inline.get("source_ref") or payload.get("source_bundle_telemetry_ref") or ""
        ),
        "sample_count": sample_count,
        "time_range_ms": list(inline.get("time_range_ms") or []),
        "samples": samples,
        "frames": frames,
    }


def restored_calibration_summary(payload: Mapping[str, Any]) -> dict[str, Any]:
    if str(payload.get("schema_version") or "") == "uav-camera-calibration.v1":
        return dict(payload)
    inline = _mapping(payload.get("source_bundle_inline"))
    frame_payloads = [
        _mapping(item.get("calibration"))
        for item in list(payload.get("frames") or [])
        if isinstance(item, Mapping)
    ]
    frame_calibration = next((item for item in frame_payloads if item), {})
    calibration = dict(inline or frame_calibration)
    calibration.setdefault("schema_version", str(payload.get("schema_version") or ""))
    calibration.setdefault(
        "calibration_id", str(payload.get("source_bundle_calibration_ref") or "")
    )
    calibration.setdefault(
        "source_ref", str(payload.get("source_bundle_calibration_ref") or "")
    )
    return calibration


def latest_run_ref(store: object) -> str:
    manifest = store.read_manifest()
    refs = tuple(getattr(manifest, "run_refs", ()) or ())
    return str(refs[-1]) if refs else ""


def root_relative_run_artifact_ref(
    run_payload: Mapping[str, Any],
    key: str,
    run_ref: str,
) -> str:
    artifact_ref = str(
        dict(run_payload.get("artifact_refs", {}) or {}).get(key) or ""
    ).strip()
    if not artifact_ref:
        return ""
    parent = _root_relative_path(run_ref).parent if run_ref else PurePosixPath()
    return _root_relative_path(artifact_ref, parent=parent).as_posix()
