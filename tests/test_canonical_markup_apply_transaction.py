from __future__ import annotations

import os
import json
from types import SimpleNamespace
from threading import Thread

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication

from screen_selector.selector.domain.features import (
    FeatureGeometry,
    FeatureKind,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.controller import (CanvasController)
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.application.undo.project_undo_service import (
    ProjectUndoService,
)
from screen_selector.selector.application.undo.canvas_project_participants import (
    CanvasProjectParticipantError,
)


_APP = QApplication.instance() or QApplication([])


class _UiManager:
    def auto_finalize_if_pending(self):
        return None


class _SettingsManager:
    def get_setting(self, key, default=None, expected_type=None):
        value = "general" if str(key) == "selector.app_mode" else default
        return expected_type(value) if expected_type is not None else value


class _MainWindowLogic:
    def __init__(self) -> None:
        self.settings_manager = _SettingsManager()
        self.ui_manager = _UiManager()
        self.unsaved_changes = False

    def mark_dirty(self) -> None:
        self.unsaved_changes = True

    def mark_clean(self) -> None:
        self.unsaved_changes = False


def _controller() -> tuple[CanvasController, ScreenElement]:
    graph = GraphManager()
    element = ScreenElement(1, 2, 11, 12, id="1", uuid_val="element-1")
    graph.add_element(element)
    controller = CanvasController(
        view=CanvasWidgetView(),
        graph_manager=graph,
        selection_manager=graph,
        elements_cache=graph.elements,
        main_window_logic=_MainWindowLogic(),
    )
    controller._selection_state.set_active(SelectionSubject.element(element.id))
    return controller, element


def _feature(feature_id: str) -> ImagePrimitiveFeature:
    return ImagePrimitiveFeature(
        id=feature_id,
        kind=FeatureKind.REGION,
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 20, "y": 20, "w": 10, "h": 10},
        ),
    )


def test_canonical_apply_failure_restores_observable_state() -> None:
    controller, selected_element = _controller()
    changed: list[str] = []
    created: list[str] = []
    selections: list[object] = []
    controller.features_changed_signal.connect(lambda: changed.append("features"))
    controller.feature_controller.feature_created.connect(created.append)
    controller.selection_subject_changed.connect(selections.append)

    with pytest.raises(RuntimeError, match="refresh failed"):
        with controller.canonical_markup_apply_transaction():
            controller.add_feature(_feature("feature-failed"))
            assert controller.main_window_logic.unsaved_changes is False
            controller.remove_feature("feature-failed")
            raise RuntimeError("refresh failed")

    assert controller.features_map == {}
    assert controller.selection_subject == SelectionSubject.element(selected_element.id)
    assert controller.selected_feature_id is None
    assert controller.main_window_logic.unsaved_changes is False
    assert changed == []
    assert created == []
    assert selections == []


def test_canonical_apply_commit_publishes_final_state_once() -> None:
    controller, _selected_element = _controller()
    changed: list[str] = []
    created: list[str] = []
    controller.features_changed_signal.connect(lambda: changed.append("features"))
    controller.feature_controller.feature_created.connect(created.append)

    with controller.canonical_markup_apply_transaction():
        controller.add_feature(_feature("feature-committed"))
        assert controller.main_window_logic.unsaved_changes is False

    assert list(controller.features_map) == ["feature-committed"]
    assert changed == ["features"]
    assert created == ["feature-committed"]
    assert controller.main_window_logic.unsaved_changes is True


def test_canonical_apply_is_one_project_command_and_round_trips() -> None:
    controller, _selected_element = _controller()
    service = ProjectUndoService(project_generation=0)
    controller.main_window_logic.project_undo_service = service

    with controller.canonical_markup_apply_transaction():
        controller.add_feature(_feature("feature-one"), select=False)
        controller.add_feature(_feature("feature-two"), select=False)

    assert service.stack.count() == 1
    assert service.is_clean is False
    assert set(controller.features_map) == {"feature-one", "feature-two"}
    assert service.undo().ok
    assert service.is_clean is True
    assert controller.features_map == {}
    assert service.redo().ok
    assert set(controller.features_map) == {"feature-one", "feature-two"}


def test_mandatory_participant_capture_failure_prevents_canonical_mutation() -> None:
    controller, _selected_element = _controller()
    service = ProjectUndoService(project_generation=0)
    controller.main_window_logic.project_undo_service = service
    entered = False
    owner = object()

    def fail_capture():
        raise RuntimeError("mandatory store unavailable")

    controller.canvas_project_state_participants.register(
        "mandatory-store",
        capture=fail_capture,
        restore=lambda _payload: None,
        owner=owner,
    )

    with pytest.raises(CanvasProjectParticipantError, match="capture failed"):
        with controller.canonical_markup_apply_transaction():
            entered = True
            controller.add_feature(_feature("must-not-exist"), select=False)

    assert entered is False
    assert controller.features_map == {}
    assert service.stack.count() == 0


def test_autosave_serializes_frozen_ui_thread_snapshot(tmp_path) -> None:
    controller, _selected_element = _controller()
    image = QImage(48, 48, QImage.Format.Format_RGB32)
    image.fill(QColor(12, 34, 56))
    controller.canvas_view.set_base_pixmap(QPixmap.fromImage(image))
    controller.canvas_layer_controller = SimpleNamespace(
        project_state=lambda: {
            "layers": [
                {"id": layer_id, "visible": True, "opacity": 1.0}
                for layer_id in (
                    "base",
                    "cv",
                    "annotations",
                    "features",
                    "agent",
                    "measurements",
                )
            ]
        }
    )
    controller.add_feature(_feature("feature-at-snapshot"), select=False)

    snapshot = controller.data_manager.capture_auto_save_snapshot()
    controller.add_feature(_feature("feature-after-snapshot"), select=False)
    target = tmp_path / "autosave.screph.json"

    assert isinstance(snapshot.canvas_controller.canvas_view.base_pixmap, QImage)
    results: list[bool] = []
    worker = Thread(
        target=lambda: results.append(
            controller.data_manager.save_annotations_from_snapshot(
                snapshot,
                str(target),
                project_name="AutoSave",
            )
        )
    )
    worker.start()
    worker.join(timeout=30)

    assert worker.is_alive() is False
    assert results == [True]

    payload = json.loads(target.read_text(encoding="utf-8"))
    feature_ids = {
        str(item.get("id") or "") for item in payload.get("image_features", [])
    }
    assert "feature-at-snapshot" in feature_ids
    assert "feature-after-snapshot" not in feature_ids


def test_autosave_snapshot_rejects_non_ui_thread_capture() -> None:
    controller, _selected_element = _controller()
    errors: list[BaseException] = []

    def capture() -> None:
        try:
            controller.data_manager.capture_auto_save_snapshot()
        except BaseException as exc:
            errors.append(exc)

    worker = Thread(target=capture)
    worker.start()
    worker.join(timeout=5)

    assert worker.is_alive() is False
    assert len(errors) == 1
    assert isinstance(errors[0], RuntimeError)
    assert "UI thread" in str(errors[0])
