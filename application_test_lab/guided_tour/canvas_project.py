"""Real image/project dialogs and a check that Canvas work continues."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QAbstractButton, QDialogButtonBox, QFileDialog, QInputDialog, QLineEdit

from .video_import import _ModalClick
from .fixtures import CASES
from .io_utils import digest
from .recording import image_digest
from ..canvas.geometry import same_bounds


def _saved_mask_checks(package, records):
    """Verify historical mask pixels in their original ROI, without replaying CV."""
    import json
    import cv2
    import numpy as np
    from .project_code_evidence import owned_file

    source_root = Path(package.project_dir)
    payload = package.payload
    manifest = json.loads(owned_file(source_root, payload['cv_result_manifest_path']).read_text(encoding='utf-8'))
    artifact_root = (source_root / payload['artifact_root']).resolve()
    if not artifact_root.is_relative_to(source_root.resolve()):
        raise AssertionError('Архив масок находится вне проекта')
    runs = {run['run_id']: run for run in manifest['cv_runs']}
    verified = {}
    for case, record in records.items():
        run = runs.get(record['run_id'])
        masks = [] if run is None else [a for a in run['outputs']['assets'] if a['kind'] == 'mask']
        if len(masks) != 1:
            raise AssertionError(f'Не найдена единственная сохранённая маска: {case}')
        asset = masks[0]
        contract = asset['coordinate_contract']
        roi = contract['roi_window_px']
        if ([roi[k] for k in ('x', 'y', 'w', 'h')] != record['roi']
                or str(contract['selection_context']['element_id']) != str(record['element_id'])):
            raise AssertionError(f'Сохранённая маска относится к другой области: {case}')
        path = owned_file(artifact_root, asset['artifact_ref'])
        if digest(path.read_bytes()) != asset['sha256']:
            raise AssertionError(f'Изменился сохранённый файл маски: {case}')
        mask = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        crop = asset['metadata']['source_window_in_base_roi_px']
        x, y, width, height = (crop[k] for k in ('x', 'y', 'w', 'h'))
        if (mask is None or mask.shape != (height, width) or min(x, y) < 0
                or width <= 0 or height <= 0 or x+width > roi['w'] or y+height > roi['h']):
            raise AssertionError(f'Сохранённая маска выходит за прежнюю ROI: {case}')
        # Persisted masks may be cropped to nonzero pixels; the receipt hashes
        # the complete original ROI, including its zero border.
        full = np.zeros((roi['h'], roi['w']), dtype=np.uint8)
        full[y:y+height, x:x+width] = mask
        if digest(full.tobytes()) != record['mask_sha256']:
            raise AssertionError(f'Сохранённая маска не совпадает с результатом Canvas: {case}')
        verified[case] = dict(run_id=record['run_id'], roi=record['roi'],
                              mask_sha256=record['mask_sha256'], artifact_sha256=asset['sha256'])
    return verified


class CanvasProjectChapter(QObject):
    def __init__(self, tour):
        super().__init__(tour)
        self.t = tour
        self.error, self.expecting, self.seen = '', None, None
        self.dialogs, self.clicks = [], []
        self.old_dir = tour.selector.action_handler.default_save_dir
        self.source_hashes = {name: digest((tour.images / (name + '.png')).read_bytes()) for name in CASES}

    def prepare(self):
        t = self.t
        t.selector.action_handler.default_save_dir = str(t.output / 'projects')
        self.apply_save_profile()
        t.selector.ensure_capture_ui(show=True)
        self.capture = t.selector.screen_capture_widget
        tabs = t.selector.capture_tabs
        for i in range(tabs.count()):
            page = tabs.widget(i)
            if page is self.capture or page.isAncestorOf(self.capture):
                tabs.setCurrentIndex(i)
                break

    def apply_save_profile(self):
        t = self.t
        profile = replace(t.original_profile, open_code_tool_after_save=False,
            result_project=replace(t.original_profile.result_project,
                agent_documents=replace(t.original_profile.result_project.agent_documents, enabled=False),
                python_environment=replace(t.original_profile.result_project.python_environment,
                    enabled=False, allow_network=False, sync_dependencies=False)))
        t.selector.action_handler.set_save_profile(profile, persist_user_settings=False)

    def eventFilter(self, obj, event):
        # Only inspect events while waiting for an owned dialog. In particular,
        # do not retain a global filter through QtWebEngine initialization.
        if not isinstance(event, QEvent) or not isinstance(obj, QObject):
            return False
        if self.expecting and event.type() == QEvent.Type.Show:
            kind, parent = self.expecting
            if isinstance(obj, kind) and obj.parentWidget() is parent:
                self.expecting, self.seen = None, obj
                QApplication.instance().removeEventFilter(self)
                self.dialogs.append(obj)
                self.t.context.dialog_guard.defer_dialog(obj, 180)
        return False

    def prepare_dialog_presentation(self, dialog):
        if isinstance(dialog, QInputDialog):
            # QInputDialog fixes its height inside showEvent, after our Show
            # filter. Resize only once the native show has completed.
            from PySide6.QtWidgets import QLayout
            card = self.t.overlay
            dialog.layout().setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
            dialog.setMaximumHeight(16777215)
            dialog.setMinimumSize(max(800, card.width()+48),
                                  max(520, card.height()+dialog.minimumSizeHint().height()+48))

    def check(self):
        if self.error:
            raise RuntimeError(self.error)

    def fail(self, error):
        self.error = str(error)
        for dialog in reversed(self.dialogs):
            from shiboken6 import isValid
            if isValid(dialog) and dialog.isVisible():
                dialog.reject()

    def recover_scene(self, error):
        # A wait timeout bypasses the modal click's own failure callback.
        # Stop those click generators before dismissing their dialogs.
        for click in self.clicks:
            click.stop()
        self.t.set_host(self.t.selector)
        self.expecting, self.seen = None, None
        QApplication.instance().removeEventFilter(self)
        self.fail(error)

    def visual_wait(self, predicate, message, seconds=20):
        yield self.t._wait(lambda: bool(self.error) or predicate(), message, seconds)
        self.check()

    def reveal(self, widget):
        from .visibility import reveal_target
        yield from reveal_target(self.t, widget)

    def open_dialog(self, button, kind, parent, *, feedback=True):
        yield from self.reveal(button)
        self.expecting, self.seen = (kind, parent), None
        QApplication.instance().installEventFilter(self)
        click = _ModalClick(self, button, feedback=feedback)
        self.clicks.append(click)
        yield from self.visual_wait(lambda: self.seen is not None, 'Диалог не открылся')
        self.prepare_dialog_presentation(self.seen)
        self.t.set_host(self.seen)
        yield self.t._settle(self.t.timing.feedback)
        return self.seen, click

    def finish_dialog(self, button, host, *, feedback=True):
        connection = button.clicked.connect(lambda *_: self.t.set_host(host), Qt.ConnectionType.DirectConnection)
        try:
            yield from self.reveal(button)
            yield from self.t._click_widget(button, feedback=feedback)
        finally:
            QObject.disconnect(connection)

    def choose_file(self, chooser, paths, host):
        field = chooser.findChild(QLineEdit, 'fileNameEdit')
        if field is None:
            raise RuntimeError('Нужен Qt QFileDialog с полем имени файла')
        yield from self.reveal(field)
        yield from self.t._paste_widget(field, ' '.join('"' + Path(p).as_posix() + '"' for p in paths))
        if {Path(p).resolve() for p in chooser.selectedFiles()} != {Path(p).resolve() for p in paths}:
            raise AssertionError('Файловый диалог содержит другие пути')
        box = chooser.findChild(QDialogButtonBox)
        yield from self.finish_dialog(box.button(QDialogButtonBox.StandardButton.Open), host)

    def import_images(self):
        from screen_selector.capture.ui.media_source_picker import _MediaSourcePickerDialog
        t = self.t
        panel = self.capture.controller.view.ui_manager.source_panel
        yield from self.reveal(panel.source_type_combo)
        yield from t._choose_widget(panel.source_type_combo, 'media_files')
        picker, outer = yield from self.open_dialog(panel.browse_btn, _MediaSourcePickerDialog, panel)
        chooser, inner = yield from self.open_dialog(picker.add_files_btn, QFileDialog, picker)
        yield from self.choose_file(chooser, [t.images / (n + '.png') for n in CASES], picker)
        yield from self.visual_wait(lambda: inner.done, 'Выбор изображений не завершился')
        yield from self.visual_wait(lambda: not picker._validation_jobs.is_running and not picker._pending_validation
                                    and picker.button_box.button(QDialogButtonBox.Ok).isEnabled(), 'PNG не прошли проверку')
        if len(picker.selected_paths()) != 3:
            raise AssertionError('Ожидались три изображения')
        yield from self.finish_dialog(picker.button_box.button(QDialogButtonBox.Ok), t.selector)
        yield from self.visual_wait(lambda: outer.done and self.capture.get_frame_count() == 3
                                   and not self.capture.has_pending_media_import(), 'Импорт PNG не завершился', 40)
        yield from t._go_frame(0, t.images / 'original.png')
        t.selector.fit_image_action.trigger()
        yield t._settle(t.timing.feedback)
        t._add_evidence(imported_via='media_source_picker', frame_count=3, source_sha256=self.source_hashes)

    def geometry_snapshot(self):
        t = self.t
        result = {}
        for key, subject in t.subjects.items():
            row = dict(kind=subject.kind, id=subject.id, bounds=list(t.scene.bounds(subject)))
            if subject.id in t.scene.canvas.elements_map:
                element = t.scene.canvas.elements_map[subject.id]
                row['description'] = element.description_human
                row['dataset_binding'] = deepcopy(element.properties.get('learning_dataset'))
            result[key] = row
        return result

    def move_template(self):
        t = self.t
        yield from t._select_case('template')
        # SELECT promotes a click only after Qt's drag distance in widget
        # pixels. Capture's fitted image can make a 24x16 image-space gesture
        # too small; use the visible 100% control before editing geometry.
        reset_zoom = t.selector.tools_panel.zoom_reset_btn
        yield from self.reveal(reset_zoom)
        yield from t._click_widget(reset_zoom)
        yield from self.visual_wait(lambda: t.scene.view.scale_factor == 1.0,
                                    'Canvas не установил масштаб 100%')
        subject = t.subjects['template']
        initial = t.scene.bounds(subject)
        start = ((initial[0]+initial[2])/2, (initial[1]+initial[3])/2)
        end = (start[0]+24, start[1]+16)
        distance = (t.scene.point(*end) - t.scene.point(*start)).manhattanLength()
        if distance < QApplication.startDragDistance():
            raise AssertionError('Жест перемещения меньше порога Qt')
        baseline = t.scene.history.stack.index()
        yield from t._drag(start, end, changing=True)
        moved = t.scene.bounds(subject)
        if not same_bounds(moved, tuple(v+(24 if i%2==0 else 16) for i,v in enumerate(initial))):
            raise AssertionError(f'Перемещение не изменило рамку на ожидаемый вектор: '
                                 f'before={initial}, actual={moved}, '
                                 f'widget_distance={distance}, qt_threshold={QApplication.startDragDistance()}')
        if t.scene.history.stack.index() != baseline+1:
            raise AssertionError('Один жест должен создавать одну запись истории')
        return subject, initial, moved, start

    def edit_history(self):
        t = self.t
        subject, initial, moved, start = yield from self.move_template()
        for action, expected in [('selectorUndoAction', initial), ('selectorRedoAction', moved),
                                 ('selectorUndoAction', initial)]:
            yield from t._point_canvas(*start)
            yield t._settle(t.timing.before_click)
            t.scene.action(action)
            yield t._settle(t.timing.feedback)
            if not same_bounds(t.scene.bounds(subject), expected):
                raise AssertionError('История не восстановила геометрию')
        t._add_evidence(before=list(initial), moved=list(moved), undo_redo_verified=True)

    def save(self, *, project_name='canvas_tutorial'):
        t = self.t
        # Deliver the actual recipes as runnable modules in the same project
        # which the separate Screph Code demonstration will copy and open.
        button = t.panel.findChild(QAbstractButton, 'CVDeliveryCode')
        if button is None:
            raise RuntimeError('Отсутствует выбор доставки CV-кода')
        t.selector.capture_tabs.setCurrentWidget(t.selector.cv_panel_scroll)
        yield t._wait(button.isEnabled, 'Доставка CV-кода недоступна')
        if not button.isChecked():
            yield from t._click_widget(button)
        # Importing the first image starts a new project and resets its save
        # profile. Apply the chapter's offline delivery choices to that live
        # project immediately before opening the real Save dialog.
        self.apply_save_profile()
        profile = t.selector.action_handler.get_save_profile()
        t._add_evidence(demo_save_profile=dict(
            open_code_tool_after_save=profile.open_code_tool_after_save,
            agent_documents_enabled=profile.result_project.agent_documents.enabled,
            python_environment_enabled=profile.result_project.python_environment.enabled,
            allow_network=profile.result_project.python_environment.allow_network,
            sync_dependencies=profile.result_project.python_environment.sync_dependencies))
        self.saved_geometry = self.geometry_snapshot()
        self.saved_pixels = image_digest(t.scene.canvas.image_source.image)
        self.saved_edges = deepcopy(t.scene.canvas.edges_map)
        # Both sides of the modal click share the Save operation. A cinematic
        # feedback hold would include synchronous publication/nested jobs;
        # await the real handler below instead of calling that time a hold.
        dialog, click = yield from self.open_dialog(t.selector.tools_panel.save_btn, QInputDialog, t.selector,
                                                   feedback=False)
        yield from t._paste_widget(dialog.findChild(QLineEdit), project_name)
        from ..narration import finish_speaking, start_speaking
        yield from finish_speaking(t)
        start_speaking(t, 'В пакет входят изображения, разметка и результаты обработки. Дождёмся сохранения.')
        yield from self.finish_dialog(dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok), t.selector,
                                      feedback=False)
        save_started = t.clock.elapsed()
        yield from finish_speaking(t)
        if not click.done:
            start_speaking(t, 'Screph записывает структуру проекта и связанные файлы. После завершения откроем копию и проверим её содержимое.')
        remaining = max(1, 60 - (t.clock.elapsed() - save_started))
        yield from self.wait_for_save(click, remaining)
        self.path = Path(t.scene.canvas.current_project_file_path)
        if not self.path.resolve().is_relative_to(t.output.resolve()):
            raise AssertionError('Проект сохранён вне учебного workspace')
        from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
        package = ProjectPackageReader().read(str(self.path))
        if not package.ok:
            raise AssertionError('Сохранённый пакет проекта не читается')
        self.project_digest = digest(self.path.read_bytes())
        t._add_evidence(project=str(self.path), canonical_sha256=self.project_digest, package_read=True,
                        geometry=self.saved_geometry, pixel_sha256=self.saved_pixels)

    def wait_for_save(self, click, seconds):
        """Recap already verified results once while the real Save is pending."""
        from ..demo_timing import emit_timing
        from ..narration import narrator, start_speaking, finish_speaking
        t = self.t
        voice = narrator(t)
        steps = {step['id']: step for step in t.steps}
        recaps = iter((record['id'], steps[record['id']]['result_narration'])
            for record in reversed(t.records) if record['status'] == 'passed'
            and record['id'] in steps and steps[record['id']].get('result_narration'))
        def completed():
            if not click.done and voice is not None and not voice.busy and not voice.error:
                recap = next(recaps, None)
                if recap is not None:
                    scene, text = recap
                    # Reuse the ready narration of a proved result. No new
                    # text, synthesis, repeated joke, or future success claim.
                    start_speaking(t, text)
                    emit_timing(t, 'demo_wait_recap', source_scene=scene, speech_text=text)
            return click.done
        yield from self.visual_wait(completed, 'Сохранение не завершилось', seconds)
        yield from finish_speaking(t)

    def reopen(self):
        from screen_selector.selector.project_io.dialog import ProjectManagerDialog
        from screen_selector.selector.project_io.table_model import ENTRY_ROLE
        t = self.t
        # Change a real subject first: reopening must restore saved state, not
        # merely preserve already-correct in-memory objects.
        yield from self.move_template()
        manager, outer = yield from self.open_dialog(t.selector.tools_panel.load_btn, ProjectManagerDialog, t.selector)
        # The owned project folder has one project, selected by the manager.
        # Validate its identity before using the visible primary Open action.
        yield from self.visual_wait(lambda: manager.projects_tree.currentIndex().isValid(),
                                    'Менеджер ещё не выбрал сохранённый проект')
        entry = manager.projects_tree.currentIndex().data(ENTRY_ROLE)
        if entry is None or Path(entry.open_path).resolve() != self.path.resolve():
            raise AssertionError('Менеджер выбрал другой проект')
        yield from self.finish_dialog(manager.open_btn, t.selector)
        yield from self.visual_wait(lambda: outer.done, 'Повторное открытие не завершилось', 45)
        yield from self.visual_wait(lambda: self.geometry_snapshot() == self.saved_geometry,
                                    'Повторное открытие не восстановило геометрию', 15)
        if image_digest(t.scene.canvas.image_source.image) != self.saved_pixels:
            raise AssertionError('После загрузки изменились пиксели')
        if t.scene.canvas.edges_map != self.saved_edges:
            raise AssertionError('После загрузки потеряны связи')
        for key, record in t.cv_records.items():
            element = t.scene.canvas.elements_map[t.subjects[key].id]
            if not any(row.cv_run_id == record['run_id'] for row in element.image_series):
                raise AssertionError('После загрузки потерян результат CV')
        if digest(self.path.read_bytes()) != self.project_digest:
            raise AssertionError('Открытие изменило сохранённый документ')
        from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
        package = ProjectPackageReader().read(str(self.path))
        if not package.ok:
            raise AssertionError('Повторно открытый пакет проекта не читается')
        masks = _saved_mask_checks(package, t.cv_records)
        yield from self.present_saved_masks()
        t._add_evidence(reloaded_via='project_manager', geometry_restored=True, pixels_restored=True,
                       cv_runs_restored=True, edges_restored=True, canonical_unchanged=True,
                       saved_masks_verified=masks, saved_masks_presented=list(masks))
        from .saved_project import freeze_project, publish_latest
        manifest = freeze_project(self.path, t.images, t.cv_records, t.output / 'saved-project',
                                  provenance=dict(scenario='demo.canvas-project',
                                                  source_tour=t.output.name,
                                                  canvas_reopen_verified=True))
        publish_latest(t.context.workspace_root, manifest)
        t._add_evidence(saved_project_manifest=str(manifest),
                        reusable_in='demo.project-code', original_project_preserved=True)

    def present_saved_masks(self):
        from .mask_focus import MaskFocus
        focus = MaskFocus(self.t)
        for case, record in self.t.cv_records.items():
            yield from self.t._select_case(case)
            # Source publication changes the compute intent to stale. Show
            # its original persisted run, never claim a fresh panel receipt.
            yield from focus.info_panel(record['run_id'])

    def run(self, identity):
        self.check()
        yield from {'GT-010':self.import_images, 'GT-022':self.edit_history,
                    'GT-050':self.save, 'GT-052':self.reopen}[identity]()
        self.check()

    def close(self):
        from shiboken6 import isValid
        QApplication.instance().removeEventFilter(self)
        self.t.set_host(self.t.selector)
        for click in self.clicks:
            click.stop()
        for dialog in reversed(self.dialogs):
            if isValid(dialog):
                if dialog.isVisible():
                    dialog.reject()
                self.t.context.dialog_guard.release_dialog(dialog)
        self.t.selector.action_handler.default_save_dir = self.old_dir
        if any(digest((self.t.images/(n+'.png')).read_bytes()) != value for n,value in self.source_hashes.items()):
            raise AssertionError('Исходные изображения были изменены')
        self.t.metadata['canvas_project_cleanup'] = dict(source_images_unchanged=True, save_directory_restored=True)
