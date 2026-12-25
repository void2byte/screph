"""Explicit, data-only installation of local user task catalogs."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import stat
from uuid import uuid4

from utils.app_paths import get_runtime_file

from .contracts import DataEgress, RecipeKind
from .loader import (
    TaskCatalogManifestError,
    catalog_digest,
    catalog_document,
    load_catalog_file,
)
from .lowering import compile_catalog_pipeline
from .registry import TaskCatalogRegistry


_USER_ID_PREFIXES = ("user.", "local.")
_MAX_INSTALLED_CATALOGS = 100
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


class UserTaskCatalogStoreError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class InstalledUserCatalog:
    digest: str
    task_ids: tuple[str, ...]
    recipe_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class UserCatalogSnapshot:
    registry: TaskCatalogRegistry
    installed: tuple[InstalledUserCatalog, ...] = ()
    warnings: tuple[str, ...] = ()


class UserTaskCatalogStore:
    """Stores only canonical JSON after strict validation and compilation."""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = (
            Path(root)
            if root is not None
            else get_runtime_file(
                "screen_selector",
                "cv",
                "task_catalog",
                "catalogs",
            )
        )

    def load_merged(
        self,
        base_registry: TaskCatalogRegistry,
    ) -> UserCatalogSnapshot:
        tasks = list(base_registry.tasks())
        recipes = list(base_registry.recipes())
        installed: list[InstalledUserCatalog] = []
        warnings: list[str] = []
        for registry, descriptor in self._load_installed(warnings):
            try:
                merged = TaskCatalogRegistry(
                    tasks=tuple((*tasks, *registry.tasks())),
                    recipes=tuple((*recipes, *registry.recipes())),
                )
            except Exception:
                warnings.append("user_catalog_conflict")
                continue
            tasks = list(merged.tasks())
            recipes = list(merged.recipes())
            installed.append(descriptor)
        return UserCatalogSnapshot(
            registry=TaskCatalogRegistry(
                tasks=tuple(tasks),
                recipes=tuple(recipes),
            ),
            installed=tuple(installed),
            warnings=tuple(dict.fromkeys(warnings)),
        )

    def install(self, source: str | Path) -> InstalledUserCatalog:
        registry = load_catalog_file(
            source,
            required_id_prefixes=_USER_ID_PREFIXES,
        )
        _validate_supported_user_catalog(registry)
        digest = catalog_digest(registry)
        descriptor = _descriptor(registry, digest)

        warnings: list[str] = []
        installed = self._load_installed(warnings)
        for existing, existing_descriptor in installed:
            if existing_descriptor.digest == digest:
                return existing_descriptor
            _assert_no_identity_conflicts(existing, registry)
        if warnings:
            raise UserTaskCatalogStoreError(
                "Installed user catalog storage contains invalid entries."
            )
        if len(installed) >= _MAX_INSTALLED_CATALOGS:
            raise UserTaskCatalogStoreError(
                "Installed user catalog count limit was reached."
            )

        _ensure_plain_directory(self.root)
        target = self.root / f"catalog_{digest.removeprefix('sha256:')}.json"
        if target.exists():
            existing = load_catalog_file(
                target,
                required_id_prefixes=_USER_ID_PREFIXES,
            )
            if catalog_digest(existing) != digest:
                raise UserTaskCatalogStoreError(
                    "Installed catalog digest collision."
                )
            return descriptor
        encoded = json.dumps(
            catalog_document(registry),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        ).encode("utf-8")
        _atomic_write(target, encoded)
        return descriptor

    def remove(self, digest: str) -> bool:
        normalized = _normalize_digest(digest)
        if not self.root.exists():
            return False
        _assert_plain_directory(self.root)
        target = self.root / (
            f"catalog_{normalized.removeprefix('sha256:')}.json"
        )
        if not target.exists():
            return False
        registry = load_catalog_file(
            target,
            required_id_prefixes=_USER_ID_PREFIXES,
        )
        if catalog_digest(registry) != normalized:
            raise UserTaskCatalogStoreError(
                "Installed catalog content does not match its identity."
            )
        target.unlink()
        try:
            self.root.rmdir()
        except OSError:
            pass
        return True

    def _load_installed(
        self,
        warnings: list[str],
    ) -> tuple[tuple[TaskCatalogRegistry, InstalledUserCatalog], ...]:
        if not self.root.exists():
            return ()
        try:
            _assert_plain_directory(self.root)
            entries = sorted(
                self.root.iterdir(),
                key=lambda item: item.name,
            )
        except Exception:
            warnings.append("user_catalog_root_unsafe")
            return ()
        if len(entries) > _MAX_INSTALLED_CATALOGS:
            warnings.append("user_catalog_count_limit")
            entries = entries[:_MAX_INSTALLED_CATALOGS]

        output: list[tuple[TaskCatalogRegistry, InstalledUserCatalog]] = []
        for path in entries:
            if (
                not path.name.startswith("catalog_")
                or path.suffix.casefold() != ".json"
            ):
                warnings.append("user_catalog_unrecognized_entry")
                continue
            try:
                registry = load_catalog_file(
                    path,
                    required_id_prefixes=_USER_ID_PREFIXES,
                )
                _validate_supported_user_catalog(registry)
                digest = catalog_digest(registry)
                expected_name = (
                    f"catalog_{digest.removeprefix('sha256:')}.json"
                )
                if path.name != expected_name:
                    raise UserTaskCatalogStoreError(
                        "Installed catalog filename does not match its digest."
                    )
                output.append(
                    (registry, _descriptor(registry, digest))
                )
            except Exception:
                warnings.append("user_catalog_invalid")
        return tuple(output)


def _validate_supported_user_catalog(
    registry: TaskCatalogRegistry,
) -> None:
    for recipe in registry.recipes():
        if recipe.kind is not RecipeKind.LINEAR_PIPELINE:
            raise TaskCatalogManifestError(
                "User catalogs currently support linear pipeline recipes only."
            )
        if recipe.data_egress is not DataEgress.LOCAL_ONLY:
            raise TaskCatalogManifestError(
                "User recipes must be local-only."
            )
        if recipe.side_effects:
            raise TaskCatalogManifestError(
                "User recipes must not declare side effects."
            )
    for task in registry.tasks():
        if task.data_egress_ceiling is not DataEgress.LOCAL_ONLY:
            raise TaskCatalogManifestError(
                "User tasks must be local-only."
            )
        for recipe in registry.recipes_for_task(task.task_id):
            common_modes = tuple(
                mode
                for mode in task.cv_modes
                if mode in recipe.cv_modes
            )
            if "general" not in common_modes:
                raise TaskCatalogManifestError(
                    "User recipes currently require General Image CV mode."
                )
            compiled = compile_catalog_pipeline(
                task,
                recipe,
                cv_mode="general",
            )
            if not compiled.compatible:
                raise TaskCatalogManifestError(
                    compiled.issue_message
                    or compiled.issue_code
                    or "User recipe is incompatible with the CV compiler."
                )


def _assert_no_identity_conflicts(
    first: TaskCatalogRegistry,
    second: TaskCatalogRegistry,
) -> None:
    task_conflicts = {
        item.task_id for item in first.tasks()
    }.intersection(item.task_id for item in second.tasks())
    recipe_conflicts = {
        item.recipe_id for item in first.recipes()
    }.intersection(item.recipe_id for item in second.recipes())
    if task_conflicts or recipe_conflicts:
        raise UserTaskCatalogStoreError(
            "User catalog IDs conflict with an installed catalog."
        )


def _descriptor(
    registry: TaskCatalogRegistry,
    digest: str,
) -> InstalledUserCatalog:
    return InstalledUserCatalog(
        digest=digest,
        task_ids=tuple(item.task_id for item in registry.tasks()),
        recipe_ids=tuple(item.recipe_id for item in registry.recipes()),
    )


def _normalize_digest(value: str) -> str:
    text = str(value or "").strip().lower()
    if text.startswith("sha256:"):
        payload = text[7:]
    else:
        payload = text
    if len(payload) != 64 or any(
        character not in "0123456789abcdef"
        for character in payload
    ):
        raise ValueError("User catalog digest is invalid.")
    return f"sha256:{payload}"


def _ensure_plain_directory(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _assert_plain_directory(path)


def _assert_plain_directory(path: Path) -> None:
    absolute = Path(os.path.abspath(os.fspath(path)))
    try:
        info = absolute.lstat()
    except OSError as exc:
        raise UserTaskCatalogStoreError(
            "User catalog directory is unavailable."
        ) from exc
    if (
        not stat.S_ISDIR(info.st_mode)
        or stat.S_ISLNK(info.st_mode)
        or _is_reparse(info)
    ):
        raise UserTaskCatalogStoreError(
            "User catalog directory is not a plain directory."
        )


def _atomic_write(path: Path, payload: bytes) -> None:
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temp.open("wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def _is_reparse(info: os.stat_result) -> bool:
    attributes = int(getattr(info, "st_file_attributes", 0) or 0)
    return bool(attributes & _REPARSE_POINT)


__all__ = [
    "InstalledUserCatalog",
    "UserCatalogSnapshot",
    "UserTaskCatalogStore",
    "UserTaskCatalogStoreError",
]
