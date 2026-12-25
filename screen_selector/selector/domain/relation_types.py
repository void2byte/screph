"""Built-in relation semantics shared by application and UI boundaries."""

from __future__ import annotations

from dataclasses import dataclass

from screen_selector.selector.domain.models import EdgeType
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind


EndpointPair = tuple[object, object]


@dataclass(frozen=True, slots=True)
class RelationTypeSpec:
    edge_type: EdgeType
    endpoint_pairs: frozenset[EndpointPair]
    unique_per_directed_pair: bool = True
    projects_hierarchy: bool = False
    acyclic: bool = False
    direction: str = "directed"
    ownership: str = "user"
    side_effect_owner: str = "none"
    editable_fields: frozenset[str] = frozenset({"description"})
    persistence: str = "canonical_project"
    consumers: frozenset[str] = frozenset({"module_export", "agent_handoff"})
    manual_tool: bool = True

    def allows(
        self,
        source_kind: object,
        target_kind: object,
    ) -> bool:
        return (source_kind, target_kind) in self.endpoint_pairs


_ELEMENT = SelectionSubjectKind.ELEMENT
_FEATURE = SelectionSubjectKind.FEATURE
_DATASET_MODEL = "dataset_model"
_SUBJECT_PAIRS = frozenset(
    {
        (_ELEMENT, _ELEMENT),
        (_ELEMENT, _FEATURE),
        (_FEATURE, _ELEMENT),
        (_FEATURE, _FEATURE),
    }
)


RELATION_TYPE_SPECS: tuple[RelationTypeSpec, ...] = (
    RelationTypeSpec(EdgeType.ASSOCIATION, _SUBJECT_PAIRS),
    RelationTypeSpec(
        EdgeType.DATASET_MODEL,
        frozenset({(_DATASET_MODEL, _DATASET_MODEL), (_DATASET_MODEL, _ELEMENT), (_ELEMENT, _DATASET_MODEL), (_DATASET_MODEL, _FEATURE), (_FEATURE, _DATASET_MODEL)}),
        consumers=frozenset({"module_export", "agent_handoff"}),
        manual_tool=False,
    ),
    RelationTypeSpec(
        EdgeType.HIERARCHY,
        frozenset({(_ELEMENT, _ELEMENT)}),
        projects_hierarchy=True,
        acyclic=True,
        ownership="user_or_selection_area_service",
        side_effect_owner="element_parent_children",
        consumers=frozenset({"tree", "module_export", "agent_handoff"}),
    ),
)

_SPEC_BY_TYPE = {spec.edge_type: spec for spec in RELATION_TYPE_SPECS}


def relation_type_spec(edge_type: EdgeType | str) -> RelationTypeSpec:
    resolved = edge_type if isinstance(edge_type, EdgeType) else EdgeType.from_string(str(edge_type))
    return _SPEC_BY_TYPE[resolved]


def relation_type_specs_for_endpoints(
    source_kind: SelectionSubjectKind,
    target_kind: SelectionSubjectKind,
    *,
    include_dataset_model: bool = False,
) -> tuple[RelationTypeSpec, ...]:
    return tuple(
        spec
        for spec in RELATION_TYPE_SPECS
        if spec.allows(source_kind, target_kind)
        and (spec.manual_tool or include_dataset_model)
    )


__all__ = [
    "RELATION_TYPE_SPECS",
    "RelationTypeSpec",
    "relation_type_spec",
    "relation_type_specs_for_endpoints",
]
