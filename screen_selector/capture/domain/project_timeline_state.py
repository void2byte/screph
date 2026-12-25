"""Project-local persistence for the edited capture media timeline."""

from __future__ import annotations

import json
import logging
import os
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from numbers import Integral
from pathlib import Path
from typing import Any, Iterable, Mapping

from .external_sources import (
    MediaSourceSpec,
    normalize_media_source_specs,
    serialize_media_source_specs,
)
from .temporal_identity import new_timeline_id
from utils.file_publication import write_json_atomic
from screph_process.messages import translate

logger = logging.getLogger(__name__)

PROJECT_TIMELINE_STATE_JSON_ROLE = "capture_timeline_state"
PROJECT_TIMELINE_STATE_SCHEMA_VERSION = 4
PROJECT_TIMELINE_STATE_SUFFIX = ".timeline-state.json"


class ProjectTimelineStateError(RuntimeError):
    pass


@dataclass(frozen=True)
class ProjectTimelineState:
    sources: tuple[MediaSourceSpec, ...]
    clips: tuple[dict[str, Any], ...]
    frame_count: int
    current_frame: int
    timeline_id: str
    timeline_revision: int
    saved_at: str = ""
    kind: str = "media"
    recorded: dict[str, Any] | None = None
    recorded_wait_handle: object | None = None
    clip_groups: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "json_role": PROJECT_TIMELINE_STATE_JSON_ROLE,
            "schema_version": PROJECT_TIMELINE_STATE_SCHEMA_VERSION,
            "saved_at": self.saved_at
            or datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "frame_count": int(self.frame_count),
            "current_frame": int(self.current_frame),
            "timeline_id": self.timeline_id,
            "timeline_revision": int(self.timeline_revision),
            "sources": serialize_media_source_specs(self.sources),
            "clips": [deepcopy(clip) for clip in self.clips],
            "kind": self.kind,
            "recorded": deepcopy(self.recorded),
            "clip_groups": deepcopy(list(self.clip_groups)),
        }


def project_timeline_state_path(project_file_path: str | Path) -> Path:
    project_path = Path(project_file_path)
    return project_path.with_name(
        f"{project_path.stem}{PROJECT_TIMELINE_STATE_SUFFIX}"
    )


def normalize_project_timeline_state(
    raw_state: ProjectTimelineState | Mapping[str, Any] | None,
) -> ProjectTimelineState | None:
    if raw_state is None:
        return None
    return _coerce_state(raw_state)


