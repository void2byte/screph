from types import SimpleNamespace

from screen_selector.selector.application.selection_coordinator import (
    SelectionCoordinator,
)
from screen_selector.selector.domain.selection_subject import SelectionSubject


class _SelectionManager:
    def __init__(self):
        self.selected_element_id = "area-1"

    def get_selected_element_id(self):
        return self.selected_element_id

    def select_element(self, element_id):
        self.selected_element_id = element_id


class _Panel:
    def __init__(self):
        self.synced = []
        self.context_changes = []

    def sync_to_selected_element(self, element_id):
        self.synced.append(element_id)

    def on_selection_context_changed(self, payload):
        self.context_changes.append(payload)


class _Info:
    def update_for_selection_subject(self, _subject):
        pass

    def update_for_new_feature_selection(self, _feature_id):
        pass

    def refresh_element_tree(self):
        pass

    def update_for_new_selection(self, _element_id):
        pass


class _Canvas:
    def __init__(self, selection):
        self._selection = selection
        self.selection_subject = SelectionSubject.element(
            selection.selected_element_id
        )

    def set_selection_subject(self, subject):
        self.selection_subject = subject
        self._selection.select_element(
            subject.id if subject.kind.value == "element" else None
        )

    def update_view(self):
        pass


def _coordinator():
    panel = _Panel()
    selection = _SelectionManager()
    frame_bound = SimpleNamespace(calls=[])
    frame_bound.handle_geometry_changed = lambda element_id, geometry_revision: (
        frame_bound.calls.append((element_id, geometry_revision))
    )
    window = SimpleNamespace(
        selection_manager=selection,
        canvas_controller=_Canvas(selection),
        info_panel_controller=_Info(),
        tools_panel=None,
        cv_panel_widget=panel,
        frame_bound_series_capture_controller=frame_bound,
        ui_manager=SimpleNamespace(auto_finalize_if_pending=lambda: None),
        mark_dirty=lambda: None,
    )
    return SelectionCoordinator(window), panel, selection, frame_bound


def test_non_element_subjects_clear_cv_selection_context():
    coordinator, panel, selection, _frame_bound = _coordinator()

    coordinator.on_subject_selected(SelectionSubject.none())
    coordinator.on_subject_selected(SelectionSubject.feature("feature-1"))
    coordinator.on_subject_selected(SelectionSubject.edge("edge-1"))
    coordinator.on_subject_selected(SelectionSubject.measurement("measurement-1"))

    assert panel.synced == [None, None, None, None]
    assert selection.selected_element_id is None


def test_geometry_commit_reaches_cv_and_frame_bound_consumers():
    coordinator, panel, _selection, frame_bound = _coordinator()
    payload = {
        "current": {"element_id": "area-1", "geometry_revision": 4},
        "refresh_targets": ["cv"],
    }

    coordinator.on_element_geometry_committed(payload)

    assert panel.context_changes == [payload]
    assert frame_bound.calls == [("area-1", 4)]
