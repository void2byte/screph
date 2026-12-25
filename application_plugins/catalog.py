"""Trusted local contributions. No discovery/import occurs until a host loads.

They come from the folders that the person connected and from the applied signed changes.
This isolates Python module names, not effects: connected local Python is trusted
code. External roots are an explicit packaging boundary, never sys.path entries.
"""
from __future__ import annotations
from functools import lru_cache
from hashlib import sha256
import importlib
import importlib.abc
import importlib.machinery
import importlib.util
from pathlib import Path
import sys
from threading import RLock
from types import ModuleType
from typing import TYPE_CHECKING

from .api import PluginContribution
from .delivered import DeliveredManifest, MemoryFinder, applied_extensions, read_delivered
from .manifest import read_manifest
from .preferences import list_connections

if TYPE_CHECKING:
    from mode_plugins.api import PluginSpec

_lock = RLock()
_errors: dict[str, str] = {}


class _ConfinedFinder(importlib.abc.MetaPathFinder):
    def __init__(self, namespace, root):
        self.namespace, self.root = namespace, root

    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith(self.namespace + "."):
            return None
        spec = importlib.machinery.PathFinder.find_spec(fullname, path)
        if spec is None:
            raise ModuleNotFoundError(fullname)
        candidates = list(spec.submodule_search_locations or ())
        if spec.origin and spec.origin not in {"namespace", "built-in", "frozen"}:
            candidates.append(spec.origin)
        for name in candidates:
            source = Path(name)
            if not source.resolve().is_relative_to(self.root):
                raise ImportError("plugin_import_outside_root")
            for part in (source, *source.parents):
                if part == self.root:
                    break
                if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
                    raise ImportError("plugin_import_symlink")
        return spec


@lru_cache(maxsize=1)
def _snapshot():
    manifests = []
    try:
        connections = list_connections()
    except Exception as exc:
        _errors["settings"] = f"{type(exc).__name__}: {exc}"
        connections = ()
    for item in connections:
        if not item["enabled"]:
            continue
        try:
            manifest = read_manifest(item["path"])
            if manifest.id != item["id"] or manifest.sha256 != item["manifest_sha256"]:
                raise ValueError("plugin_manifest_changed_reconnect_required")
            manifests.append(manifest)
        except Exception as exc:
            _errors[item["path"]] = f"{type(exc).__name__}: {exc}"
    for change in applied_extensions():
        try:
            manifests.append(read_delivered(change))
        except Exception as exc:
            _errors[change.extension.id] = f"{type(exc).__name__}: {exc}"
    # Fail both sides of a duplicate, never select an arbitrary winner.
    duplicates = {item.id for item in manifests if sum(other.id == item.id for other in manifests) > 1}
    for identity in duplicates:
        _errors[identity] = "plugin_identity_duplicate"
    return tuple(item for item in manifests if item.id not in duplicates)


def _freeze_preferences_snapshot():
    """A first connection also freezes pre-edit admission until next process."""
    with _lock:
        _snapshot()


def _factory(manifest, entry_point):
    delivered = isinstance(manifest, DeliveredManifest)
    source = f"change:{manifest.change_id}" if delivered else str(manifest.root)
    namespace = "application_plugins._personal_" + sha256(source.encode()).hexdigest()[:24]
    if namespace not in sys.modules:
        package = ModuleType(namespace)
        package.__path__ = [] if delivered else [str(manifest.root)]
        package.__package__ = namespace
        package.__spec__ = importlib.machinery.ModuleSpec(namespace, loader=None, is_package=True)
        package.__spec__.submodule_search_locations = package.__path__
        sys.modules[namespace] = package
        sys.meta_path.insert(0, MemoryFinder(namespace, manifest) if delivered
                             else _ConfinedFinder(namespace, manifest.root))
    module, name = entry_point.split(":")
    factory = getattr(importlib.import_module(namespace + "." + module), name)
    if not callable(factory):
        raise TypeError("plugin_factory_not_callable")
    return factory()


@lru_cache(maxsize=4)
def _load(host_kind):
    result = []
    for manifest in _snapshot():
        if host_kind not in manifest.entry_points:
            continue
        try:
            contribution = _factory(manifest, manifest.entry_points[host_kind])
            if host_kind == "mode":
                from mode_plugins.api import PluginSpec
                expected = PluginSpec
            else:
                expected = PluginContribution
            if not isinstance(contribution, expected) or contribution.id != manifest.id or contribution.api_version != 1:
                raise ValueError("plugin_factory_descriptor_mismatch")
            result.append(contribution)
        except Exception as exc:
            _errors[manifest.id + ":" + host_kind] = f"{type(exc).__name__}: {exc}"
    return tuple(result)


def load_contributions(host_kind: str) -> list[PluginContribution]:
    if host_kind not in {"code", "application", "workspace"}:
        raise ValueError("plugin_host_kind_invalid")
    with _lock:
        return list(_load(host_kind))


def load_mode_plugins() -> tuple[list[PluginSpec], dict[str, str]]:
    with _lock:
        return list(_load("mode")), diagnostics()


def diagnostics() -> dict[str, str]:
    with _lock:
        return dict(_errors)


__all__ = ["load_contributions", "load_mode_plugins", "diagnostics"]