def build_project_timeline_state(
    *,
    sources: object,
    clips: Iterable[Mapping[str, Any]],
    frame_count: int,
    current_frame: int,
    timeline_id: str = "",
    timeline_revision: int = 1,
    saved_at: str = "",
    kind: str | None = None,
    recorded: Mapping[str, Any] | None = None,
    recorded_wait_handle: object | None = None,
    clip_groups: Iterable[Mapping[str, Any]] = (),
) -> ProjectTimelineState | None:
    try:
        normalized_sources = tuple(normalize_media_source_specs(sources))
    except (ValueError, TypeError) as exc:
        raise ProjectTimelineStateError(f"Invalid timeline sources: {exc}") from exc
    normalized_frame_count = _required_int({"frame_count": frame_count}, "frame_count")
    if normalized_frame_count < 0:
        raise ProjectTimelineStateError("Timeline frame_count must be non-negative.")
    normalized_timeline_id = str(timeline_id or "").strip() or new_timeline_id()
    normalized_timeline_revision = _required_int({"timeline_revision": timeline_revision}, "timeline_revision")
    if normalized_timeline_revision < 0:
        raise ProjectTimelineStateError(
            translate("CaptureMessages", "Ревизия таймлайна должна быть неотрицательной.")
        )
    resolved_kind = kind or ("media" if normalized_sources else "empty")
    if recorded_wait_handle is not None:
        from .frame_store import RetainedFrameSnapshot
        if not isinstance(recorded_wait_handle, RetainedFrameSnapshot):
            raise ProjectTimelineStateError("Invalid retained recorded snapshot barrier")
    if resolved_kind not in {"empty", "media", "recorded"}:
        raise ProjectTimelineStateError("Unsupported timeline kind")
    if resolved_kind != "media":
        if clip_groups:
            raise ProjectTimelineStateError("Clip groups require a media timeline")
        if normalized_sources or tuple(clips):
            raise ProjectTimelineStateError("Empty/recorded timeline cannot contain external sources")
        current = _required_int({"current_frame": current_frame}, "current_frame")
        if resolved_kind == "empty":
            if normalized_frame_count or current or recorded is not None:
                raise ProjectTimelineStateError("Empty timeline must contain no frames")
        else:
            from .recorded_timeline_persistence import validate_recorded_payload
            recorded = validate_recorded_payload(recorded, normalized_frame_count, pending=recorded_wait_handle is not None)
            if current < 0 or current >= normalized_frame_count:
                raise ProjectTimelineStateError("Recorded current_frame is outside the timeline")
        return ProjectTimelineState((), (), normalized_frame_count, current,
            normalized_timeline_id, normalized_timeline_revision, str(saved_at or ""),
            resolved_kind, deepcopy(recorded), recorded_wait_handle)
    if recorded is not None or recorded_wait_handle is not None:
        raise ProjectTimelineStateError("Media timeline cannot contain recorded data")
    if not normalized_sources:
        if normalized_frame_count:
            raise ProjectTimelineStateError(
                translate(
                    "CaptureMessages",
                    "Таймлайн содержит кадры, но не содержит файловых источников.",
                )
            )
        raise ProjectTimelineStateError("Media timeline requires sources")

    clip_items = tuple(clips)
    if any(not isinstance(clip, Mapping) for clip in clip_items):
        raise ProjectTimelineStateError("Timeline clips must contain objects only.")
    normalized_clips = tuple(deepcopy(dict(clip)) for clip in clip_items)
    if len(normalized_clips) != len(normalized_sources):
        raise ProjectTimelineStateError(
            translate(
                "CaptureMessages",
                "Количество клипов не совпадает с количеством источников: clips={count} "
                "sources={count2}",
            ).format(count=len(normalized_clips), count2=len(normalized_sources))
        )

    clip_frame_count = sum(_required_int(clip, "frame_count") for clip in normalized_clips)
    if clip_frame_count != normalized_frame_count:
        raise ProjectTimelineStateError(
            translate(
                "CaptureMessages",
                "Количество кадров в клипах не совпадает с таймлайном: "
                "clips={clip_frame_count} timeline={normalized_frame_count}",
            ).format(
                clip_frame_count=clip_frame_count,
                normalized_frame_count=normalized_frame_count,
            )
        )

    next_frame = 0
    for index, (source, clip) in enumerate(
        zip(normalized_sources, normalized_clips)
    ):
        count = _required_int(clip, "frame_count")
        if count <= 0 or not source.enabled:
            raise ProjectTimelineStateError("Timeline clips must be enabled and contain frames.")
        expected_bounds = {
            "start_frame": next_frame,
            "end_frame": next_frame + count - 1,
            "source_start_frame": source.source_start_frame,
            "source_end_frame": source.source_start_frame + count - 1,
        }
        for key, expected in expected_bounds.items():
            if key in clip and _required_int(clip, key) != expected:
                raise ProjectTimelineStateError(f"Inconsistent timeline clip {key}: index={index}")
            clip[key] = expected
        # Splits retain the originating settings row; this is not the clip's
        # position in the edited timeline, nor its durable identity.
        if "source_index" in clip and _required_int(clip, "source_index") < 0:
            raise ProjectTimelineStateError("Timeline source_index must be non-negative.")
        if source.segment_frame_count and count > source.segment_frame_count:
            raise ProjectTimelineStateError("Timeline clip exceeds its source segment_frame_count.")
        if source.frame_count and source.source_start_frame + count > source.frame_count:
            raise ProjectTimelineStateError("Timeline clip exceeds its source frame_count.")
        next_frame += count
        clip_path = str(clip.get("source_path") or "").strip()
        if clip_path != source.path:
            raise ProjectTimelineStateError(
                translate(
                    "CaptureMessages",
                    "Путь клипа не совпадает с путём источника: index={index} "
                    "clip={clip_path!r} source={path!r}",
                ).format(index=index, clip_path=clip_path, path=source.path)
            )
        clip_id = str(clip.get("clip_id") or "").strip()
        asset_id = str(clip.get("asset_id") or "").strip()
        asset_revision_id = str(clip.get("asset_revision_id") or "").strip()
        if clip_id != source.clip_id:
            raise ProjectTimelineStateError(
                translate(
                    "CaptureMessages",
                    "Идентификатор клипа не совпадает с источником: index={index} "
                    "clip={clip_id!r} source={clip_id2!r}",
                ).format(index=index, clip_id=clip_id, clip_id2=source.clip_id)
            )
        if asset_id != source.asset_id or asset_revision_id != source.asset_revision_id:
            raise ProjectTimelineStateError(
                translate(
                    "CaptureMessages",
                    "Asset identity клипа не совпадает с источником: index={index} "
                    "clip_asset={asset_id!r}/{asset_revision_id!r} "
                    "source_asset={asset_id2!r}/{asset_revision_id2!r}",
                ).format(
                    index=index,
                    asset_id=asset_id,
                    asset_revision_id=asset_revision_id,
                    asset_id2=source.asset_id,
                    asset_revision_id2=source.asset_revision_id,
                )
            )

    normalized_current_frame = _required_int({"current_frame": current_frame}, "current_frame")
    from .clip_groups import normalize_clip_groups
    try:
        normalized_groups = normalize_clip_groups(clip_groups, normalized_clips)
    except ValueError as exc:
        raise ProjectTimelineStateError(str(exc)) from exc
    bounded_current_frame = (
        max(0, min(normalized_current_frame, normalized_frame_count - 1))
        if normalized_frame_count
        else 0
    )
    return ProjectTimelineState(
        sources=normalized_sources,
        clips=normalized_clips,
        frame_count=normalized_frame_count,
        current_frame=bounded_current_frame,
        timeline_id=normalized_timeline_id,
        timeline_revision=normalized_timeline_revision,
        saved_at=str(saved_at or ""),
        clip_groups=tuple(normalized_groups),
    )


