from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from screen_selector.selector.persistence.result_project_adapter import (
    SOURCE_PROJECT_DIR_NAME,
)
from utils.app_paths import get_runtime_file
from utils.file_publication import write_json_atomic
from screph_process.messages import translate

logger = logging.getLogger(__name__)


class ProjectHistoryStoreError(RuntimeError):
    pass


def default_project_history_path() -> Path:
    return get_runtime_file("local_state", "selector_project_history.json")


def remember_saved_projects(project_state) -> None:
    """Keep the projects this window saves on top of the recent ones.

    A first save is announced by the source file, before the result file that
    the project is opened by exists; its later name replaces the first one.
    """
    remembered: tuple[object, ...] = ()

    def remember(state) -> None:
        nonlocal remembered
        saved = (state.path, state.stored_at)
        if state.store_seconds is None or saved == remembered:
            return
        remembered = saved
        try:
            ProjectHistoryStore().record_project(state.path, state.name, source="save")
        except ProjectHistoryStoreError:
            pass  # The store has logged it; the project itself is saved.

    project_state.changed.connect(remember)


class ProjectHistoryStore:
    def __init__(self, path: str | Path | None = None, *, max_entries: int = 60) -> None:
        self.path = Path(path) if path is not None else default_project_history_path()
        self.max_entries = max(1, int(max_entries))

    def entries(self) -> list[dict[str, Any]]:
        data = self._load()
        return [
            dict(item)
            for item in list(data.get("recent_projects") or [])
            if isinstance(item, dict)
        ]

    def record_project(self, path: str | Path, name: str = "", *, source: str = "") -> None:
        normalized = self._normalize_path(path)
        if not normalized:
            raise ProjectHistoryStoreError("Project history cannot record an empty path.")
        data = self._load()
        entries = self._entries_except(data, normalized)
        entries.insert(
            0,
            {
                "path": normalized,
                "name": str(name or Path(normalized).stem),
                "source": str(source or "project_io"),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        data["recent_projects"] = entries[: self.max_entries]
        self._save(data)

    def remove_project(self, path: str | Path) -> None:
        data = self._load()
        data["recent_projects"] = self._entries_except(data, self._normalize_path(path))
        self._save(data)

    def clear_missing(self) -> int:
        data = self._load()
        kept = []
        removed_count = 0
        for item in list(data.get("recent_projects") or []):
            if not isinstance(item, dict):
                removed_count += 1
                continue
            path = self._normalize_path(item.get("path", ""))
            if path and Path(path).exists():
                kept.append(item)
            else:
                removed_count += 1
        data["recent_projects"] = kept
        self._save(data)
        return removed_count

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"schema_version": 1, "recent_projects": []}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.exception("Failed to read selector project history: %s", self.path)
            raise ProjectHistoryStoreError(
                translate(
                    "SelectorMessages",
                    "Не удалось прочитать историю проектов: {path}. {exc}",
                ).format(path=self.path, exc=exc)
            ) from exc
        if not isinstance(raw, dict):
            logger.error("Selector project history root is not an object: %s", self.path)
            raise ProjectHistoryStoreError(
                translate(
                    "SelectorMessages",
                    "История проектов повреждена: корень JSON не является object: {path}",
                ).format(path=self.path)
            )
        if not isinstance(raw.get("recent_projects"), list):
            logger.error("Selector project history has invalid recent_projects: %s", self.path)
            raise ProjectHistoryStoreError(
                translate(
                    "SelectorMessages",
                    "История проектов повреждена: recent_projects не является list: {path}",
                ).format(path=self.path)
            )
        raw["schema_version"] = 1
        return raw

    def _save(self, data: dict[str, Any]) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_json_atomic(self.path, data, overwrite=True)
        except Exception as exc:
            logger.exception("Failed to write selector project history: %s", self.path)
            raise ProjectHistoryStoreError(
                translate(
                    "SelectorMessages",
                    "Не удалось записать историю проектов: {path}. {exc}",
                ).format(path=self.path, exc=exc)
            ) from exc

    def _entries_except(self, data: dict[str, Any], path: str) -> list[dict[str, Any]]:
        """The other projects. Their stored paths are not looked up: a drive may be gone."""
        key = self._project_key(path)
        return [
            item
            for item in list(data.get("recent_projects") or [])
            if isinstance(item, dict) and self._project_key(item.get("path")) != key
        ]

    @staticmethod
    def _project_key(path: object) -> str:
        """The result file and the source file of a project name one project."""
        entry = Path(str(path or ""))
        if os.path.normcase(entry.parent.name) == os.path.normcase(SOURCE_PROJECT_DIR_NAME):
            entry = entry.parent.parent / entry.name
        return os.path.normcase(entry)

    @staticmethod
    def _normalize_path(path: str | Path | object) -> str:
        text = os.fspath(path).strip() if isinstance(path, (str, Path)) else str(path or "").strip()
        if not text:
            return ""
        try:
            return str(Path(text).expanduser().resolve(strict=False))
        except Exception:
            logger.exception("Failed to normalize project history path: %s", text)
            return text
