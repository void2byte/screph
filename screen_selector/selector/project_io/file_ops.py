from __future__ import annotations

import json
from contextlib import contextmanager
import logging
import shutil
from pathlib import Path
from typing import Any
import uuid

from screen_selector.capture.domain.project_timeline_state import (
    project_timeline_state_path,
)
from screen_selector.selector.application.frame_bound_image_series_index_service import (
    frame_bound_image_series_index_path,
)
from screen_selector.selector.application.temporal_markup_service import (
    TEMPORAL_MARKUP_PROJECT_FIELD,
    build_temporal_markup_project_ref,
    read_temporal_markup_bytes,
    read_temporal_markup_project_payload,
    temporal_markup_path,
)

from .models import ProjectEntry
from screen_selector.selector.persistence.project_location import (
    project_name_refusal,
    resolve_project_location,
    safe_project_path,
)
from screph_process.messages import translate

logger = logging.getLogger(__name__)


class ProjectFileOperationError(RuntimeError):
    pass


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


def _safe_replace(source: Path, destination: Path) -> None:
    import time

    for attempt in range(20):
        try:
            source.replace(destination)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.5)


def checked_project_name(name: str) -> str:
    """Return the name as typed; a name no file can have is refused, never rewritten."""
    text = name.strip()
    refusal = project_name_refusal(text)
    if refusal:
        raise ProjectFileOperationError(refusal)
    return text


def duplicate_project(entry: ProjectEntry, new_name: str) -> str:
    project_name = checked_project_name(new_name)
    source_json = _existing_project_json(entry)
    location = resolve_project_location(source_json)
    if location.source_root != location.workspace_root:
        return _relocate_result_project(source_json, project_name, copy=True)
    from screen_selector.selector.persistence.current_project_lock import current_project_lock

    with current_project_lock(source_json):
        _validate_temporal_boundary(source_json)
        return _copy_project_directory(source_json, project_name)


def restore_autosave(
    entry: ProjectEntry, new_name: str, default_project_dir: str | Path
) -> str:
    project_name = checked_project_name(new_name)
    source_json = _existing_project_json(entry)
    from screen_selector.selector.persistence.current_project_lock import current_project_lock

    destination_root = Path(default_project_dir).expanduser()
    with current_project_lock(source_json):
        _validate_temporal_boundary(source_json)
        return _copy_project_directory(
            source_json, project_name, destination_root=destination_root
        )


def rename_project(entry: ProjectEntry, new_name: str) -> str:
    project_name = checked_project_name(new_name)
    source_json = _existing_project_json(entry)
    location = resolve_project_location(source_json)
    if location.source_root != location.workspace_root:
        return _relocate_result_project(source_json, project_name, copy=False)
    _validate_temporal_boundary(source_json)
    source_dir = source_json.parent
    destination_dir = source_dir.parent / project_name
    if destination_dir.exists():
        raise ProjectFileOperationError(
            translate(
                "SelectorMessages",
                "Папка проекта уже существует: {destination_dir}",
            ).format(destination_dir=destination_dir)
        )
    old_json = source_json
    old_timeline_state = project_timeline_state_path(old_json)
    old_frame_bound_index = frame_bound_image_series_index_path(old_json)
    old_temporal_markup = temporal_markup_path(old_json)
    new_json = source_dir / f"{project_name}.json"
    affected_sidecars = (
        new_json, old_timeline_state, project_timeline_state_path(new_json),
        old_frame_bound_index, frame_bound_image_series_index_path(new_json),
        old_temporal_markup, temporal_markup_path(new_json),
    )
    try:
        from screen_selector.selector.persistence.current_project_lock import current_project_lock

        with current_project_lock(source_json), _relocation_rollback(source_dir, source_json, affected_sidecars):
            if old_json != new_json:
                _safe_rename(old_json, new_json)
            _rename_timeline_state(old_timeline_state, new_json)
            _rename_frame_bound_index(old_frame_bound_index, new_json)
            _rename_temporal_markup(old_temporal_markup, new_json)
            _rewrite_project_name(new_json, project_name)
            _refresh_cv_relocation(new_json, lock_held=True)
            _mark_relocated_environment(source_dir)
            _safe_rename(source_dir, destination_dir)
    except Exception as exc:
        logger.exception("Failed to rewrite renamed project JSON: %s", new_json)
        raise ProjectFileOperationError(
            translate(
                "SelectorMessages",
                "Переименование проекта не завершено: {source_json}. {exc}",
            ).format(source_json=source_json, exc=exc)
        ) from exc
    return str(destination_dir / new_json.name)


