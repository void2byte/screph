from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict


class TreeModuleError(Exception):
    """Base error for tree module build/write operations."""

    def __init__(
        self,
        message: str,
        *,
        user_message: str | None = None,
        details: Dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.user_message = user_message or message
        self.details = dict(details or {})


class TreeModuleBuildError(TreeModuleError):
    pass


class TreeModuleValidationError(TreeModuleError):
    pass


class TreeModuleWriteError(TreeModuleError):
    pass


class TreeModuleRegistryError(TreeModuleError):
    pass


@dataclass(frozen=True)
class TreeModuleDefinition:
    module_id: str
    module_slug: str
    name: str
    class_name: str
    root_element_id: str
    description: str = ""
    asset_mode: str = "refs_only"


@dataclass(frozen=True)
class TreeModuleBuildResult:
    payload: Dict[str, Any]
    tree_hash: str
    subtree_element_ids: list[str]
    internal_relation_count: int
    boundary_relation_count: int


@dataclass(frozen=True)
class TreeModuleWriteResult:
    ok: bool
    module_id: str = ""
    module_slug: str = ""
    module_json_path: str = ""
    module_json_ref: str = ""
    module_dir_ref: str = ""
    class_file_path: str = ""
    class_file_ref: str = ""
    agent_task_path: str = ""
    agent_task_ref: str = ""
    agent_request_path: str = ""
    agent_bridge: str = ""
    registry_entry: Dict[str, Any] = field(default_factory=dict)
    error: str = ""
    user_message: str = ""
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TreeModuleBulkUpdateResult:
    ok: bool
    updated_count: int = 0
    failed_count: int = 0
    skipped_count: int = 0
    results: list[TreeModuleWriteResult] = field(default_factory=list)
    errors: list[Dict[str, Any]] = field(default_factory=list)
