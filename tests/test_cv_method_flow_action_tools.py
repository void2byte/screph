from types import SimpleNamespace

from screen_selector.cv.pipeline.method_graph_ui.host_widget_parts.action_tools import MethodFlowActionMethods
from screen_selector.cv.pipeline.method_graph_ui.catalog import (
    build_graph_node,
)
from screen_selector.cv.pipeline.method_graph_ui.clipboard import (
    MethodFlowClipboardPackage,
)
from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec
from screen_selector.cv.pipeline.method_graph_ui.mutation_service import (
    GraphIdentityPolicy,
    GraphMutationRequest,
    GraphMutationService,
)


class _BrokenScenePos:
    def x(self):
        raise RuntimeError("bad x")

    def y(self):
        raise RuntimeError("bad y")


def test_suggest_paste_anchor_falls_back_when_scene_pos_is_broken():
    host = SimpleNamespace(
        graph_view=SimpleNamespace(
            get_selected_node=lambda: None,
            get_selected_comment_frame=lambda: None,
            view=SimpleNamespace(
                mapToScene=lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("bad view")),
                viewport=lambda: SimpleNamespace(rect=lambda: None),
            ),
        ),
        _suggest_new_node_position=lambda: (111.0, 222.0),
    )

    anchor = MethodFlowActionMethods._suggest_paste_anchor(host, scene_pos=_BrokenScenePos())

    assert anchor == (111.0, 222.0)


def test_unique_only_graph_package_noop_does_not_publish_change():
    source = build_graph_node("source_image")
    committed = GraphSpec(nodes=[source])
    package = MethodFlowClipboardPackage(
        nodes=[build_graph_node("source_image")],
        edges=[],
        anchor=(0.0, 0.0),
    )
    calls = []

    def _commit(candidate, *, base_spec, **_kwargs):
        return GraphMutationService().prepare(
            base_spec,
            candidate,
            request=GraphMutationRequest(
                operation="paste_graph_package",
                identity_policy=GraphIdentityPolicy.PRESERVE,
            ),
        )

    host = SimpleNamespace(
        _committed_graph_spec=committed,
        _suggest_paste_anchor=lambda scene_pos=None: (0.0, 0.0),
        _apply_node_layout_defaults_to_graph=lambda _spec: None,
        _commit_graph_candidate=_commit,
        graph_view=SimpleNamespace(
            select_items=lambda **_kwargs: calls.append("select")
        ),
        set_status_message=lambda _message: calls.append("status"),
        refresh_view=lambda: calls.append("refresh"),
        changed=SimpleNamespace(
            emit=lambda: calls.append("changed")
        ),
    )

    inserted = MethodFlowActionMethods._apply_graph_package(
        host,
        package,
        history_message="Paste graph package",
        status_message="Pasted",
    )

    assert inserted is False
    assert calls == []
