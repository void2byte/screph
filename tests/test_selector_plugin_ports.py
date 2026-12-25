"""Plugin consumers exercise real Canvas command/history owners without LLM."""
from types import SimpleNamespace

import pytest

from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.selector.plugin_ports import build_plugin_services
from tests.test_selector_canvas_selection_area_multi_selection import _make_controller


@pytest.fixture
def port(qtbot):
    canvas, view, element, _ = _make_controller()
    qtbot.addWidget(view)
    history = ProjectUndoService(project_generation=0)
    canvas.main_window_logic.project_undo_service = history
    canvas.data_manager.current_project_id = "test-project"
    owner = SimpleNamespace(canvas_controller=canvas, cv_panel_widget=SimpleNamespace(context_ports=SimpleNamespace(jobs=None)))
    state = SimpleNamespace(active=True)

    def guard():
        if not state.active:
            raise RuntimeError("inactive")

    service = build_plugin_services(owner)["selector.commands"](guard)
    return SimpleNamespace(service=service, owner=owner, canvas=canvas, history=history,
                           element=element, active=state)


def test_real_owner_rename_is_reviewed_detached_and_undoable(port):
    service = port.service
    snapshot = service.snapshot()
    query = service.query({"element_ids": [port.element.id]})
    preview = service.prepare(query["query_ref"], "rename", {"mode": "replace", "text": "Reviewed"})
    preview["arguments"]["text"] = "not reviewed"
    assert port.element.name != "Reviewed"
    result = service.apply(preview["token"])
    assert result["count"] == 1
    assert port.element.name == "Reviewed"
    assert service.snapshot()["revision"] != snapshot["revision"]
    assert port.history.stack.count() == 1
    assert port.history.undo().ok
    assert port.canvas.elements_cache[port.element.id].name != "Reviewed"
    with pytest.raises(ValueError, match="preview_expired"):
        service.apply(preview["token"])


@pytest.mark.parametrize("change", ["project", "markup", "inactive", "busy", "discard"])
def test_pending_command_cannot_cross_scope_revision_or_busy_owner(port, change):
    service = port.service
    query = service.query({"element_ids": [port.element.id]})
    preview = service.prepare(query["query_ref"], "rename", {"mode": "replace", "text": "Rejected"})
    if change == "project":
        port.canvas.data_manager.current_project_id = "different-project"
    elif change == "markup":
        port.element.name = "External change"
    elif change == "inactive":
        port.active.active = False
    elif change == "busy":
        port.owner.cv_panel_widget.context_ports.jobs = SimpleNamespace(is_running=True)
    else:
        service.discard(preview["token"])
    with pytest.raises((ValueError, RuntimeError)):
        service.apply(preview["token"])
    assert port.element.name != "Rejected"
    assert port.history.stack.count() == 0
