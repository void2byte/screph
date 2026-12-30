"""Real Canvas document replacement preserves A until B is accepted."""
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from PySide6.QtTest import QSignalSpy

from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.selector.application.undo.undo_context_registry import UndoContextRegistry
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from tests.test_selector_canvas_project_load import saved_project as saved_project_fixture
from tests.test_selector_project_undo_service import _SetValueCommand


@pytest.fixture
def saved_project(qtbot, monkeypatch, tmp_path):
    return saved_project_fixture.__wrapped__(qtbot, monkeypatch, tmp_path)


def _authored_a(state):
    c = state.reader
    assert c.load_project(str(state.path))
    generation = c._project_generation
    history = ProjectUndoService(project_generation=generation, parent=c)
    c.main_window_logic.project_undo_service = history
    registry = UndoContextRegistry(project_generation=generation, parent=c)
    c.main_window_logic.undo_context_registry = registry
    registry.register(history.adapter, project_fallback=True)
    element = ScreenElement(1, 2, 11, 22, id="1", name="unsaved A",
                            properties={"runtime_array": np.array([1, 2, 3], dtype=np.uint8)})
    c.graph_manager.add_element(element)
    c.set_selection_subject(SelectionSubject.element("1"))
    c.hidden_element_ids.add("1")
    c.canvas_layer_controller.set_layer_state("annotations", True, 0.7, locked=True)
    model = {"value": 0}
    for before, after in ((0, 1), (1, 2)):
        assert history.execute(_SetValueCommand(
            model, before=before, after=after, label=f"A{after}", generation=generation
        )).ok
    assert history.undo().ok
    history.mark_external_dirty()
    return c, history, registry, element


@pytest.mark.parametrize("failure", ["missing", "apply", "apply_noop", "layers_noop", "accept"])
def test_failed_b_preserves_real_canvas_source_history_and_authority(saved_project, monkeypatch, failure):
    c, history, registry, element = _authored_a(saved_project)
    before = SimpleNamespace(
        source=c.image_source, pixmap=c.base_pixmap, context=c.image_context,
        generation=c._project_generation, source_revision=c.source_revision,
        context_revision=c.context_revision, path=c.current_project_file_path,
        project_id=c.data_manager.current_project_id, stack=history.stack,
        index=history.stack.index(), count=history.stack.count(), clean=history.stack.cleanIndex(),
        layer=c.canvas_layer_controller.stack, registry_keys=registry.keys(),
        active=registry.active_key, calibration=c.camera_calibration_project_service.library,
    )
    published = {name: QSignalSpy(getattr(c, name)) for name in (
        "project_data_loaded", "source_image_changed", "elements_changed_signal",
        "features_changed_signal", "selection_subject_changed", "selection_set_changed",
    )}
    handoff_reset = Mock()
    monkeypatch.setattr(
        "screen_selector.selector.application.code_tool_service.reset_code_tool_handoff_for_project_transition",
        handoff_reset,
    )
    target = str(saved_project.path)
    if failure == "missing":
        target = str(saved_project.path.with_name("missing.json"))
    elif failure == "apply":
        actual = c.canvas_layer_controller.replace_stack_silently
        calls = 0

        def fail_once(stack):
            nonlocal calls
            calls += 1
            actual(stack)
            if calls == 1:
                raise RuntimeError("failure after partial B apply")

        monkeypatch.setattr(c.canvas_layer_controller, "replace_stack_silently", fail_once)
    elif failure == "apply_noop":
        monkeypatch.setattr(c, "apply_prepared_project_load", lambda _prepared: None)
    elif failure == "layers_noop":
        # Restore of the old exact stack remains valid, but B was never applied.
        monkeypatch.setattr(c.canvas_layer_controller, "replace_stack_silently", lambda _stack: None)
    else:
        from screen_selector.selector.application.undo.document_reset import PreparedDocumentReset
        actual = PreparedDocumentReset.commit

        def fail_accept(plan):
            # A prepared history stage can fail before final authority swap.
            actual(plan)
            raise RuntimeError("failure before final Canvas acceptance")

        monkeypatch.setattr(PreparedDocumentReset, "commit", fail_accept)

    assert not c.load_project(target)

    assert c.image_source is before.source and c.base_pixmap is before.pixmap
    assert c.image_context is before.context
    assert (c._project_generation, c.source_revision, c.context_revision) == (
        before.generation, before.source_revision, before.context_revision)
    assert c.current_project_file_path == before.path
    assert c.data_manager.current_project_id == before.project_id
    assert c.elements_cache["1"] is element and element.name == "unsaved A"
    np.testing.assert_array_equal(element.properties["runtime_array"], [1, 2, 3])
    assert c._selection_state.active == SelectionSubject.element("1") and c.hidden_element_ids == {"1"}
    assert c.canvas_layer_controller.stack is before.layer
    assert c.camera_calibration_project_service.library is before.calibration
    assert history.stack is before.stack
    assert (history.stack.index(), history.stack.count(), history.stack.cleanIndex()) == (
        before.index, before.count, before.clean)
    assert history.can_redo and not history.is_clean and not history.is_quarantined
    assert registry.keys() == before.registry_keys and registry.active_key == before.active
    assert all(spy.count() == 0 for spy in published.values())
    handoff_reset.assert_not_called()
    assert c.data_manager.get_current_load_report()["errors"]


