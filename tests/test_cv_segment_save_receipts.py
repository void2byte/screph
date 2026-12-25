"""Actual segment writer/receipt/gateway with injected failure at the tested boundary."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QRectF, Qt, QTranslator
from PySide6.QtGui import QImage, QPixmap, QRegion
from PySide6.QtWidgets import QWidget

from project_core.storage import ArtifactStore
from screen_selector.cv.results import cv_saver, segment_saver
from screen_selector.cv.results.segment_attachment import capture_segment_target, retry_segment_attachment
from screen_selector.cv.results.segment_feedback import SegmentSaveFeedback, present_segment_receipts
from screen_selector.cv.results.segment_receipt import AttachmentStatus, BundleStatus
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.application.undo.canvas.gateway import CanvasProjectMutationGateway
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.shared.selection_context import SelectionContextToken
from test_selector_canvas_project_undo import _Canvas
from test_selector_cv_metadata_persistence import _DummyModeBox, _DummyMethodParamsEditor


@pytest.fixture
def panel(qtbot, tmp_path):
    owner = QWidget()
    qtbot.addWidget(owner)
    canvas = _Canvas()
    canvas._project_generation = 3
    canvas.project_ref = "project:test"
    canvas.source_revision = 1
    element = ScreenElement(0, 0, 24, 16, id="1", name="Original")
    canvas.elements_cache[element.id] = element
    canvas.graph_manager.graph.add_node(element.id, data=element)
    canvas.selection_subject = SelectionSubject.element(element.id)
    service = ProjectUndoService(project_generation=3, parent=owner)
    gateway = CanvasProjectMutationGateway(canvas, service)
    canvas._project_mutation_gateway = lambda: gateway
    autosaves = []
    canvas.trigger_auto_save = lambda: autosaves.append(True)
    source = QImage(24, 16, QImage.Format.Format_RGBA8888)
    source.fill(Qt.GlobalColor.yellow)
    owner.mw = SimpleNamespace(
        canvas_controller=canvas, project_undo_service=service,
        screenshot_manager=SimpleNamespace(session_data_path=str(tmp_path / "session")),
        selection_manager=SimpleNamespace(get_element_by_id=canvas.elements_cache.get),
        canvas_view=SimpleNamespace(base_pixmap=QPixmap.fromImage(source)),
        info_panel_controller=SimpleNamespace(refresh_element_tree=lambda _id: None))
    canvas.main_window_logic = owner.mw
    owner.mode_box = _DummyModeBox("single_method")
    owner.single_method_box = _DummyModeBox("Edges")
    owner.method_params_editor = _DummyMethodParamsEditor({"threshold1": 50, "threshold2": 100})
    owner.save_segments_mode_box = _DummyModeBox("mask_all")
    owner.last_metrics = {}
    owner.last_roi = np.full((16, 24, 3), 80, dtype=np.uint8)
    owner.last_roi_rect = QRectF(0, 0, 24, 16)
    owner.last_contours = [np.array([[[2, 2]], [[20, 2]], [[20, 12]], [[2, 12]]], dtype=np.int32)]
    owner._selection_context_status = "current"
    owner.current_selection_context_token = lambda: SelectionContextToken(
        project_ref=canvas.project_ref, element_id=canvas.selection_subject.id,
        geometry_revision=getattr(canvas.elements_cache.get(canvas.selection_subject.id), "geometry_revision", 0),
        source_revision=canvas.source_revision, source_ref="synthetic:source")
    owner.color_r = owner.color_g = owner.color_b = SimpleNamespace(value=lambda: 100)
    owner.alpha_slider = SimpleNamespace(value=lambda: 255)
    owner.test_image = source
    owner.test_autosaves = autosaves
    yield owner


def save(panel):
    return segment_saver._save_segment_entry(
        panel, target=capture_segment_target(panel), image=panel.test_image,
        source_image=panel.test_image, annotation_text="Synthetic segment",
        kind="cv_seg_bbox", primary_output_kind="cutout", metrics={"segments": 1})


def artifacts(receipt):
    store = ArtifactStore(receipt.target.artifact_root)
    return {item.artifact_ref: store.current_digest(item.artifact_ref) for item in receipt.artifacts}


def fail(*_args, **_kwargs):
    raise OSError("injected attachment failure")


def test_bundle_success_attachment_failure_and_retry_without_new_bundle(panel, monkeypatch):
    with monkeypatch.context() as fault:
        fault.setattr(cv_saver, "append_image_to_element_series", fail)
        receipt = save(panel)
    assert receipt.bundle_status == BundleStatus.SAVED
    assert receipt.attachment_status == AttachmentStatus.FAILED and not receipt.complete
    assert receipt.image_path and receipt.metadata["run_id"]
    before = artifacts(receipt)
    root = Path(receipt.target.artifact_root)
    files = {str(path.relative_to(root)) for path in root.rglob("*") if path.is_file()}
    stored = ArtifactStore(root).load_json(receipt.receipt_ref)
    assert stored["attachment_status"] == "failed"
    assert stored["bundle_metadata"] == receipt.metadata
    assert not panel.mw.canvas_controller.elements_cache["1"].image_series
    with monkeypatch.context() as guard:
        guard.setattr(segment_saver, "_persist_segment_bundle_for_panel", fail)
        retried = retry_segment_attachment(panel, receipt)
        repeated = retry_segment_attachment(panel, retried)
    assert retried.complete and repeated.complete
    assert retried.operation_id == receipt.operation_id
    assert retried.metadata == receipt.metadata
    assert artifacts(retried) == before
    assert {str(path.relative_to(root)) for path in root.rglob("*") if path.is_file()} == files
    assert len(panel.mw.canvas_controller.elements_cache["1"].image_series) == 1
    assert panel.mw.project_undo_service.stack.count() == 1


def test_normal_attachment_is_one_real_undoable_mutation(panel):
    receipt = save(panel)
    assert receipt.complete
    canvas = panel.mw.canvas_controller
    entry, = canvas.elements_cache["1"].image_series
    assert entry.cv_run_id == receipt.metadata["run_id"]
    assert entry.artifact_ref == receipt.metadata["primary_output_artifact_ref"]
    assert panel.test_autosaves
    before = artifacts(receipt)
    assert panel.mw.project_undo_service.undo().ok
    assert not canvas.elements_cache["1"].image_series
    assert artifacts(receipt) == before  # Undo never deletes exported user data.
    assert panel.mw.project_undo_service.redo().ok
    assert len(canvas.elements_cache["1"].image_series) == 1


@pytest.mark.parametrize("stage", ["before", "primary", "structured", "config"])
def test_bundle_failures_preserve_written_artifacts_without_attachment(panel, monkeypatch, stage):
    if stage == "before":
        monkeypatch.setattr(segment_saver, "_persist_segment_bundle_for_panel", fail)
    elif stage == "primary":
        monkeypatch.setattr(segment_saver, "write_png_output", fail)
    elif stage == "structured":
        panel.last_text = "Canonical result"
        monkeypatch.setattr(segment_saver.CvResultPackageWriter, "write_structured_results", fail)
    else:
        original = ArtifactStore.write_json
        def broken_config(self, artifact_ref, value, **kwargs):
            if artifact_ref.endswith("config_snapshot.json"):
                raise OSError("injected config failure")
            return original(self, artifact_ref, value, **kwargs)
        monkeypatch.setattr(ArtifactStore, "write_json", broken_config)
    receipt = save(panel)
    assert receipt.bundle_status == BundleStatus.FAILED
    assert receipt.attachment_status == AttachmentStatus.NOT_REQUESTED
    assert not receipt.can_retry_attachment
    assert not panel.mw.canvas_controller.elements_cache["1"].image_series
    assert panel.mw.project_undo_service.stack.count() == 0
    assert all(artifacts(receipt).values())
    if stage != "before":
        assert receipt.metadata["run_id"] and receipt.artifacts
    assert ArtifactStore(receipt.target.artifact_root).load_json(receipt.receipt_ref)["bundle_status"] == "failed"


@pytest.mark.parametrize("change", ["selection", "deleted", "replaced", "project", "same_path_reopen", "source", "geometry", "root"])
def test_retry_rejects_changed_original_identity(panel, monkeypatch, change):
    with monkeypatch.context() as fault:
        fault.setattr(cv_saver, "append_image_to_element_series", fail)
        receipt = save(panel)
    before = artifacts(receipt)
    canvas = panel.mw.canvas_controller
    if change == "selection":
        other = ScreenElement(0, 0, 8, 8, id="2")
        canvas.elements_cache["2"] = other
        canvas.selection_subject = SelectionSubject.element("2")
    elif change == "deleted":
        del canvas.elements_cache["1"]
    elif change == "replaced":
        canvas.elements_cache["1"] = ScreenElement(0, 0, 24, 16, id="1")
    elif change == "project":
        canvas.project_ref = "project:other"
    elif change == "same_path_reopen":
        canvas._project_generation += 1
    elif change == "source":
        canvas.source_revision += 1
    elif change == "geometry":
        canvas.elements_cache["1"].geometry_revision += 1
    else:
        panel.mw.screenshot_manager.session_data_path += "-other"
    updated = retry_segment_attachment(panel, receipt)
    assert updated.attachment_status == AttachmentStatus.BLOCKED
    assert not any(element.image_series for element in canvas.elements_cache.values())
    assert artifacts(updated) == before
    assert updated.metadata == receipt.metadata
    assert updated.image_path == receipt.image_path
    if change == "selection":
        canvas.selection_subject = SelectionSubject.element("1")
        assert retry_segment_attachment(panel, updated).complete


def test_exception_after_real_append_rolls_back_canonical_only(panel, monkeypatch):
    original = cv_saver.append_image_to_element_series
    def append_then_fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("after append before transaction completion")
    with monkeypatch.context() as fault:
        fault.setattr(cv_saver, "append_image_to_element_series", append_then_fail)
        receipt = save(panel)
    assert receipt.attachment_status == AttachmentStatus.FAILED
    assert not panel.mw.canvas_controller.elements_cache["1"].image_series
    assert panel.mw.project_undo_service.stack.count() == 0
    assert all(artifacts(receipt).values())
    assert retry_segment_attachment(panel, receipt).complete


def test_swallowed_append_error_is_not_reported_as_attached(panel):
    class RejectAppend(list):
        def append(self, item):
            raise OSError("series is not writable")
    panel.mw.canvas_controller.elements_cache["1"].image_series = RejectAppend()
    receipt = save(panel)
    assert receipt.attachment_status == AttachmentStatus.FAILED
    assert "not applied" in receipt.error_detail
    assert not panel.mw.canvas_controller.elements_cache["1"].image_series
    assert all(artifacts(receipt).values())


def test_changed_output_blocks_retry_without_destroying_other_artifacts(panel, monkeypatch):
    with monkeypatch.context() as fault:
        fault.setattr(cv_saver, "append_image_to_element_series", fail)
        receipt = save(panel)
    image = Path(receipt.image_path)
    image.write_bytes(b"modified outside the result store")
    updated = retry_segment_attachment(panel, receipt)
    assert updated.attachment_status == AttachmentStatus.FAILED
    assert not updated.complete and image.read_bytes() == b"modified outside the result store"
    assert not panel.mw.canvas_controller.elements_cache["1"].image_series


def test_autosave_failure_is_not_attachment_failure(panel):
    panel.mw.canvas_controller.trigger_auto_save = fail
    receipt = save(panel)
    assert receipt.attachment_status == AttachmentStatus.ATTACHED
    assert receipt.feedback_error and not receipt.complete
    assert len(panel.mw.canvas_controller.elements_cache["1"].image_series) == 1
    assert panel.mw.project_undo_service.stack.count() == 1


def test_feedback_shows_partial_retry_and_language_change(panel, monkeypatch, qtbot):
    class Translator(QTranslator):
        def isEmpty(self): return False
        def translate(self, context, source, disambiguation=None, n=-1):
            return "TRANSLATED " + source if context == "SegmentSaveFeedback" else ""
    with monkeypatch.context() as fault:
        fault.setattr(cv_saver, "append_image_to_element_series", fail)
        receipt = save(panel)
    panel.show()
    dialog = present_segment_receipts(panel, (receipt,))
    qtbot.waitUntil(dialog.isVisible)
    assert dialog.retry_button.isEnabled()
    assert "Прикреплено: 0" in dialog.summary.text()
    assert receipt.image_path in dialog.details.toPlainText()
    translator = Translator()
    try:
        assert QCoreApplication.installTranslator(translator)
        QCoreApplication.sendEvent(dialog, QEvent(QEvent.Type.LanguageChange))
        assert dialog.summary.text().startswith("TRANSLATED")
        assert dialog.receipts[0].operation_id == receipt.operation_id
        qtbot.mouseClick(dialog.retry_button, Qt.MouseButton.LeftButton)
        assert dialog.receipts[0].complete
        assert not dialog.retry_button.isEnabled()
        assert "Сохранено и прикреплено" in dialog.summary.text()
        assert dialog.summary.accessibleName() == dialog.summary.text()
        assert dialog.summary.wordWrap()
        qtbot.waitUntil(lambda: dialog.summary.height() >= dialog.summary.heightForWidth(dialog.summary.width()))
        assert QRegion(dialog.summary.contentsRect()).subtracted(dialog.summary.visibleRegion()).isEmpty()
    finally:
        QCoreApplication.removeTranslator(translator)
        dialog.close()


@pytest.mark.parametrize("mode", ["each_full", "each_full_ignore_nested", "all_one", "all_one_ignore_nested",
                                    "bbox", "bbox_ignore_nested", "fill_color", "mask_all", "mask_each"])
def test_public_segment_save_returns_receipts_and_real_feedback(panel, qtbot, mode):
    panel.save_segments_mode_box = _DummyModeBox(mode)
    panel.show()
    result = segment_saver.save_segments_to_results(panel)
    assert len(result) == 1 and result[0].complete
    assert panel.last_segment_save_receipts == result
    dialog = panel.findChild(SegmentSaveFeedback, "cvSegmentSaveFeedback")
    assert dialog is not None and dialog.isVisible()
    dialog.close()


def test_receipt_update_failure_after_commit_retains_exactly_one_entry(panel, monkeypatch):
    original = ArtifactStore.replace_json
    def fail_receipt(self, artifact_ref, value, **kwargs):
        if artifact_ref.startswith("segment_receipts/"):
            raise OSError("receipt update failed after attachment")
        return original(self, artifact_ref, value, **kwargs)
    with monkeypatch.context() as fault:
        fault.setattr(ArtifactStore, "replace_json", fail_receipt)
        receipt = save(panel)
    assert receipt.attachment_status == AttachmentStatus.ATTACHED
    assert receipt.receipt_error and not receipt.complete
    before = artifacts(receipt)
    refreshed = retry_segment_attachment(panel, receipt)
    assert refreshed.complete and artifacts(refreshed) == before
    assert len(panel.mw.canvas_controller.elements_cache["1"].image_series) == 1
    assert panel.mw.project_undo_service.stack.count() == 1


def test_receipt_identity_tampering_blocks_before_canonical_mutation(panel, monkeypatch):
    with monkeypatch.context() as fault:
        fault.setattr(cv_saver, "append_image_to_element_series", fail)
        receipt = save(panel)
    store = ArtifactStore(receipt.target.artifact_root)
    document = store.load_json(receipt.receipt_ref)
    document["target"]["element_uuid"] = "tampered"
    store.replace_json(receipt.receipt_ref, document, expected_current_digest=store.current_digest(receipt.receipt_ref))
    result = retry_segment_attachment(panel, receipt)
    assert result.attachment_status == AttachmentStatus.BLOCKED
    assert result.error_code == "receipt_version_conflict"
    assert not panel.mw.canvas_controller.elements_cache["1"].image_series
    assert store.load_json(receipt.receipt_ref) == document  # No overwrite of the conflicting diagnostic.


def test_selection_change_during_bundle_write_cannot_retarget_saved_metadata(panel, monkeypatch):
    canvas = panel.mw.canvas_controller
    original = segment_saver._persist_segment_bundle_for_panel
    def write_then_select(*args, **kwargs):
        metadata = original(*args, **kwargs)
        canvas.elements_cache["2"] = ScreenElement(0, 0, 8, 8, id="2")
        canvas.selection_subject = SelectionSubject.element("2")
        return metadata
    monkeypatch.setattr(segment_saver, "_persist_segment_bundle_for_panel", write_then_select)
    receipt = save(panel)
    assert receipt.metadata["element_id"] == "1"
    assert receipt.attachment_status == AttachmentStatus.BLOCKED
    assert not any(item.image_series for item in canvas.elements_cache.values())
    assert all(artifacts(receipt).values())


def test_no_selected_element_is_saved_only_not_reported_as_attached(panel):
    panel.mw.canvas_controller.selection_subject = SelectionSubject.none()
    receipt = save(panel)
    assert receipt.bundle_status == BundleStatus.SAVED
    assert receipt.attachment_status == AttachmentStatus.NOT_REQUESTED
    assert not receipt.complete and not receipt.can_retry_attachment
    assert receipt.image_path and all(artifacts(receipt).values())


def test_retry_verifies_transitive_image_view_dependencies(panel, monkeypatch):
    from screen_selector.cv.image_artifacts.contracts import ImageView
    from screen_selector.cv.image_artifacts.reader import is_image_view
    pixels = np.random.default_rng(4203).integers(0, 256, (120, 160, 4), dtype=np.uint8)
    pixels[:, :, 3] = 255
    source = QImage(pixels.data, 160, 120, pixels.strides[0], QImage.Format.Format_RGBA8888).copy()
    crop = pixels[:64, :64].copy()
    crop[::2, :, 3] = 0
    cutout = QImage(crop.data, 64, 64, crop.strides[0], QImage.Format.Format_RGBA8888).copy()
    with monkeypatch.context() as fault:
        fault.setattr(cv_saver, "append_image_to_element_series", fail)
        receipt = segment_saver._save_segment_entry(
            panel, target=capture_segment_target(panel), image=cutout, source_image=source,
            annotation_text="Image view dependency", kind="cv_seg_bbox", primary_output_kind="cutout",
            metrics={"bbox_px": {"x": 0, "y": 0, "w": 64, "h": 64}})
    primary = Path(receipt.image_path)
    assert is_image_view(primary)
    descriptor_bytes = primary.read_bytes()
    descriptor = ImageView.from_dict(json.loads(descriptor_bytes))
    assert descriptor.alpha is not None
    dependency = primary.parent / descriptor.alpha.file
    before = artifacts(receipt)
    dependency.write_bytes(b"damaged source dependency")
    assert artifacts(receipt) == before  # Corruption is in the transitive, not listed, dependency.
    result = retry_segment_attachment(panel, receipt)
    assert not result.complete and result.attachment_status == AttachmentStatus.FAILED
    assert primary.read_bytes() == descriptor_bytes
    assert not panel.mw.canvas_controller.elements_cache["1"].image_series


def test_late_invalid_metadata_preserves_saved_primary_and_receipt(panel):
    receipt = segment_saver._save_segment_entry(
        panel, target=capture_segment_target(panel), image=panel.test_image, source_image=panel.test_image,
        annotation_text="Invalid metric", kind="cv_seg_bbox", primary_output_kind="cutout",
        metrics={"measurement": float("nan")})
    assert receipt.bundle_status == BundleStatus.FAILED
    assert receipt.attachment_status == AttachmentStatus.NOT_REQUESTED
    assert "Metadata serialization failed" in receipt.error_detail
    assert receipt.metadata["invalid_metadata_fields"]
    assert receipt.image_path and Path(receipt.image_path).is_file()
    assert receipt.artifacts and all(artifacts(receipt).values())
    assert not panel.mw.canvas_controller.elements_cache["1"].image_series
    assert ArtifactStore(receipt.target.artifact_root).load_json(receipt.receipt_ref)["bundle_status"] == "failed"


@pytest.mark.parametrize("field,value", [
    ("attachment_status", "attached"), ("error_detail", "external diagnostic edit"),
])
def test_status_only_receipt_edit_blocks_retry_without_any_mutation(panel, monkeypatch, field, value):
    with monkeypatch.context() as fault:
        fault.setattr(cv_saver, "append_image_to_element_series", fail)
        receipt = save(panel)
    store = ArtifactStore(receipt.target.artifact_root)
    document = store.load_json(receipt.receipt_ref)
    document[field] = value
    store.replace_json(receipt.receipt_ref, document, expected_current_digest=receipt.receipt_sha256)
    foreign_bytes = store.read_bytes(receipt.receipt_ref)
    before = artifacts(receipt)
    calls = []
    original = cv_saver.append_image_to_element_series
    def observed_append(*args, **kwargs):
        calls.append(True)
        return original(*args, **kwargs)
    monkeypatch.setattr(cv_saver, "append_image_to_element_series", observed_append)
    result = retry_segment_attachment(panel, receipt)
    assert result.attachment_status == AttachmentStatus.BLOCKED
    assert result.error_code == "receipt_version_conflict" and not result.complete
    assert result.receipt_sha256 == receipt.receipt_sha256
    assert calls == [] and not panel.mw.canvas_controller.elements_cache["1"].image_series
    assert panel.mw.project_undo_service.stack.count() == 0
    assert store.read_bytes(receipt.receipt_ref) == foreign_bytes
    assert artifacts(result) == before and result.image_path == receipt.image_path


def test_stale_own_receipt_is_not_silently_rebased_after_successful_retry(panel, monkeypatch):
    with monkeypatch.context() as fault:
        fault.setattr(cv_saver, "append_image_to_element_series", fail)
        receipt = save(panel)
    updated = retry_segment_attachment(panel, receipt)
    assert updated.complete and updated.receipt_sha256 != receipt.receipt_sha256
    store = ArtifactStore(updated.target.artifact_root)
    current_bytes = store.read_bytes(updated.receipt_ref)
    stale = retry_segment_attachment(panel, receipt)
    assert stale.error_code == "receipt_version_conflict"
    assert stale.attachment_status == AttachmentStatus.BLOCKED
    assert store.read_bytes(updated.receipt_ref) == current_bytes
    assert retry_segment_attachment(panel, updated).complete
    assert len(panel.mw.canvas_controller.elements_cache["1"].image_series) == 1
    assert panel.mw.project_undo_service.stack.count() == 1


def test_missing_acknowledged_receipt_blocks_retry_without_recreation(panel, monkeypatch):
    with monkeypatch.context() as fault:
        fault.setattr(cv_saver, "append_image_to_element_series", fail)
        receipt = save(panel)
    store = ArtifactStore(receipt.target.artifact_root)
    receipt_path = store.resolve_ref(receipt.receipt_ref)
    receipt_path.unlink()
    result = retry_segment_attachment(panel, receipt)
    assert result.error_code == "receipt_version_conflict"
    assert result.attachment_status == AttachmentStatus.BLOCKED
    assert not receipt_path.exists()
    assert not panel.mw.canvas_controller.elements_cache["1"].image_series
    assert panel.mw.project_undo_service.stack.count() == 0
    assert all(artifacts(result).values())


@pytest.mark.parametrize("stage", ["initial", "failed_attachment_update"])
def test_failed_own_receipt_publication_keeps_expected_version_for_retry(panel, monkeypatch, stage):
    original_write = ArtifactStore.write_json
    original_replace = ArtifactStore.replace_json
    def reject_receipt_write(self, artifact_ref, value, **kwargs):
        if artifact_ref.startswith("segment_receipts/"):
            raise OSError("diagnostic publication unavailable")
        return original_write(self, artifact_ref, value, **kwargs)
    def reject_receipt_update(self, artifact_ref, value, **kwargs):
        if artifact_ref.startswith("segment_receipts/"):
            raise OSError("diagnostic update unavailable")
        return original_replace(self, artifact_ref, value, **kwargs)
    with monkeypatch.context() as fault:
        if stage == "initial":
            fault.setattr(ArtifactStore, "write_json", reject_receipt_write)
        else:
            fault.setattr(cv_saver, "append_image_to_element_series", fail)
            fault.setattr(ArtifactStore, "replace_json", reject_receipt_update)
        receipt = save(panel)
    store = ArtifactStore(receipt.target.artifact_root)
    assert receipt.bundle_status == BundleStatus.SAVED
    assert receipt.receipt_error and not receipt.complete
    assert not panel.mw.canvas_controller.elements_cache["1"].image_series
    if stage == "initial":
        assert not receipt.receipt_sha256 and not store.has_artifact(receipt.receipt_ref)
    else:
        assert receipt.receipt_sha256 == store.current_digest(receipt.receipt_ref)
        assert store.load_json(receipt.receipt_ref)["attachment_status"] == "pending"
    before = artifacts(receipt)
    updated = retry_segment_attachment(panel, receipt)
    assert updated.complete and updated.receipt_sha256 == store.current_digest(updated.receipt_ref)
    assert artifacts(updated) == before and updated.metadata == receipt.metadata
    assert retry_segment_attachment(panel, updated).complete
    assert len(panel.mw.canvas_controller.elements_cache["1"].image_series) == 1
    assert panel.mw.project_undo_service.stack.count() == 1


def test_unacknowledged_receipt_cannot_adopt_an_existing_diagnostic(panel, monkeypatch):
    original_write = ArtifactStore.write_json
    def reject_receipt(self, artifact_ref, value, **kwargs):
        if artifact_ref.startswith("segment_receipts/"):
            raise OSError("initial diagnostic unavailable")
        return original_write(self, artifact_ref, value, **kwargs)
    with monkeypatch.context() as fault:
        fault.setattr(ArtifactStore, "write_json", reject_receipt)
        receipt = save(panel)
    assert not receipt.receipt_sha256
    store = ArtifactStore(receipt.target.artifact_root)
    foreign = receipt.to_dict()
    foreign["error_detail"] = "Another writer occupied the diagnostic path"
    store.write_json(receipt.receipt_ref, foreign)
    foreign_bytes = store.read_bytes(receipt.receipt_ref)
    result = retry_segment_attachment(panel, receipt)
    assert result.error_code == "receipt_version_conflict"
    assert result.attachment_status == AttachmentStatus.BLOCKED
    assert not result.receipt_sha256 and not result.complete
    assert store.read_bytes(receipt.receipt_ref) == foreign_bytes
    assert not panel.mw.canvas_controller.elements_cache["1"].image_series
    assert panel.mw.project_undo_service.stack.count() == 0


def test_post_commit_receipt_cas_uses_preflight_version_and_preserves_late_edit(panel, monkeypatch):
    with monkeypatch.context() as fault:
        fault.setattr(cv_saver, "append_image_to_element_series", fail)
        receipt = save(panel)
    store = ArtifactStore(receipt.target.artifact_root)
    before = artifacts(receipt)
    original_replace = ArtifactStore.replace_json
    late = {}
    def race_at_cas(self, artifact_ref, value, **kwargs):
        if artifact_ref == receipt.receipt_ref and not late:
            late["expected_used"] = kwargs["expected_current_digest"]
            foreign = self.load_json(artifact_ref)
            foreign["error_detail"] = "Changed after attachment, before receipt CAS"
            foreign["attachment_status"] = "blocked"
            original_replace(self, artifact_ref, foreign,
                             expected_current_digest=receipt.receipt_sha256)
            late["bytes"] = self.read_bytes(artifact_ref)
        return original_replace(self, artifact_ref, value, **kwargs)
    with monkeypatch.context() as race:
        race.setattr(ArtifactStore, "replace_json", race_at_cas)
        result = retry_segment_attachment(panel, receipt)
    assert late["expected_used"] == receipt.receipt_sha256
    assert result.attachment_status == AttachmentStatus.ATTACHED
    assert result.receipt_error == "receipt_version_conflict" and not result.complete
    assert result.receipt_sha256 == receipt.receipt_sha256
    assert store.read_bytes(receipt.receipt_ref) == late["bytes"]
    assert artifacts(result) == before
    assert len(panel.mw.canvas_controller.elements_cache["1"].image_series) == 1
    assert panel.mw.project_undo_service.stack.count() == 1
    repeated = retry_segment_attachment(panel, result)
    assert repeated.error_code == "receipt_version_conflict" and not repeated.complete
    assert store.read_bytes(receipt.receipt_ref) == late["bytes"]
    assert len(panel.mw.canvas_controller.elements_cache["1"].image_series) == 1
    assert panel.mw.project_undo_service.stack.count() == 1
