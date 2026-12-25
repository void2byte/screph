"""Bounded structural file operations for the Screph Code workspace.

Text edits retain their document/Builder owners. This owner changes names and
directory entries, never recursively deletes data or overwrites a destination.
"""

from __future__ import annotations

import ctypes
import os
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from uuid import uuid4

from .write_guards import (
    EditorFileOperationError, assert_file_operation, release_file_operation,
    reserve_file_operation,
)


@dataclass(frozen=True)
class FileOperationPlan:
    operation_id: str
    operation: str
    root: Path
    source: Path
    destination: Path | None
    is_directory: bool
    identities: tuple[tuple[Path, tuple[int, int, int]], ...]

    @property
    def affected_paths(self) -> tuple[Path, ...]:
        if self.operation in {"create_file", "create_folder"}:
            return (self.destination,)
        return (self.source,) + ((self.destination,) if self.destination else ())


@dataclass(frozen=True)
class FileOperationResult:
    plan: FileOperationPlan
    success: bool
    code: str = ""
    error: str = ""
    recovery_path: str = ""

    def as_receipt(self) -> dict[str, object]:
        return {
            "operation_id": self.plan.operation_id,
            "operation": self.plan.operation,
            "root": str(self.plan.root),
            "source": str(self.plan.source),
            "destination": str(self.plan.destination or ""),
            "is_directory": self.plan.is_directory,
            "success": self.success,
            "code": self.code,
            "error": self.error,
            "recovery": "system_trash" if self.success and self.plan.operation == "trash" else "",
            "recovery_path": self.recovery_path,
        }


def validate_entry_name(name: str) -> str:
    """A single portable filename, never a relative path or Windows device/ADS."""
    if (
        not isinstance(name, str) or not name.strip() or name in {".", ".."}
        or any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF or char in '<>:"/\\|?*' for char in name)
        or name.endswith((".", " "))
        or len(name.encode("utf-16-le", errors="surrogatepass")) > 510
        or re.match(r"^(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", name, re.I)
    ):
        raise EditorFileOperationError("invalid_name", "Enter a single file or folder name without path separators or reserved characters.")
    return name


def _identity(path: Path) -> tuple[int, int, int]:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise EditorFileOperationError("linked_path", "File operations do not follow symbolic links or junctions.")
    if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
        raise EditorFileOperationError("unsupported_entry", "Only regular files and directories are supported.")
    return (info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode))


def _rename_no_replace(source: Path, destination: Path) -> None:
    # Windows rename fails if the destination exists. POSIX rename does not;
    # request the native exclusive primitive instead of check-then-overwrite.
    if os.name == "nt":
        os.rename(source, destination)
        return
    library = ctypes.CDLL(None, use_errno=True)
    if sys.platform.startswith("linux"):
        function = getattr(library, "renameat2", None)
        if function is None:
            raise EditorFileOperationError("unsupported_rename", "Exclusive rename is unavailable on this system.")
        function.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        function.restype = ctypes.c_int
        result = function(-100, os.fsencode(source), -100, os.fsencode(destination), 1)
    else:
        raise EditorFileOperationError("unsupported_rename", "Exclusive rename is supported on Windows and Linux.")
    if result != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(destination))


class WorkspaceFileOperations:
    def capture(self, root: Path, source: Path) -> tuple[tuple[Path, tuple[int, int, int]], ...]:
        root, source = Path(os.path.abspath(root)), Path(os.path.abspath(source))
        try:
            source.relative_to(root)
        except ValueError as exc:
            raise EditorFileOperationError("outside_root", "The selected path is outside the explorer root.") from exc
        return tuple((path, _identity(path)) for path in list(reversed(source.parents)) + [source])

    def prepare(self, root: Path, operation: str, source: Path, *, name: str = "", captured=None) -> FileOperationPlan:
        if operation not in {"create_file", "create_folder", "rename", "trash"}:
            raise EditorFileOperationError("unsupported_operation", "Unsupported file operation.")
        root = Path(os.path.abspath(root))
        source = Path(os.path.abspath(source))
        try:
            source.relative_to(root)
        except ValueError as exc:
            raise EditorFileOperationError("outside_root", "The selected path is outside the explorer root.") from exc
        if operation in {"rename", "trash"} and source == root:
            raise EditorFileOperationError("root_protected", "The explorer root cannot be renamed or deleted.")
        # Check every ancestor, including those above root: an alias must not
        # silently redirect this request between preparation and execution.
        identities = self.capture(root, source)
        if captured is not None and identities != captured:
            raise EditorFileOperationError("stale_path", "The selected file changed while the dialog was open.")
        is_directory = identities[-1][1][2] == stat.S_IFDIR
        if operation in {"create_file", "create_folder"}:
            base = source if is_directory else source.parent
            destination = base / validate_entry_name(name)
        elif operation == "rename":
            destination = source.with_name(validate_entry_name(name))
            if str(destination) == str(source):
                raise EditorFileOperationError("same_name", "The name has not changed.")
        else:
            destination = None
        if destination is not None:
            case_only = operation == "rename" and os.name == "nt" and destination == source
            if os.path.lexists(destination) and not case_only:
                raise EditorFileOperationError("destination_exists", "An entry with this name already exists.")
        if operation in {"create_file", "create_folder"}:
            is_directory = operation == "create_folder"
        return FileOperationPlan(uuid4().hex, operation, root, source, destination, is_directory, identities)

    def execute(
        self, plan: FileOperationPlan, *, move_to_trash: Callable[[Path], str],
        should_stop: Callable[[], bool] = lambda: False,
        reservation: str | None = None,
    ) -> FileOperationResult:
        owns_reservation = reservation is None
        try:
            if owns_reservation:
                reservation = reserve_file_operation(plan.affected_paths, reject_dirty=plan.operation != "rename")
            assert_file_operation(reservation, plan.affected_paths)
            for path, expected in plan.identities:
                if _identity(path) != expected:
                    raise EditorFileOperationError("stale_path", "The selected file or one of its parent directories has been replaced.")
            if should_stop():
                return FileOperationResult(plan, False, "cancelled")
            if plan.operation == "create_file":
                with plan.destination.open("xb"):
                    pass
            elif plan.operation == "create_folder":
                plan.destination.mkdir()
            elif plan.operation == "rename":
                _rename_no_replace(plan.source, plan.destination)
            elif plan.operation == "trash":
                recovery_path = move_to_trash(plan.source)
                return FileOperationResult(plan, True, recovery_path=recovery_path)
            else:
                raise EditorFileOperationError("unsupported_operation", "Unsupported file operation.")
            return FileOperationResult(plan, True)
        except EditorFileOperationError as exc:
            return FileOperationResult(plan, False, exc.code, str(exc))
        except FileExistsError as exc:
            return FileOperationResult(plan, False, "destination_exists", str(exc))
        except OSError as exc:
            return FileOperationResult(plan, False, "io_error", str(exc))
        finally:
            if owns_reservation and reservation is not None:
                release_file_operation(reservation)
