"""Inventory explicit projects through their owners; never infer cleanup rights."""

from pathlib import Path
import hashlib

from data_privacy_center.contracts import (
    CleanupCapability,
    DataClass,
    DataScope,
    DataSurfaceDescriptor,
    EnforcementSource,
)
from data_privacy_center.filesystem_inventory import (
    FilesystemInventoryProvider,
    FilesystemSurface,
)


def build_project_data_provider(project_entries=()) -> FilesystemInventoryProvider:
    from screen_selector.selector.persistence.project_location import (
        resolve_project_location,
    )
    from ide_interaction.agent_handoff_v2.snapshot.publisher import (
        generation_root_for_project,
    )

    surfaces = []
    seen = set()
    for entry in project_entries:
        location = resolve_project_location(Path(entry))
        root = location.workspace_root
        if root in seen:
            continue
        seen.add(root)
        identity = hashlib.sha256(str(root).casefold().encode("utf-8")).hexdigest()[:16]
        for kind, title, data_class, roots in (
            (
                "environments",
                "Project Python environments",
                DataClass.MANAGED_RUNTIME,
                (root / ".venv", root / ".screph/environments"),
            ),
            (
                "handoff",
                "Project agent documents and deliveries",
                DataClass.HANDOFF_DELIVERY,
                (
                    generation_root_for_project(location.canonical_path),
                    root / "screph_agent_handoff/v2",
                ),
            ),
        ):
            area = f"project.{identity}.{kind}"
            surfaces.append(
                FilesystemSurface(
                    descriptor=DataSurfaceDescriptor(
                        area_id=area,
                        title=title,
                        owner_id="project_data",
                        data_class=data_class,
                        scope=DataScope.PROJECT,
                        cleanup_capability=CleanupCapability.INVENTORY_ONLY,
                        enforcement_source=EnforcementSource.OWNER_MANAGED,
                        coverage_key=area,
                        sensitivity="sensitive",
                    ),
                    root_resolvers=tuple(lambda path=path: path for path in roots),
                )
            )
    return FilesystemInventoryProvider("project_data", tuple(surfaces))
