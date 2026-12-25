"""Opening a processing graph without operations is not a failed calculation."""

from types import SimpleNamespace

from screen_selector.cv.panel import mode as panel_mode
from screen_selector.cv.pipeline.method_graph_ui.models import GraphNodeRole


def _node(role, enabled=True):
    return SimpleNamespace(role=role, enabled=enabled)


def _panel(spec):
    return SimpleNamespace(
        pipeline_editor=SimpleNamespace(get_runtime_graph_spec=lambda: spec)
    )


def test_graph_with_only_source_and_sinks_has_no_operations():
    spec = SimpleNamespace(nodes=(
        _node(GraphNodeRole.SOURCE), _node("sink"), _node(GraphNodeRole.UTILITY),
    ))
    assert panel_mode._graph_has_operation_nodes(_panel(spec)) is False


def test_disabled_operations_do_not_count_and_enabled_ones_do():
    disabled = SimpleNamespace(nodes=(
        _node(GraphNodeRole.SOURCE), _node(GraphNodeRole.METHOD, enabled=False),
    ))
    assert panel_mode._graph_has_operation_nodes(_panel(disabled)) is False
    for role in (GraphNodeRole.METHOD, "control"):
        spec = SimpleNamespace(nodes=(_node(GraphNodeRole.SOURCE), _node(role)))
        assert panel_mode._graph_has_operation_nodes(_panel(spec)) is True


def test_unknown_graph_state_is_left_to_the_apply_owner():
    assert panel_mode._graph_has_operation_nodes(_panel(None)) is True
    assert panel_mode._graph_has_operation_nodes(SimpleNamespace()) is True
    broken = SimpleNamespace(nodes=(_node("not-a-role"),))
    assert panel_mode._graph_has_operation_nodes(_panel(broken)) is True
