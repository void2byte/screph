from __future__ import annotations

from .support import bind_methods

from ..models import get_graph_node_layout_size, set_graph_node_layout_size
from ..persistence import (
    save_method_flow_favorite_node_types,
    save_method_flow_recent_node_types,
    save_method_flow_node_layout_defaults,
    save_method_flow_recent_snippet_ids,
)
from ..snippets import get_method_flow_snippet


def _persist_quick_add_preferences(self) -> None:
    save_method_flow_favorite_node_types(
        self._panel,
        sorted(self._favorite_node_types),
    )
    save_method_flow_recent_node_types(
        self._panel,
        list(self._recent_node_types),
    )


def _persist_snippet_preferences(self) -> None:
    save_method_flow_recent_snippet_ids(
        self._panel,
        list(self._recent_snippet_ids),
    )


def _persist_node_layout_defaults(self) -> None:
    save_method_flow_node_layout_defaults(self._panel, dict(self._node_layout_defaults))


def _apply_node_layout_defaults_to_node(self, node) -> bool:
    if node is None:
        return False
    node_type = str(getattr(node, "node_type", "") or "").strip()
    if not node_type:
        return False
    if get_graph_node_layout_size(node) is not None:
        return False
    size = self._node_layout_defaults.get(node_type)
    if size is None:
        return False
    set_graph_node_layout_size(node, size)
    return True


def _apply_node_layout_defaults_to_graph(self) -> bool:
    changed = False
    for node in (self._graph_spec.nodes or []):
        changed = self._apply_node_layout_defaults_to_node(node) or changed
    return changed


def _remember_node_layout_size(self, node) -> bool:
    if node is None:
        return False
    node_type = str(getattr(node, "node_type", "") or "").strip()
    if not node_type:
        return False
    size = get_graph_node_layout_size(node)
    if size is None:
        return False
    normalized = (max(float(size[0]), 1.0), max(float(size[1]), 1.0))
    if self._node_layout_defaults.get(node_type) == normalized:
        return False
    self._node_layout_defaults[node_type] = normalized
    self._persist_node_layout_defaults()
    return True


def _record_recent_node_type(self, node_type: str) -> None:
    normalized = str(node_type or "").strip()
    if not normalized:
        return
    self._recent_node_types = [
        item for item in self._recent_node_types if str(item or "").strip() != normalized
    ]
    self._recent_node_types.insert(0, normalized)
    self._recent_node_types = self._recent_node_types[:24]
    self._persist_quick_add_preferences()
    self._refresh_recommended_actions()


def _record_recent_snippet_id(self, snippet_id: str) -> None:
    normalized = str(snippet_id or "").strip()
    if not normalized:
        return
    self._recent_snippet_ids = [
        item for item in self._recent_snippet_ids if str(item or "").strip() != normalized
    ]
    self._recent_snippet_ids.insert(0, normalized)
    self._recent_snippet_ids = self._recent_snippet_ids[:16]
    self._persist_snippet_preferences()
    self._refresh_snippet_actions()
    self._refresh_recommended_actions()


def _set_node_type_favorite(self, node_type: str, favorite: bool) -> bool:
    normalized = str(node_type or "").strip()
    if not normalized:
        return False
    updated = set(self._favorite_node_types)
    if favorite:
        updated.add(normalized)
    else:
        updated.discard(normalized)
    if updated == self._favorite_node_types:
        return False
    self._favorite_node_types = updated
    self._persist_quick_add_preferences()
    self._refresh_recommended_actions()
    return True


def _recent_snippets(self, *, limit: int = 5):
    result = []
    for snippet_id in self._recent_snippet_ids[: max(int(limit or 5), 0)]:
        snippet = get_method_flow_snippet(snippet_id)
        if snippet is not None:
            result.append(snippet)
    return result


def _refresh_snippet_actions(self) -> None:
    recent_snippets = self._recent_snippets(limit=4)
    if not recent_snippets:
        self.snippets_btn.setToolTip(self.tr("Вставить встроенный фрагмент потока CV-методов."))
        return
    titles = ", ".join(str(item.title or item.snippet_id or self.tr("Фрагмент")) for item in recent_snippets)
    self.snippets_btn.setToolTip(
        self.tr(
            "Вставить встроенный фрагмент потока CV-методов.\nНедавние: {titles}"
        ).format(titles=titles)
    )


STATE_METHOD_NAMES = [
    "_persist_quick_add_preferences",
    "_persist_snippet_preferences",
    "_persist_node_layout_defaults",
    "_apply_node_layout_defaults_to_node",
    "_apply_node_layout_defaults_to_graph",
    "_remember_node_layout_size",
    "_record_recent_node_type",
    "_record_recent_snippet_id",
    "_set_node_type_favorite",
    "_recent_snippets",
    "_refresh_snippet_actions",
]


def bind_state_methods(target_cls) -> None:
    bind_methods(target_cls, globals(), STATE_METHOD_NAMES)
