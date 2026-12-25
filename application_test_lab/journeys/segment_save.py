"""Segment persistence feedback with real CPU output and one explicit attachment fault."""
from __future__ import annotations

import json

from PySide6.QtCore import Qt
from PySide6.QtGui import QRegion
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from .base import PrerequisiteUnavailable
from .cv import configure, source, apply, jobs
from screen_selector.cv.panel.constants import get_current_segment_mode_key


def _select_segment_mode(panel, mode_key):
    # Segment export uses the standard UserRole, unlike algorithm mode selectors.
    index = panel.save_segments_mode_box.findData(mode_key)
    if index < 0:
        raise AssertionError(f"{mode_key} export mode is unavailable")
    panel.save_segments_mode_box.setCurrentIndex(index)
    if get_current_segment_mode_key(panel) != mode_key:
        raise AssertionError("Segment export mode did not reach its requested key")


def _preserve_segment_mode(ex):
    original = get_current_segment_mode_key(ex.panel)

    def restore():
        _select_segment_mode(ex.panel, original)
        ex.final_evidence["segment_mode_restored"] = True

    ex.defer(restore)
    return original


def _click(widget):
    if not widget.isVisible() or not widget.isEnabled() or widget.visibleRegion().isEmpty():
        raise AssertionError("Segment-save control is not visible/enabled")
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=widget.rect().center())


def _save_with_expected_attachment_fault(ex):
    """Inject once at the real attachment port; expect only that receipt's log."""
    from screen_selector.cv.results import cv_saver, segment_saver

    original_retry = segment_saver.retry_segment_attachment
    observed = []

    def expected_retry(owner, receipt):
        if owner is not ex.panel:
            return original_retry(owner, receipt)
        if observed:
            raise AssertionError("The segment fault fixture requires exactly one receipt")
        message = "Segment attachment failed; saved bundle retained: " + receipt.operation_id
        observation = {"operation_id": receipt.operation_id, "kind": "logging.exception",
                       "message": message, "scope_closed": False}
        observed.append(observation)
        original = cv_saver.append_image_to_element_series

        def attachment_fault(main_window, element, image_path, *args, **kwargs):
            metadata = kwargs.get("cv_metadata") or {}
            if (main_window is owner.mw and image_path == receipt.image_path
                    and metadata.get("run_id") == receipt.metadata["run_id"]
                    and str(element.id) == receipt.target.context.element_id):
                raise OSError("Application Test Lab: injected segment attachment failure")
            return original(main_window, element, image_path, *args, **kwargs)

        with ex.context.diagnostics.expectations.expect(
                "logging.exception", message, count=1) as expectation:
            try:
                cv_saver.append_image_to_element_series = attachment_fault
                result = original_retry(owner, receipt)
            finally:
                cv_saver.append_image_to_element_series = original
        observation.update(observed=expectation["observed"], scope_closed=True)
        return result

    try:
        segment_saver.retry_segment_attachment = expected_retry
        _click(ex.panel.save_segments_btn)
    finally:
        segment_saver.retry_segment_attachment = original_retry
        ex.final_evidence["injected_attachment_failure"] = list(observed)
    if len(observed) != 1:
        raise AssertionError("The visible segment Save did not exercise the attachment fault")


def _hashes(receipt):
    from project_core.storage import ArtifactStore
    store = ArtifactStore(receipt.target.artifact_root)
    return {item.artifact_ref: store.current_digest(item.artifact_ref) for item in receipt.artifacts}


def _capture(ex, dialog, label):
    geometry = {"size": dialog.size().toTuple(), "summary_size": dialog.summary.size().toTuple(),
                "required_summary_height": dialog.summary.heightForWidth(dialog.summary.width()),
                "summary_fully_visible": QRegion(dialog.summary.contentsRect()).subtracted(dialog.summary.visibleRegion()).isEmpty(),
                "horizontal_scroll": dialog.details.horizontalScrollBar().maximum()}
    if not geometry["summary_fully_visible"] or dialog.summary.height() < geometry["required_summary_height"]:
        raise AssertionError("Segment outcome is clipped")
    result = {"summary": dialog.summary.text(), "details": dialog.details.toPlainText(),
              "retry_enabled": dialog.retry_button.isEnabled(), "geometry": geometry}
    if ex.parameters.get("screenshots", True):
        path = ex.output / ("segment-save-" + label + ".png")
        if not dialog.grab().save(str(path)):
            raise RuntimeError("Could not capture segment feedback")
        result["screenshot"] = str(path)
    return result