def _copy_project_directory(
    source_json: Path,
    project_name: str,
    *,
    destination_root: Path | None = None,
) -> str:
    source_dir = source_json.parent
    root = destination_root or source_dir.parent
    destination_dir = root / project_name
    if destination_dir.exists():
        raise ProjectFileOperationError(
            translate(
                "SelectorMessages",
                "Папка проекта уже существует: {destination_dir}",
            ).format(destination_dir=destination_dir)
        )
    staging = root / f".pc-{uuid.uuid4().hex[:8]}"
    try:
        root.mkdir(parents=True, exist_ok=True)
        safe_project_path(source_dir)
        safe_project_path(destination_dir)
        shutil.copytree(
            source_dir, staging, ignore=_portable_copy_ignore(source_dir)
        )
    except Exception as exc:
        logger.exception(
            "Failed to copy project directory: %s -> %s", source_dir, destination_dir
        )
        _remove_relocation_staging(root, staging)
        raise ProjectFileOperationError(
            translate(
                "SelectorMessages",
                "Не удалось скопировать проект: {source_dir} -> {destination_dir}. {exc}",
            ).format(source_dir=source_dir, destination_dir=destination_dir, exc=exc)
        ) from exc

    copied_json = staging / source_json.name
    copied_timeline_state = project_timeline_state_path(copied_json)
    copied_frame_bound_index = frame_bound_image_series_index_path(copied_json)
    copied_temporal_markup = temporal_markup_path(copied_json)
    destination_json = staging / f"{project_name}.json"
    try:
        if copied_json.exists() and copied_json != destination_json:
            _safe_rename(copied_json, destination_json)
        _rename_timeline_state(copied_timeline_state, destination_json)
        _rename_frame_bound_index(copied_frame_bound_index, destination_json)
        _rename_temporal_markup(copied_temporal_markup, destination_json)
        if not destination_json.exists():
            raise ProjectFileOperationError(
                translate(
                    "SelectorMessages",
                    "Скопированный JSON проекта не найден: {destination_json}",
                ).format(destination_json=destination_json)
            )
        _rewrite_project_name(
            destination_json,
            project_name,
            project_id=str(uuid.uuid4()),
        )
        _refresh_cv_relocation(destination_json)
        _mark_relocated_environment(staging)
        _safe_rename(staging, destination_dir)
    except Exception as exc:
        _remove_relocation_staging(root, staging)
        logger.exception("Failed to finalize copied project JSON: %s", destination_json)
        raise ProjectFileOperationError(
            translate(
                "SelectorMessages",
                "Копия проекта не опубликована: {destination_dir}. {exc}",
            ).format(destination_dir=destination_dir, exc=exc)
        ) from exc
    return str(destination_dir / destination_json.name)


def _existing_project_json(entry: ProjectEntry) -> Path:
    path = safe_project_path(entry.path)
    if not path.exists():
        raise ProjectFileOperationError(translate(
            "SelectorMessages",
            "Файл проекта не найден: {path}",
        ).format(path=path))
    if not path.is_file():
        raise ProjectFileOperationError(translate(
            "SelectorMessages",
            "Путь проекта не является файлом: {path}",
        ).format(path=path))
    return path


def _relocate_result_project(entry: Path, name: str, *, copy: bool) -> str:
    """Move the complete workspace; stable internal filenames preserve code refs."""
    from screen_selector.selector.persistence.result_project_adapter import (
        _recover_result_transactions,
        result_project_lock,
    )

    location = resolve_project_location(entry)
    source = location.workspace_root
    destination = source.parent / name
    if safe_project_path(destination).parent != source.parent or destination.exists():
        raise ProjectFileOperationError(
            f"Project destination is unavailable: {destination}"
        )
    ignore = _portable_copy_ignore(source)

    canonical_ref = location.canonical_path.relative_to(source)
    entry_ref = location.entry_path.relative_to(source)
    # A source entry still returns the stable result descriptor when available.
    descriptor_ref = Path(location.canonical_path.name)
    if (source / descriptor_ref).exists():
        entry_ref = descriptor_ref
    with result_project_lock(source):
        _recover_result_transactions(source)
        _validate_temporal_boundary(location.canonical_path)
        if copy:
            staging = source.parent / f".pc-{uuid.uuid4().hex[:8]}"
            try:
                shutil.copytree(source, staging, ignore=ignore)
                _rewrite_project_name(
                    staging / canonical_ref, name, project_id=str(uuid.uuid4())
                )
                _mark_relocated_environment(staging)
                _refresh_cv_relocation(staging / canonical_ref, result_root=staging)
                staging.rename(destination)
            except Exception:
                _remove_relocation_staging(source.parent, staging)
                raise
        else:
            # Inner paths remain stable. Renaming a workspace does not rewrite
            # editable source code or reinterpret its embedded filenames.
            with _relocation_rollback(source, location.canonical_path):
                _rewrite_project_name(location.canonical_path, name)
                _mark_relocated_environment(source)
                _refresh_cv_relocation(location.canonical_path, result_root=source, lock_held=True)
                safe_project_path(source)
                source.rename(destination)
    return str(destination / entry_ref)


