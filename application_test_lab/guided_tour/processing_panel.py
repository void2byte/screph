"""Processing-panel tour using the actual authoring and preview owners."""

from copy import deepcopy

import numpy as np
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QAbstractItemView
from PySide6.QtTest import QTest
from shiboken6 import isValid

from screen_selector.cv.panel.constants import MODE_KEY_ROLE
from screen_selector.cv.pipeline.models import serialize_pipeline_spec
from screen_selector.cv.pipeline.result_identity import displayed_publication

from .cv_pipeline import CVPipelineChapter, PRESET, verify_steps
from .processing_panel_navigation import ProcessingPanelNavigation
from .recording import image_digest
from .visibility import PositionedTarget, clipped_rect, reveal_together, scroll_bar
from ..demo_gestures import click_widget, key_stroke
from ..demo_choices import choose_combo
from ..processing_choices import add_method
from ..processing_decisions import confirm_replacement


class ProcessingPanelChapter:
    def __init__(self, tour):
        self.t, self.p = tour, tour.panel
        self.fixture = CVPipelineChapter(tour)
        self.e, self.w = self.fixture.e, self.fixture.w
        self.navigation = ProcessingPanelNavigation(tour)
        self.selection = self.p.preview_selection
        self.controls = self.p.preview_selection_controls
        self.window = self.dialog = None
        self.timeline_button = tour.selector.capture_dock_title_bar._timeline_button
        self.timeline_visible = self.timeline_button.isChecked()

    def prepare(self):
        yield from self.fixture.prepare()
        self.secondary = self.t.scene.add("ordinary", (20, 20, 100, 60), name="Другая область")
        self.t.scene.canvas.set_selection_subject(self.fixture.subject)
        self.t.scene.tool("select")
        yield self.t._wait(self.fixture._input_ready, "The primary processing input was not restored", 10)
        self.fixture.lineage = self.p.context_ports.input.capture_selected_roi(self.p).lineage
        self.selection.pin(False)
        self.t.metadata["processing_panel"] = dict(
            separate_interface_tour=True, native_controls=True,
            prepared_preset=True, results_computed_during_show=True,
        )

    def _stage(self, index):
        return self.w.get_spec().steps[index].id

    def _choose(self, widget, value, *, role=Qt.ItemDataRole.UserRole):
        yield from self.t._choose_widget(widget, value, role=role)

    def _choose_preset(self):
        if not self.e.presets_group.isExpanded():
            yield from self.fixture.click(self.e.presets_group._toggle)
        yield from self._choose(self.e.preset_box, {"name": PRESET, "builtin": False})

    def _select_stage(self, index):
        stage_id = self._stage(index)
        item = self.e.steps_list.item(index)
        self.e.steps_list.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtTop)
        card = self.e._step_cards[stage_id]
        yield from self.t._click_widget(card, position=lambda: QPoint(12, 12))
        yield self.t._wait(lambda: self.selection.active_stage_id() == stage_id,
                           "The list did not select the expected processing step", 5)
        self.t._add_evidence(editing_stage=stage_id, preview_stage=self.selection.resolved_target(),
                             preview_pinned=self.selection.choice.pinned)

    def _present_compact_context(self):
        # Use the shared temporary dock owner and real existing headings. The
        # title of the selected card and all preview controls must share a
        # visible frame; merely scrolling to its inline output is insufficient.
        yield from self.t.panel_focus.focus(self.controls)
        yield from self.t.panel_focus._resize(round(self.t.selector.height() * 0.86))
        if self.timeline_button.isChecked():
            yield from self.t._click_widget(self.timeline_button)
        if self.e.presets_group.isExpanded():
            yield from self.fixture.click(self.e.presets_group._toggle)
        card = self.e._step_cards[self.selection.active_stage_id()]
        self.e.steps_list.doItemsLayout()
        self.e.steps_list.scrollToItem(next(self.e.steps_list.item(i) for i in range(self.e.steps_list.count())
            if self.e.steps_list.item(i).data(Qt.ItemDataRole.UserRole) == self.selection.active_stage_id()),
            QAbstractItemView.ScrollHint.PositionAtTop)
        yield self.t._settle(self.t.timing.feedback)
        # The title is transparent to mouse events. Point through its actual
        # card to its lower edge so all nested scroll areas reveal the whole
        # text, rather than merely the previously clicked header point.
        yield from self.t._point(PositionedTarget(card, lambda: card.title_lbl.mapTo(
            card, QPoint(card.title_lbl.width() // 2, card.title_lbl.height() - 1))))
        yield from self.t._point(self.controls.combo)
        # The list may fit both cards while the enclosing stage clips it.
        # Scroll that real stage after framing the preview controls.
        area = self.p.pipeline_stage_scroll
        visible = clipped_rect(area.viewport(), self.t.host)
        top = card.title_lbl.mapTo(area.viewport(), QPoint()).y()
        bottom = top + card.title_lbl.height() - 1
        delta = (bottom - visible.bottom() + 8 if bottom > visible.bottom() else
                 top - visible.top() - 8 if top < visible.top() else 0)
        if delta:
            bar = area.verticalScrollBar()
            yield from scroll_bar(self.t, area, bar, min(bar.maximum(), max(bar.minimum(), bar.value() + delta)))
        # Frame the complete heading and preview together. Revealing only the
        # heading's lower edge can scroll the preview controls out of view.
        targets = (card.title_lbl, self.controls.combo, self.controls.pin, self.p.preview)
        yield from reveal_together(self.t, targets)
        for widget in targets:
            if not clipped_rect(widget, self.t.host).contains(widget.rect()):
                raise AssertionError("Processing step and compact preview do not fit together: " + widget.objectName()
                                     + f"; geometry={widget.rect().getRect()}, visible={clipped_rect(widget, self.t.host).getRect()}"
                                     + f"; active={self.selection.active_stage_id()}, current_row={self.e.steps_list.currentRow()}, "
                                     + f"title_pos={card.title_lbl.mapTo(self.t.host, QPoint())}, list={self.e.steps_list.size()}, "
                                     + f"list_scroll={self.e.steps_list.verticalScrollBar().value()}/{self.e.steps_list.verticalScrollBar().maximum()}, "
                                     + f"stage_scroll={self.p.pipeline_stage_scroll.verticalScrollBar().value()}/{self.p.pipeline_stage_scroll.verticalScrollBar().maximum()}")
        self.t._add_evidence(selected_step_and_preview_visible_together=True,
                             dock_height=self.t.selector.capture_dock.height())

    def _expect_image(self, target):
        yield self.t._wait(lambda: self.selection.resolved_target() == target
                           and self.selection.image is not None and not self.selection.image.isNull(),
                           "No image for the selected preview step", 5)
        publication = displayed_publication(self.p)
        if publication is None:
            raise AssertionError("The preview has no accepted execution identity")
        self.t._add_evidence(preview_target=target, image_sha256=image_digest(self.selection.image),
                             publication_job_id=publication.run_id)
        yield self.t._settle(self.t.timing.result_hold)

    def _open(self, button, *, dialog=None):
        yield from click_widget(self.t, button, move=self.t._point, feedback=False)
        window = self.p.preview._preview_popup
        if window is None or not isValid(window) or not window.isVisible():
            raise AssertionError("The large processing preview did not open")
        if dialog is not None and window.settings_dialog is not dialog:
            raise AssertionError("The preview replaced the existing method settings")
        self.window = window
        self.t.set_host(window)
        yield self.t._settle(self.t.timing.feedback)
        if not window.isFullScreen():
            raise AssertionError("Processing preview did not open fullscreen")
        if window.viewer._image is None or image_digest(window.viewer._image) != image_digest(self.selection.image):
            raise AssertionError("The large preview shows another image")
        self.t._add_evidence(large_preview_open=True, fullscreen=True,
                             editing_stage=window._stage_id, shared_selection=True,
                             existing_settings_reused=dialog is not None)

    def _close_window(self, return_host):
        window = self.window
        yield from click_widget(self.t, window.close_button, move=self.t._point, feedback=False,
                                before_release=lambda: self.t.set_host(return_host))
        self.window = None
        yield self.t._wait(lambda: not isValid(window) or not window.isVisible(),
                           "The large preview did not close", 5)
        yield self.t._settle(self.t.timing.feedback)

    def _edit_blur(self, value):
        window = self.window
        dialog = window.settings_dialog
        if dialog is None or dialog._step_id != self._stage(1):
            raise AssertionError("The sidebar does not edit the selected Canny step")
        before = displayed_publication(self.p)
        spin = dialog._widgets["blur"].primary_widget()
        yield from self.t._type_widget(spin.lineEdit(), str(value))
        yield from self.t._press_key(spin, Qt.Key.Key_Return)
        yield self.t._wait(lambda: self.e._get_step_by_id(dialog._step_id).params.get("blur") == value
                           and not self.fixture.jobs.is_running
                           and displayed_publication(self.p) is not None
                           and displayed_publication(self.p) != before,
                           "Changing the method parameter did not produce a fresh preview", 30)
        if window.viewer._image is None or image_digest(window.viewer._image) != image_digest(self.selection.image):
            raise AssertionError("The large image did not follow the accepted result")
        self.t._add_evidence(blur=value, publication_accepted=True,
                             job_id=displayed_publication(self.p).run_id,
                             viewer_matches_selected_result=True)
        yield self.t._settle(2 * self.t.timing.result_hold)

    def run(self, identity):
        if identity == "GT-901":
            yield from self.t._point_canvas(400, 200)
            yield from self.t._point(self.p.single_method_box)
            if self.p.preview.mapTo(self.p, QPoint()).x() <= self.p.pipeline_section.mapTo(self.p, QPoint()).x():
                raise AssertionError("The compact preview is not to the right of the settings")
            self.t._add_evidence(roi_id=self.fixture.subject.id,
                                 source_ref=self.fixture.lineage.canonical_source_ref,
                                 compact_preview_on_right=True)
        elif identity == "GT-902":
            yield from self.t._choose_processing_method("Edges")
            yield from self.t._point(self.p.method_params_editor)
            for key in ("Color", "Edges"):
                yield from add_method(self.t, self.p, key, move=self.t._point, keep_open=True)
                if not self.p.single_method_box.view().isVisible():
                    raise AssertionError("Adding an operation closed the catalog")
            outside_local = QPoint(self.t.selector.width() - 10, 10)
            yield from self.t._point(PositionedTarget(self.t.selector, lambda: outside_local))
            outside = self.t.selector.mapToGlobal(outside_local)
            QCursor.setPos(outside)
            viewport = self.p.single_method_box.view().viewport()
            QTest.mouseMove(viewport, viewport.mapFromGlobal(outside))
            QApplication.sendEvent(viewport, QEvent(QEvent.Type.Leave))
            yield self.t._wait(lambda: not self.p.single_method_box.view().isVisible(),
                               "The operation catalog did not close when the pointer left", 5)
            yield from self._select_stage(1)
            target_id = self._stage(1)
            from screen_selector.cv.panel.settings_access import (
                confirm_method_replacement_for_panel, save_confirm_method_replacement_for_panel,
            )
            original = confirm_method_replacement_for_panel(self.p)
            save_confirm_method_replacement_for_panel(self.p, True)
            try:
                with confirm_replacement(self.t):
                    yield from choose_combo(self.t, self.p.single_method_box, "AdaptiveThreshold",
                        move=self.t._point, role=MODE_KEY_ROLE,
                        accepted=lambda: self.w.get_spec().steps[1].id == target_id
                        and self.w.get_spec().steps[1].type == "adaptive_threshold")
            finally:
                save_confirm_method_replacement_for_panel(self.p, original)
            self.t._add_evidence(plus_keeps_catalog_open=True, catalog_additions=2,
                                 replacement_preserves_block=target_id, replacement_confirmation_handled=True)
            for mode in ("pipeline_graph", "pipeline_linear"):
                yield from self.t._choose_processing_view(mode)
                if mode == "pipeline_graph":
                    yield from self.t._click_widget(self.w.graph_host.zoom_fit_btn)
                yield from self.t._point(self.e.steps_list if mode == "pipeline_linear"
                                         else self.w.graph_host.graph_view.view)
                self.t._add_evidence(visible_processing_mode=mode)
                yield self.t._settle(self.t.timing.result_hold)
        elif identity == "GT-903":
            yield from self._choose_preset()
            self.fixture.selected_pipeline = deepcopy(serialize_pipeline_spec(self.w.get_spec()))
            verify_steps(self.fixture.selected_pipeline)
            yield from self.fixture.apply("panel-chain", self.fixture.selected_pipeline)
            self.final_mask = self.p.last_mask.copy()
        elif identity == "GT-904":
            yield from self.t.panel_focus.focus(self.controls)
            yield from self.t.panel_focus._resize(round(self.t.selector.height() * 0.86))
            if self.timeline_button.isChecked():
                yield from self.t._click_widget(self.timeline_button)
            if self.e.presets_group.isExpanded():
                yield from self.fixture.click(self.e.presets_group._toggle)
            for index in (0, 1):
                yield from self._select_stage(index)
                yield from self._expect_image(self._stage(index))
                yield from self._present_compact_context()
        elif identity == "GT-905":
            if self.selection.active_stage_id() != self._stage(1):
                yield from self._select_stage(1)
            for target in ("final", self._stage(0)):
                yield from self._choose(self.controls.combo, target)
                yield from self._expect_image(target)
                if self.selection.active_stage_id() != self._stage(1):
                    raise AssertionError("Preview selection changed the method being edited")
                yield from self._present_compact_context()
        elif identity == "GT-906":
            yield from self._choose(self.controls.combo, self._stage(0))
            yield from self._expect_image(self._stage(0))
            yield from self.t._click_widget(self.controls.pin)
            pinned = image_digest(self.selection.image)
            for index in (0, 1):
                yield from self._select_stage(index)
                yield from self._expect_image(self._stage(0))
                if not self.selection.choice.pinned or image_digest(self.selection.image) != pinned:
                    raise AssertionError("Pinned preview changed while selecting method settings")
                yield from self._present_compact_context()
            self.t._add_evidence(pin_scope=list(self.selection._scope), pinned_image_unchanged=True)
        elif identity == "GT-907":
            if self.selection.active_stage_id() != self._stage(1):
                yield from self._select_stage(1)
            yield from self._open(self.controls.open_button)
            yield from self.t._point(self.window.settings_title)
            yield from self._choose(self.window.selection_controls.combo, "final")
            yield from self._expect_image("final")
            yield from self._edit_blur(9)
            if np.array_equal(self.p.last_mask, self.final_mask):
                raise AssertionError("The parameter change did not alter the final image")
            yield from self._edit_blur(0)
            if not np.array_equal(self.p.last_mask, self.final_mask):
                raise AssertionError("Returning the parameter did not restore the original image")
        elif identity == "GT-908":
            yield from self.t._click_widget(self.window.selection_controls.pin)
            yield from self._expect_image(self._stage(1))
            yield from self._close_window(self.t.selector)
            yield from click_widget(self.t, self.e._step_cards[self._stage(1)].settings_btn,
                                    move=self.t._point, feedback=False)
            self.dialog = self.e._step_settings_windows.get(self._stage(1))
            if self.dialog is None or not self.dialog.isVisible():
                raise AssertionError("The method settings did not open")
            self.t.set_host(self.dialog)
            yield self.t._settle(self.t.timing.feedback)
            parent = self.dialog.preview_settings.parentWidget()
            yield from self._open(self.dialog.preview_button, dialog=self.dialog)
            yield self.t._settle(2 * self.t.timing.result_hold)
            yield from self._close_window(self.dialog)
            if self.dialog.preview_settings.parentWidget() is not parent:
                raise AssertionError("The settings form did not return to the same dialog")
            self.t._add_evidence(method_form_restored=True)
            # Return the overlays before Escape can destroy the transient host.
            self.t.set_host(self.t.selector)
            yield from key_stroke(self.t, self.dialog, Qt.Key.Key_Escape)
            self.dialog = None
            yield self.t._settle(self.t.timing.feedback)
            # Explicit saving remains a visible action in ordinary mode.
            self.fixture.selected_pipeline = serialize_pipeline_spec(self.w.get_spec())
            yield from self.fixture.apply("panel-returned", self.fixture.selected_pipeline)
        elif identity == "GT-909":
            yield from self.navigation.run(self.fixture.subject, self.fixture.source_framing.fit)
        else:
            raise ValueError("Unknown processing-panel scene: " + identity)

    def close(self):
        self.t.set_host(self.t.selector)
        if self.window is not None and isValid(self.window):
            self.window.close()
        if self.dialog is not None and isValid(self.dialog):
            self.dialog.reject()
        self.timeline_button.setChecked(self.timeline_visible)
        self.navigation.close()
        self.fixture.close()
