"""Bounded plugin-owned preferences, persisted atomically before publication.

This store is separate from application settings, admission and credentials.
Each port is confined to the manifest identity issued by its live host.
"""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing

MAX_BYTES = 65_536
MAX_DEPTH = 8


def get_plugin_preferences_path():
    """Return the canonical store path without opening or creating the store."""
    from utils.app_paths import get_runtime_file

    return get_runtime_file("local_state", "plugin_preferences.sqlite3")


def _values(value, depth=0):
    if depth > MAX_DEPTH:
        raise ValueError("plugin_preferences_depth_limit")
    if type(value) is dict:
        if len(value) > 256 or any(type(key) is not str or len(key) > 128 for key in value):
            raise ValueError("plugin_preferences_keys_invalid")
        for child in value.values():
            _values(child, depth + 1)
    elif type(value) is list:
        if len(value) > 1024:
            raise ValueError("plugin_preferences_list_limit")
        for child in value:
            _values(child, depth + 1)
    elif value is not None and type(value) not in (str, int, float, bool):
        raise ValueError("plugin_preferences_json_required")


class PluginPreferencesPort:
    """Read/replace only this plugin's JSON values with a required CAS revision."""

    def __init__(self, plugin_id, require_active):
        if not isinstance(plugin_id, str) or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,127}", plugin_id):
            raise ValueError("plugin_identity_invalid")
        self._plugin_id = plugin_id
        self._guard = require_active
        self._path = get_plugin_preferences_path()

    def _open(self):
        connection = sqlite3.connect(self._path, timeout=.05)
        connection.execute("CREATE TABLE IF NOT EXISTS preferences "
                           "(plugin_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, value TEXT NOT NULL)")
        return connection

    def describe(self):
        self._guard()
        return {"access": "read_write", "scope": "plugin", "max_bytes": MAX_BYTES,
                "operations": {"snapshot": "read", "replace": "write"},
                "write_precondition": "expected_revision", "contains_application_settings": False}

    def snapshot(self):
        self._guard()
        if not self._path.exists():
            return {"plugin_id": self._plugin_id, "revision": 0, "values": {}}
        with closing(self._open()) as connection, connection:
            row = connection.execute("SELECT revision, value FROM preferences WHERE plugin_id=?",
                                     (self._plugin_id,)).fetchone()
        self._guard()
        return {"plugin_id": self._plugin_id, "revision": row[0] if row else 0,
                "values": json.loads(row[1]) if row else {}}

    def replace(self, values, *, expected_revision):
        self._guard()
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError("plugin_preferences_revision_required")
        if type(values) is not dict:
            raise ValueError("plugin_preferences_object_required")
        _values(values)
        encoded = json.dumps(values, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > MAX_BYTES:
            raise ValueError("plugin_preferences_size_limit")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._open()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT revision FROM preferences WHERE plugin_id=?",
                                     (self._plugin_id,)).fetchone()
            revision = row[0] if row else 0
            if revision != expected_revision:
                raise ValueError("plugin_preferences_stale_revision")
            self._guard()
            connection.execute("INSERT INTO preferences VALUES (?, ?, ?) "
                               "ON CONFLICT(plugin_id) DO UPDATE SET revision=excluded.revision, value=excluded.value",
                               (self._plugin_id, revision + 1, encoded))
        return {"plugin_id": self._plugin_id, "revision": revision + 1, "values": json.loads(encoded)}


__all__ = ["PluginPreferencesPort", "get_plugin_preferences_path"]