def _stored_state_payload(state, state_path: Path, resource_root) -> dict[str, Any]:
    payload = _make_paths_project_relative(
        state.to_dict(),
        project_dir=state_path.parent,
        resource_root=_storage_resource_root(state_path.parent, resource_root),
    )
    if state.kind == "recorded":
        from .recorded_timeline_persistence import stored_recorded_payload
        payload["recorded"] = stored_recorded_payload(state.recorded, state_path.parent)
    return payload


def project_timeline_state_is_saved(
    project_file_path: str | Path,
    raw_state: ProjectTimelineState | Mapping[str, Any] | None,
    *,
    resource_root: str | Path | None = None,
) -> bool:
    """Whether writing this state would change nothing but its write time."""
    state_path = project_timeline_state_path(project_file_path)
    if raw_state is None or not state_path.is_file():
        return raw_state is None and not state_path.exists()
    state = prepare_project_timeline_state(project_file_path, raw_state, resource_root=resource_root)
    payload = json.loads(json.dumps(_stored_state_payload(state, state_path, resource_root)))
    stored = json.loads(state_path.read_text(encoding="utf-8"))
    return isinstance(stored, dict) and {**stored, "saved_at": payload["saved_at"]} == payload


def write_project_timeline_state(
    project_file_path: str | Path,
    raw_state: ProjectTimelineState | Mapping[str, Any] | None,
    *,
    resource_root: str | Path | None = None,
) -> Path:
    state_path = project_timeline_state_path(project_file_path)
    if raw_state is None:
        _remove_stale_state_file(state_path)
        return state_path

    state = prepare_project_timeline_state(project_file_path, raw_state, resource_root=resource_root)
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = _stored_state_payload(state, state_path, resource_root)
        write_json_atomic(state_path, payload, overwrite=True)
    except Exception as exc:
        logger.exception("Failed to write project timeline state: %s", state_path)
        raise ProjectTimelineStateError(
            translate(
                "CaptureMessages",
                "Не удалось записать состояние таймлайна: {state_path}. {exc}",
            ).format(state_path=state_path, exc=exc)
        ) from exc
    logger.info(
        "Project timeline state saved: path=%s sources=%s frames=%s current=%s",
        state_path,
        len(state.sources),
        state.frame_count,
        state.current_frame,
    )
    return state_path


