"""Regular saving and Runtime, without the agent substituting code generation."""
from __future__ import annotations
import json
import cv2
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QToolTip, QWidget
from ui_common.demo_timing import DemoTiming
from ..demo_timing import emit_timing
from .fixtures import CASES, verify_matches
from .io_utils import digest
from .program import materialize


class DeliverySteps:
    def _act_save_project(self):
        yield from self._select_case('template')
        # Reuse the real Save dialog and finite narration-backed wait. A direct
        # synchronous save used to block this generator through several nested
        # preparation jobs and misattribute their tail to a 0.3-second hold.
        from .canvas_project import CanvasProjectChapter
        chapter = CanvasProjectChapter(self)
        self.canvas_project_chapter = chapter
        self.selector.action_handler.default_save_dir = str(self.output)
        yield from chapter.save(project_name='object_search')
        self.descriptor = chapter.path
        self.project_root = self.descriptor.parent
        from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
        from screen_selector.cv.code_export import capture_project_subjects, generate_bundle
        package = ProjectPackageReader().read(str(self.descriptor))
        if not package.ok:
            raise RuntimeError(f'Сохранённый проект не читается: {package.error_detail}')
        subjects = capture_project_subjects(package.payload, project_dir=package.project_dir)
        by_run = {s.source_binding['run_id']: s for s in subjects}
        self.modules = {}
        self.export_hashes = {}
        for case in ('search', 'template'):
            record = self.cv_records[case]
            subject = by_run.get(record['run_id'])
            if subject is None or subject.source_binding['roi'] != record['roi']:
                raise AssertionError('Сохранение потеряло CV-result/ROI identity')
            bundle = generate_bundle(subject)
            if not bundle.ready:
                raise RuntimeError(f'CV export не готов: {bundle.issues}')
            name = bundle.manifest['package_name']
            folder = self.project_root / 'cv_methods' / name
            for filename, content in bundle.files.items():
                path = folder / filename
                if not path.resolve().is_relative_to(folder.resolve()) or path.read_bytes() != content:
                    raise AssertionError(f'Доставка CV-кода не соответствует рецепту: {filename}')
                self.export_hashes[str(path.relative_to(self.project_root))] = digest(content)
            self.modules[case] = f'cv_methods.{name}.pipeline'
        self._add_evidence(package_read=True, modules=self.modules, cv_file_sha256=self.export_hashes,
                           network_install_enabled=False, agent_launched=False)

    def _act_prepare_program(self):
        self.entry, self.entry_digest, self.code_hashes = materialize(self.project_root, self.modules, self.images)
        self._add_evidence(prepared_code=True, generated_by_agent=False, entry_sha256=self.entry_digest,
                           helper_sha256=self.code_hashes['helper'])
        yield self._settle(0.3)

    def _act_run_program(self):
        from ..authoring_cycle.runtime import RuntimeSearchSession
        # Re-check the closure of the delivered code before launch, not only the entrypoint.
        for name, expected in self.export_hashes.items():
            if digest((self.project_root / name).read_bytes()) != expected:
                raise AssertionError('CV-код изменился между сохранением и запуском')
        if digest((self.project_root / self.code_hashes['helper_file']).read_bytes()) != self.code_hashes['helper']:
            raise AssertionError('Учебный алгоритм изменился перед запуском')
        from ..runtime_commands import script_python
        python = script_python(self.selector.settings_manager, self.context.python_executable)
        self.runtime = RuntimeSearchSession(self.selector, python,
                                          self.entry, expected_digest=self.entry_digest)
        from ..runtime_cleanup import register_runtime_cleanup
        register_runtime_cleanup(self, self.runtime)
        self.runtime.open()
        yield self._wait(self.runtime.ready, 'Окно «Запуск и проверка» не готово', 45)
        self.runtime.window.showMaximized()
        self.set_host(self.runtime.window)
        yield self._settle(0.4)
        self.runtime.select_target()
        yield from self._click_widget(self.runtime.window.attach_button)
        yield self._wait(self.runtime.window.start_button.isEnabled, 'Runtime не разрешил Start')
        yield from self._click_widget(self.runtime.window.start_button)
        yield self._wait(self.runtime.terminal, 'Программа не завершилась с проверяемым receipt', 60)
        result_dir = self.project_root / 'demo-output'
        result = json.loads((result_dir / 'summary.json').read_text(encoding='utf-8'))
        if result.get('format') != 'screph.tour-detections.v1' or result.get('author') != 'prepared-tutorial-code':
            raise AssertionError('Неверный отчёт учебной программы')
        verify_matches(result['results'], authored_roi=self.cv_records['template']['roi'])
        for case, filename in (('search', 'original-edges.png'), ('template', 'template-edges.png')):
            mask = cv2.imread(str(result_dir / filename), cv2.IMREAD_GRAYSCALE)
            if mask is None or digest(mask.tobytes()) != self.cv_records[case]['mask_sha256']:
                raise AssertionError(f'Runtime использовал другую CV-маску: {case}')
        self.result_dir = result_dir
        self._add_evidence(runtime=self.runtime.evidence, results=result['results'],
                           positive_shifted_negative_verified=True, exact_masks=True,
                           physical_input=False)
        emit_timing(self, 'action_complete', action='run_program', target='Runtime',
                    result_format=result['format'], exact_masks=True)

    def _act_show_results(self):
        from .panel_focus import FullSourceFraming

        if self.runtime is not None:
            self.runtime.window.hide()
        self.set_host(self.selector)
        self.selector.showMaximized()
        self.selector.raise_()
        self.selector.activateWindow()
        yield self._wait(self.selector.isActiveWindow, 'Selector активен для показа результатов', 8)
        yield from self.panel_focus.restore()
        # Imported output PNGs are a new source, not the old authored scene.
        # Use the same current-image scopes exposed in the Canvas toolbar.
        actions = [(self.selector.findChild(QAction, name), checked) for name, checked in (
            ('canvasObjectDisplayAction', True), ('canvasDatasetObjectDisplayAction', False))]
        if any(action is None for action, _ in actions):
            raise RuntimeError('Отсутствует штатный фильтр объектов текущего изображения')
        previous = [(action, action.isChecked()) for action, _ in actions]
        area = self.selector.active_scroll_area
        alignment = area.alignment()
        def restore_comparison():
            area.setAlignment(alignment)
            for action, checked in previous:
                if action.isChecked() != checked:
                    action.trigger()
        yield from self.panel_focus.present_canvas(restore_comparison)
        for action, checked in actions:
            if action.isChecked() != checked:
                action.trigger()
        area.setAlignment(Qt.AlignmentFlag.AlignCenter)
        yield from self._point(self.selector.menuBar())
        QToolTip.hideText()
        files = [str(self.result_dir / (case + '-found.png')) for case in CASES]
        capture = self.selector.screen_capture_widget.controller
        if not capture.source_controller.replace_media_sources(files):
            raise RuntimeError('Capture отклонил реальные результаты программы')
        yield self._wait(lambda: capture.model.get_frame_count() == 3
                         and not capture.source_controller.is_media_update_pending,
                         'Не завершён импорт результатов')
        for index in (0, 1, 2):
            yield from self._go_frame(index, self.result_dir / (CASES[index] + '-found.png'))
            loading = self.selector.findChild(QWidget, 'canvasFrameLoadingOverlay')
            yield self._wait(
                lambda: capture.model.get_current_frame_number() == index
                and (loading is None or not loading.isVisible()),
                f'Результат {index + 1} загружен без перекрытия Canvas', 30)
            image = self.scene.canvas.image_source.image
            framing = FullSourceFraming(self, (image.width(), image.height()))
            framing.fit()
            yield self._wait(framing.visible, f'Полный результат {index + 1} виден на Canvas', 8)
            source_bounds, _ = framing.geometry()
            if source_bounds.width() < 600 or source_bounds.height() < 400:
                raise AssertionError('Canvas слишком мал для сравнения результатов программы')
            # Comparison requires an actual dwell even when speech disables
            # generic caption-reading holds. Keep the authored narration.
            hold = DemoTiming.from_parameters(self.parameters).result_hold
            emit_timing(self, 'action_complete', action='program_output_visible', target='Canvas',
                        frame_count=3, frame_index=index, case=CASES[index], hold_seconds=hold)
            yield self._settle(hold)
            if not framing.visible() or (loading is not None and loading.isVisible()):
                raise AssertionError(f'Результат {index + 1} был перекрыт во время выдержки')
            source_bounds, viewport_bounds = framing.geometry()
            if source_bounds.width() < 600 or source_bounds.height() < 400:
                raise AssertionError('Canvas уменьшился во время сравнения результатов')
            self._add_evidence(output_case=CASES[index], visible_hold_seconds=hold,
                               source_bounds=list(source_bounds.getRect()),
                               viewport_bounds=list(viewport_bounds.getRect()))
        self._add_evidence(shown='actual_program_outputs', final_case='absent')
        emit_timing(self, 'action_complete', action='show_results', target='Capture',
                    frame_count=3, frame_index=2)

    def _act_recap(self):
        self._add_evidence(scope=self.parameters['scope'], cv_runs=len(self.cv_records),
                           all_product_capabilities_demonstrated=False)
        yield self._settle(0.2)
