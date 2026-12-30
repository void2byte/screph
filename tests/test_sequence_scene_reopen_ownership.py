"""Observed native Open with real Capture storage, Projects button and Qt signals."""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QPoint, Qt, Signal

from application_test_lab.sequence_scene_demo.fixture import COUNT, copy_fixture
from application_test_lab.sequence_scene_demo.source import SceneCaptureScope
from application_test_lab.state_audit import StateAudit
from screen_selector.capture import controller as capture_controller
from screen_selector.capture.application import export_controller
from screen_selector.capture.domain.project_timeline_state import write_project_timeline_state
from screen_selector.capture.widget import ScreenCaptureWidget
from screen_selector.selector.application.project_timeline_state_service import restore_project_timeline_state
from screen_selector.selector.project_io.dialog import ProjectManagerDialog
from screen_selector.selector.project_io.history_store import ProjectHistoryStore
from screen_selector.selector.project_io.metadata_store import ProjectMetadataStore
from screen_selector.selector.project_io.models import ProjectEntry
from settings_modules.settings_manager import SettingsManager
from i18n.translation_manager import TranslationManager


class Canvas(QObject):
    project_data_loaded = Signal()

    def __init__(self, path, pixmap):
        super().__init__()
        self.current_project_file_path = str(path)
        self.data_manager = SimpleNamespace(current_project_id="saved-scene-uuid")
        self._project_generation = 4
        self.base_pixmap = pixmap


@pytest.fixture
def scene(qtbot, tmp_path, monkeypatch, request):
    monkeypatch.setattr(capture_controller, "get_runtime_file", lambda *_: tmp_path / "autosave")
    monkeypatch.setattr(export_controller, "get_runtime_file", lambda *_: tmp_path / "autosave")
    settings = SettingsManager(settings_file=str(tmp_path / "settings.json"))
    translations = TranslationManager(settings)
    widget = ScreenCaptureWidget(translations, settings_manager=settings)
    qtbot.addWidget(widget)
    widget.controller.model.frame_manager.configure_storage(output_dir=tmp_path / "storage")
    selector = SimpleNamespace(screen_capture_widget=widget, update_status_bar=lambda *_: None,
        undo_context_registry=SimpleNamespace(project_generation=4),
        sequence_workspace=SimpleNamespace(snapshot=SimpleNamespace(context=SimpleNamespace(project_revision=4))))
    deferred = []
    ex = SimpleNamespace(selector=selector, output=tmp_path, audit=StateAudit(), final_evidence={},
                         context=SimpleNamespace(session_tainted=False), defer=deferred.append)
    scope = SceneCaptureScope(ex)
    manifest, _truth, paths = copy_fixture(tmp_path / "inputs")
    imported = [path.as_posix() for path in paths] if getattr(request, "param", None) == "picker-paths" else paths
    assert widget.import_media_sources(imported, append=False)
    qtbot.waitUntil(lambda: widget.get_frame_count() == COUNT and not widget.has_pending_media_import())
    scope.adopt_import(paths)
    frozen = widget.temporal_source_service.freeze_range(0, COUNT - 1)
    widget.go_to_frame(9)
    canonical = tmp_path / "project" / "SCREPH_SOURCE_PROJECT" / "scene.json"
    canonical.parent.mkdir(parents=True)
    canonical.write_text('{"json_role":"canonical_project"}', encoding="utf-8")
    entry = canonical.parent.parent / "scene.json"
    entry.write_text(json.dumps(dict(json_role="result_project", schema_version="1.0.0",
        source_project_ref="SCREPH_SOURCE_PROJECT/scene.json")), encoding="utf-8")
    write_project_timeline_state(canonical, widget.get_project_timeline_state())
    selector.canvas_controller = Canvas(entry, widget.get_current_frame())
    scope.remember_saved_project(entry, canonical, sha256(entry.read_bytes()).hexdigest(),
                                sha256(canonical.read_bytes()).hexdigest(), manifest, frozen)
    scan_root = tmp_path / "empty-project-list"
    scan_root.mkdir()
    dialog = ProjectManagerDialog(default_project_dir=str(scan_root),
        history_store=ProjectHistoryStore(tmp_path / "history.json"),
        metadata_store=ProjectMetadataStore(tmp_path / "metadata.json"))
    qtbot.addWidget(dialog)
    # A selected row is the fixture; retain the real existing clicked -> Open owner.
    dialog._current_entry = ProjectEntry(str(entry), "scene", "canonical_project", "ready", elements_count=1)
    dialog.open_btn.setEnabled(True)
    case = SimpleNamespace(ex=ex, scope=scope, widget=widget, paths=paths, frozen=frozen,
        canonical=canonical, entry=entry, canvas=selector.canvas_controller, dialog=dialog,
        order=[], before_restore=lambda: None, after_restore=lambda: None,
        restore=lambda: restore_project_timeline_state(selector))

    def loaded_owner():
        case.order.append("restore-owner")
        case.before_restore()
        case.restore_result = case.restore()
        case.after_restore()

    # MainWindow consumes project_data_loaded before our later observer as in the app.
    case.canvas.project_data_loaded.connect(loaded_owner)

    def open_project(path):
        case.order.append(("clicked-owner", scope._reopen.pressed, scope._reopen.released))
        case.opened_path = path
        case.canvas._project_generation += 1
        selector.undo_context_registry.project_generation = case.canvas._project_generation
        case.canvas.project_data_loaded.emit()
        case.order.append("open-return")
        return True

    dialog.set_operation_handlers(open_project=open_project, save_project=lambda _: False)
    scope.prepare_project_open(dialog.open_btn)
    case.canvas.project_data_loaded.connect(lambda: case.order.append(("loaded-observer", scope._reopen.candidate is not None)))
    dialog.open_btn.clicked.connect(lambda: case.order.append(("late-clicked", scope._reopen.candidate is not None)))
    case.press = lambda: qtbot.mousePress(dialog.open_btn, Qt.MouseButton.LeftButton)
    case.release = lambda: qtbot.mouseRelease(dialog.open_btn, Qt.MouseButton.LeftButton)
    case.click = lambda: qtbot.mouseClick(dialog.open_btn, Qt.MouseButton.LeftButton)
    try:
        yield case
    finally:
        scope._reopen.disconnect_observers()
        dialog.close()
        widget.cleanup()
        translations.cleanup()


