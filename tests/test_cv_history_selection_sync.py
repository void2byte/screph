from types import SimpleNamespace

import numpy as np
from PySide6.QtCore import QCoreApplication, QRectF
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QLabel, QWidget

from screen_selector.cv.history.integration import (
    clear_context_edit_pending,
    discard_element_history,
    init_history,
    mark_context_edit_pending,
    save_to_history,
    sync_to_selected_element,
)
from screen_selector.cv.results.cv_saver import _selection_context_payload
from screen_selector.cv.history.manager import HistoryManager, HistoryState
from screen_selector.shared.selection_context import SelectionContextToken
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec, serialize_pipeline_spec


class _OutputBar:
    def __init__(self):
        self.outputs = None

    def set_preview_outputs(self, outputs):
        self.outputs = tuple(outputs)


class _Panel(QWidget):
    pass


def _panel(qtbot, *, selected_id="area-1"):
    preview = QLabel()
    preview.resize(240, 160)
    qtbot.addWidget(preview)
    source = QImage(40, 30, QImage.Format.Format_RGB888)
    source.fill(0x336699)
    preview.setPixmap(QPixmap.fromImage(source))
    panel = _Panel()
    qtbot.addWidget(panel)
    panel.mw = SimpleNamespace(
        selection_manager=SimpleNamespace(selected_element_id=selected_id),
        canvas_controller=SimpleNamespace(
            selection_subject=SimpleNamespace(id=selected_id)
        ),
    )
    panel.preview = preview
    panel.preview_outputs_bar = _OutputBar()
    panel.metrics_label = QLabel()
    panel.pipeline_editor = None
    panel.method_params_editor = None
    panel.last_mask = np.full((6, 8), 255, dtype=np.uint8)
    panel.last_contours = None
    panel.last_detections = [{"id": "det-1"}]
    panel.last_elements = None
    panel.last_text = "detected text"
    panel.last_metrics = {"objects": 1}
    panel.last_roi = np.full((6, 8, 3), 32, dtype=np.uint8)
    panel.last_roi_rect = QRectF(10, 20, 8, 6)
    panel._format_metrics_label = lambda _mode: "restored metrics"
    init_history(panel)
    return panel


def test_history_manager_keeps_undo_redo_scoped_to_selected_element():
    manager = HistoryManager()
    manager.push(HistoryState(id="a1", selection_element_id="area-a"))
    manager.push(HistoryState(id="b1", selection_element_id="area-b"))
    manager.push(HistoryState(id="a2", selection_element_id="area-a"))

    restored = manager.restore_latest_for_selection("area-a")

    assert restored is not None and restored.id == "a2"
    assert manager.can_undo() is True
    assert manager.undo().id == "a1"
    assert manager.can_redo() is True
    assert manager.redo().id == "a2"


def test_save_and_reselect_restores_roi_result_and_preview(qtbot):
    panel = _panel(qtbot)
    step_preview = QImage(18, 12, QImage.Format.Format_RGB888)
    step_preview.fill(0xCC8844)
    panel._pipeline_step_previews = [
        {"idx": 1, "type": "canny", "qimg": step_preview}
    ]
    save_to_history(panel)

    panel.last_mask = None
    panel.last_detections = None
    panel.last_text = None
    panel.last_metrics = {}
    panel.last_roi = None
    panel.last_roi_rect = None
    panel.preview.clear()
    panel._pipeline_step_previews = []

    restored = sync_to_selected_element(panel, "area-1")

    assert restored is True
    assert panel.last_roi_rect == QRectF(10, 20, 8, 6)
    assert panel.last_roi.shape == (6, 8, 3)
    assert panel.last_mask.shape == (6, 8)
    assert panel.last_detections == [{"id": "det-1"}]
    assert panel.last_text == "detected text"
    assert panel.last_metrics == {"objects": 1}
    assert panel.preview.pixmap() is not None
    assert panel.preview.pixmap().isNull() is False
    assert panel.metrics_label.text() == "restored metrics"
    assert len(panel._pipeline_step_previews) == 1
    assert panel._pipeline_step_previews[0]["type"] == "canny"
    assert panel._pipeline_step_previews[0]["qimg"].isNull() is False


