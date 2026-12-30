from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from project_core.paths import project_artifact_dir, project_artifact_dir_name
from project_core.storage import ArtifactStore

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProjectArtifactStorage:
    canonical_path: str
    artifact_dir_name: str
    artifact_dir_path: str
    staging_dir_path: str
    artifact_store: ArtifactStore
    # Name of the folder that held the materials until this save, when it differs.
    earlier_dir_name: str = ""


class ProjectArtifactStoragePreparer:
    """Prepares the project artifact root for a canonical project save."""

    @staticmethod
    def artifact_storage_for_project(filepath: str) -> tuple[str, str]:
        """Name and path of the folder a save publishes for this project file."""
        name = project_artifact_dir_name(filepath)
        return name, str(Path(filepath).parent / name)

    @classmethod
    def prepare_for_save(cls, filepath: str) -> ProjectArtifactStorage:
        artifact_dir_name, artifact_dir_path = cls.artifact_storage_for_project(
            filepath
        )
        staging_dir_path = cls.staging_artifact_storage_path(artifact_dir_path)
        cls.recover_interrupted_publication(
            canonical_path=filepath,
            artifact_dir_path=artifact_dir_path,
        )
        cls.reset_staging_artifact_storage(staging_dir_path)
        # The first save of a project whose folder had a name in another language
        # fills the Latin folder. The earlier folder stays as it was.
        present_dir = project_artifact_dir(filepath)
        present_dir_path = str(present_dir)
        cls.preserve_derived_modules(
            active_artifact_dir_path=present_dir_path,
            staging_dir_path=staging_dir_path,
            copy_to_staging=present_dir.name != artifact_dir_name,
        )
        cls.preserve_agent_document_archive(
            active_artifact_dir_path=present_dir_path,
            staging_dir_path=staging_dir_path,
        )
        cls.preserve_cv_code_generations(
            active_artifact_dir_path=present_dir_path,
            staging_dir_path=staging_dir_path,
        )
        return ProjectArtifactStorage(
            canonical_path=str(Path(filepath).resolve()),
            artifact_dir_name=artifact_dir_name,
            artifact_dir_path=artifact_dir_path,
            staging_dir_path=staging_dir_path,
            artifact_store=ArtifactStore(staging_dir_path),
            earlier_dir_name=(
                present_dir.name if present_dir.name != artifact_dir_name else ""
            ),
        )

    @staticmethod
    def preserve_cv_code_generations(
        *, active_artifact_dir_path: str, staging_dir_path: str,
    ) -> None:
        from .cv_code_delivery import safe_delivery_path

        active = Path(active_artifact_dir_path).absolute()
        staging = Path(staging_dir_path).absolute()
        if (not active.name.endswith("_artifacts")
                or staging.parent != active.parent
                or not staging.name.endswith("_artifacts.__staging")):
            raise ValueError("Unexpected CV generation staging location")
        source = safe_delivery_path(active, "cv_code")
        target = safe_delivery_path(staging, "cv_code")
        if not source.exists():
            return
        if not source.is_dir() or target.exists():
            raise ValueError("CV generations require a fresh staging directory")
        ProjectArtifactStoragePreparer._reject_symlink_tree(source)
        for item in source.rglob("*"):
            safe_delivery_path(source, item.relative_to(source).as_posix())
        shutil.copytree(source, target, symlinks=False)

    @staticmethod
    def staging_artifact_storage_path(artifact_dir_path: str) -> str:
        active_candidate = Path(str(artifact_dir_path or ""))
        active_path = active_candidate.parent.resolve() / active_candidate.name
        return str(active_path.with_name(f"{active_path.name}.__staging"))

    @staticmethod
    def previous_artifact_storage_path(artifact_dir_path: str) -> str:
        active_candidate = Path(str(artifact_dir_path or ""))
        active_path = active_candidate.parent.resolve() / active_candidate.name
        return str(active_path.with_name(f"{active_path.name}.__previous"))

    @staticmethod
    def reset_staging_artifact_storage(staging_dir_path: str) -> None:
        candidate = Path(str(staging_dir_path or ""))
        if candidate.is_symlink():
            raise ValueError(f"Refusing to reset symlinked staging path: {candidate}")
        path = candidate.resolve()
        if not str(path):
            return
        if not path.name.endswith("_artifacts.__staging"):
            raise ValueError(f"Refusing to reset unexpected staging path: {path}")
        if path.exists():
            shutil.rmtree(path)
        path.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def preserve_derived_modules(
        *,
        active_artifact_dir_path: str,
        staging_dir_path: str,
        copy_to_staging: bool,
    ) -> None:
        active_path = Path(str(active_artifact_dir_path or "")).resolve()
        staging_path = Path(str(staging_dir_path or "")).resolve()
        source = active_path / "modules"
        target = staging_path / "modules"
        if source.is_symlink() or source.is_junction():
            raise ValueError(f"Refusing to preserve symlinked modules path: {source}")
        if not source.exists():
            return
        if not source.is_dir():
            raise ValueError(f"Project artifact modules path is not a directory: {source}")
        if not active_path.name.endswith("_artifacts"):
            raise ValueError(
                f"Refusing to preserve modules from unexpected artifact path: {active_path}"
            )
        if not staging_path.name.endswith("_artifacts.__staging"):
            raise ValueError(
                f"Refusing to preserve modules into unexpected staging path: {staging_path}"
            )
        ProjectArtifactStoragePreparer._reject_symlink_tree(source)
        # Only a folder migration needs a detached copy for rewriting references.
        # Ordinary saves transfer the live directory after rotating the roots.
        if copy_to_staging:
            shutil.copytree(source, target, symlinks=False)

    @classmethod
    def _transfer_modules(cls, source_root: Path, target_root: Path) -> None:
        source = source_root / "modules"
        target = target_root / "modules"
        if source.is_symlink() or source.is_junction():
            raise ValueError(f"Refusing to move linked modules: {source}")
        if not source.exists():
            return
        if not source.is_dir() or target.exists() or target.is_symlink() or target.is_junction():
            raise RuntimeError(f"Conflicting module paths: {source} and {target}")
        cls._safe_rename(source, target)

    @staticmethod
    def _remove_rotated_root(root: Path, *, keep_modules: bool = False) -> None:
        # Never rmtree a root where a concurrent editor can create modules.
        # A new entry after enumeration makes rmdir fail and leaves the journal.
        children = list(root.iterdir())
        modules = [child for child in children if child.name.casefold() == "modules"]
        if modules and not keep_modules:
            raise RuntimeError(f"Unexpected modules in retired artifact root: {root}")
        for child in children:
            if child in modules:
                continue
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
        if not modules:
            root.rmdir()

    @staticmethod
    def preserve_agent_document_archive(
        *,
        active_artifact_dir_path: str,
        staging_dir_path: str,
    ) -> None:
        """Keep immutable source objects, but never carry a stale projection."""

        active_path = Path(str(active_artifact_dir_path or "")).resolve()
        staging_path = Path(str(staging_dir_path or "")).resolve()
        from .agent_document_adapter import AGENT_DOCUMENT_RELATIVE_ROOT

        source = active_path / AGENT_DOCUMENT_RELATIVE_ROOT / "archive"
        target = staging_path / AGENT_DOCUMENT_RELATIVE_ROOT / "archive"
        if not source.exists():
            return
        if not source.is_dir():
            logger.error(
                "Project agent document archive is not a directory: %s",
                source,
            )
            return
        if not active_path.name.endswith("_artifacts"):
            raise ValueError(
                "Refusing to preserve agent documents from unexpected "
                f"artifact path: {active_path}"
            )
        if not staging_path.name.endswith("_artifacts.__staging"):
            raise ValueError(
                "Refusing to preserve agent documents into unexpected "
                f"staging path: {staging_path}"
            )
        current = active_path
        for part in (*AGENT_DOCUMENT_RELATIVE_ROOT.parts, "archive"):
            current = current / part
            if current.is_symlink():
                raise ValueError(
                    "Refusing to preserve an agent document archive through "
                    f"a symlink: {current}"
                )
        if target.exists():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        ProjectArtifactStoragePreparer._reject_symlink_tree(source)
        shutil.copytree(source, target, symlinks=False)

    @staticmethod
    def _reject_symlink_tree(root: Path) -> None:
        for current_root, directory_names, file_names in os.walk(
            root,
            followlinks=False,
        ):
            current = Path(current_root)
            for name in (*directory_names, *file_names):
                candidate = current / name
                if candidate.is_symlink() or candidate.is_junction():
                    raise ValueError(
                        f"Refusing to preserve artifact tree containing symlink: {candidate}"
                    )

    @staticmethod
    def _safe_rename(source: Path, destination: Path) -> None:
        import time
        for attempt in range(20):
            try:
                source.rename(destination)
                return
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.5)

    @classmethod
    def publish_prepared_storage(
        cls,
        storage: ProjectArtifactStorage,
        *,
        canonical_tmp_path: str | Path,
        canonical_verified: bool = False,
    ) -> Path:
        """Publish staged materials under a recovery journal (transaction marker).

        The journal makes a canonical revision committable by recovery only
        when ``canonical_verified``: its bytes are the final, validated
        project. A canonical written before the published tree is validated
        (report ``pending``) is recorded as unverified; recovery never commits
        it, and ``update_publication_canonical_digest`` replaces it with the
        verified canonical before the canonical commit.
        """
        active_candidate = Path(storage.artifact_dir_path)
        staging_candidate = Path(storage.staging_dir_path)
        if (active_candidate.is_symlink() or active_candidate.is_junction()
                or staging_candidate.is_symlink() or staging_candidate.is_junction()):
            raise ValueError("Artifact publication paths must not be symlinks")
        active_path = active_candidate.resolve()
        staging_path = staging_candidate.resolve()
        previous_path = Path(
            cls.previous_artifact_storage_path(storage.artifact_dir_path)
        )
        if not active_path.name.endswith("_artifacts"):
            raise ValueError(f"Refusing to publish unexpected artifact path: {active_path}")
        if not staging_path.name.endswith("_artifacts.__staging"):
            raise ValueError(f"Refusing to publish unexpected staging path: {staging_path}")
        if not staging_path.exists():
            raise FileNotFoundError(f"Artifact staging directory not found: {staging_path}")
        if not staging_path.is_dir():
            raise ValueError(f"Artifact staging path is not a directory: {staging_path}")
        had_active = active_path.exists()
        if had_active and not active_path.is_dir():
            raise ValueError(f"Active artifact path is not a directory: {active_path}")
        if had_active and storage.earlier_dir_name:
            raise RuntimeError("Artifact migration destination appeared during save")

        marker_path = cls.publication_marker_path(storage.artifact_dir_path)
        if marker_path.is_symlink():
            raise ValueError("Artifact publication marker must not be a symlink")
        if (previous_path.exists() or previous_path.is_symlink()
                or previous_path.is_junction() or marker_path.exists()):
            raise RuntimeError("An unresolved artifact publication transaction exists")
        new_sha256 = cls._file_sha256(Path(canonical_tmp_path))
        if not new_sha256:
            raise ValueError("Canonical temporary project is unavailable")
        marker_tmp = marker_path.with_name(f".{marker_path.name}.tmp")
        marker_tmp.write_text(
            json.dumps(
                {
                    "canonical_path": storage.canonical_path,
                    "had_active": had_active,
                    "folder_migration": bool(storage.earlier_dir_name),
                    "old_sha256": cls._file_sha256(Path(storage.canonical_path)),
                    "new_sha256": new_sha256 if canonical_verified else "",
                    "unverified_sha256": "" if canonical_verified else new_sha256,
                },
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        marker_tmp.replace(marker_path)
        if had_active:
            try:
                cls._safe_rename(active_path, previous_path)
            except PermissionError as exc:
                # No publication has happened. Keep the readable old revision
                # and remove only this attempt's marker; never unlink busy files.
                marker_path.unlink()
                raise PermissionError(
                    f"Cannot replace project artifacts at {active_path}: the folder "
                    "is in use or access is denied. The previous saved revision "
                    f"is unchanged. Close its readers or check permissions and retry. {exc}"
                ) from exc
        try:
            cls._safe_rename(staging_path, active_path)
        except Exception:
            if previous_path.exists() and active_path.exists():
                raise
            if previous_path.exists():
                cls._safe_rename(previous_path, active_path)
            if marker_path.exists():
                marker_path.unlink()
            raise
        if had_active:
            try:
                cls._transfer_modules(previous_path, active_path)
            except Exception:
                # A failed publish returns no marker to the caller for rollback.
                # On a second conflict both trees and the journal must survive.
                cls.rollback_published_storage(storage)
                raise
        return marker_path

    @classmethod
    def commit_published_storage(cls, storage: ProjectArtifactStorage) -> None:
        previous_path = Path(cls.previous_artifact_storage_path(storage.artifact_dir_path))
        marker_path = cls.publication_marker_path(storage.artifact_dir_path)
        if previous_path.is_symlink() or previous_path.is_junction() or marker_path.is_symlink():
            raise ValueError("Artifact publication transaction paths must not be symlinks")
        if previous_path.exists():
            cls._remove_rotated_root(previous_path)
        if marker_path.exists():
            marker_path.unlink()

    @classmethod
    def update_publication_canonical_digest(
        cls,
        storage: ProjectArtifactStorage,
        canonical_tmp_path: str | Path,
    ) -> None:
        """Record the verified canonical revision: only now can recovery commit it.

        Called after the published tree passed validation and before the
        canonical replace, with the canonical that carries that report.
        """
        marker_path = cls.publication_marker_path(storage.artifact_dir_path)
        if marker_path.is_symlink():
            raise ValueError("Artifact publication marker must not be a symlink")
        payload = json.loads(marker_path.read_text(encoding="utf-8"))
        new_sha256 = cls._file_sha256(Path(canonical_tmp_path))
        if not new_sha256:
            raise ValueError("Canonical temporary project is unavailable")
        payload["new_sha256"] = new_sha256
        payload["unverified_sha256"] = ""
        temporary = marker_path.with_name(f".{marker_path.name}.tmp")
        temporary.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
        temporary.replace(marker_path)

    @classmethod
    def rollback_published_storage(cls, storage: ProjectArtifactStorage) -> None:
        active_candidate = Path(storage.artifact_dir_path)
        if active_candidate.is_symlink() or active_candidate.is_junction():
            raise ValueError("Active artifact path must not be a symlink")
        active_path = active_candidate.resolve()
        previous_path = Path(cls.previous_artifact_storage_path(storage.artifact_dir_path))
        marker_path = cls.publication_marker_path(storage.artifact_dir_path)
        if marker_path.is_symlink() or previous_path.is_symlink() or previous_path.is_junction():
            raise ValueError("Artifact publication transaction paths must not be symlinks")
        payload = json.loads(marker_path.read_text(encoding="utf-8"))
        if type(payload.get("had_active")) is not bool or type(payload.get("folder_migration")) is not bool:
            raise ValueError("Missing artifact rotation state in publication journal")
        if previous_path.exists():
            if active_path.exists():
                cls._transfer_modules(active_path, previous_path)
                cls._remove_rotated_root(active_path)
            cls._safe_rename(previous_path, active_path)
        elif not payload["had_active"] and active_path.exists():
            if payload["folder_migration"] and (active_path / "modules").exists():
                # Keep possible edits to the rewritten copies without hiding the
                # original, still authoritative folder from project_artifact_dir.
                saved = active_path.with_name(f"{active_path.name}.__recovered-{uuid4().hex}")
                cls._safe_rename(active_path, saved)
                logger.warning("Retained interrupted module migration at %s", saved)
            else:
                cls._remove_rotated_root(active_path, keep_modules=True)
        marker_path.unlink()

    @staticmethod
    def publication_marker_path(artifact_dir_path: str) -> Path:
        active_candidate = Path(artifact_dir_path)
        active = active_candidate.parent.resolve() / active_candidate.name
        return active.with_name(f"{active.name}.__transaction.json")

    @classmethod
    def recover_interrupted_publication(
        cls,
        *,
        canonical_path: str,
        artifact_dir_path: str,
    ) -> None:
        marker = cls.publication_marker_path(artifact_dir_path)
        previous = Path(cls.previous_artifact_storage_path(artifact_dir_path))
        if marker.is_symlink() or previous.is_symlink() or previous.is_junction():
            raise ValueError("Artifact publication transaction paths must not be symlinks")
        if not marker.exists():
            if previous.exists():
                raise RuntimeError(
                    f"Orphan artifact backup has no transaction marker: {previous}"
                )
            return
        if Path(artifact_dir_path).is_symlink() or Path(artifact_dir_path).is_junction():
            raise ValueError("Active artifact path must not be a link")
        payload = json.loads(marker.read_text(encoding="utf-8"))
        actual = cls._file_sha256(Path(canonical_path))
        storage = ProjectArtifactStorage(
            canonical_path=str(Path(canonical_path).resolve()),
            artifact_dir_name=Path(artifact_dir_path).name,
            artifact_dir_path=str(Path(artifact_dir_path).resolve()),
            staging_dir_path=cls.staging_artifact_storage_path(artifact_dir_path),
            artifact_store=ArtifactStore(artifact_dir_path),
        )
        new_sha256 = str(payload.get("new_sha256") or "")
        if new_sha256 and actual == new_sha256:
            cls.commit_published_storage(storage)
            return
        if actual == str(payload.get("old_sha256") or ""):
            cls.rollback_published_storage(storage)
            return
        if actual and actual == str(payload.get("unverified_sha256") or ""):
            # Never committed and never rolled back silently: the canonical
            # names materials whose published tree was not validated.
            raise RuntimeError(
                "Canonical project holds a revision whose published materials "
                "were never verified; the interrupted transaction is kept"
            )
        raise RuntimeError("Canonical project does not match interrupted transaction")

    @staticmethod
    def _file_sha256(path: Path) -> str:
        if not path.is_file() or path.is_symlink():
            return ""
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def discard_prepared_storage(storage: ProjectArtifactStorage) -> None:
        candidate = Path(str(storage.staging_dir_path or ""))
        if candidate.is_symlink():
            raise ValueError(f"Refusing to discard symlinked staging path: {candidate}")
        staging_path = candidate.resolve()
        if not staging_path.name.endswith("_artifacts.__staging"):
            return
        if staging_path.exists():
            shutil.rmtree(staging_path)
