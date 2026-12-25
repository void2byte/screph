from __future__ import annotations

"""Durable named pipeline library, separate from local editor settings."""

import json
import os
from collections.abc import Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any
import uuid

from utils.app_paths import get_runtime_file
from project_core.locking import AdvisoryFileLock, LockUnavailableError

from .models import (
    PipelineSpec,
    deserialize_pipeline_spec_strict,
    serialize_pipeline_spec,
)


NAMED_PIPELINE_LIBRARY_ROLE = "cv_named_pipeline_library"
NAMED_PIPELINE_LIBRARY_SCHEMA_VERSION = "0.1.0"


class NamedPipelineRepositoryError(RuntimeError):
    pass


class NamedPipelineIntegrityError(NamedPipelineRepositoryError):
    pass


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


class NamedPipelineRepository:
    """One atomic manifest containing named strict ``PipelineSpec`` payloads."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.manifest_path = self.root / "manifest.json"

    @classmethod
    def default(cls) -> "NamedPipelineRepository":
        return cls(get_runtime_file("cv", "named_pipelines"))

    def list_names(self) -> tuple[str, ...]:
        return tuple(
            sorted(
                (entry["name"] for entry in self._read_entries()),
                key=str.casefold,
            )
        )

    def load(self, name: str) -> PipelineSpec:
        normalized = self.normalize_name(name)
        entry = next(
            (
                item
                for item in self._read_entries()
                if item["name"].casefold() == normalized.casefold()
            ),
            None,
        )
        if entry is None:
            raise NamedPipelineRepositoryError(
                f"Named pipeline {normalized!r} was not found."
            )
        return deserialize_pipeline_spec_strict(entry["spec"])

    def save(
        self,
        name: str,
        spec: PipelineSpec,
        *,
        overwrite: bool = True,
    ) -> None:
        self.save_many({name: spec}, overwrite=overwrite)

    def save_many(
        self,
        presets: Mapping[str, PipelineSpec],
        *,
        overwrite: bool = False,
    ) -> None:
        """Validate the complete batch before replacing the manifest once."""
        prepared = {}
        for name, spec in presets.items():
            normalized = self.normalize_name(name)
            key = normalized.casefold()
            if key in prepared:
                raise NamedPipelineRepositoryError(
                    f"Duplicate named pipeline {normalized!r} in batch."
                )
            payload = serialize_pipeline_spec(spec)
            deserialize_pipeline_spec_strict(payload)
            prepared[key] = {"name": normalized, "spec": payload}
        if not prepared:
            return
        with self._write_lock():
            entries = {item["name"].casefold(): item for item in self._read_entries()}
            if not overwrite:
                conflicts = entries.keys() & prepared.keys()
                if conflicts:
                    raise NamedPipelineRepositoryError(
                        f"Named pipelines already exist: {', '.join(sorted(conflicts))}."
                    )
            entries.update(prepared)
            self._write_entries(list(entries.values()))

    def delete(self, name: str) -> bool:
        normalized = self.normalize_name(name)
        with self._write_lock():
            entries = list(self._read_entries())
            kept = [
                item
                for item in entries
                if item["name"].casefold() != normalized.casefold()
            ]
            if len(kept) == len(entries):
                return False
            self._write_entries(kept)
            return True

    @contextmanager
    def _write_lock(self):
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            # Hold the OS lock across read/merge/replace, including other windows
            # and processes. A busy library fails promptly without losing edits.
            with AdvisoryFileLock(self.root / "manifest.lock", timeout_seconds=0.5):
                yield
        except LockUnavailableError as exc:
            raise NamedPipelineRepositoryError(
                "Named pipeline library is being updated. Retry saving."
            ) from exc

    def _read_entries(self) -> tuple[dict[str, Any], ...]:
        if not self.manifest_path.exists():
            return ()
        try:
            payload = json.loads(
                self.manifest_path.read_text(encoding="utf-8")
            )
        except Exception as exc:
            raise NamedPipelineIntegrityError(
                "Failed to read named pipeline manifest."
            ) from exc
        if not isinstance(payload, dict):
            raise NamedPipelineIntegrityError(
                "Named pipeline manifest must be an object."
            )
        if str(payload.get("json_role") or "") != NAMED_PIPELINE_LIBRARY_ROLE:
            raise NamedPipelineIntegrityError(
                "Unexpected named pipeline manifest json_role."
            )
        if str(payload.get("schema_version") or "") != (
            NAMED_PIPELINE_LIBRARY_SCHEMA_VERSION
        ):
            raise NamedPipelineIntegrityError(
                "Unsupported named pipeline manifest schema."
            )
        raw_entries = payload.get("artifacts")
        if not isinstance(raw_entries, list):
            raise NamedPipelineIntegrityError(
                "Named pipeline manifest artifacts must be a list."
            )
        entries: list[dict[str, Any]] = []
        for raw in raw_entries:
            if not isinstance(raw, dict) or not isinstance(raw.get("spec"), dict):
                raise NamedPipelineIntegrityError(
                    "Named pipeline artifact must contain a spec object."
                )
            try:
                name = self.normalize_name(raw.get("name"))
            except NamedPipelineRepositoryError as exc:
                raise NamedPipelineIntegrityError(
                    "Named pipeline artifact has an invalid name."
                ) from exc
            entry = {
                "name": name,
                "spec": dict(raw["spec"]),
            }
            try:
                deserialize_pipeline_spec_strict(entry["spec"])
            except Exception as exc:
                raise NamedPipelineIntegrityError(
                    f"Named pipeline {entry['name']!r} spec is invalid."
                ) from exc
            entries.append(entry)
        names = [entry["name"].casefold() for entry in entries]
        if len(set(names)) != len(names):
            raise NamedPipelineIntegrityError(
                "Named pipeline manifest contains duplicate authority."
            )
        return tuple(entries)

    def _write_entries(self, entries: list[dict[str, Any]]) -> None:
        ordered = sorted(entries, key=lambda entry: entry["name"].casefold())
        _write_json_atomic(
            self.manifest_path,
            {
                "json_role": NAMED_PIPELINE_LIBRARY_ROLE,
                "schema_version": NAMED_PIPELINE_LIBRARY_SCHEMA_VERSION,
                "artifacts": ordered,
            },
        )

    @staticmethod
    def normalize_name(name: object) -> str:
        normalized = " ".join(str(name or "").split()).strip()
        if not normalized:
            raise NamedPipelineRepositoryError(
                "Named pipeline name must not be empty."
            )
        if len(normalized) > 160:
            raise NamedPipelineRepositoryError(
                "Named pipeline name is too long."
            )
        return normalized


def named_pipeline_repository_for_panel(panel) -> NamedPipelineRepository | None:
    for owner in (panel, getattr(panel, "mw", None)):
        repository = getattr(owner, "pipeline_artifact_repository", None)
        if isinstance(repository, NamedPipelineRepository):
            return repository
    return None


__all__ = [
    "NAMED_PIPELINE_LIBRARY_ROLE",
    "NAMED_PIPELINE_LIBRARY_SCHEMA_VERSION",
    "NamedPipelineIntegrityError",
    "NamedPipelineRepository",
    "NamedPipelineRepositoryError",
    "named_pipeline_repository_for_panel",
]