def segment_save(ex):
    from screen_selector.cv.results.segment_receipt import AttachmentStatus

    if QApplication.platformName() != "windows":
        raise PrerequisiteUnavailable("cv.segment-save requires a managed --platform windows session")
    if (QApplication.instance().property("screph.test_mode") is not True
            or not hasattr(ex.context, "model_budget")):
        raise PrerequisiteUnavailable("Managed Application Test Lab session is required")
    panel = ex.panel
    previous_dialog = getattr(panel, "_segment_save_feedback", None)
    if previous_dialog is not None and isValid(previous_dialog):
        raise PrerequisiteUnavailable("An existing segment feedback dialog is present")
    previous_receipts = getattr(panel, "last_segment_save_receipts", None)
    previous_tab = ex.selector.capture_tabs.currentIndex()
    manager = ex.selector.screenshot_manager
    previous_session = manager.session_data_path
    session = ex.output / "segment-results"
    session.mkdir()
    layout_state = panel.layout_controller.snapshot()

    def restore():
        dialog = getattr(panel, "_segment_save_feedback", None)
        if dialog is not None and isValid(dialog):
            dialog.close()
        panel._segment_save_feedback = previous_dialog
        if previous_receipts is None:
            if hasattr(panel, "last_segment_save_receipts"):
                delattr(panel, "last_segment_save_receipts")
        else:
            panel.last_segment_save_receipts = previous_receipts
        manager.session_data_path = previous_session
        panel.layout_controller.restore(layout_state, persist=True)
        panel.layout_controller.flush()
        ex.selector.capture_tabs.setCurrentIndex(previous_tab)
        ex.final_evidence["feedback_closed"] = dialog is None or not isValid(dialog) or not dialog.isVisible()
        ex.final_evidence["session_path_restored"] = manager.session_data_path == previous_session

    def write_evidence():
        path = ex.output / "segment-save-evidence.json"
        path.write_text(json.dumps({**ex.final_evidence, "steps": ex.journal.steps,
                                   "final_status_authority": "Test Lab report after managed shutdown"},
                                  ensure_ascii=False, indent=2), encoding="utf-8")
        ex.final_evidence["segment_evidence_path"] = str(path)

    ex.defer(write_evidence)
    ex.defer(restore)
    ex.final_evidence["segment_mode_initial"] = _preserve_segment_mode(ex)
    manager.session_data_path = str(session)
    ex.final_evidence["qualification"] = {
        "boundary": "real CPU Canny -> visible segment Save -> bundle writer -> canonical gateway -> feedback/Retry",
        "fault": "one synchronous append_image_to_element_series call raises before mutation",
        "model_dispatch": "not_requested", "project_autosave_completion_qualified": False}
    yield from configure(ex)
    source(ex, 160, 120)
    subject = ex.scene.add("element", (2, 2, 158, 118), name="Segment save acceptance")
    ex.canvas.set_selection_subject(subject)
    yield ex.settle()
    yield from apply(ex, subject)
    yield ex.wait(lambda: not jobs(ex).is_running and bool(panel.last_contours), "Real Canny contours are ready")
    before_count = len(ex.scene.frame(subject).image_series)
    # Normal presentation controls; the Save itself is always a visible click.
    panel.secondary_controls_group.setExpanded(True)
    panel.segments_group.set_display_mode("open")
    _select_segment_mode(panel, "mask_all")
    ex.final_evidence["segment_mode_used"] = get_current_segment_mode_key(panel)
    # The opened blocks get their geometry on the next Qt turn; scroll to the
    # button only when its final position is known.
    yield ex.settle()
    ex.selector.cv_panel_scroll.ensureWidgetVisible(panel.save_segments_btn)
    yield ex.settle()
    _click(panel.save_segments_btn)
    dialog = panel._segment_save_feedback
    yield ex.wait(dialog.isVisible, "Normal segment-save feedback is visible")
    normal, = dialog.receipts
    ex.check("Normal bundle and attachment succeeded", True, normal.complete, matches=normal.complete)
    ex.check("One new series entry", before_count + 1, len(ex.scene.frame(subject).image_series),
             matches=len(ex.scene.frame(subject).image_series) == before_count + 1)
    ex.final_evidence["normal"] = {"receipt": normal.to_dict(), "ui": _capture(ex, dialog, "success")}
    _click(dialog.close_button)
    yield ex.settle()
    _save_with_expected_attachment_fault(ex)
    ex.check("Expected attachment failure did not cancel the journey", False,
             ex.cancel_requested or ex.done, matches=not ex.cancel_requested and not ex.done)
    dialog = panel._segment_save_feedback
    yield ex.wait(dialog.isVisible, "Partial segment-save feedback is visible")
    partial, = dialog.receipts
    ex.check("Partial receipt was persisted without a secondary storage error", "",
             partial.receipt_error, matches=not partial.receipt_error)
    ex.check("Saved bundle is retained after attachment failure", AttachmentStatus.FAILED.value,
             partial.attachment_status.value, matches=partial.attachment_status == AttachmentStatus.FAILED and bool(partial.image_path))
    ex.check("Failed attachment adds no series", before_count + 1, len(ex.scene.frame(subject).image_series),
             matches=len(ex.scene.frame(subject).image_series) == before_count + 1)
    original_hashes = _hashes(partial)
    ex.final_evidence["partial"] = {"receipt": partial.to_dict(), "byte_hashes": original_hashes,
                                    "ui": _capture(ex, dialog, "partial")}
    _click(dialog.retry_button)
    yield ex.settle()
    retried, = dialog.receipts
    ex.check("Visible Retry attaches the original saved bundle", True, retried.complete, matches=retried.complete)
    ex.check("Retry adds exactly one entry", before_count + 2, len(ex.scene.frame(subject).image_series),
             matches=len(ex.scene.frame(subject).image_series) == before_count + 2)
    ex.check("Retry preserves bundle identity and exact bytes", original_hashes, _hashes(retried),
             matches=original_hashes == _hashes(retried) and retried.metadata == partial.metadata
             and retried.operation_id == partial.operation_id)
    ex.final_evidence["retried"] = {"receipt": retried.to_dict(), "byte_hashes": _hashes(retried),
                                    "ui": _capture(ex, dialog, "retried"),
                                    "series_count": len(ex.scene.frame(subject).image_series)}
    ex.check("Retry is no longer available", False, dialog.retry_button.isEnabled(), matches=not dialog.retry_button.isEnabled())
    _click(dialog.close_button)
    ex.final_evidence["assertions_completed"] = True
