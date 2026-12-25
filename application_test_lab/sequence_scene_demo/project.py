"""Native project Save/Open gestures and read-only package verification."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialogButtonBox, QInputDialog, QLineEdit

from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
from ..demo_timing import emit_timing
from .fixture import COUNT


def preserve_experiment_library(ex):
    manager = ex.selector.canvas_controller.data_manager
    original = manager.get_current_sequence_experiment_library_state()
    ex.audit.watch("sequence_experiment_library", lambda: sha256(json.dumps(
        manager.get_current_sequence_experiment_library_state(), sort_keys=True,
        ensure_ascii=False).encode("utf-8")).hexdigest())
    ex.defer(manager.set_current_sequence_experiment_library_state, **original)


def save_initial_project(nav):
    ex, handler = nav.ex, nav.ex.selector.action_handler
    profile = handler.get_save_profile()
    handler.set_save_profile(replace(profile, open_code_tool_after_save=False, save_scope="current_project",
        result_project=replace(profile.result_project,
            agent_documents=replace(profile.result_project.agent_documents, enabled=False),
            python_environment=replace(profile.result_project.python_environment,
                enabled=False, allow_network=False, sync_dependencies=False))), persist_user_settings=False)
    previous_dir = handler.default_save_dir
    ex.defer(setattr, handler, "default_save_dir", previous_dir)
    handler.default_save_dir = str(ex.output / "projects")
    dialog, click = yield from nav.dialogs.open(ex.selector.tools_panel.save_btn, QInputDialog, ex.selector)
    field = dialog.findChild(QLineEdit)
    if field is None:
        raise RuntimeError("Project name dialog has no native text field")
    yield from ex.presentation.click(field)
    QTest.keyClick(field, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClicks(field, "scene_boundaries")
    yield from nav.dialogs.finish(dialog, QDialogButtonBox.StandardButton.Ok, ex.selector, click)
    path = Path(ex.selector.canvas_controller.current_project_file_path).resolve(strict=True)
    if not path.is_relative_to(ex.output.resolve()):
        raise AssertionError("Scene project was saved outside its owned output directory")
    package = ProjectPackageReader().read(str(path))
    if not package.ok:
        raise AssertionError("Initial scene project does not reopen through the project package reader")
    nav.project_path = path
    emit_timing(ex, "action_complete", action="sequence_initial_project_saved", project=str(path))
    receipt = dict(project=str(path), source_project_saved=True, experiment_roundtrip_verified=False)
    ex.final_evidence["sequence_initial_project"] = receipt
    return [receipt]


def read_saved_library(path):
    from screen_selector.selector.persistence.sequence_experiment_artifacts import (
        load_sequence_experiment_project_artifact,
    )
    package = ProjectPackageReader().read(str(path))
    if not package.ok:
        raise AssertionError("Saved scene project package is not readable")
    loaded = load_sequence_experiment_project_artifact(project_payload=package.payload,
        project_dir=package.project_dir, artifact_root_rel=package.artifact_root_rel)
    if not loaded.ok or loaded.library is None:
        raise AssertionError("Saved scene project has no verified experiment library: " + loaded.error)
    return package, loaded.library


def save_project_with_experiment(nav, manifest):
    ex = nav.ex
    if Path(ex.selector.canvas_controller.current_project_file_path).resolve() != nav.project_path:
        raise AssertionError("Project save destination changed before saving the experiment")
    # The existing current_project save profile commits through the normal button.
    yield from ex.presentation.click(ex.selector.tools_panel.save_btn)
    package, library = read_saved_library(nav.project_path)
    restored = next((item for item in library.experiments if item.experiment_id == manifest.experiment_id), None)
    if restored is None or restored.to_dict() != manifest.to_dict():
        raise AssertionError("Project Save did not publish the exact selected experiment")
    nav.saved_project_digest = sha256(nav.project_path.read_bytes()).hexdigest()
    nav.saved_canonical_digest = package.canonical_content_sha256
    nav.capture_scope.remember_saved_project(nav.project_path, package.canonical_project_path,
        nav.saved_project_digest, nav.saved_canonical_digest, nav.manifest, nav.frozen)
    emit_timing(ex, "action_complete", action="sequence_experiment_project_saved",
                project=str(nav.project_path), experiment_id=manifest.experiment_id,
                canonical_sha256=package.canonical_content_sha256)
    return library


def reopen_project(nav):
    from screen_selector.selector.project_io.dialog import ProjectManagerDialog
    from screen_selector.selector.project_io.table_model import ENTRY_ROLE
    ex = nav.ex
    project_id = ex.selector.canvas_controller.data_manager.current_project_id
    generation = nav.workspace.snapshot.context.project_revision
    nav.capture_scope.close_framing()
    manager, click = yield from nav.dialogs.open(ex.selector.tools_panel.load_btn, ProjectManagerDialog, ex.selector)
    tree = manager.projects_tree
    yield ex.wait(lambda: tree.model().rowCount() > 0, "Менеджер показал сохранённый проект", 20)
    indexes = []
    for row in range(tree.model().rowCount()):
        index = tree.model().index(row, 0)
        entry = index.data(ENTRY_ROLE)
        if entry is not None and Path(entry.open_path).resolve() == nav.project_path:
            indexes.append(index)
    if len(indexes) != 1:
        raise AssertionError("Project manager does not identify one exact saved scene project")
    index = indexes[0]
    tree.scrollTo(index)
    point = tree.visualRect(index).center()
    yield from ex.presentation.click(tree.viewport(), position=lambda: point)
    selected = tree.currentIndex().data(ENTRY_ROLE)
    if selected is None or Path(selected.open_path).resolve() != nav.project_path:
        raise AssertionError("Project manager selected another project")
    nav.capture_scope.prepare_project_open(manager.open_btn)
    yield from nav.dialogs.finish_button(manager.open_btn, ex.selector, click)
    current = nav.capture_scope.confirm_project_open_capture()
    # Resolve current owner ports after the native load; retain only immutable
    # receipt values from A/B, never a previous query or read authority.
    nav.workspace = ex.selector.sequence_workspace
    nav.host = nav.workspace.authoring_host
    yield from nav._show_sequences()
    yield ex.wait(lambda: nav.workspace.snapshot is not None
                  and nav.workspace.snapshot.context.project_revision > generation
                  and ex.selector.screen_capture_widget.get_frame_count() == COUNT
                  and not ex.selector.screen_capture_widget.has_pending_media_import()
                  and not ex.selector.screen_capture_widget.controller.source_controller.is_media_update_pending
                  and not ex.selector.screen_capture_widget.controller.source_controller.has_active_media_import(),
                  "Проект открыт в новой сессии и источник готов", 45)
    canvas = ex.selector.canvas_controller
    if (Path(canvas.current_project_file_path).resolve() != nav.project_path
            or canvas.data_manager.current_project_id != project_id
            or sha256(nav.project_path.read_bytes()).hexdigest() != nav.saved_project_digest):
        raise AssertionError("Native reopen changed the project path, identity or saved document")
    package, _library = read_saved_library(nav.project_path)
    if package.canonical_content_sha256 != nav.saved_canonical_digest:
        raise AssertionError("Native reopen changed the saved canonical source document")
    nav.capture_scope.confirm_project_open_capture()
    selected_frame = nav.capture_scope.widget.get_current_frame_number()
    return dict(project=str(nav.project_path), project_id=project_id,
                generation_before=generation, generation_after=nav.workspace.snapshot.context.project_revision,
                canonical_sha256=package.canonical_content_sha256,
                capture_exact_identity=(current.entries == nav.frozen.entries),
                capture_selected_frame=selected_frame,
                capture_selected_source_frame_ref=current.entries[selected_frame].source_frame_ref.to_dict())
