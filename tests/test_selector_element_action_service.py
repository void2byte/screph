from types import SimpleNamespace
import pytest

from PySide6.QtWidgets import QMessageBox

from screen_selector.selector.application import element_action_service


def test_delete_action_routes_blue_selection_set_before_active_anchor(monkeypatch):
    calls = []

    class _Canvas:
        def selection_set_action_state(self):
            return {
                "count": 2,
                "element_count": 2,
                "feature_count": 0,
                "delete_conflict_count": 0,
            }

        def delete_selection_set(self):
            calls.append("delete_set")
            return True

        def update_view(self):
            calls.append("update_view")

    class _DataManager:
        def trigger_auto_save(self):
            calls.append("auto_save")

    class _InfoPanel:
        def refresh_element_tree(self):
            calls.append("refresh_tree")

    window = SimpleNamespace(
        canvas_controller=_Canvas(),
        info_panel_controller=_InfoPanel(),
        update_status_bar=lambda message: calls.append(("status", str(message))),
    )
    window.canvas_controller.data_manager = _DataManager()
    handler = SimpleNamespace(main_window_ref=window)

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )

    element_action_service.delete_selected_element(handler)

    assert calls[0] == "delete_set"
    assert "refresh_tree" in calls
    assert "update_view" in calls
    assert "auto_save" in calls


@pytest.mark.parametrize("kind", ["element", "feature"])
@pytest.mark.parametrize("response", [QMessageBox.StandardButton.No, QMessageBox.StandardButton.NoButton])
def test_delete_requires_explicit_yes_even_when_test_guard_rejects(monkeypatch, kind, response):
    from screen_selector.selector.domain.selection_subject import SelectionSubject
    canvas = SimpleNamespace(
        selection_subject=getattr(SelectionSubject, kind)("12"),
        require_element_delete_unlocked=lambda identity: True,
        remove_element=lambda *a: pytest.fail("Deletion was not confirmed"),
        delete_selected_feature=lambda: pytest.fail("Deletion was not confirmed"),
    )
    handler = SimpleNamespace(main_window_ref=SimpleNamespace(canvas_controller=canvas))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: response)
    element_action_service.delete_selected_element(handler)
