"""Admission for one managed Python destination, separate from its base Python."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import stat

from .install_process import InstallProcessError


def _absolute(value):
    path = Path(value).expanduser()
    if not value or not path.is_absolute():
        raise InstallProcessError('install_destination_invalid')
    return path


def _anchor(path):
    while not path.exists():
        path = path.parent
    identity = path.stat()
    if not stat.S_ISDIR(identity.st_mode):
        raise InstallProcessError('install_destination_invalid')
    return path, identity.st_dev, identity.st_ino


@dataclass(frozen=True)
class ManagedPythonInstallDestination:
    executable: Path
    root: Path
    runtime_root: Path
    declared_paths: tuple[Path, ...]
    anchors: tuple[tuple[Path, int, int], ...]

    @classmethod
    def admit(cls, *, runtime_root, target_path, state, default_local_path):
        if state.selected_source != 'local' or not state.enabled:
            raise InstallProcessError('install_destination_not_managed')
        declared = tuple(_absolute(value) for value in (
            target_path, state.path, state.local_path or default_local_path))
        executable = declared[0].resolve(strict=False)
        if any(path.resolve(strict=False) != executable for path in declared):
            raise InstallProcessError('install_destination_mismatch')
        if executable.name.lower() != 'python.exe' or executable.parent.name.lower() != 'scripts':
            raise InstallProcessError('install_destination_invalid')
        root = executable.parent.parent
        runtime_root = _absolute(runtime_root).resolve(strict=False)
        if root == runtime_root or not root.is_relative_to(runtime_root):
            raise InstallProcessError('install_destination_outside_runtime')
        result = cls(executable, root, runtime_root, declared,
                     tuple(set((_anchor(runtime_root), _anchor(root)))))
        result.revalidate()
        return result

    def revalidate(self):
        if (self.runtime_root.resolve(strict=False) != self.runtime_root
                or any(path.resolve(strict=False) != self.executable for path in self.declared_paths)):
            raise InstallProcessError('install_destination_changed')
        try:
            for path, device, inode in self.anchors:
                identity = path.stat()
                if not stat.S_ISDIR(identity.st_mode) or (identity.st_dev, identity.st_ino) != (device, inode):
                    raise InstallProcessError('install_destination_changed')
        except OSError as exc:
            raise InstallProcessError('install_destination_changed') from exc
