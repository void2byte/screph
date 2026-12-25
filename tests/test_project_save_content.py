"""An image/sequence is a project before any recognition regions exist."""

from types import SimpleNamespace

import pytest
from PySide6.QtGui import QImage

from screen_selector.selector.application import project_save_flow_service as owner
from tests.project_state_test_double import ProjectStateRecorder


def _handler(image=None, manager=None):
    return SimpleNamespace(main_window_ref=SimpleNamespace(
        canvas_controller=SimpleNamespace(canvas_view=SimpleNamespace(base_pixmap=image),
                                          features_map={}, data_manager=manager),
        selection_manager=SimpleNamespace(get_all_elements_flat=lambda: []),
        project_state=ProjectStateRecorder()))


@pytest.mark.parametrize("content", ["image", "graph", "timeline"])
def test_agent_can_enter_normal_save_flow_before_regions_exist(tmp_path, content):
    image = QImage(12, 9, QImage.Format.Format_RGB32) if content == "image" else None
    manager = SimpleNamespace(
        get_current_named_graph_artifact_library_state=lambda: {
            "payload": {"graphs": [{"name": "tracking"}]} if content == "graph" else None},
        _get_project_timeline_state=lambda: SimpleNamespace(frame_count=2) if content == "timeline" else None)
    handler = _handler(image, manager)
    class EnteredOwnerSave(Exception):
        pass
    def profile():
        raise EnteredOwnerSave
    handler.get_save_profile = profile
    with pytest.raises(EnteredOwnerSave):
        owner.save_with_current_profile(handler, default_project_dir=str(tmp_path), agent_mode=True)


@pytest.mark.parametrize("image", [None, QImage()])
def test_truly_empty_project_does_not_publish(tmp_path, image):
    handler = _handler(image)
    assert not owner.save_with_current_profile(handler, default_project_dir=str(tmp_path), agent_mode=True)
    assert list(tmp_path.iterdir()) == []
    assert not handler._agent_save_canonical_committed
    assert handler.main_window_ref.project_state.reports == []  # nothing to save is no failure


def test_invalid_authored_asset_reaches_owning_integrity_validator():
    handler = _handler(manager=SimpleNamespace(
        get_current_cv_variant_library_state=lambda: {"payload": None, "error": "asset digest differs"}))
    assert owner.has_project_content(handler)


def test_explicit_empty_timeline_does_not_make_an_empty_project_saveable(tmp_path):
    handler = _handler(manager=SimpleNamespace(
        _get_project_timeline_state=lambda: SimpleNamespace(kind="empty", frame_count=0)))
    assert not owner.save_with_current_profile(handler, default_project_dir=str(tmp_path), agent_mode=True)
    assert list(tmp_path.iterdir()) == []
