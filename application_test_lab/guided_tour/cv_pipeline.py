"""Training preset Median → Canny; computations are started only by the visible Apply."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from time import monotonic

import cv2
import numpy as np

SIZE = (640, 360)
RECT = (190, 100, 450, 260)  # x1,y1,x2,y2; geometry of the training part.
MEDIAN = 'preprocess_median_blur'
PRESET = 'Учебный: точечные помехи → границы'
CANNY = dict(threshold1=50, threshold2=150, blur=0, aperture_size=3, l2gradient=False)


def plain(value):
    return json.loads(json.dumps(value, ensure_ascii=False))


def digest(image):
    return sha256(np.ascontiguousarray(image).tobytes()).hexdigest()


def fixture(seed):
    if type(seed) is not int or not 0 <= seed <= 2147483647:
        raise ValueError('Недопустимый seed')
    image = np.full((SIZE[1], SIZE[0], 3), 220, np.uint8)
    x1, y1, x2, y2 = RECT
    image[y1:y2, x1:x2] = 40
    rng = np.random.default_rng(seed)
    for y in range(12, SIZE[1] - 12, 12):
        for x in range(12, SIZE[0] - 12, 12):
            px, py = x + int(rng.integers(0, 4)), y + int(rng.integers(0, 4))
            # Do not damage the part boundary: we check removal of interference, not restoration.
            near_vertical = min(abs(px-x1), abs(px-(x2-1))) < 8 and y1-8 < py < y2+8
            near_horizontal = min(abs(py-y1), abs(py-(y2-1))) < 8 and x1-8 < px < x2+8
            if not (near_vertical or near_horizontal):
                image[py, px] = 0 if rng.integers(0, 2) else 255
    return image


def quality(mask):
    if (not isinstance(mask, np.ndarray) or mask.dtype != np.uint8
            or mask.shape != (SIZE[1], SIZE[0]) or not np.isin(mask, (0, 255)).all()):
        raise AssertionError('Ожидалась бинарная uint8-маска исходной геометрии')
    outline = np.zeros(mask.shape, np.uint8)
    x1, y1, x2, y2 = RECT
    outline[y1, x1:x2] = outline[y2-1, x1:x2] = 255
    outline[y1:y2, x1] = outline[y1:y2, x2-1] = 255
    band = cv2.dilate(outline, np.ones((7, 7), np.uint8)) > 0
    supported = cv2.dilate(mask, np.ones((5, 5), np.uint8)) > 0
    return dict(noise_edges=int(np.count_nonzero(mask[~band])),
                boundary_coverage=float(np.mean(supported[outline > 0])),
                edge_pixels=int(np.count_nonzero(mask)))


def improvement(before, after):
    a, b = quality(before), quality(after)
    if (a['noise_edges'] < 1000 or b['noise_edges'] > .10 * a['noise_edges']
            or b['boundary_coverage'] < .98
            or b['boundary_coverage'] < a['boundary_coverage'] - .01):
        raise AssertionError('Нет требуемого подавления помех с сохранением контура детали')
    return dict(before=a, after=b, noise_reduction=1-b['noise_edges']/a['noise_edges'])


def verify_steps(payload):
    steps = payload.get('steps', [])
    if (len(steps) != 2 or [s['type'] for s in steps] != [MEDIAN, 'canny']
            or len({s['id'] for s in steps}) != 2
            or any(not s['id'] or s['enabled'] is not True for s in steps)
            or steps[0]['params'] != {'kernel': 3}
            or any(steps[1]['params'].get(k) != v for k, v in CANNY.items())):
        raise AssertionError('Ожидались ровно Median(kernel=3) → Canny без смены его параметров')
    return [(s['id'], s['type']) for s in steps]


def verify_graph_layout(before, after):
    """Auto layout may change only positions, not the processing program."""
    expected = deepcopy(before)
    old_nodes, new_nodes = expected['nodes'], after['nodes']
    if len(old_nodes) != len(new_nodes):
        raise AssertionError('Автораскладка изменила состав узлов')
    for old, new in zip(old_nodes, new_nodes):
        old['position'] = new['position']
    if after['revision']['layout'] not in (
            before['revision']['layout'], before['revision']['layout'] + 1):
        raise AssertionError('Автораскладка создала лишние редакции компоновки')
    expected['revision']['layout'] = after['revision']['layout']
    if expected != after:
        raise AssertionError('Автораскладка изменила операции, настройки или связи графа')


def verify_apply(expected, request, result, publication, shown_mask):
    """Does not use the single-method-only current_result_receipt for a pipeline."""
    if (not result.ok or result.value is None or result.value.request is not request
            or not publication or not publication.accepted or not result.request.job_id):
        raise AssertionError('Нет принятой публикации именно этого запроса')
    frame = result.value.frame
    if (str(frame.normalized_status()) not in ('ok', 'CVResultStatus.OK')
            or request.mode != expected['mode'] or request.ui_mode != expected['ui_mode']
            or request.owner_id != expected['owner'] or request.context_revision != expected['context']
            or request.live_preview or not request.force_save or request.is_full_image
            or request.method_flow_json
            or tuple(request.roi_rect) != expected['rect']
            or request.execution_recipe().lineage != expected['lineage']
            or request.execution_recipe_hash != publication.execution_recipe_hash
            or not np.array_equal(request.image, expected['image'])
            or json.loads(request.params_json) != expected['params']
            or any(request.roi_input_token().get(k) != v for k, v in expected['token'].items())):
        raise AssertionError('Не совпали status/request/source/recipe/parameters')
    if expected['pipeline'] is None:
        if request.pipeline_json:
            raise AssertionError('Вместо одной операции отправлена цепочка')
    else:
        if json.loads(request.pipeline_json) != expected['pipeline']:
            raise AssertionError('В worker ушла другая редакция pipeline')
        stages = verify_steps(expected['pipeline'])
        trace = frame.metrics.get('pipeline_steps', [])
        if ([(r.get('id'), r.get('type')) for r in trace] != stages
                or any(r.get('status') != 'ok' or r.get('stop_pipeline')
                       or r.get('source_identity_stable') is not True for r in trace)):
            raise AssertionError('Нет успешного выполнения обоих ожидаемых этапов')
    quality(frame.mask)
    if not np.array_equal(shown_mask, frame.mask):
        raise AssertionError('Панель показывает не принятую маску')
    return np.array(frame.mask, copy=True)


class CVPipelineChapter:
    def __init__(self, tour):
        from PySide6.QtCore import QTimer
        self.t, self.p = tour, tour.panel
        self.w = getattr(self.p, 'pipeline_editor', None)
        self.e = getattr(self.w, 'linear_editor', None)
        self.jobs = self.p.context_ports.jobs
        if self.e is None or self.jobs is None:
            self.missing('нет штатного linear_editor или CV job owner')
        self.error = ''
        self.links, self.runs = [], {}
        self.watch = self.saved = None
        self.source_framing = None
        self.expanded = None
        self.selected_pipeline = None
        self.timer = QTimer(tour)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._deadline)

    @staticmethod
    def missing(message):
        from ..journeys.base import PrerequisiteUnavailable
        raise PrerequisiteUnavailable('cv_pipeline: ' + message)

    def check(self):
        if self.error:
            raise RuntimeError(self.error)

    def prepare(self):
        from PySide6.QtGui import QImage
        from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec, serialize_pipeline_spec
        from screen_selector.cv.pipeline.artifact_repository import NamedPipelineRepository
        from screen_selector.cv.pipeline.registry import merge_params_with_defaults
        if self.jobs is None or self.t.selector.width() < 1280 or self.t.selector.height() < 720:
            self.missing('нужны CV job owner и окно от 1280×720')
        if any(getattr(self.p, name).isChecked() for name in (
                'auto_recalculate_result_chk', 'auto_apply_future_chk', 'apply_to_full_image_chk')):
            self.missing('setup должен отключить авторасчёт, автоназначение и full-image')
        if self.w.get_draft_relationship().has_graph_local_edits or self.e._step_settings_windows:
            self.missing('нужен свежий managed-контекст без открытых настроек/чужого draft')
        yield self.t._wait(lambda: not self.jobs.is_running
            and not self.e._pipeline_save_pending and not self.w._method_flow_save_pending,
            'CV/draft ещё занят до подготовки главы', 10)
        self.store = self.p.context_ports.settings.parameter_store
        self.saved = dict(spec=deepcopy(self.w.get_spec()),
            cv_panel=deepcopy(self.store.get_setting('cv_panel', {}, expected_type=dict)),
            repository=self.p.pipeline_artifact_repository,
            preset_expanded=self.e.presets_group.isExpanded(),
            preset_data=deepcopy(self.e.preset_box.currentData()),
            method_cache=deepcopy(getattr(self.p, '_method_params_by_mode', None)))
        self.root = self.t.output / 'cv-pipeline'
        self.root.mkdir(exist_ok=False)
        self.image = fixture(self.t.parameters['seed'])
        qimage = QImage(self.image.data, *SIZE, self.image.strides[0], QImage.Format.Format_RGB888).copy()
        from .fixture_source import import_fixture_image
        yield from import_fixture_image(self.t, qimage, self.root / 'input.png')
        canvas = self.t.scene.canvas
        self.subject = self.t.scene.add('ordinary', (0, 0, *SIZE), name='Деталь с точечными помехами')
        canvas.set_selection_subject(self.subject)
        canvas.update_view()
        self.t.selector.capture_tabs.setCurrentWidget(self.t.selector.cv_panel_scroll)
        yield self.t._wait(self._input_ready, 'Исходный ROI не дошёл до панели компьютерного зрения', 15)
        from .panel_focus import FullSourceFraming
        # Replacing the source and opening the CV dock changes the viewport.
        yield self.t._settle(self.t.timing.feedback)
        self.source_framing = FullSourceFraming(self.t, self.image.shape[1::-1])
        self.source_framing.fit()
        yield self.t._wait(self.source_framing.visible,
                           'Учебный источник целиком не помещается в Canvas', 5)
        self.source_framing.install()
        self.lineage = self.p.context_ports.input.capture_selected_roi(self.p).lineage
        mode = self.w.get_spec().cv_mode
        try:
            params = merge_params_with_defaults('canny', CANNY, cv_mode=mode)
            recipe = PipelineSpec(cv_mode=mode, steps=[
                StepSpec('tour-median', MEDIAN, params={'kernel': 3}),
                StepSpec('tour-canny', 'canny', params=params)])
            verify_steps(serialize_pipeline_spec(recipe))
            # Only the training library; the active chain is not replaced here.
            library = NamedPipelineRepository(self.root / 'preset-library')
            library.save(PRESET, recipe, overwrite=False)
        except Exception as error:
            self.missing('учебный пресет недоступен в текущем каталоге: ' + str(error))
        self.p.pipeline_artifact_repository = library
        self.e._reload_presets()
        self.t.metadata['cv_pipeline_fixture'] = dict(input_sha256=digest(self.image),
            preset_prepared_before_show=True, preset=PRESET, steps=[MEDIAN, 'canny'],
            preparation_not_user_authoring=True)
        self.timer.start()

    def _input_ready(self):
        snapshot = self.p.context_ports.input.capture_selected_roi(self.p)
        return (snapshot is not None and tuple(snapshot.rect) == (0., 0., *map(float, SIZE))
                and bool(snapshot.lineage.canonical_source_ref)
                and self.p.current_selection_context_token().source_ref == snapshot.lineage.canonical_source_ref
                and np.array_equal(snapshot.image, self.image))

    def reveal(self, widget):
        from .visibility import reveal_target
        yield from reveal_target(self.t, widget)
        if self.source_framing is not None and self.source_framing.installed \
                and not self.source_framing.visible():
            raise AssertionError('Canvas обрезал учебное изображение после изменения панели')

    def choose(self, widget, value, *, role=None):
        from PySide6.QtCore import Qt
        role = Qt.ItemDataRole.UserRole if role is None else role
        if widget.findData(value, role) < 0:
            self.missing('нет варианта: ' + str(value))
        yield from self.reveal(widget)
        yield from self.t._choose_widget(widget, value, role=role)

    def click(self, widget):
        yield from self.reveal(widget)
        yield from self.t._click_widget(widget)
        self.check()

    def snapshot(self, pipeline):
        from screen_selector.cv.panel.constants import get_current_algo_mode_key, get_current_algo_ui_mode
        wanted = ('Pipeline', 'pipeline_linear') if pipeline is not None else ('Edges', 'single_method')
        if (get_current_algo_mode_key(self.p), get_current_algo_ui_mode(self.p)) != wanted:
            raise AssertionError('Панель переключилась на другую операцию или режим')
        if not self._input_ready():
            raise AssertionError('Изменился исходный ROI')
        snapshot = self.p.context_ports.input.capture_selected_roi(self.p)
        if snapshot.lineage != self.lineage:
            raise AssertionError('Изменилась ревизия/идентичность источника')
        if pipeline is not None:
            verify_steps(pipeline)
        params = {} if pipeline is not None else self.p.method_params_editor.get_params()
        if pipeline is None and any(params.get(k) != v for k, v in CANNY.items()):
            raise AssertionError('Canny не принял заданные параметры')
        return dict(image=self.image.copy(), lineage=snapshot.lineage, rect=tuple(snapshot.rect),
            token=snapshot.roi_input_token_payload(), owner=self.p.execution_context.owner_id,
            context=self.p.current_selection_context_token().stable_key,
            mode='Pipeline' if pipeline is not None else 'Edges',
            ui_mode='pipeline_linear' if pipeline is not None else 'single_method',
            params=plain(params), pipeline=deepcopy(pipeline))

    def _deadline(self):
        watch = self.watch
        if not self.error and watch is not None and watch['clicked_at'] is not None and watch['completed_at'] is None:
            if monotonic() - watch['clicked_at'] > 30:
                self.error = 'CV не завершился за 30 секунд реального времени'
                self.jobs.cancel(self.error)

    def apply(self, key, pipeline=None):
        from PySide6.QtCore import QObject, Qt
        from screen_selector.cv.pipeline.models import serialize_pipeline_spec
        yield self.t._wait(lambda: not self.jobs.is_running, 'Предыдущий CV ещё выполняется', 10)
        expected = self.snapshot(pipeline)
        watch = self.watch = dict(request=None, packet=None, clicks=0, completions=0,
                                 clicked_at=None, completed_at=None)

        def clicked(*_):
            watch['clicks'] += 1
            watch['clicked_at'] = monotonic()
            watch['request'] = self.jobs.active_request
            if watch['request'] is None and watch['packet'] is not None:
                watch['request'] = watch['packet'][0]  # Nested delivery of a fast result.

        def completed(request, result, publication):
            watch['completions'] += 1
            watch['completed_at'] = monotonic()
            watch['packet'] = request, result, publication

        button = self.p.apply_now_btn
        self.links = [button.clicked.connect(clicked, Qt.ConnectionType.DirectConnection),
                      self.jobs.completed.connect(completed, Qt.ConnectionType.DirectConnection)]
        try:
            yield from self.click(button)
            if watch['clicks'] != 1 or watch['request'] is None:
                raise AssertionError('Нажатие Apply не создало один наблюдаемый запрос')
            remaining = max(.01, 30 - (monotonic()-watch['clicked_at']))
            yield self.t._wait(lambda: bool(self.error) or watch['packet'] is not None,
                               'Нет публикации CV', remaining)
            self.check()
            if (watch['completions'] != 1 or watch['packet'][0] is not watch['request']
                    or watch['completed_at'] - watch['clicked_at'] > 30):
                raise AssertionError('Чужая, повторная или просроченная публикация')
            request, result, publication = watch['packet']
            mask = verify_apply(expected, request, result, publication, self.p.last_mask)
            yield self.t._wait(lambda: not self.jobs.is_running, 'CV owner не вернулся в idle', 5)
            self.snapshot(pipeline)
            if (self.p._last_execution_recipe_hash != request.execution_recipe_hash
                    or pipeline is not None and serialize_pipeline_spec(self.w.get_spec()) != pipeline):
                raise AssertionError('Результат устарел до показа')
            pixmap = self.p.preview.pixmap()
            if pixmap is None or pixmap.isNull():
                raise AssertionError('В штатном preview нет изображения результата')
            job_id = result.request.job_id
            if any(item['job_id'] == job_id for item in self.runs.values()):
                raise AssertionError('Повторно использован прежний job_id')
            self.runs[key] = dict(mask=mask, job_id=job_id, recipe_hash=request.execution_recipe_hash)
            ok, encoded = cv2.imencode('.png', mask)
            if not ok:
                raise OSError('Не удалось кодировать вычисленную маску')
            (self.root / (key + '.png')).write_bytes(encoded.tobytes())
            self.t._add_evidence(job_id=job_id, publication_accepted=True,
                recipe_hash=request.execution_recipe_hash, roi=list(request.roi_rect),
                source_ref=expected['lineage'].canonical_source_ref,
                input_token=request.roi_input_token(), parameters=expected['params'],
                pipeline=pipeline, mask_sha256=digest(mask), quality=quality(mask))
        finally:
            for link in self.links:
                QObject.disconnect(link)
            self.links.clear()
            self.watch = None
        yield from self.reveal(self.p.preview)
        yield from self.t._point(self.p.preview)
        from PySide6.QtCore import QPoint
        self.t.overlay.avoid(self.p.preview.rect().translated(self.p.preview.mapTo(self.t.host, QPoint())))
        yield self.t._settle(self.t.timing.feedback)
        yield self.t._settle(2 * self.t.timing.result_hold)
        self.snapshot(pipeline)
        if (self.p._last_execution_recipe_hash != self.runs[key]['recipe_hash']
                or not np.array_equal(self.p.last_mask, self.runs[key]['mask'])
                or pipeline is not None and serialize_pipeline_spec(self.w.get_spec()) != pipeline):
            raise AssertionError('Во время показа изменился результат или pipeline')

    def run(self, identity):
        from PySide6.QtWidgets import QLineEdit
        from screen_selector.cv.panel.constants import MODE_KEY_ROLE
        from screen_selector.cv.pipeline.models import serialize_pipeline_spec
        self.t.set_host(self.expanded if self.expanded is not None else self.t.selector)
        if identity == 'GT-501':
            yield self.t._settle(self.t.timing.chapter_lead)
            yield from self.t._choose_processing_method('Edges')
            yield from self.click(self.p.reset_btn)
            yield self.t._wait(lambda: not self.jobs.is_running and self.p.current_result_receipt() is not None,
                               'Сброс Canny не завершил расчёт с параметрами по умолчанию', 35)
            spin = self.p.method_params_editor.parameter_widget('blur')
            if spin is None:
                self.missing('нет контрола сглаживания Canny')
            field = spin.findChild(QLineEdit)
            yield from self.reveal(field)
            yield from self.t._type_widget(field, '0')
            from PySide6.QtCore import Qt
            yield from self.t._press_key(spin, Qt.Key.Key_Return)
            yield from self.click(self.p.method_params_editor.parameter_widget('threshold1'))
            yield self.t._wait(lambda: self.p.method_params_editor.get_params().get('blur') == 0,
                               'Не завершён ввод сглаживания', 5)
            # A real focus/enter expands the built-in cvParameterHelp, not new help.
            yield from self.click(field)
            help_label = self.p.method_params_editor.parameter_help
            yield self.t._wait(lambda: help_label.isVisible() and bool(help_label.text().strip())
                              and self.p.method_params_editor._help_param == 'blur',
                              'не появилась встроенная контекстная справка параметра', 5)
            yield from self.reveal(help_label)
            yield from self.t._point(help_label)
            yield self.t._settle(2 * self.t.timing.result_hold)
            self.t._add_evidence(actual_parameter_help=help_label.text())
            yield from self.apply('single')
        elif identity == 'GT-502':
            yield from self.t._choose_processing_view('pipeline_linear')
            group = self.e.presets_group
            if not group.isExpanded():
                yield from self.click(group._toggle)
            yield from self.choose(self.e.preset_box, {'name': PRESET, 'builtin': False})
            payload = serialize_pipeline_spec(self.w.get_spec())
            verify_steps(payload)
            self.selected_pipeline = deepcopy(payload)
            # IDs are recorded after the regular preset import: the owner is allowed to reissue them.
            self.t._add_evidence(authored_stage_ids=[s['id'] for s in payload['steps']],
                                 selection_route='real_user_preset_combo')
            yield from self.reveal(self.e.steps_list)
            yield from self.t._point(self.e.steps_list)
            yield self.t._settle(2 * self.t.timing.result_hold)
            yield from self.apply('pipeline', payload)
            self.t._add_evidence(**improvement(self.runs['single']['mask'], self.runs['pipeline']['mask']))
        elif identity == 'GT-503':
            yield from self.expand('linear')
            from PySide6.QtCore import QPoint, Qt
            for stage in self.selected_pipeline['steps']:
                card = self.e._step_cards[stage['id']]
                # A previous hover pane can cover the card centre. The title
                # is mouse-transparent; address its free left edge through
                # the actual card, which owns gallery hover and pinning.
                yield from self.t._click_widget(card, position=lambda: card.title_lbl.mapTo(
                    card, QPoint(8, card.title_lbl.height() // 2)))
                popup = self.expanded._hover_popup
                yield self.t._wait(popup.isVisible, 'Не открылся большой результат шага', 5)
                item = next(item for item in self.expanded._items if item.stage_id == stage['id'])
                if (item.image is None or item.image.isNull()
                        or popup.title_label.text() != f'{item.index}. {item.title}'):
                    raise AssertionError('Показан чужой или пустой результат шага')
                self.t._add_evidence(expanded_stage_id=stage['id'], result_title=item.title,
                                     result_size=[item.image.width(), item.image.height()])
                yield self.t._settle(2 * self.t.timing.result_hold)
                if stage is not self.selected_pipeline['steps'][-1]:
                    yield from self.t._press_key(self.expanded, Qt.Key.Key_Escape)
        elif identity == 'GT-504':
            yield from self.close_expanded()
            yield from self.t._choose_processing_view('pipeline_graph')
            yield from self.expand('graph')
            host = self.w.graph_host
            if not host._advanced_actions_btn.isChecked():
                yield from self.click(host._advanced_actions_btn)
            yield from self.click(host.auto_layout_btn)
            from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec
            arranged = serialize_graph_spec(self.w.get_graph_spec())
            verify_graph_layout(self.expanded_graph, arranged)
            self.expanded_graph = deepcopy(arranged)
            yield from self.click(host._advanced_actions_btn)
            yield from self.click(host.zoom_fit_btn)
            yield from self.t._point(host.graph_view.view)
            bounds = [item.sceneBoundingRect() for item in host.graph_view._node_items.values()]
            if any(first.intersects(second)
                   for index, first in enumerate(bounds) for second in bounds[index+1:]):
                raise AssertionError('Карточки графа перекрываются после автораскладки')
            graph = self.w.get_graph_spec()
            types = [node.node_type for node in graph.nodes]
            if MEDIAN not in types or 'canny' not in types or not graph.edges:
                raise AssertionError('Раскрытый граф не показывает операции и связи учебной схемы')
            self.t._add_evidence(expanded_graph_nodes=len(graph.nodes),
                                 expanded_graph_edges=len(graph.edges),
                                 graph_layout_only=True, graph_nodes_do_not_overlap=True,
                                 graph_execution_demonstrated=False)
            yield self.t._settle(2 * self.t.timing.result_hold)
        elif identity == 'GT-505':
            yield from self.close_expanded()
            yield from self.t._choose_processing_view('pipeline_linear')
            if serialize_pipeline_spec(self.w.get_spec()) != self.selected_pipeline:
                raise AssertionError('Раскрытие окна изменило учебную цепочку')
            yield from self.apply('returned', self.selected_pipeline)
            if not np.array_equal(self.runs['returned']['mask'], self.runs['pipeline']['mask']):
                raise AssertionError('Возврат из расширенного редактора изменил результат цепочки')
            self.t._add_evidence(expanded_editors_restored=True, same_pipeline_result=True)
        else:
            raise ValueError('Неизвестная сцена cv_pipeline')
        self.check()

    def expand(self, source):
        from screen_selector.cv.pipeline.models import serialize_pipeline_spec
        from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec
        editor = self.e if source == 'linear' else self.w.graph_host
        button = self.e.stage_gallery_btn if source == 'linear' else self.w.graph_stage_gallery_btn
        if button.icon().isNull() or button.text():
            raise AssertionError('Расширенное представление должно открываться через иконку')
        self.expanded_parent = editor.parentWidget()
        self.expanded_pipeline = serialize_pipeline_spec(self.w.get_spec())
        self.expanded_graph = serialize_graph_spec(self.w.get_graph_spec())
        yield from self.click(button)
        self.expanded = getattr(self.p, '_pipeline_stage_gallery_window', None)
        if self.expanded is None:
            raise AssertionError('Клик по иконке не создал окно схемы')
        yield self.t._wait(lambda: self.expanded.isVisible()
                          and self.expanded._attached_editor is editor,
                          'Штатный редактор не перенесён в отдельное окно', 5)
        self.t.set_host(self.expanded)
        yield self.t._settle(self.t.timing.feedback)
        self.t._add_evidence(expanded_source=source, launch_target=button.objectName(),
                             editor_reused=True, window=self.expanded.objectName())

    def close_expanded(self):
        from ..demo_gestures import click_widget
        from screen_selector.cv.pipeline.models import serialize_pipeline_spec
        from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec
        window = self.expanded
        editor = window._attached_editor
        yield from click_widget(self.t, window.close_button, move=self.t._point, feedback=False)
        self.t.set_host(self.t.selector)
        yield self.t._wait(lambda: not window.isVisible()
                          and editor.parentWidget() is self.expanded_parent,
                          'Редактор не вернулся в панель компьютерного зрения', 5)
        if (serialize_pipeline_spec(self.w.get_spec()) != self.expanded_pipeline
                or serialize_graph_spec(self.w.get_graph_spec()) != self.expanded_graph):
            raise AssertionError('Показ отдельного окна изменил схему обработки')
        self.expanded = None
        self.t._add_evidence(editor_restored_to_panel=True, authored_schemes_unchanged=True)

    def close(self):
        from PySide6.QtCore import QEventLoop, QObject, QTimer
        from screen_selector.cv.pipeline.models import serialize_pipeline_spec
        from screen_selector.cv.panel.params import explicit_parameter_edit
        if self.expanded is not None:
            self.t.set_host(self.t.selector)
            self.expanded.close()
            self.expanded = None
        if self.source_framing is not None:
            self.source_framing.close()
        self.timer.stop()
        for link in self.links:
            QObject.disconnect(link)
        self.links.clear()
        self.watch = None
        if self.saved is None:
            return
        if self.jobs.is_running:
            self.jobs.cancel('Глава cv_pipeline завершена/отменена')
            loop, poll = QEventLoop(), QTimer()
            deadline = monotonic() + 5
            poll.setInterval(25)
            poll.timeout.connect(lambda: loop.quit() if not self.jobs.is_running or monotonic() >= deadline else None)
            poll.start()
            loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
            poll.stop()
        if self.jobs.is_running:
            self.t.context.session_tainted = True
            raise RuntimeError('CV owner не остановился; восстановление поверх worker запрещено')
        errors = []

        def attempt(label, operation):
            try:
                operation()
            except Exception as error:
                errors.append(label + ': ' + str(error))

        def stop_saves():
            self.e._pipeline_save_timer.stop()
            self.w._method_flow_save_timer.stop()
            self.e._pipeline_save_pending = self.w._method_flow_save_pending = False

        with explicit_parameter_edit(self.p):
            stop_saves()
            attempt('Восстановление цепочки', lambda: self.w.hydrate_spec(self.saved['spec'], silent=True))
            self.p.pipeline_artifact_repository = self.saved['repository']
            self.p._method_params_by_mode = deepcopy(self.saved['method_cache'] or {})
            attempt('Настройки', lambda: self.store.set_setting('cv_panel', deepcopy(self.saved['cv_panel'])))
            attempt('Состояние workspace', self.w.restore_persisted_state)
            attempt('Список пресетов', self.e._reload_presets)
            self.e.presets_group.setExpanded(self.saved['preset_expanded'])
            combo = self.e.preset_box
            index = combo.findData(self.saved['preset_data'])
            if index >= 0:
                old_blocked = combo.blockSignals(True)
                try:
                    combo.setCurrentIndex(index)  # Restoration only, outside the demonstration.
                finally:
                    combo.blockSignals(old_blocked)
            stop_saves()
            if self.saved['method_cache'] is None:
                if hasattr(self.p, '_method_params_by_mode'):
                    del self.p._method_params_by_mode
            else:
                self.p._method_params_by_mode = deepcopy(self.saved['method_cache'])
        restored = (serialize_pipeline_spec(self.w.get_spec()) == serialize_pipeline_spec(self.saved['spec'])
                    and self.store.get_setting('cv_panel', {}, expected_type=dict) == self.saved['cv_panel']
                    and self.p.pipeline_artifact_repository is self.saved['repository']
                    and getattr(self.p, '_method_params_by_mode', None) == self.saved['method_cache'])
        self.t.metadata['cv_pipeline_cleanup'] = dict(owner_idle=not self.jobs.is_running,
            pipeline_and_settings_restored=restored, errors=errors)
        if errors or not restored:
            self.t.context.session_tainted = True
            raise RuntimeError('Восстановление неполное: ' + '; '.join(errors))
