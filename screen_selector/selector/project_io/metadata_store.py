from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from utils.app_paths import get_runtime_file
from screph_process.messages import translate

logger = logging.getLogger(__name__)


class ProjectMetadataStoreError(RuntimeError):
    pass


def default_project_metadata_path() -> Path:
    return get_runtime_file("local_state", "selector_project_metadata.json")


class ProjectMetadataStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_project_metadata_path()

    def metadata_for(self, path: str | Path) -> dict[str, Any]:
        key = self._normalize_path(path)
        projects = self._load().get("projects", {})
        data = projects.get(key, {}) if isinstance(projects, dict) else {}
        if key and key in projects and not isinstance(data, dict):
            raise ProjectMetadataStoreError(
                translate(
                    "SelectorMessages",
                    "Метаданные проекта повреждены: entry не object: {key}",
                ).format(key=key)
            )
        if not isinstance(data, dict):
            return {"tags": [], "notes": ""}
        return {
            "tags": _normalize_tags(data.get("tags", [])),
            "notes": str(data.get("notes") or ""),
        }

    def set_metadata(
        self,
        path: str | Path,
        *,
        tags: list[str] | tuple[str, ...],
        notes: str,
    ) -> None:
        key = self._normalize_path(path)
        if not key:
            raise ProjectMetadataStoreError("Project metadata path is empty.")
        data = self._load()
        projects = data.setdefault("projects", {})
        if not isinstance(projects, dict):
            raise ProjectMetadataStoreError(
                f"Project metadata store has invalid projects object: {self.path}"
            )
        projects[key] = {
            "tags": _normalize_tags(tags),
            "notes": str(notes or ""),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self._save(data)

    def update_tags(self, path: str | Path, tags_text: str) -> None:
        current = self.metadata_for(path)
        self.set_metadata(
            path,
            tags=parse_tags_text(tags_text),
            notes=str(current.get("notes") or ""),
        )

    def update_notes(self, path: str | Path, notes: str) -> None:
        current = self.metadata_for(path)
        self.set_metadata(
            path,
            tags=list(current.get("tags") or []),
            notes=str(notes or ""),
        )

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"schema_version": 1, "projects": {}}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.exception("Failed to read selector project metadata: %s", self.path)
            raise ProjectMetadataStoreError(
                translate(
                    "SelectorMessages",
                    "Не удалось прочитать метаданные проектов: {path}. {exc}",
                ).format(path=self.path, exc=exc)
            ) from exc
        if not isinstance(raw, dict):
            raise ProjectMetadataStoreError(
                translate(
                    "SelectorMessages",
                    "Метаданные проектов повреждены: JSON root не object: {path}",
                ).format(path=self.path)
            )
        if not isinstance(raw.get("projects"), dict):
            raise ProjectMetadataStoreError(
                translate(
                    "SelectorMessages",
                    "Метаданные проектов повреждены: projects не object: {path}",
                ).format(path=self.path)
            )
        raw["schema_version"] = 1
        return raw

    def _save(self, data: dict[str, Any]) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_path = tempfile.mkstemp(
                prefix=f"{self.path.stem}_",
                suffix=self.path.suffix or ".json",
                dir=os.fspath(self.path.parent),
            )
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
        except Exception as exc:
            logger.exception("Failed to write selector project metadata: %s", self.path)
            raise ProjectMetadataStoreError(
                translate(
                    "SelectorMessages",
                    "Не удалось записать метаданные проектов: {path}. {exc}",
                ).format(path=self.path, exc=exc)
            ) from exc

    @staticmethod
    def _normalize_path(path: str | Path | object) -> str:
        text = os.fspath(path).strip() if isinstance(path, (str, Path)) else str(path or "").strip()
        if not text:
            return ""
        try:
            return str(Path(text).expanduser().resolve(strict=False))
        except Exception as exc:
            logger.exception("Failed to normalize project metadata path: %s", text)
            raise ProjectMetadataStoreError(
                translate(
                    "SelectorMessages",
                    "Не удалось нормализовать путь проекта для метаданных: {text}. {exc}",
                ).format(text=text, exc=exc)
            ) from exc


def parse_tags_text(text: str) -> list[str]:
    return _normalize_tags(str(text or "").replace(";", ",").split(","))


def _normalize_tags(raw_tags: Any) -> list[str]:
    if isinstance(raw_tags, str):
        items = raw_tags.replace(";", ",").split(",")
    elif isinstance(raw_tags, (list, tuple)):
        items = list(raw_tags)
    else:
        items = []
    seen: set[str] = set()
    tags: list[str] = []
    for raw in items:
        tag = str(raw or "").strip()
        if not tag:
            continue
        key = tag.casefold()
        if key in seen:
            continue
        seen.add(key)
        tags.append(tag)
    return tags[:24]
