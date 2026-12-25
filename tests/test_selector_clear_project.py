"""Explicit cleanup scopes, confirmation lifetime and durable empty state."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, Qt, QTranslator
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QWidget

from screen_selector.capture.domain.external_sources import (
    MediaSourceSpec,
    SOURCE_KIND_IMAGE_FOLDER,
)
from screen_selector.capture.domain.project_timeline_state import (
    read_project_timeline_state,
)
from screen_selector.selector.application import project_lifecycle_service as lifecycle
from screen_selector.selector.application.canvas.workspace.layer_controller import (
    CanvasLayerController,
)
from screen_selector.selector.application.undo.project_undo_service import (
    ProjectUndoService,
)
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.ui.dialogs.clear_project_dialog import (
    ClearProjectDialog,
    confirm_clear_current_project,
)
from test_canvas_frame_picking import _mark_dataset
from test_project_timeline_state import _timeline_state
from test_selector_canvas_selection_area_multi_selection import _make_controller
from test_selector_new_project_lifecycle import _Handler, _MainWindow
from test_selector_tools_panel import ToolsPanel


@pytest.fixture
def project(qtbot, tmp_path):
    canvas, view, frame, feature = _make_controller()
    qtbot.addWidget(view)
    canvas.canvas_layer_controller = CanvasLayerController(
        canvas_view=view,
        canvas_controller=canvas,
        parent=view,
    )
    window = _MainWindow(unsaved_changes=True)
    window.settings_manager = canvas.main_window_logic.settings_manager
    window.ui_manager = canvas.main_window_logic.ui_manager
    window.canvas_controller = canvas
    canvas.main_window_logic = window
    manager = canvas.data_manager
    manager.auto_save_base_dir = str(tmp_path / "autosave")
    image = QImage(100, 100, QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.red)
    context = CanvasImageContext.from_image_size(
        width=100,
        height=100,
        capture_context={"capture_origin": {"x": 123, "y": 456}},
    )
    canvas.set_image_source(CanvasImageSource.from_qimage(image, context=context))
    manager.set_current_capture_context(canvas.image_context.to_capture_context())
    source = canvas.image_source
    frame.properties["geometry_source_revision"] = (
        canvas.geometry_source_revision_token()
    )
    _mark_dataset(frame)
    canvas.set_selection_set(element_ids=[frame.id], feature_ids=[feature.id])
    canvas.hidden_element_ids.add(frame.id)

    images = tmp_path / "timeline"
    images.mkdir()
    image_path = images / "frame.png"
    assert image.save(str(image_path))
    timeline = _timeline_state(
        sources=[
            MediaSourceSpec(
                kind=SOURCE_KIND_IMAGE_FOLDER,
                path=str(images),
                frame_count=1,
                resolved_frame_paths=(str(image_path),),
            )
        ],
        frame_counts=[1],
    )
    window.screen_capture_widget.frame_count = 1
    window.screen_capture_widget.project_timeline_state = timeline
    history = ProjectUndoService(project_generation=canvas._project_generation)
    window.project_undo_service = history
    from screen_selector.selector.application.undo.canvas.gateway import CanvasProjectMutationGateway
    gateway = CanvasProjectMutationGateway(canvas, history)
    gateway.run_element_mutation(
        [frame.id], lambda: setattr(frame, "name", "old annotation"), label="Rename frame"
    )
    window._reset_undo_history_for_current_project = lambda *, initially_clean: (
        history.reset_for_document(
            canvas._project_generation, initially_clean=initially_clean
        )
    )
    handler = _Handler(window)
    yield handler, source, timeline
    manager.stop_auto_save()
    history.stack.clear()
    view.close()


@pytest.mark.parametrize("preserve_source", [True, False], ids=["markup", "everything"])
def test_cleanup_replaces_autosave_and_rejects_old_snapshot(
    project, tmp_path, preserve_source
):
    handler, source, timeline = project
    window = handler.main_window_ref
    canvas = window.canvas_controller
    manager = canvas.data_manager
    old_project_id = manager.current_project_id
    old_generation = canvas._project_generation
    named_path = tmp_path / "saved.json"
    assert manager.save_annotations(str(named_path)), manager.current_save_diagnostics
    canvas.current_project_file_path = str(named_path)
    canvas.current_project_name = "Saved"
    named_bytes = named_path.read_bytes()
    snapshot = manager.capture_auto_save_snapshot()
    assert manager.save_auto_save_now()[0], manager.current_save_diagnostics
    old_autosave_generation = manager._autosave_generation
    autosave_path = Path(manager.get_auto_save_filepath())
    before = json.loads(autosave_path.read_text(encoding="utf-8"))
    assert before["gui_elements"] and before["image_features"]
    assert before["capture_context"]["capture_origin"] == {"x": 123, "y": 456}
    source = canvas.image_source

    assert lifecycle.clear_current_project(handler, preserve_source=preserve_source)

    assert canvas._project_generation == old_generation + 1
    assert manager.current_project_id != old_project_id
    assert (
        not canvas.elements_cache and not canvas.features_map and not canvas.edges_map
    )
    assert not canvas.selection_set and not canvas.hidden_element_ids
    assert window.project_undo_service.stack.count() == 0
    assert (
        canvas.current_project_file_path is None and canvas.current_project_name is None
    )
    assert window.frame_bound_series_capture_controller.reset_calls == 1
    assert window.info_panel_controller.calls == [
        "clear_all_displays",
        "refresh_element_tree",
    ]
    assert not window.unsaved_changes
    if preserve_source:
        assert canvas.image_source.image == source.image
        assert (
            canvas.image_context.source_image_sha256
            == source.context.source_image_sha256
        )
        assert canvas.image_context.capture_origin == source.context.capture_origin
        assert canvas.base_pixmap.toImage() == source.to_pixmap().toImage()
        assert window.screen_capture_widget.project_timeline_state is timeline
        assert window.screen_capture_widget.clear_calls == 0
    else:
        assert canvas.image_source is None and canvas.base_pixmap is None
        assert window.screen_capture_widget.frame_count == 0
        assert window.screen_capture_widget.project_timeline_state is None
        assert window.screen_capture_widget.clear_calls == 1

    clean_bytes = autosave_path.read_bytes()
    saved = json.loads(clean_bytes)
    assert (
        not saved["gui_elements"] and not saved["image_features"] and not saved["edges"]
    )
    saved_timeline = read_project_timeline_state(autosave_path)
    if preserve_source:
        assert saved_timeline.timeline_id == timeline.timeline_id
        assert saved_timeline.current_frame == timeline.current_frame
        assert (
            saved["capture_context"]["source_image_hash"]
            == source.context.source_image_sha256
        )
        assert saved["capture_context"]["capture_origin"] == {"x": 123, "y": 456}
        image_ref = saved["capture_context"]["source_image_ref"]
        assert not QImage(str(autosave_path.parent / image_ref)).isNull()
    else:
        assert saved_timeline is None
        assert not saved["capture_context"]["source_image_ref"]
        assert not saved["capture_context"]["source_image_hash"]
    assert manager.save_annotations_from_snapshot(
        snapshot,
        str(autosave_path),
        expected_autosave_generation=old_autosave_generation,
    )
    assert autosave_path.read_bytes() == clean_bytes
    assert named_path.read_bytes() == named_bytes
    assert (tmp_path / "timeline" / "frame.png").is_file()


@pytest.fixture
def confirmation(qtbot, monkeypatch):
    window = QWidget()
    qtbot.addWidget(window)
    manager = SimpleNamespace(
        timeline_id="timeline", timeline_revision=1,
        external_source_generation=0, current_frame=0, frame_count=2,
    )
    manager.timeline_mapping_service = lambda: SimpleNamespace(
        resolve_placement=lambda index: SimpleNamespace(source_frame_ref=SimpleNamespace(
            asset_id="asset", asset_revision_id="revision", source_frame_ordinal=index
        ))
    )
    window.screen_capture_widget = SimpleNamespace(
        controller=SimpleNamespace(model=SimpleNamespace(frame_manager=manager)),
        get_frame_count=lambda: manager.frame_count,
    )
    image = QImage(8, 8, QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.red)
    context = CanvasImageContext.from_image_size(width=8, height=8, capture_context={
        "preview_timeline_context": {
            "timeline_id": "timeline", "timeline_revision": 1, "frame_index": 0,
            "source_ref": "asset@revision", "frame_ref": "asset@revision:0",
        },
    })
    window.canvas_controller = SimpleNamespace(
        _project_generation=1, source_revision=1,
        current_project_file_path="saved.json",
        data_manager=SimpleNamespace(current_project_id="old"),
        image_source=CanvasImageSource.from_qimage(
            image, context=context, source_ref="asset@revision", frame_ref="asset@revision:0"
        ),
    )
    messages = []
    window.update_status_bar = messages.append
    handler = SimpleNamespace(main_window_ref=window)
    calls = []
    monkeypatch.setattr(
        lifecycle, "clear_current_project", lambda h, **kw: calls.append((h, kw))
    )
    window.show()
    return handler, calls, messages


@pytest.mark.parametrize(
    "action", ["markup", "all", "cancel", "escape", "enter", "close"]
)
def test_confirmation_routes_only_explicit_destructive_choice(
    qtbot, confirmation, action
):
    handler, calls, _messages = confirmation
    confirm_clear_current_project(handler)
    dialog = handler._clear_project_dialog
    assert dialog.isVisible() and not dialog.isModal()
    assert dialog.defaultButton() is dialog.cancel_button
    assert dialog.escapeButton() is dialog.cancel_button
    assert calls == []
    confirm_clear_current_project(handler)
    assert handler._clear_project_dialog is dialog
    if action in {"escape", "enter"}:
        qtbot.keyClick(
            dialog, Qt.Key.Key_Escape if action == "escape" else Qt.Key.Key_Return
        )
    elif action == "close":
        dialog.close()
    else:
        qtbot.mouseClick(getattr(dialog, f"{action}_button"), Qt.MouseButton.LeftButton)
    assert handler._clear_project_dialog is None
    assert calls == (
        [(handler, {"preserve_source": action == "markup"})]
        if action in {"markup", "all"}
        else []
    )


@pytest.mark.parametrize("change", [
    "project", "project_generation", "loaded_image", "selected_frame",
    "timeline", "timeline_revision", "source_generation", "new_captured_frame",
])
def test_modeless_confirmation_does_not_clear_replacement_project(
    qtbot, confirmation, change
):
    handler, calls, messages = confirmation
    confirm_clear_current_project(handler)
    dialog = handler._clear_project_dialog
    canvas = handler.main_window_ref.canvas_controller
    manager = handler.main_window_ref.screen_capture_widget.controller.model.frame_manager
    if change == "project":
        canvas.data_manager.current_project_id = "new"
    elif change == "project_generation":
        canvas._project_generation += 1
    elif change == "loaded_image":
        image = QImage(8, 8, QImage.Format.Format_RGBA8888)
        image.fill(Qt.GlobalColor.blue)
        canvas.image_source = CanvasImageSource.from_qimage(image)
        canvas.source_revision += 1
    elif change == "selected_frame":
        manager.current_frame = 1
    elif change == "timeline":
        manager.timeline_id = "new-timeline"
    elif change == "timeline_revision":
        manager.timeline_revision += 1
    elif change == "source_generation":
        manager.external_source_generation += 1
    else:
        manager.frame_count += 1
        manager.current_frame += 1
        manager.timeline_revision += 1
    qtbot.mouseClick(dialog.all_button, Qt.MouseButton.LeftButton)
    assert not calls
    assert messages
    assert handler._clear_project_dialog is None


def test_same_selected_frame_republication_keeps_clear_confirmation_valid(qtbot, confirmation):
    handler, calls, messages = confirmation
    confirm_clear_current_project(handler)
    dialog = handler._clear_project_dialog
    canvas = handler.main_window_ref.canvas_controller
    source = canvas.image_source
    canvas.image_source = CanvasImageSource.from_qimage(
        source.image.copy(), context=source.context,
        source_ref=source.source_ref, frame_ref=source.frame_ref,
    )
    canvas.source_revision += 1
    qtbot.mouseClick(dialog.markup_button, Qt.MouseButton.LeftButton)
    assert calls == [(handler, {"preserve_source": True})]
    assert not messages


def test_same_frame_refs_with_changed_pixels_make_clear_confirmation_stale(qtbot, confirmation):
    handler, calls, messages = confirmation
    confirm_clear_current_project(handler)
    dialog = handler._clear_project_dialog
    # Deliberate in-place mutation also must not change the frozen dialog pixels.
    source = handler.main_window_ref.canvas_controller.image_source
    source.image.setPixelColor(0, 0, Qt.GlobalColor.blue)
    qtbot.mouseClick(dialog.all_button, Qt.MouseButton.LeftButton)
    assert not calls
    assert messages


def test_pending_screenshot_does_not_block_clear_confirmation(qtbot, confirmation):
    handler, calls, messages = confirmation
    confirm_clear_current_project(handler)
    dialog = handler._clear_project_dialog
    handler.main_window_ref.screenshot_service = SimpleNamespace(screenshot_pending=True)
    qtbot.mouseClick(dialog.all_button, Qt.MouseButton.LeftButton)
    assert calls == [(handler, {"preserve_source": False})]
    assert not messages


def test_cleanup_cancels_pending_explicit_capture():
    from unittest.mock import Mock
    window = _MainWindow(unsaved_changes=True)
    window.frame_service = SimpleNamespace(cancel_pending_capture=Mock())
    handler = _Handler(window)
    assert lifecycle.clear_current_project(handler, preserve_source=False)
    window.frame_service.cancel_pending_capture.assert_called_once()
    assert window.canvas_controller.clear_calls == 1
    assert window.canvas_controller.data_manager.autosave_calls == 1


def test_retained_capture_context_does_not_leak_to_different_pixels(project):
    handler, _source, _timeline = project
    manager = handler.main_window_ref.canvas_controller.data_manager
    assert manager.save_auto_save_now()[0], manager.current_save_diagnostics
    other_image = QImage(100, 100, QImage.Format.Format_RGBA8888)
    other_image.fill(Qt.GlobalColor.blue)
    context = manager.build_capture_context(base_image=other_image)
    assert context["capture_origin"] != {"x": 123, "y": 456}


def test_cleanup_reports_failed_autosave_and_keeps_project_dirty(monkeypatch):
    window = _MainWindow(unsaved_changes=True)
    handler = _Handler(window)
    window.canvas_controller.data_manager.autosave_result = False
    errors = []
    monkeypatch.setattr(
        lifecycle.notifications, "critical", lambda *args: errors.append(args)
    )
    assert not lifecycle.clear_current_project(handler, preserve_source=False)
    assert window.canvas_controller.clear_calls == 1
    assert window.screen_capture_widget.clear_calls == 1
    assert window.unsaved_changes and window.clean_calls == 0
    assert errors


@pytest.mark.parametrize(
    "locale, label",
    [
        ("ru_RU", "Очистить всё"),
        ("en_US", "Clear everything"),
        ("zh_CN", "清除所有内容"),
    ],
)
def test_cleanup_dialog_initial_and_live_translations(qtbot, qapp, locale, label):
    existing_dialog = ClearProjectDialog()
    panel = ToolsPanel()
    qtbot.addWidget(existing_dialog)
    qtbot.addWidget(panel)
    translator = QTranslator()
    catalogs = Path(__file__).resolve().parents[1] / "i18n"
    assert translator.load(str(catalogs / f"{locale}_auto.qm"))
    qapp.installTranslator(translator)
    try:
        qapp.sendEvent(existing_dialog, QEvent(QEvent.Type.LanguageChange))
        panel.retranslate_ui()
        new_dialog = ClearProjectDialog()
        qtbot.addWidget(new_dialog)
        for dialog in (existing_dialog, new_dialog):
            assert dialog.all_button.text() == label
            assert dialog.defaultButton() is dialog.cancel_button
            assert dialog.windowTitle() == translator.translate(
                "ClearProjectDialog", "Очистить текущий проект?"
            )
        assert panel.clear_project_btn.text() == translator.translate(
            "ToolsPanel", "Очистить проект…"
        )
        assert panel.clear_project_btn.accessibleName() == translator.translate(
            "ToolsPanel", "Очистить текущий проект"
        )
    finally:
        qapp.removeTranslator(translator)
