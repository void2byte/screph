"""Per-project media source selection history."""

from __future__ import annotations

import json
import logging
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Iterable

from project_core.locking import AdvisoryFileLock
from utils.app_paths import get_runtime_file

from .external_sources import (
    MediaSourceSpec,
    normalize_media_source_specs,
    serialize_media_source_specs,
)
from screph_process.messages import translate

logger = logging.getLogger(__name__)

GLOBAL_MEDIA_SOURCE_PROJECT_KEY = "__global__"


def media_source_project_key(
    project_file_path: str | Path | None,
    project_name: str | None = "",
) -> str:
    path_text = str(project_file_path or "").strip()
    if path_text:
        try:
            resolved = Path(path_text).expanduser().resolve(strict=False)
        except Exception:
            logger.exception("Failed to normalize media source project path: %s", path_text)
            resolved = Path(path_text)
        return "file:" + str(resolved)
    name_text = str(project_name or "").strip()
    if name_text:
        return "project:" + name_text
    return GLOBAL_MEDIA_SOURCE_PROJECT_KEY


def media_source_project_label(
    project_file_path: str | Path | None,
    project_name: str | None = "",
) -> str:
    name_text = str(project_name or "").strip()
    if name_text:
        return name_text
    path_text = str(project_file_path or "").strip()
    if path_text:
        return Path(path_text).stem or path_text
    return translate("CaptureMessages", "Глобально")


class MediaSourceHistoryStore:
    """Small JSON store for current media source selection and recent choices."""

    def __init__(self, path: str | Path | None = None, *, max_entries: int = 25) -> None:
        self.path = (Path(path) if path is not None else get_runtime_file(
            "screen_selector",
            "capture",
            "media_source_history.json",
        )).expanduser().resolve()
        self.max_entries = max(1, int(max_entries))

    def current_sources(self, project_key: str) -> list[MediaSourceSpec]:
        project = self._project(project_key)
        return normalize_media_source_specs(project.get("current_sources", []))

    def history(self, project_key: str) -> list[dict[str, Any]]:
        return self._history_entries(self._project(project_key))

    def _history_entries(self, project: dict[str, Any]) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for item in project.get("history", []):
            if not isinstance(item, dict):
                continue
            try:
                sources = serialize_media_source_specs(item.get("sources", []))
            except (TypeError, ValueError):
                logger.warning("Ignoring invalid media history entry in %s", self.path)
                continue
            if not sources:
                continue
            entries.append(
                {
                    "label": str(item.get("label") or self._selection_label(sources)),
                    "sources": sources,
                    "updated_at": str(item.get("updated_at") or ""),
                }
            )
        return entries

    def record_selection(
        self,
        project_key: str,
        project_label: str,
        sources: Iterable[MediaSourceSpec | dict | str],
    ) -> None:
        serialized = serialize_media_source_specs(sources)
        if not serialized:
            self.clear_current_sources(project_key, project_label)
            return

        with self._edit() as data:
            project = self._ensure_project(data, project_key)
            project["display_name"] = str(project_label or project_key)
            project["current_sources"] = serialized

            selection_key = self._selection_key(serialized)
            history = [
                item
                for item in self._history_entries(project)
                if self._selection_key(item["sources"]) != selection_key
            ]
            history.insert(
                0,
                {
                    "label": self._selection_label(serialized),
                    "sources": serialized,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            project["history"] = history[: self.max_entries]

    def clear_current_sources(self, project_key: str, project_label: str = "") -> None:
        with self._edit() as data:
            project = self._ensure_project(data, project_key)
            if project_label:
                project["display_name"] = str(project_label)
            project["current_sources"] = []

    def remove_history_entry(self, project_key: str, sources: object) -> None:
        selection_key = self._selection_key(sources)
        with self._edit() as data:
            project = self._ensure_project(data, project_key)
            project["history"] = [
                item for item in self._history_entries(project)
                if self._selection_key(item["sources"]) != selection_key
            ]

    @contextmanager
    def _edit(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with AdvisoryFileLock(
            self.path.with_name(self.path.name + ".lock"), timeout_seconds=2.0
        ):
            data = self._load()
            yield data
            self._save(data)

    def _project(self, project_key: str) -> dict[str, Any]:
        try:
            data = self._load()
        except (OSError, ValueError):
            # Recent choices are optional for displaying Capture. Mutations use
            # strict _load() and must never overwrite an unreadable history.
            logger.exception("Failed to read media source history: %s", self.path)
            return {}
        key = str(project_key or GLOBAL_MEDIA_SOURCE_PROJECT_KEY)
        return dict(data["projects"].get(key, {}))

    def _load(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"schema_version": 1, "projects": {}}
        if not isinstance(raw, dict) or raw.get("schema_version") != 1:
            raise ValueError(f"Invalid media source history schema: {self.path}")
        projects = raw.get("projects")
        if not isinstance(projects, dict) or any(
            not isinstance(project, dict)
            or not isinstance(project.get("history", []), list)
            or not isinstance(project.get("current_sources", []), list)
            for project in projects.values()
        ):
            raise ValueError(f"Invalid media source history projects: {self.path}")
        return raw

    def _save(self, data: dict[str, Any]) -> None:
        tmp_path = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent,
                prefix=f".{self.path.name}.", suffix=".tmp", delete=False,
            ) as stream:
                tmp_path = Path(stream.name)
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp_path, self.path)
        except Exception:
            logger.exception("Failed to write media source history: %s", self.path)
            raise
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)

    @staticmethod
    def _ensure_project(data: dict[str, Any], project_key: str) -> dict[str, Any]:
        projects = data.setdefault("projects", {})
        key = str(project_key or GLOBAL_MEDIA_SOURCE_PROJECT_KEY)
        project = projects.setdefault(key, {})
        project.setdefault("history", [])
        project.setdefault("current_sources", [])
        return project

    @staticmethod
    def _selection_key(sources: object) -> str:
        specs = normalize_media_source_specs(sources)
        key_data = []
        for spec in specs:
            key_data.append({
                "path": spec.path,
                "kind": spec.kind,
                "recursive": spec.recursive,
            })
        return json.dumps(key_data, sort_keys=True)

    @staticmethod
    def _selection_label(sources: object) -> str:
        specs = normalize_media_source_specs(sources)
        if not specs:
            return translate("CaptureMessages", "Пусто")
        if len(specs) == 1:
            return Path(specs[0].path).name or specs[0].path
        return translate(
            "CaptureMessages",
            "{count} источников, первый: {name}",
        ).format(count=len(specs), name=Path(specs[0].path).name or specs[0].path)
