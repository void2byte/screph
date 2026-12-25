"""Pinned directory operations for project-local mutation boundaries.

On POSIX, every descendant is opened without following links and mutations use
``dir_fd`` relative syscalls.  On Windows, every directory in the chain is
opened as the reparse point itself and kept open without delete sharing, which
prevents rename/junction substitution while path-based child operations run.
"""

from __future__ import annotations

import os
from pathlib import Path
import stat
import time
from types import TracebackType


class PinnedDirectoryError(RuntimeError):
    """A directory chain is unavailable, link-like, or changed identity."""


class PinnedDirectoryNotFoundError(PinnedDirectoryError):
    """A directory component did not exist while opening a pinned chain."""


class PinnedDirectoryCaseCollisionError(PinnedDirectoryError):
    """A portable path component collides under case-insensitive semantics."""


def _validate_name(value: object) -> str:
    if (
        type(value) is not str
        or not value
        or value in {".", ".."}
        or "/" in value
        or "\\" in value
    ):
        raise ValueError("pinned directory child must be one exact path segment")
    return value


def _windows_extended_path(path: Path) -> str:
    """Return an absolute Win32 namespace path without changing its identity."""

    value = str(path.absolute())
    if value.startswith("\\\\?\\"):
        return value
    if value.startswith("\\\\"):
        return "\\\\?\\UNC\\" + value[2:]
    return "\\\\?\\" + value


def _is_link_like(path: Path) -> bool:
    if os.name == "nt":
        try:
            item = os.stat(_windows_extended_path(path), follow_symlinks=False)
        except OSError:
            return False
        return bool(
            stat.S_ISLNK(item.st_mode)
            or int(getattr(item, "st_file_attributes", 0))
            & _FILE_ATTRIBUTE_REPARSE_POINT
        )
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction is not None and is_junction())


def _casefold_collision(names: tuple[str, ...], requested: str) -> bool:
    matches = tuple(name for name in names if name.casefold() == requested.casefold())
    return bool(matches and matches != (requested,))


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _GENERIC_READ = 0x80000000
    _FILE_SHARE_READ = 0x00000001
    _FILE_SHARE_WRITE = 0x00000002
    _OPEN_EXISTING = 3
    _FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
    _FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
    _FILE_ATTRIBUTE_DIRECTORY = 0x00000010
    _FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
    _INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class _ByHandleFileInformation(ctypes.Structure):
        _fields_ = (
            ("dwFileAttributes", wintypes.DWORD),
            ("ftCreationTime", wintypes.FILETIME),
            ("ftLastAccessTime", wintypes.FILETIME),
            ("ftLastWriteTime", wintypes.FILETIME),
            ("dwVolumeSerialNumber", wintypes.DWORD),
            ("nFileSizeHigh", wintypes.DWORD),
            ("nFileSizeLow", wintypes.DWORD),
            ("nNumberOfLinks", wintypes.DWORD),
            ("nFileIndexHigh", wintypes.DWORD),
            ("nFileIndexLow", wintypes.DWORD),
        )

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _create_file = _kernel32.CreateFileW
    _create_file.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    _create_file.restype = wintypes.HANDLE
    _close_handle = _kernel32.CloseHandle
    _close_handle.argtypes = (wintypes.HANDLE,)
    _close_handle.restype = wintypes.BOOL
    _get_file_information = _kernel32.GetFileInformationByHandle
    _get_file_information.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(_ByHandleFileInformation),
    )
    _get_file_information.restype = wintypes.BOOL


