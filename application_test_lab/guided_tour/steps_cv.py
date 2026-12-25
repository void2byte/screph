"""A real CV request, its accepted publication and the link with the selected ROI."""
from __future__ import annotations
import cv2
import numpy as np
from ..demo_timing import emit_timing
from ..demo_gestures import click_widget
from shiboken6 import isValid
from ui_common.presentation_input import present_key_press, release_presented_input
from .io_utils import digest

CANNY = {'threshold1': 45, 'threshold2': 135, 'blur': 3}


class CVSteps:
    def _reveal_cv(self, widget):
        from .visibility import reveal_target
        yield from reveal_target(self, widget)

    def _select_case(self, case):
        self.set_host(self.selector)
        self.selector.capture_tabs.setCurrentWidget(self.selector.cv_panel_scroll)
        self.scene.tool('select')
        subject = self.subjects[case]
        if self.scene.canvas.selection_subject == subject:
            return
        bounds = self.scene.bounds(subject)
        point = (bounds[0]+(bounds[2]-bounds[0])*0.2, bounds[1]+(bounds[3]-bounds[1])*0.2)
        # With a large frame, the point must not fall into a smaller nested frame.
        if case == 'search':
            point = (bounds[0]+20, bounds[1]+20)
        needs_click = self.scene.canvas.selection_subject != subject
        with self.cursor.intent("click" if needs_click else "move",
                lead_seconds=self.timing.before_click if needs_click else 0.,
                action_seconds=self.timing.feedback):
            yield from self._point_canvas(*point)
        if self.scene.canvas.selection_subject != subject:
            yield self._settle(self.timing.before_click)
            self.scene.click(*point)
            self.cursor.click_pulse()
        yield self._wait(lambda: self.scene.canvas.selection_subject == subject,
                         'Canvas не выбрал требуемый ROI')
        yield self._settle(self.timing.feedback)
        emit_timing(self, 'select', action='select_cv_roi', target='Canvas',
                    case=case, element_id=subject.id)

    def _cv_completed(self, request, result, publication):
        del result
        if self.done or self.pending_cv is None or request is not self.pending_cv:
            return
        receipt = self.panel.current_result_receipt()
        self.cv_outcome = {'accepted': bool(publication and publication.accepted),
                           'method': receipt.method_id if receipt else None}

    def _calculate(self, case):
        yield from self._select_case(case)
        yield from self._choose_processing_method('Edges')
        editor = self.panel.method_params_editor
        for key, value in CANNY.items():
            widget = editor.parameter_widget(key)
            if widget is None:
                raise RuntimeError(f'У Edges нет контрола параметра {key}')
            if editor.get_params().get(key) == value:
                continue
            from PySide6.QtWidgets import QSpinBox
            if not isinstance(widget, QSpinBox):
                raise RuntimeError(f'Параметр {key} не является числовым контролом')
            yield from self._reveal_cv(widget)
            yield from self._type_widget(widget.lineEdit(), str(value))
            # Commit through QAbstractSpinBox itself: its embedded line edit
            # can retain a draft while keyboardTracking is disabled.
            from PySide6.QtCore import Qt
            from PySide6.QtTest import QTest
            QTest.keyPress(widget, Qt.Key.Key_Return)
            feedback_receipt = present_key_press(widget, Qt.Key.Key_Return)
            try:
                yield self._settle(self.timing.click_hold)
            finally:
                if isValid(widget):
                    QTest.keyRelease(widget, Qt.Key.Key_Return)
                release_presented_input(feedback_receipt)
            emit_timing(self, 'key_end', action='commit_cv_parameter',
                        target=widget.objectName() or type(widget).__name__,
                        key='Return', parameter=key)
            if editor.get_params().get(key) != value:
                other = editor.parameter_widget('threshold2' if key == 'threshold1' else 'threshold1')
                yield from self._reveal_cv(other)
                yield from self._click_widget(other)
            self._add_evidence(parameter=key, entered=widget.text(), spin_value=widget.value(),
                               model_value=editor.get_params().get(key), expected=value)
            yield self._wait(lambda: editor.get_params().get(key) == value, f'Не принят {key}', 5)
        if any(editor.get_params().get(key) != value for key, value in CANNY.items()):
            raise AssertionError('Панель компьютерного зрения не приняла параметры Canny')
        yield self._wait(lambda: not self.panel.context_ports.jobs.is_running, 'Предыдущий CV не завершился')
        element_id = self.subjects[case].id
        before = {entry.cv_run_id for entry in self.scene.canvas.elements_map[element_id].image_series}
        self.cv_outcome = None
        yield from self._reveal_cv(self.panel.apply_now_btn)
        yield from click_widget(self, self.panel.apply_now_btn, move=self._point, feedback=False)
        self.pending_cv = self.panel.context_ports.jobs.active_request
        if self.pending_cv is None:
            raise RuntimeError('CV Apply не зарегистрировал active_request')
        try:
            yield self._wait(lambda: self.cv_outcome is not None, 'Нет публикации именно этого CV-запроса', 35)
            if self.cv_outcome != {'accepted': True, 'method': 'Edges'}:
                raise AssertionError(f'CV-публикация не принята: {self.cv_outcome}')
            yield self._wait(lambda: any(e.cv_run_id and e.cv_run_id not in before
                             for e in self.scene.canvas.elements_map[element_id].image_series),
                             'Результат CV не прикреплён к выбранной рамке')
            yield self._wait(lambda: not self.panel.context_ports.jobs.is_running, 'CV owner не вернулся в idle')
            element = self.scene.canvas.elements_map[element_id]
            snapshot = self.panel.context_ports.input.capture_selected_roi(self.panel)
            roi = list(map(int, snapshot.rect))
            bounds = self.scene.bounds(self.subjects[case])
            expected = [round(bounds[0]), round(bounds[1]), round(bounds[2]-bounds[0]), round(bounds[3]-bounds[1])]
            if any(abs(a-b) > 2 for a, b in zip(roi, expected)) or len(roi) != 4:
                raise AssertionError('CV использовал не ту область изображения')
            mask = np.asarray(self.panel.last_mask)
            if mask.ndim != 2 or mask.dtype != np.uint8 or not np.count_nonzero(mask):
                raise AssertionError('Нет реальной непустой uint8-маски Canny')
            record = {'case': case, 'element_id': element_id, 'roi': roi,
                      'run_id': element.image_series[-1].cv_run_id, 'parameters': dict(CANNY),
                      'mask_sha256': digest(mask.tobytes()), 'publication_accepted': True}
            self.cv_records[case] = record
            evidence_dir = self.output / 'evidence'
            evidence_dir.mkdir(exist_ok=True)
            if not cv2.imwrite(str(evidence_dir / (case + '-edges.png')), mask):
                raise RuntimeError('Не удалось сохранить вычисленную CV-маску')
            self._add_evidence(**record)
            emit_timing(self, 'action_complete', action='cv_compute', target='CVPanel',
                        case=case, run_id=record['run_id'])
            from .mask_focus import MaskFocus
            yield from MaskFocus(self).present(record['run_id'])
            self._add_evidence(mask_previews_presented=['cv_panel', 'info_panel'],
                               highlighted_cv_run=record['run_id'])
        finally:
            self.pending_cv = None

    def _act_search_cv(self):
        yield from self._calculate('search')

    def _act_template_cv(self):
        yield from self._calculate('template')

    def _show_cv_editor(self, key):
        from screen_selector.cv.panel.constants import get_current_algo_ui_mode
        from .visibility import clipped_rect
        if get_current_algo_ui_mode(self.panel) != key:
            yield from self._choose_processing_view(key)
        editor = (self.panel.pipeline_linear_editor.steps_list if key == 'pipeline_linear'
                  else self.panel.pipeline_graph_editor.graph_view.view)
        yield from self.panel_focus.focus(editor)
        yield from self.panel_focus._resize(round(self.selector.height() * .86))
        target = editor.viewport()
        yield from self._point(target)
        rectangle = clipped_rect(target, self.host)
        if rectangle.width() < target.width() * .85 or rectangle.height() < min(260, target.height() * .85):
            raise RuntimeError(f'Редактор {key} не помещается в видимую область')
        self._add_evidence(processing_editor=key,
                           visible_viewport=[rectangle.x(), rectangle.y(), rectangle.width(), rectangle.height()])

    def _act_cv_modes(self):
        yield self._settle(self.timing.result_hold)
        yield from self._show_cv_editor('pipeline_graph')
        yield self._settle(self.timing.result_hold)
        self._add_evidence(pipeline_executed=False, navigation_only=['pipeline_linear', 'pipeline_graph'])
        yield from self.panel_focus.restore()
        yield from self._calculate('template')
