from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Iterable

from project_core.locking import AdvisoryFileLock, project_lock_path
from project_core.paths import ProjectNameProblem, project_artifact_dir, project_name_problem
from utils.project_localization import project_text, validate_project_language


SOURCE_PROJECT_DIR_NAME = "SCREPH_SOURCE_PROJECT"
SOURCE_PROJECT_MARKER = "SOURCE_PROJECT.json"
RESULT_PROJECT_MANIFEST = ".screph-result.json"
RESULT_PROJECT_JSON_ROLE = "result_project"
RESULT_PROJECT_SCHEMA_VERSION = "1.0.0"
RESULT_MANIFEST_VERSION = "2.0.0"
_PROTECTED_ROOT_NAMES = {
    SOURCE_PROJECT_DIR_NAME,
    ".venv",
    ".screph-result.lock",
    RESULT_PROJECT_MANIFEST,
}
_GENERATED_MAIN_SOURCE_MAP_REF = ".screph/source_maps/main.py.json"


@dataclass(frozen=True)
class ResultProjectPaths:
    result_root: Path
    result_project_path: Path
    source_root: Path
    source_project_path: Path


@dataclass(frozen=True)
class ResultSourceFile:
    """A declared source artifact and its owned result-relative destination."""

    source: Path
    target_ref: str
    expected_sha256: str | None = None


@dataclass(frozen=True)
class ResultFileChange:
    path: str
    action: str
    reason: str


@dataclass(frozen=True)
class ResultBuildReceipt:
    changes: tuple[ResultFileChange, ...]

    @property
    def conflicts(self) -> tuple[ResultFileChange, ...]:
        return tuple(item for item in self.changes if item.action == "conflict")


def result_project_lock(root: Path) -> AdvisoryFileLock:
    """Keep rename coordination outside the directory being moved (Windows)."""
    path = project_lock_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    return AdvisoryFileLock(path, timeout_seconds=10)


def paths_for_result_project(
    result_root: str | os.PathLike[str], project_name: str
) -> ResultProjectPaths:
    from .project_location import safe_project_path

    root = safe_project_path(result_root)
    name = str(project_name or "").strip()
    problem = project_name_problem(name)
    # The length limits a new name; a project that already exists under a long one is saved.
    if problem not in (None, ProjectNameProblem.TOO_LONG):
        raise ValueError(f"project_name cannot name a file: {problem}")
    source_root = root / SOURCE_PROJECT_DIR_NAME
    return ResultProjectPaths(
        result_root=root,
        result_project_path=root / f"{name}.json",
        source_root=source_root,
        source_project_path=source_root / f"{name}.json",
    )


def result_root_for_source_project(path: str | os.PathLike[str]) -> Path:
    source_path = Path(path).resolve()
    if source_path.parent.name != SOURCE_PROJECT_DIR_NAME:
        raise ValueError(f"Canonical project is not inside {SOURCE_PROJECT_DIR_NAME}")
    return source_path.parent.parent


def resolve_result_project_source(
    descriptor_path: str | os.PathLike[str], payload: dict
) -> Path:
    descriptor_candidate = Path(descriptor_path)
    from .project_location import safe_project_path

    safe_project_path(descriptor_candidate)
    if _is_link(descriptor_candidate):
        raise ValueError("Result project descriptor must not be a symlink")
    descriptor = descriptor_candidate.resolve()
    raw_ref = payload.get("source_project_ref")
    ref = _safe_relative_ref(raw_ref, field="source_project_ref")
    expected_prefix = f"{SOURCE_PROJECT_DIR_NAME}/"
    if not ref.as_posix().startswith(expected_prefix):
        raise ValueError(
            f"source_project_ref must point into {SOURCE_PROJECT_DIR_NAME}"
        )
    source_root_candidate = descriptor.parent / SOURCE_PROJECT_DIR_NAME
    if _is_link(source_root_candidate):
        raise ValueError("Source project directory must not be a symlink")
    source_root = source_root_candidate.resolve()
    source_candidate = descriptor.parent / Path(*ref.parts)
    current = descriptor.parent
    for part in ref.parts:
        current = current / part
        if _is_link(current):
            raise ValueError("source_project_ref traverses a symlink")
    source = source_candidate.resolve()
    if source_root not in source.parents or source == source_root:
        raise ValueError("source_project_ref escapes the source project directory")
    return source