def _open_windows_directory(path: Path) -> tuple[object, tuple[int, int]]:
    handle = _create_file(
        _windows_extended_path(path),
        _GENERIC_READ,
        _FILE_SHARE_READ | _FILE_SHARE_WRITE,
        None,
        _OPEN_EXISTING,
        _FILE_FLAG_BACKUP_SEMANTICS | _FILE_FLAG_OPEN_REPARSE_POINT,
        None,
    )
    if handle == _INVALID_HANDLE_VALUE:
        error = ctypes.get_last_error()
        error_type = (
            PinnedDirectoryNotFoundError if error in {2, 3} else PinnedDirectoryError
        )
        raise error_type(f"cannot pin directory: {path}") from OSError(
            error,
            os.strerror(error),
            str(path),
        )
    information = _ByHandleFileInformation()
    if not _get_file_information(handle, ctypes.byref(information)):
        error = ctypes.get_last_error()
        _close_handle(handle)
        raise PinnedDirectoryError(f"cannot inspect pinned directory: {path}") from OSError(
            error,
            os.strerror(error),
            str(path),
        )
    attributes = int(information.dwFileAttributes)
    if not attributes & _FILE_ATTRIBUTE_DIRECTORY or attributes & _FILE_ATTRIBUTE_REPARSE_POINT:
        _close_handle(handle)
        raise PinnedDirectoryError(f"directory is link-like or not a directory: {path}")
    identity = (
        int(information.dwVolumeSerialNumber),
        (int(information.nFileIndexHigh) << 32) | int(information.nFileIndexLow),
    )
    return handle, identity


