"""Immutable render projection payload shared by selector canvas panes."""

from __future__ import annotations

from dataclasses import dataclass, field
from threading import get_ident
from collections.abc import Mapping


def _immutable(*_args, **_kwargs):
    raise TypeError("Canvas render snapshot containers are immutable")


class FrozenDict(dict):
    __setitem__ = _immutable
    __delitem__ = _immutable
    clear = _immutable
    pop = _immutable
    popitem = _immutable
    setdefault = _immutable
    update = _immutable
    __ior__ = _immutable


class FrozenList(list):
    __setitem__ = _immutable
    __delitem__ = _immutable
    append = _immutable
    clear = _immutable
    extend = _immutable
    insert = _immutable
    pop = _immutable
    remove = _immutable
    reverse = _immutable
    sort = _immutable
    __iadd__ = _immutable
    __imul__ = _immutable


def _freeze(value: object) -> object:
    if value is None or type(value) in (str, int, float, bool):
        return value
    if isinstance(value, Mapping):
        return FrozenDict({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return FrozenList(_freeze(item) for item in value)
    if isinstance(value, tuple):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, set):
        return frozenset(_freeze(item) for item in value)
    return value


def freeze_canvas_render_value(value: object) -> object:
    """Freeze descriptor containers while preserving GUI/domain object references."""
    return _freeze(value)


def _readonly_mapping(value: Mapping | None) -> Mapping:
    return _freeze(value or {})


def _readonly_optional_mapping(value: object) -> object:
    if isinstance(value, Mapping):
        return _readonly_mapping(value)
    return value


@dataclass(frozen=True, slots=True, kw_only=True)
class BorrowedCanvasRenderView:
    """One GUI-thread borrowed projection of the canonical Canvas document.

    Containers are copied/frozen, but domain and GUI objects are intentionally
    shared by reference. Their fields may therefore reflect later canonical
    mutations without a new ``render_revision``. The payload may be retained only
    by the synchronous GUI projection path and must never cross a thread boundary.
    """

    source_revision: int
    context_revision: int
    render_revision: int
    elements: Mapping[str, object] = field(default_factory=dict)
    selected_id: str | None = None
    multi_selected_element_ids: tuple[str, ...] = ()
    cv_context_annotations: Mapping[str, str] = field(default_factory=dict)
    authoring_annotations: Mapping[str, object] = field(default_factory=dict)
    source_node_id: str | None = None
    edges: tuple[object, ...] = ()
    edge_paths: object | None = None
    temp_edge: object | None = None
    control_points: tuple[object, ...] = ()
    features: Mapping[str, object] = field(default_factory=dict)
    feature_statuses: Mapping[str, object] = field(default_factory=dict)
    feature_semantics: Mapping[str, object] = field(default_factory=dict)
    selected_feature_id: str | None = None
    multi_selected_feature_ids: tuple[str, ...] = ()
    hover_feature_id: str | None = None
    feature_matches: Mapping[str, object] = field(default_factory=dict)
    selected_feature_match_id: str | None = None
    resize_handles_data: object | None = None
    resize_handles_layer: str = "annotations"
    resize_handles_scale: float = 1.0
    measurements: tuple[object, ...] = ()
    selected_measurement_id: str = ""
    profile_line: object | None = None
    layer_stack: object | None = None
    view_options: Mapping[str, object] = field(default_factory=dict)
    _owner_thread_id: int = field(
        default_factory=get_ident,
        init=False,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        for name in ("source_revision", "context_revision", "render_revision"):
            value = int(getattr(self, name))
            if value < 0:
                raise ValueError(f"{name} must be non-negative")
            object.__setattr__(self, name, value)
        object.__setattr__(self, "elements", _readonly_mapping(self.elements))
        object.__setattr__(self, "edges", tuple(self.edges or ()))
        object.__setattr__(
            self,
            "edge_paths",
            _readonly_optional_mapping(self.edge_paths),
        )
        object.__setattr__(
            self,
            "multi_selected_element_ids",
            tuple(str(item) for item in self.multi_selected_element_ids),
        )
        object.__setattr__(self, "authoring_annotations", _readonly_mapping(self.authoring_annotations))
        object.__setattr__(
            self,
            "cv_context_annotations",
            _readonly_mapping(self.cv_context_annotations),
        )
        object.__setattr__(self, "control_points", tuple(self.control_points or ()))
        object.__setattr__(self, "features", _readonly_mapping(self.features))
        object.__setattr__(
            self,
            "feature_statuses",
            _readonly_mapping(self.feature_statuses),
        )
        object.__setattr__(
            self,
            "feature_semantics",
            _readonly_mapping(self.feature_semantics),
        )
        object.__setattr__(
            self,
            "multi_selected_feature_ids",
            tuple(str(item) for item in self.multi_selected_feature_ids),
        )
        object.__setattr__(
            self,
            "feature_matches",
            _readonly_mapping(self.feature_matches),
        )
        object.__setattr__(
            self,
            "resize_handles_data",
            _readonly_optional_mapping(self.resize_handles_data),
        )
        object.__setattr__(self, "measurements", tuple(self.measurements or ()))
        object.__setattr__(
            self,
            "view_options",
            _readonly_mapping(self.view_options),
        )

    def render_kwargs(self) -> dict[str, object]:
        """Return the exact existing ``CanvasWidgetView.update_render_data`` API."""
        self.assert_access_thread()
        return {
            "elements": self.elements,
            "selected_id": self.selected_id,
            "multi_selected_element_ids": self.multi_selected_element_ids,
            "cv_context_annotations": self.cv_context_annotations,
            "authoring_annotations": self.authoring_annotations,
            "source_node_id": self.source_node_id,
            "edges": self.edges,
            "edge_paths": self.edge_paths,
            "temp_edge": self.temp_edge,
            "control_points": self.control_points,
            "features": self.features,
            "feature_statuses": self.feature_statuses,
            "feature_semantics": self.feature_semantics,
            "selected_feature_id": self.selected_feature_id,
            "multi_selected_feature_ids": self.multi_selected_feature_ids,
            "hover_feature_id": self.hover_feature_id,
            "feature_matches": self.feature_matches,
            "selected_feature_match_id": self.selected_feature_match_id,
            "resize_handles_data": self.resize_handles_data,
            "resize_handles_layer": self.resize_handles_layer,
            "resize_handles_scale": self.resize_handles_scale,
        }

    def assert_access_thread(self) -> None:
        if get_ident() != self._owner_thread_id:
            raise RuntimeError(
                "Borrowed Canvas render view cannot cross its GUI-thread boundary"
            )


# Compatibility for integrations outside the Canvas-owned migration boundary.
# New Canvas code must use the honest borrowed-view name above.
CanvasRenderSnapshot = BorrowedCanvasRenderView
