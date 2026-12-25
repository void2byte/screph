"""Project-owned immutable captured series; no GUI or runtime timeline access."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from .temporal_identity import SourceFrameRef


def _error(message):
    from .project_timeline_state import ProjectTimelineStateError
    return ProjectTimelineStateError(message)


def _safe_path(path, root=None):
    path = Path(path).absolute()
    for part in (path, *path.parents):
        if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
            raise _error(f"Recorded timeline traverses a link: {part}")
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise _error(f"Recorded artifact is missing: {path}") from exc
    if root is not None and not resolved.is_relative_to(Path(root).resolve(strict=True)):
        raise _error("Recorded timeline path escapes its project-owned directory")
    return resolved


def _digest(path, checkpoint=lambda: None):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        while data := stream.read(1024 * 1024):
            checkpoint()
            sha.update(data)
    return sha.hexdigest()


def validate_recorded_payload(raw, count, *, pending=False):
    if not isinstance(raw, dict) or count <= 0:
        raise _error("Recorded timeline requires a nonempty series")
    payload = deepcopy(raw)
    for key in ("asset_id", "asset_revision_id", "clip_id"):
        if not isinstance(payload.get(key), str) or not payload[key].strip():
            raise _error(f"Recorded timeline requires {key}")
    start = payload.get("source_start_frame")
    if type(start) is not int or start < 0:
        raise _error("Invalid captured source ordinal")
    frames = payload.get("frames")
    if not isinstance(frames, list) or len(frames) != count:
        raise _error("Recorded frame count differs from timeline")
    for index, frame in enumerate(frames):
        if not isinstance(frame, dict) or not isinstance(frame.get("metadata"), dict):
            raise _error("Recorded frame requires metadata")
        try:
            datetime.fromisoformat(frame["timestamp"])
            ref = SourceFrameRef.from_dict(frame["source_frame_ref"])
        except (KeyError, TypeError, ValueError) as exc:
            raise _error(f"Invalid captured frame identity/timestamp: {exc}") from exc
        expected = SourceFrameRef(payload["asset_id"], payload["asset_revision_id"], start + index)
        if ref != expected:
            raise _error("Recorded frame identity differs from captured series")
    sidecars = payload.get("sidecars", [])
    if not isinstance(sidecars, list):
        raise _error("Recorded sidecars must be a list")
    files = frames + sidecars
    seen = set()
    for item in files:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not item["path"]:
            raise _error("Recorded artifact requires a path")
        key = item["path"].casefold()
        if key in seen:
            raise _error("Duplicate recorded artifact path")
        seen.add(key)
        if not pending:
            digest = item.get("sha256")
            if not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
                raise _error("Recorded artifact requires sha256")
            if type(item.get("size_bytes")) is not int or item["size_bytes"] < 0:
                raise _error("Recorded artifact requires size_bytes")
    return payload


def verify_recorded_files(payload, *, checkpoint=lambda: None):
    for item in payload["frames"] + payload.get("sidecars", []):
        checkpoint()
        path = _safe_path(item["path"])
        if not path.is_file() or path.stat().st_size != item["size_bytes"] or _digest(path, checkpoint) != item["sha256"]:
            raise _error(f"Recorded artifact changed or is missing: {path}")


def _publish_generation(staging, destination):
    """Keep the same atomic rename across brief Windows deny-delete readers."""
    from project_core.safe_fs import PinnedDirectory

    if staging.parent != destination.parent:
        raise _error("Recorded generation publication requires sibling directories")
    with PinnedDirectory(staging.parent) as parent:
        def identity():
            _safe_path(staging, parent.path)
            item = parent.stat_child(staging.name)
            if item is None or not staging.is_dir():
                raise _error("Recorded staging directory disappeared")
            return item.st_dev, item.st_ino, item.st_mode, item.st_mtime_ns

        original = identity()
        for attempt in range(11):
            parent.assert_unchanged()
            if identity() != original:
                raise _error("Recorded staging directory changed before publication")
            if parent.stat_child(destination.name) is not None:
                # The caller verifies all files before accepting a competing
                # immutable generation. Never replace an existing directory.
                raise FileExistsError(str(destination))
            try:
                staging.rename(destination)
                return
            except PermissionError as exc:
                if os.name != "nt" or getattr(exc, "winerror", None) not in (5, 32) or attempt == 10:
                    raise
                time.sleep(0.05)


def prepare_recorded_payload(payload, barrier, project_path, resource_root):
    if barrier is not None:
        barrier.wait()
    payload = deepcopy(payload)
    files = payload["frames"] + payload.get("sidecars", [])
    project_dir = project_path.parent.resolve(strict=True)
    if all(Path(item["path"]).resolve().is_relative_to(project_dir)
           and any(parent.name.endswith(".timeline-assets") for parent in Path(item["path"]).parents)
           and "sha256" in item for item in files):
        verify_recorded_files(payload)
        return payload
    series = {}
    for item in files:
        source = _safe_path(item["path"])
        if not source.is_file():
            raise _error(f"Recorded artifact is not a file: {source}")
        if "sha256" in item and (_digest(source) != item["sha256"] or source.stat().st_size != item["size_bytes"]):
            raise _error(f"Recorded artifact changed: {source}")
        item["sha256"] = _digest(source)
        item["size_bytes"] = source.stat().st_size
        source_root = _safe_path(item.get("series_root", source.parent))
        if not source.is_relative_to(source_root):
            raise _error("Recorded file escapes its explicit series root")
        origin = str(source_root)
        series.setdefault(origin, len(series))
        item["relative_path"] = f"series_{series[origin]:04d}/{source.relative_to(source_root).as_posix()}"
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    assets = project_path.parent / f"{project_path.stem}.timeline-assets"
    assets.mkdir(exist_ok=True)
    _safe_path(assets, resource_root)
    destination = assets / fingerprint
    relative_paths = [item["relative_path"].casefold() for item in files]
    if len(set(relative_paths)) != len(relative_paths):
        raise _error("Recorded artifact destination collision")
    if not destination.exists():
        staging = Path(tempfile.mkdtemp(prefix=".pending-", dir=assets))
        staging_stat = staging.stat()
        staging_identity = (staging_stat.st_dev, staging_stat.st_ino)
        try:
            for item in files:
                target = staging / item["relative_path"]
                target.parent.mkdir(parents=True, exist_ok=True)
                with _safe_path(item["path"]).open("rb") as source, target.open("xb") as out:
                    shutil.copyfileobj(source, out)
                    out.flush()
                    os.fsync(out.fileno())
                if target.stat().st_size != item["size_bytes"] or _digest(target) != item["sha256"]:
                    raise _error("Recorded artifact copy failed verification")
            # Immutable publication; the old sidecar and its generation survive.
            try:
                _publish_generation(staging, destination)
            except FileExistsError:
                pass
        finally:
            if staging.exists():
                current = staging.lstat()
                if (current.st_dev, current.st_ino) == staging_identity:
                    shutil.rmtree(staging)
    _safe_path(destination, assets)
    for item in files:
        item["path"] = str(_safe_path(destination / item.pop("relative_path"), destination))
        item.pop("series_root", None)
    verify_recorded_files(payload)
    return payload


def stored_recorded_payload(payload, project_dir):
    payload = deepcopy(payload)
    for item in payload["frames"] + payload.get("sidecars", []):
        path = _safe_path(item["path"], project_dir)
        item["path"] = path.relative_to(Path(project_dir).resolve(strict=True)).as_posix()
    return payload


def resolve_recorded_payload(payload, project_dir):
    if not isinstance(payload, dict):
        raise _error("Recorded payload is missing")
    payload = deepcopy(payload)
    frames, sidecars = payload.get("frames"), payload.get("sidecars", [])
    if not isinstance(frames, list) or not isinstance(sidecars, list):
        raise _error("Recorded frames and sidecars must be lists")
    for item in frames + sidecars:
        if not isinstance(item, dict):
            raise _error("Recorded artifacts must be objects")
        if not isinstance(item.get("path"), str):
            raise _error("Recorded artifact path must be a string")
        path = Path(item["path"])
        if path.is_absolute() or ".." in path.parts or not path.parts:
            raise _error("Recorded assets must be project-relative and contained")
        if len(path.parts) < 4 or not path.parts[0].endswith(".timeline-assets"):
            raise _error("Recorded artifact is outside its timeline asset owner")
        item["path"] = str(_safe_path(Path(project_dir) / path, project_dir))
        if not Path(item["path"]).is_file():
            raise _error("Recorded artifact is not a file")
    return payload
