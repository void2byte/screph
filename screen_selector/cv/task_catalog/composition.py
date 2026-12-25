"""Default built-in CV task catalog composition."""

from __future__ import annotations

from .builtins import build_builtin_task_catalog
from .service import TaskCatalogService
from .user_store import UserTaskCatalogStore


def build_default_task_catalog_service(
    *,
    capability_reader=None,
    user_store: UserTaskCatalogStore | None = None,
) -> TaskCatalogService:
    base_registry = build_builtin_task_catalog()
    effective_store = user_store or UserTaskCatalogStore()
    snapshot = effective_store.load_merged(base_registry)
    return TaskCatalogService(
        snapshot.registry,
        capability_reader=capability_reader,
        base_registry=base_registry,
        user_store=effective_store,
        installed_user_catalogs=snapshot.installed,
        catalog_warnings=snapshot.warnings,
    )


__all__ = ["build_default_task_catalog_service"]