def test_selecting_unprocessed_area_shows_crop_and_clears_previous_result(
    qtbot,
    monkeypatch,
):
    panel = _panel(qtbot, selected_id="area-new")
    crop = np.full((12, 16, 3), (10, 20, 30), dtype=np.uint8)
    monkeypatch.setattr(
        "screen_selector.cv.utils.roi.get_selected_roi",
        lambda _panel: (crop, QRectF(4, 5, 16, 12)),
    )

    restored = sync_to_selected_element(panel, "area-new")

    assert restored is False
    assert panel.last_mask is None
    assert panel.last_detections is None
    assert panel.last_text is None
    assert panel.last_roi_rect == QRectF(4, 5, 16, 12)
    assert np.array_equal(panel.last_roi, crop)
    assert panel.preview.pixmap() is not None
    assert panel.preview_outputs_bar.outputs == ()
    assert panel.metrics_label.text() == QCoreApplication.translate(
        "CVHistoryIntegration",
        "Показано исходное изображение области. Выберите операцию и нажмите «Запустить и сохранить», чтобы увидеть результат.",
    )


def test_reselect_after_restart_loads_saved_linear_step_preview(
    qtbot,
    monkeypatch,
    tmp_path,
):
    panel = _panel(qtbot)
    image = QImage(24, 16, QImage.Format.Format_RGB888)
    image.fill(0x884422)
    preview_path = tmp_path / "step.png"
    assert image.save(str(preview_path), "PNG")
    spec = PipelineSpec(steps=[StepSpec(id="step-1", type="canny")])
    refreshed = []

    class _Workspace:
        def set_spec(self, value, silent=False):
            self.spec = value

        def select_runtime_mode(self, value):
            self.runtime = value

        def refresh_runtime_previews(self):
            refreshed.append(True)

        def get_spec(self):
            return self.spec

        def get_graph_spec(self):
            return None

        def get_runtime_mode_key(self):
            return self.runtime

    workspace = _Workspace()
    panel.pipeline_editor = workspace
    panel.mw.canvas_controller = SimpleNamespace(
        data_manager=SimpleNamespace(
            current_project_dir=str(tmp_path),
            current_artifact_root_rel="artifacts",
            current_manifest_index=object(),
        )
    )
    metadata = {
        "run_id": "run-1",
        "config_snapshot": {
            "linear_pipeline_spec": serialize_pipeline_spec(spec),
            "metadata": {
                "selection_context": {"element_id": "area-1"},
            },
        },
        "metrics": {"runtime": "linear_pipeline"},
        "assets": [
            {
                "kind": "pipeline_step_preview",
                "path": str(preview_path),
                "metadata": {
                    "trace_ordinal": 0,
                    "step_index": 1,
                    "step_type": "canny",
                },
            }
        ],
    }
    monkeypatch.setattr(
        "screen_selector.selector.persistence.project_cv_store.build_cv_entry_projections_for_element",
        lambda **_kwargs: [SimpleNamespace(cv_metadata=metadata)],
    )
    monkeypatch.setattr(
        "screen_selector.cv.history.integration.set_current_algo_mode",
        lambda *_args, **_kwargs: True,
    )
    crop = np.full((10, 14, 3), 20, dtype=np.uint8)
    monkeypatch.setattr(
        "screen_selector.cv.utils.roi.get_selected_roi",
        lambda _panel: (crop, QRectF(2, 3, 14, 10)),
    )

    restored = sync_to_selected_element(panel, "area-1")

    assert restored is True
    assert len(panel._pipeline_step_previews) == 1
    assert panel._pipeline_step_previews[0]["type"] == "canny"
    assert panel._pipeline_step_previews[0]["qimg"].isNull() is False
    assert refreshed
    assert "из ресурсов сохранённого запуска" in panel.metrics_label.text()