def prepare_source_project(
    paths: ResultProjectPaths,
    *,
    language_code: str,
) -> None:
    language = validate_project_language(language_code)
    paths.result_root.mkdir(parents=True, exist_ok=True)
    if paths.source_root.is_symlink():
        raise ValueError(
            f"Source project directory must not be a symlink: {paths.source_root}"
        )
    paths.source_root.mkdir(parents=True, exist_ok=True)
    marker = paths.source_root / SOURCE_PROJECT_MARKER
    if marker.is_symlink():
        raise ValueError(f"Source project marker must not be a symlink: {marker}")
    marker_payload = {
        "schema_version": RESULT_PROJECT_SCHEMA_VERSION,
        "role": "canonical_source_project",
        "project_file": paths.source_project_path.name,
        "language": language,
        "notice": project_text(language, "source_project_notice"),
    }
    _atomic_write_json(marker, marker_payload)


def migrate_existing_project(
    paths: ResultProjectPaths,
    *,
    language_code: str,
) -> None:
    """Move only known project-owned roots; never touch .venv or arbitrary files."""

    prepare_source_project(paths, language_code=language_code)
    candidates = (
        paths.result_project_path,
        project_artifact_dir(paths.result_project_path),
    )
    for source in candidates:
        if not source.exists() or source.is_symlink():
            continue
        if source == paths.result_project_path:
            try:
                payload = json.loads(source.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                payload = None
            if (
                isinstance(payload, dict)
                and payload.get("json_role") == RESULT_PROJECT_JSON_ROLE
            ):
                # An existing result already owns its runtime reports. Its
                # *_artifacts directory is not an unmigrated canonical source.
                # Validate the descriptor before leaving both owners in place.
                if resolve_result_project_source(source, payload) != paths.source_project_path:
                    raise ValueError("Result descriptor points to a different canonical project")
                return
            destination = paths.source_project_path
        else:
            destination = paths.source_root / source.name
        if destination.exists():
            raise FileExistsError(
                f"Both result and canonical source paths exist: {source} / {destination}"
            )
        source.replace(destination)


def rebuild_result_project(
    paths: ResultProjectPaths,
    *,
    source_files: Iterable[str | os.PathLike[str] | ResultSourceFile] = (),
    language_code: str,
) -> ResultBuildReceipt:
    """Publish declared outputs under the shared project mutation lock."""
    with result_project_lock(paths.result_root):
        return _rebuild_result_project_unlocked(
            paths, source_files=source_files, language_code=language_code,
        )


def _rebuild_result_project_unlocked(
    paths: ResultProjectPaths,
    *,
    source_files: Iterable[str | os.PathLike[str] | ResultSourceFile] = (),
    language_code: str,
) -> ResultBuildReceipt:
    """Publish outputs; the caller must hold result_project_lock(paths.result_root)."""

    from .project_job import check_cancelled

    check_cancelled()
    prepare_source_project(paths, language_code=language_code)
    if not paths.source_project_path.is_file():
        raise FileNotFoundError(paths.source_project_path)
    if paths.source_project_path.is_symlink():
        raise ValueError("Canonical source project must not be a symlink")

    managed_sources: dict[str, Path] = {}
    managed_names: list[str] = []
    source_hashes: dict[str, str] = {}
    for raw_path in source_files:
        candidate = raw_path.source if isinstance(raw_path, ResultSourceFile) else Path(raw_path)
        if _is_link(candidate):
            raise ValueError(f"Result source must not be a link: {candidate}")
        source = candidate.resolve()
        if not source.is_file():
            raise FileNotFoundError(f"Declared result source is unavailable: {source}")
        if not source.is_relative_to(paths.source_root):
            raise ValueError(f"Result source file is outside source root: {source}")
        from .cv_code_delivery import safe_delivery_path

        safe_delivery_path(paths.source_root, candidate.absolute().relative_to(paths.source_root).as_posix())
        name = raw_path.target_ref if isinstance(raw_path, ResultSourceFile) else source.name
        if not isinstance(raw_path, ResultSourceFile) and paths.source_root != source.parent:
            raise ValueError("Nested result sources require an explicit destination")
        if (
            name in _PROTECTED_ROOT_NAMES
            or name.startswith(".screph-result-txn-")
            or name == paths.result_project_path.name
        ):
            continue
        managed_names.append(name)
        if isinstance(raw_path, ResultSourceFile):
            if not _valid_digest(raw_path.expected_sha256):
                raise ValueError("Typed result sources require their exact declared SHA256")
            source_hashes[name] = raw_path.expected_sha256
        managed_sources[name] = source

    # Preserve every declared name: dict keys would conceal exact duplicates.
    _validate_managed_names(tuple(managed_names))

    descriptor = {
        "schema_version": RESULT_PROJECT_SCHEMA_VERSION,
        "json_role": RESULT_PROJECT_JSON_ROLE,
        "project_name": paths.result_project_path.stem,
        "source_project_ref": (
            PurePosixPath(SOURCE_PROJECT_DIR_NAME) / paths.source_project_path.name
        ).as_posix(),
    }
    _recover_result_transactions(paths.result_root)
    from .project_reading_documents import build_project_reading_documents

    source_bytes = paths.source_project_path.read_bytes()
    source_authority_sha256 = hashlib.sha256(source_bytes).hexdigest()
    source_payload = json.loads(source_bytes)
    descriptor["project_name"] = str(
        source_payload.get("project_info", {}).get("name")
        or paths.result_project_path.stem
    )
    generated_documents = build_project_reading_documents(
        paths, set(managed_sources) | {paths.result_project_path.name}
    )
    new_names = (
        set(managed_sources)
        | set(generated_documents)
        | {paths.result_project_path.name}
    )
    previous = _read_result_manifest(paths.result_root)
    old_outputs = previous.get("outputs", {})
    old_names = set(old_outputs)
    transaction = paths.result_root / f".screph-result-txn-{uuid.uuid4().hex[:8]}"
    staged = transaction / "staged"
    backup = transaction / "backup"
    staged.mkdir(parents=True)
    backup.mkdir(parents=True)
    try:
        for name, source in managed_sources.items():
            destination = _managed_target(staged, name, create_parent=True)
            shutil.copy2(source, destination)
            if name in source_hashes and _current_digest(destination) != source_hashes[name]:
                raise ValueError(f"Declared source changed before publication: {name}")
        for name, data in generated_documents.items():
            (staged / name).write_bytes(data)
        _atomic_write_json(staged / paths.result_project_path.name, descriptor)

        changes = []
        entries = {}
        outputs = {}
        for name in sorted(old_names | new_names):
            before = _current_digest(_managed_target(paths.result_root, name))
            after = _current_digest(_managed_target(staged, name))
            baseline = old_outputs.get(name, {}).get("generated_sha256")
            if before is not None and (baseline is None or before != baseline):
                changes.append(
                    ResultFileChange(
                        name,
                        "conflict",
                        "Existing file has no matching generated baseline; preserved",
                    )
                )
                if name in old_outputs:
                    outputs[name] = old_outputs[name]
                continue
            action = (
                "unchanged"
                if before == after
                else (
                    "delete"
                    if after is None
                    else "create"
                    if before is None
                    else "update"
                )
            )
            changes.append(
                ResultFileChange(
                    name,
                    action,
                    "Declared output compared with its generated baseline",
                )
            )
            if after is not None:
                outputs[name] = {
                    "owner": "selector.result_project",
                    "role": "descriptor"
                    if name == paths.result_project_path.name
                    else "generated_workspace",
                    "source_ref": ".screph/python-environment.json"
                    if name == "ENVIRONMENT.md"
                    else descriptor["source_project_ref"]
                    if name == paths.result_project_path.name
                    or name in generated_documents
                    else managed_sources[name].relative_to(paths.result_root).as_posix(),
                    "generated_sha256": after,
                    "regeneration_policy": "update_if_unmodified",
                }
            if action != "unchanged":
                entries[name] = {"before_sha256": before, "after_sha256": after}
        check_cancelled()
        journal = {
            "schema_version": RESULT_MANIFEST_VERSION,
            "transaction_id": transaction.name,
            "phase": "prepared",
            "files": entries,
        }
        from ide_interaction.codegen.workspace_entry import guard_codegen_workspace_writes

        with guard_codegen_workspace_writes(
            tuple(_managed_target(paths.result_root, name) for name in entries)
            + (paths.result_root / RESULT_PROJECT_MANIFEST,)
        ):
            # All destinations are checked while editor state is reserved.
            if _sha256(paths.source_project_path) != source_authority_sha256:
                raise ValueError("Canonical project changed during result publication")
            for name, entry in entries.items():
                target = _managed_target(paths.result_root, name)
                if _current_digest(target) != entry["before_sha256"]:
                    raise ValueError(f"Result changed during publication: {target}")
            _atomic_write_json(transaction / "transaction.json", journal)
            for name, entry in entries.items():
                target = _managed_target(paths.result_root, name, create_parent=True)
                if entry["before_sha256"] is not None:
                    target.replace(_managed_target(backup, name, create_parent=True))
                if entry["after_sha256"] is not None:
                    (staged / name).replace(target)
            _verify_transaction_files(paths.result_root, entries, "after_sha256")
            _atomic_write_json(
                paths.result_root / RESULT_PROJECT_MANIFEST,
                {
                    "schema_version": RESULT_MANIFEST_VERSION,
                    "transaction_id": transaction.name,
                    "source_project_ref": descriptor["source_project_ref"],
                    "outputs": outputs,
                    "source_sha256": source_authority_sha256,
                    "changes": [vars(change) for change in changes],
                },
            )
    except Exception:
        if (transaction / "transaction.json").exists():
            # Recovery owns cleanup. A failed rollback retains the journal
            # and the only surviving original bytes for a later retry.
            _recover_result_transactions(paths.result_root)
        else:
            _remove_transaction(paths.result_root, transaction)
        raise
    _remove_transaction(paths.result_root, transaction)
    return ResultBuildReceipt(tuple(changes))


def declared_result_source_files(paths: ResultProjectPaths) -> tuple[Path | ResultSourceFile, ...]:
    """Outputs declared by the current save strategies; never scan arbitrary files."""
    base: tuple[Path | ResultSourceFile, ...] = tuple(
        paths.source_root / name
        for name in ("main.py", "AGENT_INSTRUCTIONS.md")
        if (paths.source_root / name).exists()
    )
    main_source = paths.source_root / "main.py"
    source_map = paths.source_root / _GENERATED_MAIN_SOURCE_MAP_REF
    if main_source.is_file() and source_map.is_file():
        base = (*base, ResultSourceFile(
            source_map,
            _GENERATED_MAIN_SOURCE_MAP_REF,
            hashlib.sha256(source_map.read_bytes()).hexdigest(),
        ))
    from .cv_code_delivery import CV_DELIVERY_INDEX_NAME, load_cv_project_delivery
    from screen_selector.cv.delivery_contracts import project_cv_delivery_profile

    payload = json.loads(paths.source_project_path.read_bytes())
    index_path = paths.source_root / CV_DELIVERY_INDEX_NAME
    if not index_path.exists() and project_cv_delivery_profile(payload).mode == "parameters":
        return base
    delivery = load_cv_project_delivery(paths.source_project_path)
    from ros_integration.save_strategy import declared_saved_ros_files

    ros_files = declared_saved_ros_files(paths.source_project_path)
    return (*base, *ros_files, ResultSourceFile(delivery.index_path, CV_DELIVERY_INDEX_NAME, delivery.index_sha256), *(
        ResultSourceFile(item.source, item.target_ref, item.sha256) for item in delivery.files
    ))


def update_source_save_profile(paths: ResultProjectPaths, save_profile: dict, *, platform_target=None) -> None:
    from .current_project_lock import current_project_lock
    from .material_sidecar_transaction import recover_temporal_material

    with current_project_lock(paths.source_project_path):
        recover_temporal_material(paths.source_project_path)
        source = paths.source_project_path
        if source.is_symlink() or not source.is_file():
            raise FileNotFoundError(source)
        payload = json.loads(source.read_text(encoding="utf-8"))
        if (
            not isinstance(payload, dict)
            or str(payload.get("json_role") or "canonical_project")
            != "canonical_project"
        ):
            raise ValueError("Source project is not a canonical project object")
        payload["save_profile"] = dict(save_profile)
        if platform_target is not None:
            from mode_plugins.project_target import validate_target_state
            target = validate_target_state(platform_target)
            if target:
                payload["platform_target"] = target
            else:
                payload.pop("platform_target", None)
        _atomic_write_json(source, payload)


def _read_result_manifest(root: Path) -> dict:
    path = root / RESULT_PROJECT_MANIFEST
    if not path.exists():
        return {}
    _current_digest(path)
    with path.open("rb") as stream:
        raw = stream.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise ValueError("Result ownership manifest exceeds its byte limit")
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("Result manifest must contain an object")
    if payload.get("schema_version") != RESULT_MANIFEST_VERSION:
        raise ValueError(
            "Unsupported result ownership manifest; preserve existing files and explicitly rebuild ownership"
        )
    outputs = payload.get("outputs")
    if not isinstance(outputs, dict):
        raise ValueError("Result manifest must declare outputs")
    _validate_managed_names(outputs)
    for entry in outputs.values():
        if (
            not isinstance(entry, dict)
            or set(entry)
            != {
                "owner",
                "role",
                "source_ref",
                "generated_sha256",
                "regeneration_policy",
            }
            or not _valid_digest(entry.get("generated_sha256"))
        ):
            raise ValueError("Result output has no valid ownership record")
        if (
            entry["owner"] != "selector.result_project"
            or entry["regeneration_policy"] != "update_if_unmodified"
        ):
            raise ValueError("Unsupported result output owner or regeneration policy")
        _safe_relative_ref(entry["source_ref"], field="output.source_ref")
    return payload


def _recover_result_transactions(root: Path) -> None:
    for transaction in root.glob(".screph-result-txn-*"):
        if transaction.is_symlink() or not transaction.is_dir():
            raise ValueError(f"Unsafe result transaction path: {transaction}")
        journal_path = transaction / "transaction.json"
        if not journal_path.exists() and not _is_link(journal_path):
            backup = transaction / "backup"
            if backup.is_dir() and not _is_link(backup) and not any(backup.iterdir()):
                # No root mutation is allowed until the journal is published.
                _remove_transaction(root, transaction)
                continue
        if not journal_path.is_file() or journal_path.is_symlink():
            raise ValueError(f"Result transaction has no safe journal: {transaction}")
        journal = json.loads(journal_path.read_text(encoding="utf-8"))
        if (
            journal.get("schema_version") != RESULT_MANIFEST_VERSION
            or journal.get("transaction_id") != transaction.name
        ):
            raise ValueError(
                f"Unsupported result recovery journal; original files preserved: {transaction}"
            )
        entries = journal.get("files")
        if not isinstance(entries, dict):
            raise ValueError("Result recovery journal must declare files")
        _validate_managed_names(entries)
        for entry in entries.values():
            if (
                not isinstance(entry, dict)
                or set(entry) != {"before_sha256", "after_sha256"}
                or any(
                    value is not None and not _valid_digest(value)
                    for value in entry.values()
                )
            ):
                raise ValueError("Invalid result recovery hashes")
        if _read_result_manifest(root).get("transaction_id") == transaction.name:
            _verify_transaction_files(root, entries, "after_sha256")
            _remove_transaction(root, transaction)
            continue
        backup = transaction / "backup"
        if _is_link(backup) or not backup.is_dir():
            raise ValueError(f"Unsafe result transaction backup: {backup}")
        from ide_interaction.codegen.workspace_entry import guard_codegen_workspace_writes

        with guard_codegen_workspace_writes(tuple(_managed_target(root, name) for name in entries)):
            # Validate the whole operation before undoing any part of it.
            for name, entry in entries.items():
                current = _current_digest(_managed_target(root, name))
                original = _current_digest(_managed_target(backup, name))
                before, after = entry["before_sha256"], entry["after_sha256"]
                if current not in {None, before, after} or (
                    original is not None and original != before
                ):
                    raise ValueError(
                        f"Result recovery conflict; files and backup preserved: {root / name}"
                    )
                if before is not None and current != before and original != before:
                    raise ValueError(f"Result recovery missing original: {root / name}")
            for name, entry in entries.items():
                target = _managed_target(root, name, create_parent=True)
                if _current_digest(target) == entry["before_sha256"]:
                    continue
                if entry["before_sha256"] is None:
                    target.unlink(missing_ok=True)
                else:
                    _managed_target(backup, name).replace(target)
            _verify_transaction_files(root, entries, "before_sha256")
        _remove_transaction(root, transaction)


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _valid_digest(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(c in "0123456789abcdef" for c in value)
    )


def _current_digest(path: Path) -> str | None:
    if _is_link(path):
        raise ValueError(f"Refusing link-like result path: {path}")
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError(f"Refusing non-regular or hardlinked result file: {path}")
    return _sha256(path)


def _verify_transaction_files(root: Path, entries: dict, state: str) -> None:
    for name, entry in entries.items():
        if _current_digest(_managed_target(root, name)) != entry[state]:
            raise ValueError(f"Result transaction verification failed: {root / name}")


def _remove_transaction(root: Path, transaction: Path) -> None:
    if (
        _is_link(transaction)
        or transaction.resolve().parent != root.resolve()
        or not transaction.name.startswith(".screph-result-txn-")
    ):
        raise ValueError(f"Unsafe result transaction cleanup: {transaction}")
    for item in transaction.rglob("*"):
        if _is_link(item):
            raise ValueError(f"Unsafe result transaction member: {item}")
    shutil.rmtree(transaction)


def _validate_managed_names(names: Iterable[object]) -> None:
    seen = set()
    for value in names:
        name = str(value or "")
        parts = name.split("/")
        if (
            not name
            or name in {".", ".."}
            or name in _PROTECTED_ROOT_NAMES
            or name.startswith(".screph-result-txn-")
            or (len(parts) > 1 and parts[0] != "cv_methods"
                and not name.startswith(("src/screph_cv_node/", ".agents/skills/ros2-codegen/"))
                and name != _GENERATED_MAIN_SOURCE_MAP_REF)
            or len(parts) > 16
            or name == "cv_methods"
            or any(not part or part in {".", ".."}
                   or any(char in part for char in '<>:"\\|?*')
                   or any(ord(char) < 32 for char in part)
                   or part.endswith((".", " ")) or PureWindowsPath(part).is_reserved()
                   for part in parts)
            or name.casefold() in seen
            or any(name.casefold().startswith(prior + "/") or prior.startswith(name.casefold() + "/") for prior in seen)
        ):
            raise ValueError(f"Unsafe managed result path: {value!r}")
        seen.add(name.casefold())


def _managed_target(root: Path, name: str, *, create_parent: bool = False) -> Path:
    from .cv_code_delivery import safe_delivery_path

    _validate_managed_names((name,))
    target = safe_delivery_path(root, name)
    if create_parent:
        target.parent.mkdir(parents=True, exist_ok=True)
        target = safe_delivery_path(root, name)
    return target


def _safe_relative_ref(value: object, *, field: str) -> PurePosixPath:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty relative path")
    text = value.strip().replace("\\", "/")
    if ":" in text.split("/", 1)[0] or text.startswith("/") or "://" in text:
        raise ValueError(f"{field} must be a relative project path")
    ref = PurePosixPath(text)
    if any(part in {"", ".", ".."} for part in ref.parts):
        raise ValueError(f"{field} contains unsafe path components")
    return ref


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".w-{uuid.uuid4().hex[:8]}")
    try:
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
