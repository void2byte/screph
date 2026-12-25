"""One chapter of the real computer vision panel. Computation is performed only by its Apply button."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import json
from time import monotonic

import numpy as np


def make_image(seed: int) -> np.ndarray:
    if type(seed) is not int or not 0 <= seed <= 2147483647:
        raise ValueError('Недопустимый seed')
    image = np.full((360, 640, 3), 220, dtype=np.uint8)
    shift = seed % 7
    image[80:260, 80 + shift:240 + shift] = 32
    image[80:260, 380 + shift:540 + shift] = 192
    return image


def mask_hash(mask):
    return sha256(np.ascontiguousarray(mask).tobytes()).hexdigest()


def verify_publication(expected, packet):
    """Pure check: worker, owner receipt, input and result pixels."""
    request, result, publication, receipt, mask = packet
    if not result.ok or result.value is None or result.value.request is not request:
        raise AssertionError('Worker не подтвердил именно этот запрос')
    if not publication or not publication.accepted:
        raise AssertionError('Публикация отклонена: ' + str(getattr(publication, 'reason', 'нет receipt')))
    if receipt is None:
        raise AssertionError('Панель не предоставила актуальный CVResultReceipt')
    checks = (
        request.mode == receipt.method_id == 'Edges',
        request.ui_mode == receipt.ui_mode == 'single_method',
        not request.live_preview and request.force_save,
        bool(result.request.job_id),
        receipt.parameter_revision == request.automatic_revision,
        receipt.job_id == result.request.job_id,
        receipt.owner_id == request.owner_id == expected['owner'],
        receipt.context_key == request.context_revision == expected['context'],
        receipt.input_json == request.input_token_json,
        receipt.params_json == request.params_json,
        json.loads(request.params_json) == expected['params'],
        receipt.recipe_hash == publication.execution_recipe_hash == request.execution_recipe_hash,
        request.execution_recipe().lineage == expected['lineage'],
        tuple(request.roi_rect) == expected['rect'],
        np.array_equal(request.image, expected['image']),
        all(request.roi_input_token().get(k) == v for k, v in expected['token'].items()),
    )
    if not all(checks):
        raise AssertionError('Не совпали request/input/params/recipe/job identity')
    if (not isinstance(mask, np.ndarray) or mask.dtype != np.uint8
            or mask.shape != expected['image'].shape[:2]
            or not np.isin(mask, (0, 255)).all() or not np.count_nonzero(mask)):
        raise AssertionError('Нет непустой бинарной uint8-маски ожидаемого размера')
    if (not np.array_equal(mask, result.value.frame.mask)
            or receipt.mask_digest != mask_hash(mask)
            or receipt.edge_pixels != int(np.count_nonzero(mask))
            or receipt.pixels != mask.size):
        raise AssertionError('Показанная панелью маска отличается от принятой')
    return mask.copy()


def compare_masks(low, high, restored=None):
    if (low.shape != high.shape or low.dtype != np.uint8 or high.dtype != np.uint8
            or not np.array_equal(low[:, :320], high[:, :320])
            or np.count_nonzero(high[:, :320]) == 0
            or np.count_nonzero(low[:, 320:]) == 0
            or np.count_nonzero(high[:, 320:]) != 0):
        raise AssertionError('Пороги изменили не ожидаемые слабые границы')
    changed = int(np.count_nonzero(low != high))
    if changed == 0 or (restored is not None and not np.array_equal(low, restored)):
        raise AssertionError('Нет разницы масок либо исходный результат не воспроизвёлся')
    return dict(low_edges=int(np.count_nonzero(low)), high_edges=int(np.count_nonzero(high)),
                changed_pixels=changed, strong_edges_unchanged=True,
                restored_equal=restored is not None)


class ApplyWatch:
    """clicked is recorded in the same GUI call, before the feedback of the common click helper."""
    def __init__(self, jobs, now=monotonic):
        self.jobs, self.now = jobs, now
        self.pending = self.packet = None
        self.clicks = self.completions = 0
        self.started = self.finished = None
        self.error = ''

    def clicked(self, *_args):
        self.clicks += 1
        self.started = self.now()
        self.pending = self.jobs.active_request
        # the apply slot could serve a nested Qt loop before the next clicked slot.
        if self.pending is None and self.packet is not None:
            self.pending = self.packet[0]
        if self.pending is None or self.clicks != 1:
            self.error = 'Apply не создал один наблюдаемый запрос'

    def completed(self, packet):
        self.completions += 1
        self.finished = self.now()
        self.packet = packet
        if self.completions != 1:
            self.error = 'За одно нажатие получено несколько CV-результатов'

    def require(self):
        if self.error:
            raise AssertionError(self.error)
        if self.packet is None and self.started is not None and self.now() - self.started >= 30:
            raise TimeoutError('CV не завершился за 30 секунд')
        if (self.clicks != 1 or self.packet is None
                or self.packet[0] is not self.pending):
            raise AssertionError('Завершился другой запрос либо нажатие не наблюдалось')
        if self.finished - self.started > 30:
            raise TimeoutError('Публикация CV получена позже 30 секунд')


class CVMethodsChapter:
    def __init__(self, tour):
        self.t, self.p = tour, tour.panel
        self.jobs = self.p.context_ports.jobs
        self.runs, self.links = {}, []
        self.watch = None
        self.closed = False
        self.source_framing = None
        self.preview_layout_original = None
        self.configuration_minimums = {}

    @staticmethod
    def missing(message):
        from ..journeys.base import PrerequisiteUnavailable
        raise PrerequisiteUnavailable('cv_methods: ' + message)

    def control(self, name):
        widget = getattr(self.p, name, None)
        if widget is None:
            self.missing('CVPanel.' + name + ' отсутствует')
        return widget

    def prepare(self):
        """Before recording.start_step: a fixture, not a user operation being demonstrated."""
        from PySide6.QtGui import QImage
        from .fixture_source import import_fixture_image
        if self.t.selector.width() < 1280 or self.t.selector.height() < 720:
            self.missing('требуется окно не меньше 1280×720')
        if not hasattr(self.t, 'timing') or not callable(getattr(self.t, '_type_widget', None)):
            self.missing('нет общего DemoTiming / Unicode type helper')
        if self.jobs is None:
            self.missing('не подключён CVPanel.context_ports.jobs')
        for name in ('single_method_box', 'method_params_editor',
                     'reset_btn', 'apply_now_btn', 'preview'):
            self.control(name)
        for name in ('auto_recalculate_result_chk', 'auto_apply_future_chk', 'apply_to_full_image_chk'):
            if self.control(name).isChecked():
                self.missing('общий setup должен отключить ' + name)
        yield self.t._wait(lambda: not self.jobs.is_running, 'CV owner занят до подготовки', 10)
        self.pixels = make_image(self.t.parameters['seed'])
        image = QImage(self.pixels.data, 640, 360, self.pixels.strides[0], QImage.Format.Format_RGB888).copy()
        self.artifacts = self.t.output / 'cv-methods-evidence'
        self.artifacts.mkdir(exist_ok=False)
        yield from import_fixture_image(self.t, image, self.artifacts / 'input.png')
        canvas = self.t.scene.canvas
        self.subject = self.t.scene.add('ordinary', (0, 0, 640, 360), name='Сильные и слабые границы')
        canvas.set_selection_subject(self.subject)
        canvas.update_view()
        self.t.selector.capture_tabs.setCurrentWidget(self.t.selector.cv_panel_scroll)
        yield self.t._wait(self._input_ready, 'Учебный ROI не дошёл до CV input port', 15)
        # Source replacement happened after CanvasScene prepared its old zoom.
        # Fit the settled CV layout, then follow this chapter's dock animation.
        from .panel_focus import FullSourceFraming
        yield self.t._settle(self.t.timing.feedback)
        self.source_framing = FullSourceFraming(self.t, self.pixels.shape[1::-1])
        self.source_framing.fit()
        yield self.t._wait(self.source_framing.visible,
                           'Учебный источник целиком не помещается в Canvas', 5)
        self.source_framing.install()
        self.input_lineage = self.p.context_ports.input.capture_selected_roi(self.p).lineage
        self.t.metadata['cv_methods_fixture'] = dict(
            setup_not_user_operation=True, size=[640, 360],
            pixels_sha256=mask_hash(self.pixels), seed=self.t.parameters['seed'])

    def _input_ready(self):
        snapshot = self.p.context_ports.input.capture_selected_roi(self.p)
        return (snapshot is not None and tuple(snapshot.rect) == (0., 0., 640., 360.)
                and bool(snapshot.lineage.canonical_source_ref)
                and self.p.current_selection_context_token().source_ref == snapshot.lineage.canonical_source_ref
                and np.array_equal(snapshot.image, self.pixels))

    def reveal(self, widget):
        from .visibility import reveal_target
        yield from self.present_configuration_geometry(widget)
        yield from reveal_target(self.t, widget)
        if self.source_framing is not None and self.source_framing.installed \
                and not self.source_framing.visible():
            raise AssertionError('Canvas обрезал учебное изображение после изменения панели')

    def present_configuration_geometry(self, widget):
        """Reserve content-derived space for the chapter's responsive controls.

        A mode change reveals rows inside the existing grid cell. Its aligned
        group can retain the preceding smaller height even after scrolling,
        compressing the real operation combo to one pixel. Presentation must
        give those containers their actual layout minimum before input.
        """
        grid = getattr(self.p, 'cv_configuration_grid', None)
        if grid is None or not grid.isAncestorOf(widget):
            return
        resized = False
        ancestor = widget.parentWidget()
        while ancestor is not None and ancestor is not grid:
            layout = ancestor.layout()
            if layout is not None and ancestor.isVisible():
                required = max(ancestor.minimumSizeHint().height(),
                               layout.totalMinimumSize().height())
                if layout.hasHeightForWidth():
                    required = max(required, layout.totalHeightForWidth(ancestor.width()))
                if required > ancestor.minimumHeight():
                    if ancestor not in self.configuration_minimums:
                        self.configuration_minimums[ancestor] = ancestor.minimumHeight()
                    ancestor.setMinimumHeight(required)
                    ancestor.updateGeometry()
                    layout.invalidate()
                    layout.activate()
                    resized = True
            ancestor = ancestor.parentWidget()
        if resized:
            yield self.t._settle(self.t.timing.feedback)

    def restore_configuration_geometry(self):
        from shiboken6 import isValid
        original, self.configuration_minimums = self.configuration_minimums, {}
        for widget, height in reversed(tuple(original.items())):
            if isValid(widget):
                widget.setMinimumHeight(height)
                widget.updateGeometry()

    def number(self, name, value):
        from PySide6.QtWidgets import QLineEdit, QSpinBox
        spin = self.p.method_params_editor.parameter_widget(name)
        if not isinstance(spin, QSpinBox):
            self.missing('MethodParamsEditor.parameter_widget(' + name + ') не QSpinBox')
        yield from self.reveal(spin)
        edit = spin.findChild(QLineEdit)
        if edit is None:
            self.missing('у параметра ' + name + ' отсутствует QLineEdit')
        yield from self.t._type_widget(edit, str(value))
        # Commit through the spin box: its line edit can still hold a draft.
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from shiboken6 import isValid
        from ui_common.presentation_input import present_key_press, release_presented_input
        QTest.keyPress(spin, Qt.Key.Key_Return)
        feedback_receipt = present_key_press(spin, Qt.Key.Key_Return)
        try:
            yield self.t._settle(self.t.timing.click_hold)
        finally:
            if isValid(spin):
                QTest.keyRelease(spin, Qt.Key.Key_Return)
            release_presented_input(feedback_receipt)
        other = self.p.method_params_editor.parameter_widget('threshold2' if name == 'threshold1' else 'threshold1')
        yield from self.t._click_widget(other)
        yield self.t._wait(lambda: self.p.method_params_editor.get_params().get(name) == value,
                          'Не принят параметр ' + name, 5)

    def expected(self, params):
        if self.p.method_params_editor.get_params() != params or not self._input_ready():
            raise AssertionError('Изменились параметры либо учебный вход')
        snapshot = self.p.context_ports.input.capture_selected_roi(self.p)
        if snapshot.lineage != self.input_lineage:
            raise AssertionError('Между расчётами изменились источник или ревизия входа')
        return dict(params=deepcopy(params), image=self.pixels.copy(), rect=tuple(snapshot.rect),
                    token=snapshot.roi_input_token_payload(), lineage=snapshot.lineage,
                    owner=self.p.execution_context.owner_id,
                    context=self.p.current_selection_context_token().stable_key)

    def detach(self):
        from PySide6.QtCore import QObject
        for connection in self.links:
            QObject.disconnect(connection)
        self.links.clear()

    def enlarge_mask_preview(self):
        """Give the real result preview enough pixels before Apply scales its pixmap."""
        controller = self.control('layout_controller')
        if self.preview_layout_original is None:
            self.preview_layout_original = deepcopy(controller.snapshot())
            expanded = deepcopy(self.preview_layout_original)
            expanded['arrangement'] = 'stacked'
            stage = self.control('preview_stage')
            expanded['heights']['preview'] = min(stage.maximum_content_height(), 520)
            controller.restore(expanded, persist=False)
        preview = self.control('preview')
        # Output cards and status rows take different amounts of space across
        # screen sizes. Keep the mask near its native height rather than making
        # the whole preview taller than the lower dock's visible viewport.
        for _ in range(3):
            yield self.t._settle(self.t.timing.feedback)
            if 360 <= preview.height() <= 390:
                break
            stage = self.control('preview_stage')
            current = stage.preferred_content_height()
            desired = max(stage.minimum_content_height(), min(
                stage.maximum_content_height(), current + 370 - preview.height()))
            if desired == current:
                break
            expanded = deepcopy(controller.snapshot())
            expanded['heights']['preview'] = desired
            controller.restore(expanded, persist=False)
        yield self.t._wait(
            lambda: preview.width() >= 640 and 360 <= preview.height() <= 390,
            'Превью не показало учебную маску 640×360 в пределах видимого блока', 5,
        )

    def restore_mask_preview(self):
        original = self.preview_layout_original
        if original is None:
            return
        self.preview_layout_original = None
        self.control('layout_controller').restore(original, persist=False)

    def apply(self, key, params):
        from PySide6.QtCore import Qt
        from screen_selector.cv.utils.roi import numpy_mask_to_qimage
        yield self.t._wait(lambda: not self.jobs.is_running, 'Предыдущий CV ещё выполняется', 10)
        expected = self.expected(params)
        button = self.control('apply_now_btn')
        yield from self.reveal(button)
        if self.preview_layout_original is not None:
            preview = self.control('preview')
            yield self.t._wait(
                lambda: preview.width() >= 640 and 360 <= preview.height() <= 390,
                'Размер превью изменился перед Apply', 5,
            )
        watch = self.watch = ApplyWatch(self.jobs)

        def finished(request, result, publication):
            try:
                watch.completed((request, result, publication,
                                 self.p.current_result_receipt(), np.array(self.p.last_mask, copy=True)))
            except Exception as error:
                watch.error = 'Чтение принятого результата: ' + str(error)

        self.links.append(self.jobs.completed.connect(finished, Qt.ConnectionType.DirectConnection))
        self.links.append(button.clicked.connect(watch.clicked, Qt.ConnectionType.DirectConnection))
        try:
            yield from self.t._click_widget(button)
            if watch.error or watch.clicks != 1:
                raise AssertionError(watch.error or 'Apply не был нажат')
            remaining = max(0.01, 30 - (monotonic() - watch.started))
            yield self.t._wait(lambda: watch.packet is not None or bool(watch.error)
                              or monotonic() - watch.started >= 30,
                              'Нет принятого ответа на Apply', remaining)
            watch.require()
            mask = verify_publication(expected, watch.packet)
            yield self.t._wait(lambda: not self.jobs.is_running, 'CV owner не вернулся в idle', 5)
            receipt = self.p.current_result_receipt()
            if receipt != watch.packet[3]:
                raise AssertionError('Результат устарел во время визуальной паузы')
            self.expected(params)
            if any(run['receipt'].job_id == receipt.job_id for run in self.runs.values()):
                raise AssertionError('Повторно использован старый job_id')
            self.runs[key] = dict(mask=mask, receipt=receipt)
            path = self.artifacts / (key + '.png')
            if not numpy_mask_to_qimage(mask).save(str(path), 'PNG'):
                raise OSError('Не сохранена вычисленная маска')
            self.t._add_evidence(accepted_publication=True, receipt=asdict(receipt),
                source_ref=expected['lineage'].canonical_source_ref,
                input_pixels_sha256=mask_hash(expected['image']), roi=list(expected['rect']),
                worker_duration_ms=watch.packet[1].value.duration_ms,
                mask_file=str(path.relative_to(self.t.output)))
        finally:
            self.detach()
        preview = self.control('preview')
        if self.preview_layout_original is not None:
            pixmap = preview.pixmap()
            # ProcessingPreviewSelection owns the displayed image and scales its
            # pixmap to 400x160. The larger dock does not change that policy.
            # Verify that this is the accepted result, not an empty/stale preview;
            # full-resolution worker pixels are already checked above.
            selection = getattr(preview, 'processing_preview', None)
            displayed = getattr(selection, 'image', None)
            if (pixmap is None or pixmap.isNull() or displayed is None
                    or displayed.width() != mask.shape[1]
                    or displayed.height() != mask.shape[0]
                    or pixmap.height() < 160):
                raise AssertionError('Превью не показывает принятую маску в текущем размере интерфейса')
            from PySide6.QtGui import QImage
            grayscale = displayed.convertToFormat(QImage.Format.Format_Grayscale8)
            pixels = np.frombuffer(grayscale.constBits(), dtype=np.uint8).reshape(
                grayscale.height(), grayscale.bytesPerLine())[:, :grayscale.width()]
            if not np.array_equal(pixels, mask):
                raise AssertionError('Изображение в превью отличается от принятой маски')
            self.t._add_evidence(preview_pixels=[pixmap.width(), pixmap.height()],
                                 source_pixels=[displayed.width(), displayed.height()])
        yield from self.reveal(preview)
        yield from self.t._point(preview)
        yield self.t._settle(self.t.timing.result_hold)

    def run(self, identity):
        from screen_selector.cv.panel.constants import MODE_KEY_ROLE
        self.t.set_host(self.t.selector)
        if identity == 'GT-201':
            yield self.t._settle(self.t.timing.chapter_lead)
            yield from self.reveal(self.control('single_method_box'))
            yield from self.t._choose_processing_method('Edges')
            yield from self.reveal(self.control('reset_btn'))
            yield from self.t._click_widget(self.p.reset_btn)
            yield self.t._wait(lambda: not self.jobs.is_running and self.p.current_result_receipt() is not None,
                               'Сброс Canny не завершил расчёт с параметрами по умолчанию', 35)
            defaults = self.p.method_params_editor.get_params()
            if any(defaults.get(k) != v for k, v in dict(threshold1=50, threshold2=150,
                    blur=3, aperture_size=3, l2gradient=False).items()):
                raise AssertionError('Сброс Canny не вернул прочитанные defaults')
            self.base = dict(deepcopy(defaults), threshold1=20, threshold2=40)
        elif identity == 'GT-202':
            for name in ('threshold1', 'threshold2', 'blur'):
                yield from self.number(name, self.base[name])
            self.expected(self.base)
        elif identity in {'GT-204', 'GT-206'}:
            high = identity == 'GT-204'
            yield from self.number('threshold2', 180 if high else 40)
            params = dict(self.base, threshold2=180 if high else 40)
            self.expected(params)
            if self.p.current_result_receipt() is not None:
                raise AssertionError('Старый результат ошибочно признан актуальным после изменения порога')
            self.t._add_evidence(parameters=params, previous_result_not_current=True)
        elif identity in {'GT-203', 'GT-205', 'GT-207'}:
            key = {'GT-203': 'low', 'GT-205': 'high', 'GT-207': 'restored'}[identity]
            if key == 'low':
                yield from self.enlarge_mask_preview()
            yield from self.apply(key, dict(self.base, threshold2=180 if key == 'high' else 40))
            if key == 'low':
                # Finish this teaching state with parameters beside the accepted
                # result; an isolated enlarged mask cannot illustrate the panel.
                self.restore_mask_preview()
                yield from self.reveal(self.control('single_method_box'))
                yield self.t._settle(self.t.timing.feedback)
            if key != 'low':
                result = compare_masks(self.runs['low']['mask'], self.runs['high']['mask'],
                                       self.runs['restored']['mask'] if key == 'restored' else None)
                self.t._add_evidence(**result)
        else:
            raise ValueError('Неизвестный шаг cv_methods: ' + identity)
        yield self.t._settle(self.t.timing.result_hold)

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            if self.source_framing is not None:
                self.source_framing.close()
        finally:
            try:
                self.restore_mask_preview()
            finally:
                try:
                    self.restore_configuration_geometry()
                finally:
                    self.detach()
        if self.jobs.is_running:
            # Do not silently restore the fixture over a worker that has not finished.
            self.jobs.cancel('Глава cv_methods закрыта')
            self.t.context.session_tainted = True
            raise RuntimeError('CV ещё завершается; требуется штатный shutdown managed-процесса Lab')