def test_success_accepts_once_then_publishes_receipt_even_if_source_projection_fails(saved_project, monkeypatch):
    c, history, registry, _element = _authored_a(saved_project)
    handler = SimpleNamespace(main_window_ref=c.main_window_logic)
    monkeypatch.setattr(c.main_window_logic, "action_handler", handler, raising=False)
    handoff_reset = Mock()
    monkeypatch.setattr(
        "screen_selector.selector.application.code_tool_service.reset_code_tool_handoff_for_project_transition",
        handoff_reset,
    )
    generation, source_revision, context_revision = c._project_generation, c.source_revision, c.context_revision
    old_stack = history.stack
    loaded = QSignalSpy(c.project_data_loaded)
    reset = QSignalSpy(history.history_replaced)
    monkeypatch.setattr(c.projection_hub, "publish_source", Mock(side_effect=RuntimeError("projection failed")))
    result = c.data_manager.load_annotations(str(saved_project.path))

    assert result.committed and result.receipt is not None
    assert c._project_generation == generation + 1
    assert (c.source_revision, c.context_revision) == (source_revision + 1, context_revision + 1)
    assert history.stack is not old_stack and history.stack.count() == 0 and history.is_clean
    assert registry.project_generation == generation + 1
    assert loaded.count() == 1 and reset.count() == 1
    handoff_reset.assert_called_once_with(handler)
    assert result.receipt.project_generation == c._project_generation
    assert any(item["message"] == "project_load_projection_failed" for item in result.report["warnings"])


def test_pm_postcommit_projection_failure_keeps_success(saved_project, monkeypatch, tmp_path):
    from screen_selector.selector.project_io import service
    from screen_selector.selector.project_io.history_store import ProjectHistoryStore

    c = saved_project.reader
    handler = SimpleNamespace(main_window_ref=SimpleNamespace(canvas_controller=c))
    monkeypatch.setattr(service, "_update_after_open", Mock(side_effect=RuntimeError("UI failed")))
    warning = Mock()
    monkeypatch.setattr(service.notifications, "warning", warning)

    assert service.open_project_path(handler, str(saved_project.path),
                                     history_store=ProjectHistoryStore(tmp_path / "history.json"))
    assert c.current_project_file_path == str(saved_project.path)
    warning.assert_called_once()


def test_real_canvas_rejects_pending_geometry_before_preparation(saved_project, monkeypatch):
    c, _history, _registry, element = _authored_a(saved_project)
    c._geometry_edit_manager.begin(element, original_context=c.image_context)
    reader = Mock(side_effect=AssertionError("must not read B while authoring"))
    monkeypatch.setattr("screen_selector.selector.persistence.project_package_reader.ProjectPackageReader.read", reader)

    assert not c.load_project(str(saved_project.path))
    reader.assert_not_called()
    assert c.elements_cache["1"] is element
    assert c._geometry_edit_manager.session is not None


def test_geometry_started_during_preparation_preserves_current_a(saved_project, monkeypatch):
    from screen_selector.selector.persistence import project_load_transaction

    c, _history, _registry, element = _authored_a(saved_project)
    generation = c._project_generation
    loaded = QSignalSpy(c.project_data_loaded)
    prepare = project_load_transaction.prepare_project_load

    def start_geometry(*args, **kwargs):
        result = prepare(*args, **kwargs)
        c._geometry_edit_manager.begin(element, original_context=c.image_context)
        return result

    monkeypatch.setattr(project_load_transaction, "prepare_project_load", start_geometry)
    assert not c.load_project(str(saved_project.path))

    assert c.elements_cache["1"] is element and c._geometry_edit_manager.session is not None
    assert c._project_generation == generation and not c.data_manager.project_load_blocked
    assert loaded.count() == 0