def read_project_timeline_state(
    project_file_path: str | Path,
) -> ProjectTimelineState | None:
    state_path = project_timeline_state_path(project_file_path)
    if not state_path.exists():
        return None
    if not state_path.is_file():
        raise ProjectTimelineStateError(
            translate(
                "CaptureMessages",
                "Путь состояния таймлайна не является файлом: {state_path}",
            ).format(state_path=state_path)
        )
    try:
        payload = json.loads(state_path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.exception("Failed to read project timeline state: %s", state_path)
        raise ProjectTimelineStateError(
            translate(
                "CaptureMessages",
                "Не удалось прочитать состояние таймлайна: {state_path}. {exc}",
            ).format(state_path=state_path, exc=exc)
        ) from exc
    if not isinstance(payload, dict):
        raise ProjectTimelineStateError(
            translate(
                "CaptureMessages",
                "Корень состояния таймлайна не является object: {state_path}",
            ).format(state_path=state_path)
        )
    if "recorded_wait_handle" in payload:
        raise ProjectTimelineStateError("Runtime snapshot barriers cannot be persisted")
    role = str(payload.get("json_role") or "").strip()
    if role != PROJECT_TIMELINE_STATE_JSON_ROLE:
        raise ProjectTimelineStateError(
            translate(
                "CaptureMessages",
                "Некорректная роль файла состояния таймлайна: "
                "expected={project_timeline_state_json_role!r} actual={role!r}",
            ).format(project_timeline_state_json_role=PROJECT_TIMELINE_STATE_JSON_ROLE, role=role)
        )
    version = _required_int(payload, "schema_version")
    if version != PROJECT_TIMELINE_STATE_SCHEMA_VERSION:
        raise ProjectTimelineStateError(
            translate(
                "CaptureMessages",
                "Неподдерживаемая версия состояния таймлайна: "
                "expected={project_timeline_state_schema_version} actual={version}",
            ).format(
                project_timeline_state_schema_version=PROJECT_TIMELINE_STATE_SCHEMA_VERSION,
                version=version,
            )
        )
    if payload.get("kind") == "recorded":
        from .recorded_timeline_persistence import resolve_recorded_payload
        payload["recorded"] = resolve_recorded_payload(payload.get("recorded"), state_path.parent)
    state = _coerce_state(
        _resolve_project_relative_paths(
            payload,
            project_dir=state_path.parent,
        )
    )
    logger.info(
        "Project timeline state loaded: path=%s sources=%s frames=%s current=%s",
        state_path,
        len(state.sources),
        state.frame_count,
        state.current_frame,
    )
    return state


def prepare_project_timeline_state(project_file_path, raw_state, *, resource_root=None):
    """Prepare immutable assets before canonical save; publish no sidecar here."""
    if raw_state is None:
        return None
    state = _coerce_state(raw_state)
    if state.kind != "recorded":
        return state
    from .recorded_timeline_persistence import prepare_recorded_payload
    from dataclasses import replace
    project_path = Path(project_file_path)
    project_path.parent.mkdir(parents=True, exist_ok=True)
    root = _storage_resource_root(project_path.parent, resource_root)
    try:
        recorded = prepare_recorded_payload(state.recorded, state.recorded_wait_handle, project_path, root)
    except ProjectTimelineStateError:
        raise
    except Exception as exc:
        raise ProjectTimelineStateError(translate(
            "CaptureMessages",
            "Не удалось подготовить записанный таймлайн: {exc}",
        ).format(exc=exc)) from exc
    return replace(state, recorded=recorded, recorded_wait_handle=None)


def missing_project_timeline_source_paths(
    state: ProjectTimelineState,
) -> tuple[str, ...]:
    missing: list[str] = []
    seen: set[str] = set()
    for source in state.sources:
        resolved_frames = source.resolved_frame_paths
        if resolved_frames and source.segment_frame_count > 0:
            segment_start = max(0, int(source.source_start_frame))
            segment_end = segment_start + int(source.segment_frame_count)
            resolved_frames = resolved_frames[segment_start:segment_end]
        candidates = [source.path, *resolved_frames]
        for raw_path in candidates:
            path_text = str(raw_path or "").strip()
            if not path_text:
                continue
            key = str(Path(path_text).resolve(strict=False)).casefold()
            if key in seen:
                continue
            seen.add(key)
            if not Path(path_text).exists():
                missing.append(path_text)
    return tuple(missing)


def _coerce_state(
    raw_state: ProjectTimelineState | Mapping[str, Any],
) -> ProjectTimelineState:
    if isinstance(raw_state, ProjectTimelineState):
        state = build_project_timeline_state(
            sources=raw_state.sources, clips=raw_state.clips,
            frame_count=raw_state.frame_count, current_frame=raw_state.current_frame,
            timeline_id=raw_state.timeline_id, timeline_revision=raw_state.timeline_revision,
            saved_at=raw_state.saved_at,
            kind=raw_state.kind, recorded=raw_state.recorded,
            recorded_wait_handle=raw_state.recorded_wait_handle,
            clip_groups=raw_state.clip_groups,
        )
        if state is None:
            raise ProjectTimelineStateError("Timeline state does not contain sources.")
        return state
    if not isinstance(raw_state, Mapping):
        raise ProjectTimelineStateError(
            translate("CaptureMessages", "Состояние таймлайна должно быть object.")
        )
    raw_clips = raw_state.get("clips")
    if not isinstance(raw_clips, list | tuple):
        raise ProjectTimelineStateError(
            translate("CaptureMessages", "Состояние таймлайна не содержит список clips.")
        )
    state = build_project_timeline_state(
        sources=raw_state.get("sources"),
        clips=raw_clips,
        frame_count=_required_int(raw_state, "frame_count"),
        current_frame=_required_int(raw_state, "current_frame"),
        timeline_id=_required_text(raw_state, "timeline_id"),
        timeline_revision=_required_int(raw_state, "timeline_revision"),
        saved_at=str(raw_state.get("saved_at") or ""),
        kind=_required_text(raw_state, "kind"),
        recorded=raw_state.get("recorded"),
        recorded_wait_handle=raw_state.get("recorded_wait_handle"),
        clip_groups=raw_state.get("clip_groups", ()),
    )
    if state is None:
        raise ProjectTimelineStateError(
            translate("CaptureMessages", "Файл состояния таймлайна не содержит источников.")
        )
    return state


def _required_int(payload: Mapping[str, Any], key: str) -> int:
    if key not in payload:
        raise ProjectTimelineStateError(
            translate(
                "CaptureMessages",
                "Состояние таймлайна не содержит поле {key!r}.",
            ).format(key=key)
        )
    value = payload[key]
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise ProjectTimelineStateError(
            translate(
                "CaptureMessages",
                "Поле состояния таймлайна {key!r} не является целым числом.",
            ).format(key=key)
        )
    return int(value)


def _required_text(payload: Mapping[str, Any], key: str) -> str:
    value = str(payload.get(key) or "").strip()
    if not value:
        raise ProjectTimelineStateError(
            translate(
                "CaptureMessages",
                "Состояние таймлайна не содержит обязательное поле {key!r}.",
            ).format(key=key)
        )
    return value


def _remove_stale_state_file(state_path: Path) -> None:
    if not state_path.exists():
        return
    try:
        state_path.unlink()
    except Exception as exc:
        logger.exception("Failed to remove stale project timeline state: %s", state_path)
        raise ProjectTimelineStateError(
            translate(
                "CaptureMessages",
                "Не удалось удалить устаревшее состояние таймлайна: {state_path}. {exc}",
            ).format(state_path=state_path, exc=exc)
        ) from exc
    logger.info("Removed stale project timeline state: %s", state_path)


def _make_paths_project_relative(
    payload: dict[str, Any],
    *,
    project_dir: Path,
    resource_root: Path,
) -> dict[str, Any]:
    normalized = dict(payload)
    normalized["sources"] = [
        _map_source_paths(
            dict(source), project_dir, make_relative=True,
            resource_root=resource_root,
        )
        for source in list(payload.get("sources") or [])
        if isinstance(source, dict)
    ]
    normalized["clips"] = [
        {
            **dict(clip),
            "source_path": _path_for_storage(
                str(clip.get("source_path") or ""),
                project_dir,
                resource_root,
            ),
        }
        for clip in list(payload.get("clips") or [])
        if isinstance(clip, dict)
    ]
    return normalized


def _resolve_project_relative_paths(
    payload: dict[str, Any],
    *,
    project_dir: Path,
) -> dict[str, Any]:
    normalized = dict(payload)
    normalized["sources"] = [
        _map_source_paths(dict(source), project_dir, make_relative=False)
        for source in _state_objects(payload, "sources")
    ]
    normalized["clips"] = [
        {
            **dict(clip),
            "source_path": _resolve_stored_path(
                str(clip.get("source_path") or ""),
                project_dir,
            ),
        }
        for clip in _state_objects(payload, "clips")
    ]
    return normalized


def _state_objects(payload: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    values = payload.get(key)
    if not isinstance(values, (list, tuple)) or any(
        not isinstance(value, Mapping) for value in values
    ):
        raise ProjectTimelineStateError(f"Timeline {key} must be a list of objects.")
    return list(values)


def _map_source_paths(
    source: dict[str, Any],
    project_dir: Path,
    *,
    make_relative: bool,
    resource_root: Path | None = None,
) -> dict[str, Any]:
    def map_path(value: object) -> str:
        text = str(value or "")
        if make_relative:
            assert resource_root is not None
            return _path_for_storage(text, project_dir, resource_root)
        return _resolve_stored_path(text, project_dir)

    source["path"] = map_path(source.get("path"))
    raw_frames = source.get("resolved_frame_paths")
    if isinstance(raw_frames, list):
        source["resolved_frame_paths"] = [
            map_path(frame_path)
            for frame_path in raw_frames
            if str(frame_path or "").strip()
        ]
    return source


def _storage_resource_root(project_dir: Path, resource_root: str | Path | None) -> Path:
    raw_root = Path(resource_root).expanduser() if resource_root is not None else project_dir
    _reject_linked_path(raw_root.absolute())
    _reject_linked_path(project_dir.absolute())
    root = Path(os.path.normpath(str(raw_root.absolute())))
    project_dir = Path(os.path.normpath(str(project_dir.absolute())))
    _reject_linked_path(root)
    _reject_linked_path(project_dir)
    if not root.is_dir() or not project_dir.is_relative_to(root):
        raise ProjectTimelineStateError(
            "Timeline resource_root must contain the project sidecar directory."
        )
    return root.resolve(strict=True)


def _reject_linked_path(path: Path) -> None:
    for part in (path, *path.parents):
        if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
            raise ProjectTimelineStateError(f"Timeline resource path traverses a link: {part}")


def _path_for_storage(path_text: str, project_dir: Path, resource_root: Path) -> str:
    if not path_text.strip():
        return ""
    path = Path(path_text).expanduser()
    lexical_path = Path(os.path.normpath(str(path.absolute())))
    if lexical_path.is_relative_to(resource_root):
        _reject_linked_path(path.absolute())
        _reject_linked_path(lexical_path)
    resolved_path = path.resolve(strict=False)
    if not lexical_path.is_relative_to(resource_root):
        return str(resolved_path)
    if not resolved_path.is_relative_to(resource_root):
        raise ProjectTimelineStateError("Timeline resource path escapes resource_root.")
    return Path(os.path.relpath(resolved_path, project_dir.resolve(strict=True))).as_posix()


def _resolve_stored_path(path_text: str, project_dir: Path) -> str:
    if not path_text.strip():
        return ""
    path = Path(path_text).expanduser()
    if not path.is_absolute():
        path = project_dir / path
    return str(path.resolve(strict=False))
