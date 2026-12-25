"""Source → navigation → range → Sequence run → result, in the real Selector.

A synthetic series with one scene change is imported through the ordinary
media-source owner into a project without markup. The journey checks that
the timeline shows the frames and the frame field navigates (ordinary and
narrow window), that Sequence states where its range comes from — the whole
timeline, a committed interval, the whole timeline again after frames are
appended — that a pair method blocked at the first frame offers the move to a
valid frame, and that a run reports its progress, its completion, and a
cancellation with the processed count, without a late result afterwards.
"""

import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QSpinBox

from .base import PrerequisiteUnavailable

PROVIDER = "screph.native.scene_difference.v1"
COUNT = 13
EXTRA = 4
LONG = 900


def _write_series(folder: Path, first: int, count: int, size=(320, 180)) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    width, height = size
    paths = []
    for index in range(first, first + count):
        image = QImage(width, height, QImage.Format.Format_RGB32)
        image.fill(QColor(40, 60, 90) if index < 6 else QColor(200, 170, 60))
        painter = QPainter(image)
        painter.fillRect(20 + (index * 8) % (width - 60), height // 3, 40, 40, QColor(240, 240, 240))
        painter.end()
        path = folder / f"frame_{index:06d}.png"
        if not image.save(str(path)):
            raise RuntimeError("Could not prepare the synthetic series")
        paths.append(path)
    return paths


def _frame_field(ex):
    spin = ex.selector.screen_capture_widget.controller.view.ui_manager.capture_bar.findChild(
        QSpinBox, "timelineFrameNumber")
    if spin is None:
        raise AssertionError("Capture has no frame-number field")
    return spin


def _sequence_facts(workspace):
    scope = workspace.snapshot.context.scope if workspace.snapshot is not None else None
    return {"scope_label": workspace.scope_label.text(), "status": workspace.status_label.text(),
            "scope": None if scope is None else [scope.start_frame, scope.end_frame],
            "readiness": [item.text for item in workspace.readiness_checklist.items],
            "can_run": workspace.run_button.isEnabled()}


def _import(ex, folders, expected, label):
    capture = ex.selector.screen_capture_widget.controller
    source = capture.source_controller
    if not source.replace_media_sources([str(folder) for folder in folders]):
        raise AssertionError("Timeline import was refused")
    yield ex.wait(lambda: capture.model.get_frame_count() == expected and not source.is_media_update_pending,
                  label, 60)
    yield ex.settle(0.6)


def _select_method(ex, workspace, provider):
    item = next((workspace.method_list.item(i) for i in range(workspace.method_list.count())
                 if workspace.method_list.item(i).data(Qt.ItemDataRole.UserRole) == provider), None)
    if item is None:
        raise PrerequisiteUnavailable(f"Sequence does not offer {provider}")
    workspace.method_list.setCurrentItem(item)
    yield ex.settle(0.5)


def _new_run(workspace, before):
    snapshot = workspace.snapshot
    fresh = [row for row in (snapshot.runs if snapshot else ()) if row.run_id not in before]
    return fresh[0] if fresh else None


def sequence_path(ex):
    capture = ex.selector.screen_capture_widget.controller
    if capture.model.get_frame_count() or capture.source_controller.is_media_update_pending:
        raise PrerequisiteUnavailable("The path journey needs an empty timeline")
    canvas = ex.selector.canvas_controller
    if canvas.elements_map or canvas.features_map:
        raise PrerequisiteUnavailable("The path journey needs a project without markup")
    root = ex.context.workspace_root / "sequence-path"
    series, extra, long = root / "series", root / "extra", root / "long"
    _write_series(series, 0, COUNT)
    evidence = ex.final_evidence
    yield from _import(ex, [series], COUNT, "The series reached the timeline")

    # Source and navigation: an unmarked project shows its frames.
    timeline = ex.selector.screen_capture_widget.get_timeline_presentation_host()
    projection = timeline.frame_projection
    ex.check("An unmarked project shows every imported frame", [COUNT, COUNT],
             [projection.display_count, capture.model.get_frame_count()],
             matches=not projection.is_filtered and projection.display_count == COUNT)
    for label, width, number in (("normal", 1600, 11), ("narrow", 1100, 4)):
        ex.selector.resize(width, 900)
        yield ex.settle(0.4)
        spin = _frame_field(ex)
        evidence.setdefault("frame_field", {})[label] = {
            "enabled": spin.isEnabled(), "visible": spin.isVisible(), "width": spin.width(),
            "window": ex.selector.width()}
        ex.check(f"Frame field is available ({label})", True, spin.isEnabled() and spin.isVisible(),
                 matches=spin.isEnabled() and spin.isVisible())
        spin.setFocus(Qt.FocusReason.OtherFocusReason)
        QTest.keyClick(spin, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(spin, str(number))
        QTest.keyClick(spin, Qt.Key.Key_Return)
        yield ex.wait(lambda number=number: capture.model.get_current_frame_number() == number - 1,
                      f"Typed frame {number} became current ({label})", 10)
        ex.screenshot(f"navigation-{label}")
    ex.selector.resize(1600, 1000)
    yield ex.settle(0.3)

    binder = ex.selector.sequence_dock_tab_binder
    if binder is None:
        raise PrerequisiteUnavailable("The Sequence workspace is unavailable")
    binder.activate()
    yield ex.wait(lambda: binder.is_active, "Sequence workspace opened", 10)
    workspace = ex.selector.sequence_workspace
    yield ex.wait(lambda: workspace.snapshot is not None and workspace.snapshot.context.scope is not None,
                  "Sequence read the timeline context", 15)

    # Range: whole timeline, committed interval, whole again, appended frames.
    facts = evidence["range_whole"] = _sequence_facts(workspace)
    ex.check("Without a selection the range is the whole timeline", [0, COUNT - 1], facts["scope"],
             matches=facts["scope"] == [0, COUNT - 1] and "весь таймлайн" in facts["scope_label"]
             and f"кадры 1–{COUNT} из {COUNT}" in facts["scope_label"])
    coordinator = timeline._selection_coordinator
    coordinator.handle_interval_selection_started(3, False)
    coordinator.handle_interval_selection_preview_changed(3, 8, False)
    coordinator.handle_interval_selection_finished(3, 8, False)
    yield ex.settle(0.6)
    facts = evidence["range_interval"] = _sequence_facts(workspace)
    ex.check("A committed interval becomes the range", [3, 8], facts["scope"],
             matches=facts["scope"] == [3, 8] and "интервал таймлайна, кадры 4–9" in facts["scope_label"])
    ex.screenshot("range-interval")
    coordinator.handle_interval_selection_cleared()
    yield ex.settle(0.6)
    facts = evidence["range_cleared"] = _sequence_facts(workspace)
    ex.check("Clearing the selection returns the whole timeline", [0, COUNT - 1], facts["scope"],
             matches=facts["scope"] == [0, COUNT - 1] and "весь таймлайн" in facts["scope_label"])
    _write_series(extra, COUNT, EXTRA)
    yield from _import(ex, [series, extra], COUNT + EXTRA, "Appended frames reached the timeline")
    yield ex.wait(lambda: workspace.snapshot is not None and workspace.snapshot.context.scope is not None
                  and workspace.snapshot.context.scope.end_frame == COUNT + EXTRA - 1,
                  "The whole range includes the appended frames", 10)
    facts = evidence["range_after_append"] = _sequence_facts(workspace)
    total = COUNT + EXTRA
    ex.check("The whole range follows appended frames", [0, total - 1], facts["scope"],
             matches=f"кадры 1–{total} из {total}" in facts["scope_label"])

    # A pair method blocked at the first frame offers the fix.
    method = workspace._view_model.selected_method
    evidence["default_method"] = getattr(method, "provider_id", "")
    blocked = next((item for item in workspace.readiness_checklist.items
                    if item.action_hint == "next_input"), None)
    evidence["pair_fix"] = {"offered": blocked is not None, "text": getattr(blocked, "text", "")}
    if blocked is not None:
        ex.check("The pair issue is readable", False, "sequence_pair" in blocked.text,
                 matches="sequence_pair" not in blocked.text
                 and "sequence_pair" not in workspace.status_label.text())
        workspace._on_readiness_item_clicked("next_input")
        yield ex.wait(lambda: workspace.run_button.isEnabled(), "Moving to the offered frame enables the run", 10)

    # Processing: completion with an outcome sentence.
    yield from _select_method(ex, workspace, PROVIDER)
    yield ex.wait(lambda: workspace.run_button.isEnabled(), "Native Scene Difference is ready", 15)
    before = {row.run_id for row in workspace.snapshot.runs}
    workspace.run_button.click()
    yield ex.wait(lambda: (_new_run(workspace, before) is not None
                           and _new_run(workspace, before).status != "running"
                           and not workspace.workbench_action_state().running
                           and "Обработка" in workspace.status_label.text()
                           and "Результат" in workspace.status_label.text()),
                  "The run ended and reported its outcome", 90)
    facts = evidence["run_completed"] = _sequence_facts(workspace)
    ex.check("Completion names the processed frames, not the run ID", "completed",
             _new_run(workspace, before).status,
             matches=f"Обработка завершена: {total} из {total} кадров." in facts["status"]
             and "run_" not in facts["status"])
    ex.screenshot("run-completed")

    # Cancellation: progress, then the processed count; no late result.
    _write_series(long, total, LONG)
    yield from _import(ex, [series, extra, long], total + LONG, "The long series reached the timeline")
    yield ex.wait(lambda: workspace.run_button.isEnabled(), "The long run is ready", 20)
    before = {row.run_id for row in workspace.snapshot.runs}
    progress_texts = []
    workspace.run_button.click()

    samples = evidence.setdefault("progress_samples", [])

    def progressing():
        text = workspace.readiness_checklist.items[0].text if workspace.readiness_checklist.items else ""
        if len(samples) < 40:
            samples.append([workspace.workbench_action_state().running, workspace._run_progress(),
                            workspace._execution_poll_timer.isActive(), text[:60],
                            workspace.status_label.text()[:60]])
        if "обработано кадров" in text:
            progress_texts.append(text)
        state = workspace._run_progress()
        return bool(progress_texts) and state is not None and state[0] >= 3

    yield ex.wait(progressing, "The long run reports frame progress", 60)
    ex.screenshot("run-progress")
    workspace.cancel_run_button.click()
    yield ex.wait(lambda: (_new_run(workspace, before) is not None
                           and _new_run(workspace, before).status != "running"
                           and not workspace.workbench_action_state().running
                           and "Результат" in workspace.status_label.text()),
                  "The cancelled run ended", 60)
    row = _new_run(workspace, before)
    facts = evidence["run_cancelled"] = dict(_sequence_facts(workspace), outcome=row.status,
                                             visited=row.visited_count, requested=row.requested_count,
                                             progress_texts=progress_texts[:3])
    ex.check("Progress was shown while running", True, bool(progress_texts), matches=bool(progress_texts))
    # The temporal owner stores a run stopped by cancellation as partial.
    ex.check("Cancellation reports what was processed", "cancelled or partial", row.status,
             matches=(row.status in {"cancelled", "partial"} and row.visited_count < row.requested_count
                      and "остановлена по запросу" in facts["status"]
                      and f"обработано {row.visited_count} из {row.requested_count} кадров"
                      in facts["status"]))
    ex.screenshot("run-cancelled")
    ex.check("The outcome and the run commands stay in view after the result opens", True,
             not workspace.status_label.visibleRegion().isEmpty()
             and not workspace.run_button.visibleRegion().isEmpty(),
             matches=not workspace.status_label.visibleRegion().isEmpty()
             and not workspace.run_button.visibleRegion().isEmpty())
    runs_after_cancel = [item.run_id for item in workspace.snapshot.runs]
    yield ex.settle(2.0)
    ex.check("No late result replaces the cancelled run", runs_after_cancel,
             [item.run_id for item in workspace.snapshot.runs],
             matches=[item.run_id for item in workspace.snapshot.runs] == runs_after_cancel
             and _new_run(workspace, before).status == row.status)

    # Narrow composition of the Sequence workspace after the outcome.
    ex.selector.resize(1100, 900)
    yield ex.settle(0.5)
    evidence["narrow_sequence"] = {"scope_label_width": workspace.scope_label.width(),
                                   "scope_label_hint": workspace.scope_label.sizeHint().width(),
                                   "status_in_view": not workspace.status_label.visibleRegion().isEmpty(),
                                   "run_bar_height": workspace.run_bar.height()}
    ex.check("Narrow window keeps the outcome in view", True,
             evidence["narrow_sequence"]["status_in_view"],
             matches=evidence["narrow_sequence"]["status_in_view"])
    ex.screenshot("sequence-narrow")
    ex.selector.resize(1600, 1000)
    (root / "facts.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2, default=str),
                                     encoding="utf-8")