class PinnedDirectory:
    """Hold one real directory chain stable for the duration of an operation."""

    def __init__(
        self,
        root: str | os.PathLike[str],
        relative_parts: tuple[str, ...] = (),
        *,
        create: bool = False,
    ) -> None:
        root_path = Path(root).expanduser()
        if not root_path.is_absolute():
            raise ValueError("pinned directory root must be absolute")
        self.root = root_path.absolute()
        self.relative_parts = tuple(_validate_name(part) for part in relative_parts)
        self.create = bool(create)
        self.path = self.root.joinpath(*self.relative_parts)
        self._handles: list[object] = []
        self._identities: list[tuple[int, int]] = []
        self._paths: list[Path] = []

    @property
    def is_open(self) -> bool:
        return bool(self._handles)

    @property
    def directory_fd(self) -> int:
        if not self._handles or os.name == "nt":
            raise PinnedDirectoryError("POSIX directory fd is unavailable")
        return int(self._handles[-1])

    def _open_posix_child(self, parent_fd: int | None, path: Path, name: str | None) -> int:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            if parent_fd is None:
                return os.open(path, flags)
            assert name is not None
            return os.open(name, flags, dir_fd=parent_fd)
        except FileNotFoundError as exc:
            raise PinnedDirectoryNotFoundError(
                f"directory component does not exist: {path}"
            ) from exc
        except OSError as exc:
            raise PinnedDirectoryError(f"cannot pin real directory: {path}") from exc

    def __enter__(self) -> "PinnedDirectory":
        if self._handles:
            raise PinnedDirectoryError("pinned directory is already open")
        current = self.root
        try:
            if os.name == "nt":
                handle, identity = _open_windows_directory(current)
                self._handles.append(handle)
                self._identities.append(identity)
                self._paths.append(current)
                for part in self.relative_parts:
                    names = tuple(os.listdir(_windows_extended_path(current)))
                    if _casefold_collision(names, part):
                        raise PinnedDirectoryCaseCollisionError(
                            f"directory component collides case-insensitively: {part!r}"
                        )
                    child = current / part
                    if self.create:
                        try:
                            os.mkdir(_windows_extended_path(child))
                        except FileExistsError:
                            pass
                    handle, identity = _open_windows_directory(child)
                    self._handles.append(handle)
                    self._identities.append(identity)
                    self._paths.append(child)
                    current = child
            else:
                descriptor = self._open_posix_child(None, current, None)
                opened = os.fstat(descriptor)
                if not stat.S_ISDIR(opened.st_mode):
                    os.close(descriptor)
                    raise PinnedDirectoryError(f"pinned root is not a directory: {current}")
                self._handles.append(descriptor)
                self._identities.append((int(opened.st_dev), int(opened.st_ino)))
                self._paths.append(current)
                for part in self.relative_parts:
                    parent_fd = int(self._handles[-1])
                    names = tuple(os.listdir(parent_fd))
                    if _casefold_collision(names, part):
                        raise PinnedDirectoryCaseCollisionError(
                            f"directory component collides case-insensitively: {part!r}"
                        )
                    child = current / part
                    if self.create:
                        try:
                            os.mkdir(part, mode=0o700, dir_fd=parent_fd)
                        except FileExistsError:
                            pass
                    descriptor = self._open_posix_child(parent_fd, child, part)
                    opened = os.fstat(descriptor)
                    if not stat.S_ISDIR(opened.st_mode):
                        os.close(descriptor)
                        raise PinnedDirectoryError(f"pinned path is not a directory: {child}")
                    self._handles.append(descriptor)
                    self._identities.append((int(opened.st_dev), int(opened.st_ino)))
                    self._paths.append(child)
                    current = child
            self.assert_unchanged()
            return self
        except BaseException:
            self.close()
            raise

    def assert_casefold_unambiguous(self) -> None:
        """Recheck directory names when a pinned path is reused by a batch."""
        if not self._handles:
            raise PinnedDirectoryError("pinned directory is not open")
        for index, part in enumerate(self.relative_parts):
            parent = (_windows_extended_path(self._paths[index])
                      if os.name == "nt" else int(self._handles[index]))
            if _casefold_collision(tuple(os.listdir(parent)), part):
                raise PinnedDirectoryCaseCollisionError(
                    f"directory component collides case-insensitively: {part!r}"
                )

    def assert_unchanged(self) -> None:
        if not self._handles:
            raise PinnedDirectoryError("pinned directory is not open")
        for index, (path, expected) in enumerate(zip(self._paths, self._identities)):
            if _is_link_like(path):
                raise PinnedDirectoryError(f"pinned directory became link-like: {path}")
            try:
                if os.name == "nt":
                    verification, actual = _open_windows_directory(path)
                    _close_handle(verification)
                else:
                    current = path.stat(follow_symlinks=False)
                    actual = (int(current.st_dev), int(current.st_ino))
                    opened = os.fstat(int(self._handles[index]))
                    if actual != (int(opened.st_dev), int(opened.st_ino)):
                        raise PinnedDirectoryError(f"pinned directory identity changed: {path}")
            except OSError as exc:
                raise PinnedDirectoryError(f"pinned directory is unavailable: {path}") from exc
            if actual != expected:
                raise PinnedDirectoryError(f"pinned directory identity changed: {path}")

    def child_path(self, name: str) -> Path:
        return self.path / _validate_name(name)

    def list_names(self) -> tuple[str, ...]:
        if os.name == "nt":
            return tuple(os.listdir(_windows_extended_path(self.path)))
        return tuple(os.listdir(self.directory_fd))

    def stat_child(self, name: str) -> os.stat_result | None:
        child = _validate_name(name)
        try:
            if os.name == "nt":
                result = os.stat(
                    _windows_extended_path(self.child_path(child)),
                    follow_symlinks=False,
                )
            else:
                result = os.stat(child, dir_fd=self.directory_fd, follow_symlinks=False)
        except FileNotFoundError:
            return None
        return result

    def open_file(self, name: str, flags: int, mode: int = 0o600) -> int:
        child = _validate_name(name)
        if os.name != "nt":
            flags |= getattr(os, "O_NOFOLLOW", 0)
            return os.open(child, flags, mode, dir_fd=self.directory_fd)
        child_path = self.child_path(child)
        descriptor = os.open(_windows_extended_path(child_path), flags, mode)
        try:
            opened = os.fstat(descriptor)
            lexical = os.stat(
                _windows_extended_path(child_path),
                follow_symlinks=False,
            )
            if (
                not stat.S_ISREG(opened.st_mode)
                or not stat.S_ISREG(lexical.st_mode)
                or _is_link_like(child_path)
                or (int(opened.st_dev), int(opened.st_ino))
                != (int(lexical.st_dev), int(lexical.st_ino))
            ):
                raise PinnedDirectoryError(
                    f"file is link-like or changed while opening: {self.child_path(child)}"
                )
            return descriptor
        except BaseException:
            os.close(descriptor)
            raise

    def link_from(
        self,
        source: "PinnedDirectory",
        source_name: str,
        target_name: str,
        *,
        verify: bool = True,
    ) -> None:
        """Link a child of ``source`` here without replacing an existing name.

        ``verify=False`` skips re-opening both chains; only a caller that keeps
        them pinned for its whole operation and verifies them at its end may
        pass it (see ``project_core.storage_import``).
        """
        source_child = _validate_name(source_name)
        target_child = _validate_name(target_name)
        if verify:
            self.assert_unchanged()
            source.assert_unchanged()
        if os.name == "nt":
            os.link(
                _windows_extended_path(source.child_path(source_child)),
                _windows_extended_path(self.child_path(target_child)),
            )
        else:
            os.link(
                source_child,
                target_child,
                src_dir_fd=source.directory_fd,
                dst_dir_fd=self.directory_fd,
                follow_symlinks=False,
            )

    def publish_new_file(self, source_name: str, target_name: str) -> None:
        """Publish a staged sibling without replacing an existing destination."""
        source_child, target_child = _validate_name(source_name), _validate_name(target_name)
        self.assert_unchanged()
        if os.name == "nt":
            # Windows rename is atomic and refuses an existing destination.
            # A hard link exposes the inode before its temporary name can be
            # removed; another opener can deny deletion of that temporary name.
            os.rename(_windows_extended_path(self.child_path(source_child)),
                      _windows_extended_path(self.child_path(target_child)))
        else:
            self.link_from(self, source_child, target_child)
            self.unlink(source_child)

    def replace_from(self, source: "PinnedDirectory", source_name: str, target_name: str) -> None:
        source_child = _validate_name(source_name)
        target_child = _validate_name(target_name)
        self.assert_unchanged()
        source.assert_unchanged()
        if os.name == "nt":
            source_path = _windows_extended_path(source.child_path(source_child))
            target_path = _windows_extended_path(self.child_path(target_child))
            # Windows readers (including filesystem scanners) can briefly deny
            # delete sharing. Keep the atomic replace and pinned directories;
            # never unlink the destination or retry against a changed file.
            def identity(directory: "PinnedDirectory", name: str):
                item = directory.stat_child(name)
                return None if item is None else (
                    item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns,
                )

            source_identity = identity(source, source_child)
            target_identity = identity(self, target_child)
            for attempt in range(11):
                try:
                    os.replace(source_path, target_path)
                    break
                except PermissionError as exc:
                    if getattr(exc, "winerror", None) not in (5, 32) or attempt == 10:
                        raise
                    time.sleep(0.02)
                    self.assert_unchanged()
                    source.assert_unchanged()
                    if (
                        identity(source, source_child) != source_identity
                        or identity(self, target_child) != target_identity
                    ):
                        raise PinnedDirectoryError(
                            "file changed while waiting for atomic replacement"
                        ) from exc
        else:
            os.replace(
                source_child,
                target_child,
                src_dir_fd=source.directory_fd,
                dst_dir_fd=self.directory_fd,
            )

    def unlink(self, name: str, *, missing_ok: bool = False) -> None:
        child = _validate_name(name)
        try:
            if os.name == "nt":
                os.unlink(_windows_extended_path(self.child_path(child)))
            else:
                os.unlink(child, dir_fd=self.directory_fd)
        except FileNotFoundError:
            if not missing_ok:
                raise

    def fsync(self) -> None:
        if os.name != "nt":
            os.fsync(self.directory_fd)

    def close(self) -> None:
        while self._handles:
            handle = self._handles.pop()
            if os.name == "nt":
                _close_handle(handle)
            else:
                os.close(int(handle))
        self._identities.clear()
        self._paths.clear()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


__all__ = [
    "PinnedDirectory",
    "PinnedDirectoryCaseCollisionError",
    "PinnedDirectoryError",
    "PinnedDirectoryNotFoundError",
]
