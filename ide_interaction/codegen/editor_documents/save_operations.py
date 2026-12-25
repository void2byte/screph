"""Disk side of an acknowledged editor save; contains no Qt or live models."""

from dataclasses import dataclass
from pathlib import Path
import stat

from .file_io import EditorFilePublicationError, atomic_write_editor_file, read_editor_file
from .document_store import DocumentConflictError
from .models import DocumentSnapshot
from .write_guards import editor_write_guard


@dataclass(frozen=True)
class DocumentSavePlan:
    snapshot: DocumentSnapshot
    target: Path
    target_identity: tuple[int, int, int, int] | None


def document_file_identity(path: Path) -> tuple[int, int, int, int] | None:
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise DocumentConflictError("The save destination is not a regular file.")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


@dataclass(frozen=True)
class DocumentReadPlan:
    snapshot: DocumentSnapshot
    target: Path


@dataclass(frozen=True)
class DocumentIoResult:
    plan: DocumentSavePlan | DocumentReadPlan
    text: str
    cleanup_error: str = ""


def perform_document_io(plan, *, reservation, should_stop=lambda: False):
    if isinstance(plan, DocumentReadPlan):
        with editor_write_guard(plan.target, reservation=reservation):
            return DocumentIoResult(plan, read_editor_file(plan.target))
    try:
        write_document(plan, reservation=reservation, should_stop=should_stop)
    except EditorFilePublicationError as exc:
        if exc.target != plan.target:
            raise
        return DocumentIoResult(plan, plan.snapshot.current_text, cleanup_error=exc.cleanup_error)
    return DocumentIoResult(plan, plan.snapshot.current_text)


def write_document(
    plan: DocumentSavePlan, *, reservation: str, should_stop=lambda: False
) -> None:
    def check_publication():
        if should_stop():
            raise RuntimeError("Document operation cancelled before saving this file.")
        if document_file_identity(plan.target) != plan.target_identity:
            raise DocumentConflictError(
                "The destination changed after the save request. Retry after reviewing it."
            )

    with editor_write_guard(plan.target, reservation=reservation) as dirty:
        check_publication()
        same_file = bool(
            plan.snapshot.file_path and Path(plan.snapshot.file_path) == plan.target
        )
        if not same_file and dirty:
            raise DocumentConflictError(
                "The destination has unsaved changes in another editor window."
            )
        if same_file:
            if (
                plan.target.exists()
                and read_editor_file(plan.target) != plan.snapshot.saved_text
            ):
                raise DocumentConflictError(
                    "The file changed on disk. Reload or save the document to another path."
                )
        atomic_write_editor_file(
            plan.target,
            plan.snapshot.current_text,
            reservation=reservation,
            exclusive=plan.target_identity is None,
            before_publish=check_publication,
        )
