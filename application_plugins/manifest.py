"""Passive, bounded manifest parsing. Reading a manifest never imports Python."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re

FORMAT = "screph.plugin.v1"
MANIFEST_NAME = "screph-plugin.json"
IDENTIFIER = re.compile(r"[a-z][a-z0-9_.-]{0,127}\Z")
ENTRY_POINT = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*:[A-Za-z_]\w*\Z", re.ASCII)
HOSTS = frozenset({"mode", "code", "application", "workspace"})


@dataclass(frozen=True)
class PluginManifest:
    root: Path | None  # None: the extension has no folder, see delivered.py
    id: str
    title: str
    api_version: int
    entry_points: dict[str, str]
    sha256: str


def checked_root(path) -> Path:
    candidate = Path(path).expanduser().absolute()
    # resolve() alone would hide an explicitly supplied symlink or junction.
    for part in (candidate, *candidate.parents):
        if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
            raise ValueError("plugin_symlink_root")
    root = candidate.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("plugin_root_not_directory")
    count = 0
    def walk_error(error):
        raise error
    for current, dirs, files in os.walk(root, followlinks=False, onerror=walk_error):
        for name in (*dirs, *files):
            count += 1
            if count > 10000:
                raise ValueError("plugin_tree_limit")
            child = Path(current) / name
            if child.is_symlink() or (hasattr(child, "is_junction") and child.is_junction()):
                raise ValueError("plugin_symlink_member")
            if not child.resolve().is_relative_to(root):
                raise ValueError("plugin_path_outside_root")
        dirs[:] = [name for name in dirs if name not in {".git", "__pycache__"}]
    return root


def read_manifest(path) -> PluginManifest:
    root = checked_root(path)
    source = root / MANIFEST_NAME
    with source.open("rb") as stream:
        raw = stream.read(65537)
    return parse_manifest(raw, root)


def parse_manifest(raw: bytes, root: Path | None = None) -> PluginManifest:
    if len(raw) > 65536:
        raise ValueError("plugin_manifest_too_large")
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("plugin_manifest_duplicate_key")
            result[key] = value
        return result
    value = json.loads(raw, object_pairs_hook=unique_pairs)
    if not isinstance(value, dict) or set(value) != {"format", "id", "title", "api_version", "entry_points"}:
        raise ValueError("plugin_manifest_fields_invalid")
    if value["format"] != FORMAT or type(value["api_version"]) is not int or value["api_version"] != 1:
        raise ValueError("plugin_manifest_version_unsupported")
    if not isinstance(value["id"], str) or not IDENTIFIER.fullmatch(value["id"]):
        raise ValueError("plugin_identity_invalid")
    if not isinstance(value["title"], str) or not value["title"].strip() or len(value["title"]) > 160:
        raise ValueError("plugin_title_invalid")
    entries = value["entry_points"]
    if not isinstance(entries, dict) or not entries or set(entries) - HOSTS:
        raise ValueError("plugin_entry_points_invalid")
    if any(not isinstance(item, str) or not ENTRY_POINT.fullmatch(item) for item in entries.values()):
        raise ValueError("plugin_entry_point_invalid")
    return PluginManifest(root, value["id"], value["title"], 1, dict(entries), sha256(raw).hexdigest())


__all__ = ["PluginManifest", "parse_manifest", "read_manifest"]
