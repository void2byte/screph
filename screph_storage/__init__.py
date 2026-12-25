"""Project storage: disk usage, retention of captured frames, an archive of old folders, a private trash
with delayed purge.

A standalone library (no Qt, no other Screph package): the Screph settings page "Project storage",
the Data and Privacy Center inventory and application programs on other machines use the same owner. Only
projects with a ``screph-storage.json`` declaration are cleaned, and nothing any Screph project,
timeline or listed document cites is touched.
"""

from . import archive, space
from .archive import ArchiveError
from .declaration import (
    DECLARATION_NAME,
    ProjectStorage,
    StorageArea,
    discover_projects,
    load_declaration,
    load_declaration_safe,
)
from .engine import due, execute, keep, last_receipt, preview, prune, spawn_if_due, usage
from .paths import data_dir, projects_dir, settings_file_path
from .planner import Action, Plan, is_screph_project_file, plan
from .policy import StoragePolicy, StorageSettings, load_settings, save_settings
from .references import References, scan_references
from .temporary import pytest_basetemp, request_cleanup, temp_folder
from .trash import batches as trash_batches
from .trash import describe as describe_trash
from .trash import purge as purge_trash
from .trash import restore as restore_trash

__all__ = [
    "Action", "ArchiveError", "DECLARATION_NAME", "Plan", "ProjectStorage", "References", "StorageArea", "StoragePolicy",
    "StorageSettings", "archive", "data_dir", "describe_trash", "discover_projects", "due", "execute",
    "is_screph_project_file", "keep", "last_receipt", "load_declaration", "load_declaration_safe", "load_settings", "plan", "preview",
    "projects_dir", "prune", "purge_trash", "pytest_basetemp", "request_cleanup", "restore_trash", "save_settings", "scan_references",
    "settings_file_path", "space", "spawn_if_due", "temp_folder", "trash_batches", "usage",
]
