"""A personal extension that arrived inside a signed change.

It gets the same manifest and contribution checks as a connected folder, but its modules run
from the verified bytes in memory: nothing is written to disk, nothing is read from it, and a
module that the signed file does not list cannot be imported. It is switched only together with
its change.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib.abc import ExecutionLoader, MetaPathFinder
from importlib.machinery import ModuleSpec
from importlib.util import decode_source

from .manifest import MANIFEST_NAME, PluginManifest, parse_manifest


@dataclass(frozen=True)
class DeliveredManifest(PluginManifest):
    files: dict[str, bytes]
    change_id: str
    number: int  # of the request that the change answers


def _module_file(files: dict[str, bytes], name: str) -> tuple[str, bool] | None:
    path = name.replace(".", "/")
    return next(((file, package) for file, package in ((path + "/__init__.py", True), (path + ".py", False))
                 if file in files), None)


def read_delivered(change) -> DeliveredManifest:
    """Read the extension of a verified change; importing starts later, when a host asks."""
    extension = change.extension
    manifest = parse_manifest(extension.files[MANIFEST_NAME])
    if manifest.id != extension.id:
        raise ValueError("plugin_identity_mismatch")
    for entry_point in manifest.entry_points.values():
        if _module_file(extension.files, entry_point.partition(":")[0]) is None:
            raise ValueError("plugin_entry_point_missing")
    return DeliveredManifest(**vars(manifest), files=dict(extension.files), change_id=change.id,
                             number=change.request_number)


def applied_extensions() -> tuple:
    """The changes of this start that carry an extension."""
    from runtime.program_changes.startup import current

    return tuple(change for change in current().applied.values() if change.extension is not None)


class _MemoryLoader(ExecutionLoader):
    def __init__(self, source: bytes, origin: str, package: bool) -> None:
        self._source, self._origin, self._package = source, origin, package

    def is_package(self, _fullname: str) -> bool:
        return self._package

    def get_filename(self, _fullname: str) -> str:
        return self._origin

    def get_source(self, _fullname: str) -> str:
        return decode_source(self._source)


class MemoryFinder(MetaPathFinder):
    """Answers only for the private namespace of one extension and only from its signed files."""

    def __init__(self, namespace: str, manifest: DeliveredManifest) -> None:
        self._prefix, self._manifest = namespace + ".", manifest

    def find_spec(self, fullname: str, path=None, target=None) -> ModuleSpec | None:
        if not fullname.startswith(self._prefix):
            return None
        name, files = fullname.removeprefix(self._prefix), self._manifest.files
        found = _module_file(files, name)
        if found is not None:
            file, package = found
            origin = f"<change {self._manifest.number}>/{self._manifest.id}/{file}"
            return ModuleSpec(fullname, _MemoryLoader(files[file], origin, package), origin=origin,
                              is_package=package)
        if any(file.startswith(name.replace(".", "/") + "/") for file in files):
            return ModuleSpec(fullname, None, is_package=True)  # a folder without __init__.py
        raise ModuleNotFoundError(f"No module named {fullname!r}", name=fullname)