@pytest.mark.parametrize("projection", ["learning", "project_actions"])
def test_known_qt_loaded_observer_failure_becomes_receipt_warning(saved_project, projection):
    from screen_selector.selector.main_window import MainWindow

    c = saved_project.reader
    window = SimpleNamespace(canvas_controller=c)
    if projection == "learning":
        window.learning_workspace = SimpleNamespace(sync_project_context=Mock(side_effect=RuntimeError("sync failed")))
        observer = lambda: MainWindow._sync_learning_after_project_load(window)
    else:
        window.project_actions = SimpleNamespace(on_project_loaded=Mock(side_effect=RuntimeError("status failed")))
        observer = lambda: MainWindow.on_project_loaded(window)
    c.project_data_loaded.connect(observer)

    result = c.data_manager.load_annotations(str(saved_project.path))

    assert result.committed
    assert any(item.get("projection") == projection for item in result.report["warnings"])
    assert result.receipt.project_generation == c._project_generation


def test_failed_capture_index_reset_does_not_bind_old_index_to_b(monkeypatch):
    from screen_selector.selector import main_window

    index = SimpleNamespace(set_project_file_path=Mock(), load=Mock())
    record_warning = Mock()
    window = SimpleNamespace(
        canvas_controller=SimpleNamespace(current_project_file_path="B.json", data_manager=SimpleNamespace(
            record_project_load_projection_warning=record_warning)),
        _register_history_for_current_project=Mock(),
        _sync_capture_widget_project_context=Mock(),
        _sync_capture_project_context=Mock(side_effect=AssertionError("must not rebind index")),
        frame_bound_series_capture_controller=SimpleNamespace(reset_project_state=Mock(return_value=False)),
        frame_bound_image_series_index_service=index,
        action_handler=SimpleNamespace(refresh_save_profile_from_project=Mock()),
        frame_service=SimpleNamespace(startup_pending=True),
        tr=lambda value: value,
    )
    monkeypatch.setattr(main_window, "show_non_blocking_message_box", Mock())
    monkeypatch.setattr(main_window, "refresh_after_project_load", Mock())

    main_window.MainWindow._refresh_loaded_project_projections(window)

    index.set_project_file_path.assert_not_called()
    index.load.assert_not_called()
    window._sync_capture_project_context.assert_not_called()
    window._sync_capture_widget_project_context.assert_called_once()
    record_warning.assert_called_once_with("frame_bound_index", "RuntimeError")


def test_history_projection_failure_cannot_rebind_a_index_to_b(qtbot, monkeypatch, tmp_path):
    from screen_selector.selector import main_window
    from screen_selector.selector.application.frame_bound_image_series_index_service import (
        FrameBoundImageSeriesIndexService, read_frame_bound_image_series_index,
        write_frame_bound_image_series_index,
    )
    from screen_selector.selector.application.frame_bound_series_capture_controller import FrameBoundSeriesCaptureController
    from screen_selector.capture.domain.frame_bound_image_series_index import FrameBoundImageSeriesCapture, FrameBoundImageSeriesIndex

    source, target = tmp_path / "A.json", tmp_path / "B.json"
    capture_a = FrameBoundImageSeriesCapture(capture_id="capture-a", frame_index=1,
        image_series_entry_id="entry-a", bbox=(0, 0, 5, 5))
    capture_b = FrameBoundImageSeriesCapture(capture_id="capture-b", frame_index=2,
        image_series_entry_id="entry-b", bbox=(0, 0, 8, 8))
    index = FrameBoundImageSeriesIndexService()
    index.set_project_file_path(source)
    index.add_capture("area-a", capture_a)
    write_frame_bound_image_series_index(target, FrameBoundImageSeriesIndex().add_capture("area-b", capture_b))
    record_warning = Mock()
    window = SimpleNamespace(
        canvas_controller=SimpleNamespace(current_project_file_path=str(target), current_project_name="B",
            data_manager=SimpleNamespace(record_project_load_projection_warning=record_warning)),
        _register_history_for_current_project=Mock(side_effect=RuntimeError("temporal history failed")),
        _sync_capture_widget_project_context=Mock(),
        frame_bound_image_series_index_service=index,
        screen_capture_widget=SimpleNamespace(refresh_frame_bound_series_markers=Mock()),
        action_handler=SimpleNamespace(refresh_save_profile_from_project=Mock()),
        frame_service=SimpleNamespace(startup_pending=True), tr=lambda value: value,
    )
    window.frame_bound_series_capture_controller = FrameBoundSeriesCaptureController(window, index_service=index)
    monkeypatch.setattr(main_window, "refresh_after_project_load", Mock())

    main_window.MainWindow._refresh_loaded_project_projections(window)
    # A later generic label/context update must still refer to actual B data.
    main_window.MainWindow._sync_capture_project_context(window)
    index.save(target)

    restored = read_frame_bound_image_series_index(target)
    assert restored.captures_for_area("area-a") == ()
    assert restored.captures_for_area("area-b") == (capture_b,)
    record_warning.assert_called_once_with("history_registration", "RuntimeError")