def assert_refused(case):
    before = (case.scope._binding(), case.scope._settings_binding())
    for _ in range(2):
        with pytest.raises((AssertionError, RuntimeError)):
            case.scope.close()
        assert (case.scope._binding(), case.scope._settings_binding()) == before
    assert not case.scope.closed and case.ex.context.session_tainted
    assert case.scope._reopen.detached
    assert case.ex.final_evidence["sequence_reopen_ownership"]["cleanup"] == "refused"


def test_actual_clicked_load_order_owns_13_before_full_readiness(scene, tmp_path):
    scene.click()
    assert scene.opened_path == str(scene.entry)
    assert scene.restore_result
    assert scene.order == [("clicked-owner", True, True), "restore-owner",
                           ("loaded-observer", True), "open-return", ("late-clicked", True)]
    reopened = scene.scope.confirm_project_open_capture()
    assert reopened.entries == scene.frozen.entries
    receipt = deepcopy(scene.ex.final_evidence["sequence_reopen_ownership"])
    assert receipt["before"]["canvas_generation"] == 4
    assert receipt["candidate"]["canvas_generation"] == receipt["confirm"]["undo_generation"] == 5
    assert receipt["confirm"]["source_generation"] > receipt["before"]["source_generation"]
    assert receipt["confirm"]["frame_count"] == COUNT and receipt["confirm"]["current_frame"] == 9
    assert receipt["confirm"]["sequence_project_revision"] == 4  # Full readiness still false.
    assert not any(receipt["confirm"]["flags"].values())
    accepted = scene.scope._reopen.accepted
    scene.widget.go_to_frame(4)  # Later presentation navigation is not another adoption.
    scene.scope.confirm_project_open_capture()
    assert scene.scope._reopen.accepted is accepted
    assert scene.ex.final_evidence["sequence_reopen_ownership"]["confirm"] == receipt["confirm"]
    scene.scope.close()
    assert scene.scope.closed and not scene.ex.context.session_tainted
    assert all(check["passed"] for check in scene.ex.audit.verify())
    after = deepcopy(scene.ex.final_evidence["sequence_reopen_ownership"])
    scene.scope.close()
    scene.canvas.project_data_loaded.disconnect()  # Simulate later Canvas restoration without its loader.
    scene.canvas.project_data_loaded.emit()
    assert scene.ex.final_evidence["sequence_reopen_ownership"] == after
    (tmp_path / "paired-receipt.json").write_text(json.dumps(after, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.mark.parametrize("scene", ["picker-paths"], indirect=True)
@pytest.mark.parametrize("invalidate_sequence", [False, True])
def test_picker_paths_reopen_while_sequence_context_is_pending(scene, invalidate_sequence, tmp_path):
    initial = deepcopy(scene.scope._settings_binding())
    assert [spec["path"] for spec in initial["source_paths"]] == [path.as_posix() for path in scene.paths]
    if invalidate_sequence:
        # refresh_after_project_load invalidates Sequence before Capture restore;
        # its documented optional snapshot is republished on a later Qt turn.
        scene.before_restore = lambda: setattr(scene.ex.selector.sequence_workspace, "snapshot", None)
    scene.click()
    reopened = scene.scope.confirm_project_open_capture()
    assert reopened.entries == scene.frozen.entries
    expected = deepcopy(initial)
    for spec, path in zip(expected["source_paths"], scene.paths, strict=True):
        spec["path"] = str(path.resolve())
    assert scene.scope._settings_binding() == expected
    receipt = deepcopy(scene.ex.final_evidence["sequence_reopen_ownership"])
    assert receipt["settings_events"] == receipt["expected_settings_sha256"]
    assert receipt["candidate"]["frame_count"] == COUNT and receipt["candidate"]["current_frame"] == 9
    assert receipt["candidate"]["sequence_project_revision"] == (None if invalidate_sequence else 4)
    assert not receipt["error"] and not receipt["candidate_snapshot_error"]
    assert receipt["settings_rejection"] is None
    accepted = scene.scope._reopen.accepted
    scene.ex.selector.sequence_workspace.snapshot = SimpleNamespace(context=SimpleNamespace(project_revision=5))
    scene.scope.confirm_project_open_capture()
    assert scene.scope._reopen.accepted is accepted
    scene.scope.close()
    assert scene.scope.closed and not scene.ex.context.session_tainted
    assert all(check["passed"] for check in scene.ex.audit.verify())
    (tmp_path / "picker-reopen-receipt.json").write_text(
        json.dumps(scene.ex.final_evidence["sequence_reopen_ownership"], ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.mark.skipif(sys.platform != "win32", reason="Different native and picker path separators on Windows")
@pytest.mark.parametrize("when", ["before-press", "held-press", "candidate", "confirmed"])
def test_equivalent_path_spelling_outside_open_still_taints(scene, when):
    if when == "held-press":
        scene.press()
    elif when in {"candidate", "confirmed"}:
        scene.click()
        if when == "confirmed":
            scene.scope.confirm_project_open_capture()
    accepted = scene.scope._reopen.accepted
    original = deepcopy(scene.scope._settings_binding())
    alternate = deepcopy(original["source_paths"])
    alternate[0]["path"] = Path(alternate[0]["path"]).as_posix()
    assert alternate != original["source_paths"]
    scene.scope.settings.update_source_settings(source_paths=alternate)
    scene.scope.settings.update_source_settings(**original)
    assert scene.scope._settings_binding() == original
    receipt = scene.ex.final_evidence["sequence_reopen_ownership"]
    assert receipt["settings_rejection"]["changed_fields"] == ["source_paths"]
    assert_refused(scene)
    assert scene.scope._reopen.accepted is accepted


@pytest.mark.parametrize("snapshot_fails", [False, True])
def test_load_evidence_preserves_first_settings_error_and_candidate_facts(scene, monkeypatch, snapshot_fails):
    def snapshot_failure():
        raise RuntimeError("Injected candidate snapshot failure")

    def corrupt():
        scene.scope.settings.update_source_settings(source_last_directory=str(scene.ex.output / "foreign"))
        if snapshot_fails:
            monkeypatch.setattr(scene.scope._reopen, "snapshot", snapshot_failure)

    scene.after_restore = corrupt
    scene.click()
    receipt = scene.ex.final_evidence["sequence_reopen_ownership"]
    assert receipt["error"] == "Unexpected source settings transition during Projects Open"
    assert receipt["settings_rejection"]["changed_fields"] == ["source_last_directory"]
    assert receipt["settings_rejection"]["actual_sha256"] != receipt["settings_rejection"]["expected_sha256"]
    if snapshot_fails:
        assert receipt["candidate"] is None
        assert receipt["candidate_snapshot_error"] == "RuntimeError: Injected candidate snapshot failure"
    else:
        assert receipt["candidate"]["frame_count"] == COUNT
        assert not receipt["candidate_snapshot_error"]
    assert receipt["accepted"] is None and scene.scope._reopen.candidate is None
    assert_refused(scene)


@pytest.mark.parametrize("stop", ["before-press", "held-press", "candidate", "confirmed"])
def test_stop_releases_only_the_unchanged_owned_source(scene, qtbot, stop):
    if stop == "held-press":
        scene.press()
        qtbot.mouseRelease(scene.dialog.open_btn, Qt.MouseButton.LeftButton, pos=QPoint(-10, -10))
    elif stop in {"candidate", "confirmed"}:
        scene.click()
        if stop == "confirmed":
            scene.scope.confirm_project_open_capture()
    scene.scope.close()
    assert scene.widget.get_frame_count() == 0
    assert scene.scope.closed and not scene.ex.context.session_tainted
    assert all(check["passed"] for check in scene.ex.audit.verify())
    assert scene.scope._reopen.detached
    assert bool(scene.scope._reopen.accepted) == (stop in {"candidate", "confirmed"})
    scene.scope.close()


@pytest.mark.parametrize("fault", ["file-bytes", "spec-identity", "placement", "canonical-bytes",
                                   "project-uuid", "project-path", "no-new-session", "undo-session"])
def test_load_candidate_requires_exact_saved_bytes_and_identity(scene, fault):
    def corrupt():
        if fault == "file-bytes":
            # Still a readable PNG with identical RGB; byte identity must fail.
            scene.paths[0].write_bytes(scene.paths[0].read_bytes() + b"changed")
        elif fault == "spec-identity":
            frames = scene.scope.frames
            frames._timeline_source_specs[0] = replace(frames._timeline_source_specs[0], asset_id="foreign-asset")
        elif fault == "placement":
            frames = scene.scope.frames
            frames._timeline_media_clips[0] = replace(frames._timeline_media_clips[0], clip_id="foreign-clip")
        elif fault == "canonical-bytes":
            scene.canonical.write_bytes(scene.canonical.read_bytes() + b" ")
        elif fault == "project-uuid":
            scene.canvas.data_manager.current_project_id = "foreign-project"
        elif fault == "project-path":
            scene.canvas.current_project_file_path = str(scene.canonical)
        elif fault == "no-new-session":
            scene.canvas._project_generation = 4
        elif fault == "undo-session":
            scene.ex.selector.undo_context_registry.project_generation = 4
    scene.after_restore = corrupt
    scene.click()  # Slot errors are captured in evidence, never raised through Qt.
    assert scene.scope._reopen.candidate is None
    assert scene.scope._reopen.error
    assert_refused(scene)


@pytest.mark.parametrize("when", ["before-press", "held-press", "before-candidate", "candidate", "confirmed"])
def test_foreign_replace_is_sticky_even_when_original_series_returns(scene, when):
    saved = scene.widget.get_project_timeline_state()
    def replace_and_return():
        assert scene.widget.import_media_sources([scene.paths[2]], append=False)
        assert scene.widget.restore_project_timeline_state(saved)
    if when == "held-press":
        scene.press()
    elif when == "before-candidate":
        scene.after_restore = replace_and_return
        scene.click()
    elif when in {"candidate", "confirmed"}:
        scene.click()
        if when == "confirmed":
            scene.scope.confirm_project_open_capture()
    accepted = scene.scope._reopen.accepted
    if when != "before-candidate":
        replace_and_return()
    assert scene.widget.get_frame_count() == COUNT
    assert scene.widget.temporal_source_service.freeze_range(0, COUNT - 1).entries == scene.frozen.entries
    assert_refused(scene)
    assert scene.scope._reopen.accepted is accepted


@pytest.mark.parametrize("fault", ["zero", "partial", "pending", "unobserved-load"])
def test_incomplete_or_unobserved_load_never_grants_cleanup(scene, fault):
    if fault == "unobserved-load":
        scene.canvas.project_data_loaded.emit()
    else:
        if fault == "zero":
            scene.restore = lambda: scene.widget.clear_project_timeline()
        elif fault == "partial":
            def partial():
                scene.widget.clear_project_timeline()
                scene.widget.import_media_sources(scene.paths[:3], append=False)
            scene.restore = partial
        elif fault == "pending":
            # Fault injection at the real source pending flag, after the real restore.
            scene.after_restore = lambda: setattr(
                scene.scope.source._media_import_lifecycle,
                "pending", SimpleNamespace(job_id="late-job"),
            )
        scene.click()
    assert scene.scope._reopen.candidate is None
    assert_refused(scene)
    original = deepcopy(scene.ex.final_evidence["sequence_reopen_ownership"])
    scene.scope.source._media_import_lifecycle.pending = None
    scene.canvas.project_data_loaded.emit()  # An actual late restore cannot revive this closed attempt.
    assert scene.scope._reopen.accepted is None
    assert scene.ex.final_evidence["sequence_reopen_ownership"] == original
    scene.scope.source._media_import_lifecycle.pending = None


@pytest.mark.parametrize("when", ["candidate", "confirmed"])
def test_source_bytes_replaced_after_load_cannot_be_adopted_again(scene, when):
    scene.click()
    if when == "confirmed":
        scene.scope.confirm_project_open_capture()
    accepted = scene.scope._reopen.accepted
    scene.paths[1].write_bytes(scene.paths[2].read_bytes())
    assert_refused(scene)
    assert scene.scope._reopen.accepted is accepted


@pytest.mark.parametrize("when", ["candidate", "confirmed"])
def test_settings_roundtrip_after_load_taints_the_attempt(scene, when):
    scene.click()
    if when == "confirmed":
        scene.scope.confirm_project_open_capture()
    original = deepcopy(scene.scope._settings_binding())
    scene.scope.settings.update_source_settings(source_last_directory=str(scene.ex.output / "foreign"))
    scene.scope.settings.update_source_settings(**original)
    assert scene.scope._settings_binding() == original
    assert_refused(scene)


def test_only_one_saved_target_and_one_open_attempt(scene):
    with pytest.raises(RuntimeError, match="one saved Open target"):
        scene.scope.remember_saved_project(None, None, None, None, None, None)
    with pytest.raises(RuntimeError, match="unused saved Open target"):
        scene.scope.prepare_project_open(scene.dialog.open_btn)
    scene.scope.close()


@pytest.mark.parametrize("checkpoint", ["target", "candidate", "confirmed"])
@pytest.mark.parametrize("tamper", ["size", "hash"])
def test_unexpected_png_bytes_are_rejected_before_decode_or_live_read(scene, monkeypatch, checkpoint, tamper):
    from unittest.mock import Mock
    from application_test_lab.sequence_scene_demo import reopen_ownership as ownership
    if checkpoint != "target":
        scene.click()
        if checkpoint == "confirmed":
            scene.scope.confirm_project_open_capture()
    data = scene.paths[0].read_bytes()
    scene.paths[0].write_bytes(data + b"extra" if tamper == "size" else bytes([data[0] ^ 1]) + data[1:])
    decode = Mock(side_effect=AssertionError("Unexpected bytes reached the decoder"))
    live_read = Mock(side_effect=AssertionError("Unexpected bytes reached live Capture"))
    monkeypatch.setattr(ownership, "QImage", SimpleNamespace(fromData=decode))
    monkeypatch.setattr(scene.widget, "get_frame", live_read)
    if checkpoint == "target":
        manifest = json.loads((scene.paths[0].parent / "manifest.json").read_text("utf-8"))
        with pytest.raises(AssertionError, match="Scene PNG byte"):
            ownership.saved_target(scene.scope, scene.entry, scene.canonical,
                sha256(scene.entry.read_bytes()).hexdigest(), sha256(scene.canonical.read_bytes()).hexdigest(),
                manifest, scene.frozen)
    assert_refused(scene)
    decode.assert_not_called()
    live_read.assert_not_called()
