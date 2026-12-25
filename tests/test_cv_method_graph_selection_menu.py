import shiboken6
from PySide6.QtCore import QPoint, QTimer

from screen_selector.cv.pipeline.method_graph_ui.host_widget import (
    AdvancedCVMethodFlowHost,
)


def test_selection_menu_actions_survive_selection_until_menu_open(
    qt_application,
):
    host = AdvancedCVMethodFlowHost()
    try:
        host._refresh_selection_menu()
        initial_actions = tuple(host.selection_menu.actions())

        assert len(initial_actions) == 1
        assert initial_actions[0].isEnabled() is False

        selected_node_id = str(host.get_graph_spec().nodes[0].id)
        host.graph_view.select_node(selected_node_id)
        qt_application.processEvents()

        assert all(shiboken6.isValid(action) for action in initial_actions)
        assert tuple(host.selection_menu.actions()) == initial_actions

        actions_seen_during_exec = []

        def _capture_actions_and_close():
            actions_seen_during_exec.extend(host.selection_menu.actions())
            host.selection_menu.close()

        QTimer.singleShot(0, _capture_actions_and_close)
        host._show_selection_actions_menu(
            QPoint(10, 10),
            focus_node_id=selected_node_id,
        )

        assert not shiboken6.isValid(initial_actions[0])
        assert len(actions_seen_during_exec) > 1
        assert all(shiboken6.isValid(action) for action in actions_seen_during_exec)
    finally:
        host.close()
        host.deleteLater()
        qt_application.processEvents()