def _remove_relocation_staging(parent: Path, directory: Path) -> None:
    if not directory.exists():
        return
    if (safe_project_path(directory).parent != parent.resolve()
            or not directory.name.startswith((".pc-", ".pr-"))):
        raise ProjectFileOperationError("Unsafe project relocation staging directory")
    for item in directory.rglob("*"):
        safe_project_path(item)
    shutil.rmtree(directory)


def _refresh_cv_relocation(canonical: Path, *, result_root: Path | None = None, lock_held=False) -> None:
    from screen_selector.selector.persistence.cv_code_delivery import build_cv_project_delivery, _build_cv_project_delivery
    from screen_selector.selector.persistence.agent_document_adapter import ensure_agent_document_projection

    (_build_cv_project_delivery if lock_held else build_cv_project_delivery)(canonical)
    ensure_agent_document_projection(canonical)
    if result_root is not None:
        from screen_selector.selector.persistence.result_project_adapter import (
            paths_for_result_project, rebuild_result_project, declared_result_source_files,
            _rebuild_result_project_unlocked,
        )

        paths = paths_for_result_project(result_root, canonical.stem)
        rebuild = _rebuild_result_project_unlocked if lock_held else rebuild_result_project
        receipt = rebuild(
            paths, source_files=declared_result_source_files(paths), language_code="ru_RU",
        )
        conflicts = [item.path for item in receipt.conflicts
                     if item.path.startswith("cv_methods/") or item.path in {"cv_delivery.json", "CV_METHODS.md"}]
        if conflicts:
            raise ProjectFileOperationError("Resolve edited CV output conflicts before relocating: " + ", ".join(conflicts))


@contextmanager
def _relocation_rollback(root: Path, canonical: Path, extra_paths=()):
    """Preserve mutable CV/derived state; immutable source generations are retained.

    Rename is the last operation. A failed preparation restores the workspace in
    its original location; a failed rollback retains an explicit local backup.
    Flat backup objects keep Windows paths shorter than the source archive tree.
    """
    from ide_interaction.codegen.workspace_entry import guard_codegen_workspace_writes
    from screen_selector.selector.persistence.agent_document_adapter import AGENT_DOCUMENT_RELATIVE_ROOT
    from screen_selector.selector.persistence.result_project_adapter import (
        RESULT_PROJECT_MANIFEST, SOURCE_PROJECT_MARKER, _read_result_manifest, _current_digest,
    )

    payload = json.loads(canonical.read_bytes())
    archive = safe_project_path(canonical.parent / payload["artifact_root"] / AGENT_DOCUMENT_RELATIVE_ROOT)
    if not archive.is_relative_to(root):
        raise ProjectFileOperationError("CV document archive escapes the workspace")
    archive_ref = archive.relative_to(root)
    old_outputs = _read_result_manifest(root).get("outputs", {})
    refs = {canonical.relative_to(root), canonical.with_name("cv_delivery.json").relative_to(root),
            canonical.with_name(SOURCE_PROJECT_MARKER).relative_to(root),
            Path(RESULT_PROJECT_MANIFEST), Path(".screph/python-environment.json"),
            *(path.relative_to(root) for path in extra_paths),
            *(Path(name) for name in old_outputs)}
    archive_refs = {item.relative_to(root) for item in archive.rglob("*") if item.is_file()} if archive.exists() else set()
    refs.update(archive_refs)
    backup = root.parent / f".pr-{uuid.uuid4().hex[:8]}"
    backup.mkdir()
    saved = {}
    mutation_started = False
    try:
        for position, ref in enumerate(sorted(refs)):
            path = safe_project_path(root / ref)
            if path.exists() and not path.is_file():
                raise ProjectFileOperationError(f"Expected a regular relocation source: {path}")
            token = str(position) if path.exists() else None
            saved[ref.as_posix()] = token
            if token is not None:
                shutil.copy2(path, backup / token)
        _atomic_json_write(backup / "state.json", {"root": str(root), "files": saved})
        with guard_codegen_workspace_writes(tuple(root / ref for ref in refs)):
            mutation_started = True
            try:
                yield
            except Exception:
                try:
                    current_outputs = _read_result_manifest(root).get("outputs", {})
                    new_refs = {Path(name) for name in current_outputs} - refs
                    # A terminal or external editor does not participate in the
                    # local document guard. Never restore over its newer bytes.
                    for name in set(old_outputs) | set(current_outputs):
                        path = safe_project_path(root / name)
                        token = saved.get(name)
                        before_hash = _current_digest(backup / token) if token is not None else None
                        generated_hash = current_outputs.get(name, {}).get("generated_sha256")
                        if _current_digest(path) not in {before_hash, generated_hash}:
                            raise ProjectFileOperationError(f"Relocation rollback conflict: {path}")
                    for ref in new_refs:
                        safe_project_path(root / ref).unlink(missing_ok=True)
                    active_archive = safe_project_path(root / archive_ref)
                    if active_archive.exists():
                        for item in active_archive.rglob("*"):
                            safe_project_path(item)
                        if not active_archive.resolve().is_relative_to(root.resolve()):
                            raise ProjectFileOperationError("Unsafe CV archive rollback target")
                        shutil.rmtree(active_archive)
                    for ref, token in saved.items():
                        path = safe_project_path(root / ref)
                        if token is None:
                            path.unlink(missing_ok=True)
                        else:
                            path.parent.mkdir(parents=True, exist_ok=True)
                            temporary = path.with_name(f".r-{uuid.uuid4().hex[:8]}")
                            try:
                                shutil.copy2(backup / token, temporary)
                                _safe_replace(temporary, path)
                            finally:
                                temporary.unlink(missing_ok=True)
                except Exception as rollback_error:
                    raise ProjectFileOperationError(f"Relocation rollback failed; backup preserved at {backup}: {rollback_error}") from rollback_error
                _remove_relocation_staging(root.parent, backup)
                raise
        _remove_relocation_staging(root.parent, backup)
    except Exception:
        # Snapshot/dirty-buffer preflight failures did not mutate the workspace.
        if not mutation_started:
            _remove_relocation_staging(root.parent, backup)
        raise