def test_saved_run_without_selection_context_is_not_recomputed(
    qtbot,
    monkeypatch,
    tmp_path,
):
    panel = _panel(qtbot)
    spec = PipelineSpec(steps=[StepSpec(id="step-1", type="canny")])

    class _Workspace:
        def set_spec(self, value, silent=False):
            self.spec = value

        def select_runtime_mode(self, value):
            self.runtime = value

        def refresh_runtime_previews(self):
            pass

        def get_spec(self):
            return self.spec

        def get_graph_spec(self):
            return None

        def get_runtime_mode_key(self):
            return self.runtime

    panel.pipeline_editor = _Workspace()
    panel.mw.canvas_controller = SimpleNamespace(
        data_manager=SimpleNamespace(
            current_project_dir=str(tmp_path),
            current_artifact_root_rel="artifacts",
            current_manifest_index=object(),
        )
    )
    metadata = {
        "run_id": "legacy-run",
        "config_snapshot": {
            "linear_pipeline_spec": serialize_pipeline_spec(spec),
        },
        "assets": [],
    }
    monkeypatch.setattr(
        "screen_selector.selector.persistence.project_cv_store.build_cv_entry_projections_for_element",
        lambda **_kwargs: [SimpleNamespace(cv_metadata=metadata)],
    )
    monkeypatch.setattr(
        "screen_selector.cv.history.integration.set_current_algo_mode",
        lambda *_args, **_kwargs: True,
    )
    crop = np.full((10, 14, 3), 20, dtype=np.uint8)
    monkeypatch.setattr(
        "screen_selector.cv.utils.roi.get_selected_roi",
        lambda _panel: (crop, QRectF(2, 3, 14, 10)),
    )
    force_save_values = []

    class _Frame:
        mask = None
        contours = None
        detections = None
        elements = None
        text = None
        preview_qimg = None

        def metrics_with_status(self):
            return {"runtime": "linear_pipeline"}

    def _run(panel_arg, roi, spec_arg, *, force_save=False):
        force_save_values.append(force_save)
        qimg = QImage(14, 10, QImage.Format.Format_RGB888)
        qimg.fill(0x224466)
        panel_arg._pipeline_step_previews = [
            {"idx": 1, "type": "canny", "qimg": qimg}
        ]
        return _Frame()

    monkeypatch.setattr(
        "screen_selector.cv.pipeline.facade.run_pipeline_frame",
        _run,
    )

    restored = sync_to_selected_element(panel, "area-1")

    assert restored is True
    assert force_save_values == []
    assert panel._pipeline_step_previews == []
    assert panel._selection_context_status == "stale"

    cleared = sync_to_selected_element(
        panel,
        "area-1",
        stale_policy="clear",
    )

    assert cleared is False
    assert panel._selection_context_status == "current"
    assert panel.metrics_label.text() == QCoreApplication.translate(
        "CVHistoryIntegration",
        "Показано исходное изображение области. Выберите операцию и нажмите «Запустить и сохранить», чтобы увидеть результат.",
    )


def test_history_does_not_restore_same_element_id_from_another_project(qtbot):
    manager = HistoryManager()
    first = SelectionContextToken(
        project_ref="project-a",
        element_id="1",
        geometry_revision=2,
        source_revision=3,
    )
    manager.push(
        HistoryState(
            mode="Edges",
            selection_element_id="1",
            context_token=first.to_dict(),
        )
    )
    second = SelectionContextToken.from_value(
        {**first.to_dict(), "project_ref": "project-b"}
    )

    assert manager.restore_latest_for_context(second) is None
    stale, reason = manager.restore_latest_stale_for_context(second)
    assert stale is None
    assert reason == ""


def test_discarding_inactive_element_keeps_active_pipeline_preview(qtbot):
    panel = _panel(qtbot, selected_id="area-active")
    active_preview = QImage(18, 12, QImage.Format.Format_RGB888)
    active_preview.fill(0x336699)
    panel._pipeline_step_previews = [
        {"idx": 1, "type": "canny", "qimg": active_preview}
    ]
    save_to_history(panel)
    panel._history_manager.push(
        HistoryState(
            selection_element_id="area-inactive",
            context_token=SelectionContextToken(
                element_id="area-inactive"
            ).to_dict(),
        )
    )
    panel._history_manager.restore_latest_for_selection("area-active")

    removed = discard_element_history(panel, "area-inactive")

    assert removed == 1
    assert len(panel._pipeline_step_previews) == 1
    assert panel._pipeline_step_previews[0]["type"] == "canny"


def test_discarding_earlier_inactive_history_preserves_current_state():
    manager = HistoryManager()
    manager.push(HistoryState(id="inactive", selection_element_id="area-old"))
    manager.push(HistoryState(id="active", selection_element_id="area-active"))
    manager.push(HistoryState(id="later", selection_element_id="area-later"))
    manager.jump_to("active")

    removed = manager.discard_selection("area-old")

    assert removed == 1
    assert manager.get_current() is not None
    assert manager.get_current().id == "active"


def test_stale_result_context_cannot_be_relabelled_as_current():
    current = SelectionContextToken(
        project_ref="project-a",
        element_id="area-1",
        geometry_revision=2,
    )
    panel = SimpleNamespace(
        _selection_context_status="stale",
        _selection_context_stale_reason="geometry_changed",
        current_selection_context_token=lambda: current,
    )

    try:
        _selection_context_payload(panel)
    except RuntimeError as exc:
        assert "stale or unfinished" in str(exc)
    else:
        raise AssertionError("Stale CV results must not receive the current context token")


def test_geometry_edit_pending_clear_restores_previous_context_status(qtbot):
    label = QLabel()
    qtbot.addWidget(label)
    panel = SimpleNamespace(
        selection_context_status_label=label,
        _selection_context_status="stale",
        _selection_context_stale_reason="source_changed",
    )

    mark_context_edit_pending(panel)
    assert panel._selection_context_status == "editing"

    clear_context_edit_pending(panel)

    assert panel._selection_context_status == "stale"
    assert panel._selection_context_stale_reason == "source_changed"
    assert "устарел" in label.text()
