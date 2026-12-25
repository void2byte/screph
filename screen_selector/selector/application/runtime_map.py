"""Selector side of the Runtime project map. The projection is exact and read-only."""

from pathlib import Path

from ide_interaction.codegen.navigation.contracts import ObjectRef
from runtime.program.markup import describe_element
from runtime.workbench.activity import ProjectLink
from screen_selector.selector.persistence.project_location import read_project_document, resolve_project_location


def read_catalog(path: Path, project_id: str, revision: str) -> list[dict]:
    document, digest = read_project_document(resolve_project_location(path).canonical_path)
    if not project_id or project_id != document["project_info"]["project_id"] or digest != revision:
        raise ValueError("map.project_changed")
    return [describe_element(row) for row in document["gui_elements"] if row.get("uuid_val")]


def project_link(path: Path, adapter=None) -> ProjectLink:
    """Only Selector can supply live navigation. No path or code is taken from a trace."""
    def reveal(project_id, element_id):
        return adapter.reveal(ObjectRef(project_id, "element", element_id)).message

    return ProjectLink(lambda project_id, revision: read_catalog(path, project_id, revision),
                       reveal if adapter is not None else None)