def _portable_copy_ignore(root: Path):
    excluded = {
        ".venv",
        "__pycache__",
        ".pytest_cache",
        "agent_handoff_v2",
        "screph_agent_handoff",
    }

    def ignore(directory, names):
        relative = Path(directory).relative_to(root)
        omitted = {
            name
            for name in names
            if name in excluded
            or name.startswith(".screph-result-txn-")
            or (name.startswith(".screph-") and name.endswith(".lock"))
            or (
                relative == Path(".screph")
                and name in {"environments", "environment-operation.json"}
            )
        }
        for name in set(names) - omitted:
            safe_project_path(Path(directory) / name)
        return omitted

    return ignore


def _mark_relocated_environment(root: Path) -> None:
    contract = root / ".screph/python-environment.json"
    if contract.is_file():
        payload = json.loads(contract.read_bytes())
        payload["status"] = "prepared"
        payload.setdefault("diagnostics", []).append(
            {
                "code": "project_relocated",
                "severity": "warning",
                "message": "Project moved or copied; recreate and verify the local environment from its dependency recipe.",
            }
        )
        _atomic_json_write(contract, payload)


def _validate_temporal_boundary(project_json: Path) -> None:
    """Validate temporal ownership before moving or copying a project."""

    try:
        payload = json.loads(project_json.read_text(encoding="utf-8"))
        read_temporal_markup_project_payload(payload, project_json)
    except (OSError, TypeError, ValueError) as exc:
        raise ProjectFileOperationError(
            f"Temporal markup boundary is invalid: {project_json}. {exc}"
        ) from exc


def _rewrite_project_name(
    project_json: Path,
    project_name: str,
    *,
    project_id: str | None = None,
) -> None:
    try:
        payload = json.loads(project_json.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.exception(
            "Could not read project JSON for name rewrite: %s", project_json
        )
        raise ProjectFileOperationError(
            translate(
                "SelectorMessages",
                "Не удалось прочитать JSON проекта для переименования: {project_json}. "
                "{exc}",
            ).format(project_json=project_json, exc=exc)
        ) from exc
    if not isinstance(payload, dict):
        raise ProjectFileOperationError(
            translate(
                "SelectorMessages",
                "JSON проекта поврежден: корень не является object: {project_json}",
            ).format(project_json=project_json)
        )
    project_info = payload.setdefault("project_info", {})
    if not isinstance(project_info, dict):
        project_info = {}
        payload["project_info"] = project_info
    project_info["name"] = project_name
    if project_id is not None:
        _rebind_cv_variant_library(project_json, payload, str(uuid.UUID(project_id)))
        project_info["project_id"] = str(uuid.UUID(project_id))
    payload[TEMPORAL_MARKUP_PROJECT_FIELD] = build_temporal_markup_project_ref(
        project_json,
        read_temporal_markup_bytes(project_json),
    )
    _atomic_json_write(project_json, payload)


def _rebind_cv_variant_library(project_json: Path, payload: dict, project_id: str) -> None:
    from project_core.storage import ArtifactStore
    from screen_selector.selector.persistence.cv_variant_artifacts import (
        CV_VARIANT_LIBRARY_PROJECT_FIELD, load_cv_variant_project_artifact,
        write_cv_variant_project_artifact,
    )

    if CV_VARIANT_LIBRARY_PROJECT_FIELD not in payload:
        return
    loaded = load_cv_variant_project_artifact(
        project_payload=payload, project_dir=str(project_json.parent),
        artifact_root_rel=payload["artifact_root"],
    )
    if loaded.error or loaded.payload is None:
        raise ProjectFileOperationError(loaded.error or "CV variant library is unavailable")
    library = loaded.payload
    library["project_id"] = project_id
    library["revision"] += 1
    for study in library["studies"]:
        study["project_id"] = project_id
    # Frozen input bytes, runs, source revisions and provenance remain exact.
    payload[CV_VARIANT_LIBRARY_PROJECT_FIELD] = write_cv_variant_project_artifact(
        artifact_store=ArtifactStore(safe_project_path(project_json.parent / payload["artifact_root"])),
        library_payload=library, project_id=project_id,
    )


def _rename_timeline_state(old_state_path: Path, new_project_json: Path) -> None:
    new_state_path = project_timeline_state_path(new_project_json)
    if not old_state_path.exists() or old_state_path == new_state_path:
        return
    if new_state_path.exists():
        raise ProjectFileOperationError(
            translate(
                "SelectorMessages",
                "Файл состояния таймлайна уже существует: {new_state_path}",
            ).format(new_state_path=new_state_path)
        )
    _safe_rename(old_state_path, new_state_path)


def _rename_frame_bound_index(
    old_index_path: Path,
    new_project_json: Path,
) -> None:
    new_index_path = frame_bound_image_series_index_path(new_project_json)
    if not old_index_path.exists() or old_index_path == new_index_path:
        return
    if new_index_path.exists():
        raise ProjectFileOperationError(
            translate(
                "SelectorMessages",
                "Файл индекса захватов рамок уже существует: {new_index_path}",
            ).format(new_index_path=new_index_path)
        )
    _safe_rename(old_index_path, new_index_path)
    try:
        payload = json.loads(new_index_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("index root is not an object")
        project_ref = payload.get("project_ref")
        if not isinstance(project_ref, dict):
            project_ref = {}
            payload["project_ref"] = project_ref
        project_ref["path"] = new_project_json.name
        _atomic_json_write(new_index_path, payload)
    except Exception as exc:
        logger.exception(
            "Failed to update frame-bound index project reference: %s",
            new_index_path,
        )
        raise ProjectFileOperationError(
            translate(
                "SelectorMessages",
                "Индекс захватов рамок переименован, но ссылка на проект не обновлена: "
                "{new_index_path}. {exc}",
            ).format(new_index_path=new_index_path, exc=exc)
        ) from exc


def _rename_temporal_markup(
    old_sidecar_path: Path,
    new_project_json: Path,
) -> None:
    new_sidecar_path = temporal_markup_path(new_project_json)
    if not old_sidecar_path.exists() or old_sidecar_path == new_sidecar_path:
        return
    if new_sidecar_path.exists():
        raise ProjectFileOperationError(
            translate(
                "SelectorMessages",
                "Файл temporal markup уже существует: {new_sidecar_path}",
            ).format(new_sidecar_path=new_sidecar_path)
        )
    _safe_rename(old_sidecar_path, new_sidecar_path)


def _atomic_json_write(path: Path, payload: dict[str, Any]) -> None:
    temp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        _safe_replace(temp_path, path)
    except Exception:
        logger.exception("Failed to atomically write project JSON: %s", path)
        if temp_path.exists():
            try:
                temp_path.unlink()
            except Exception:
                logger.exception(
                    "Failed to remove temporary project JSON: %s", temp_path
                )
        raise
