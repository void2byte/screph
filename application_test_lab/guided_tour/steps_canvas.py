"""Tutorial gestures on top of the existing CanvasScene and Learning owners."""
from __future__ import annotations
from math import hypot
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QComboBox, QToolButton
from ..canvas.geometry import same_bounds
from ..demo_timing import emit_timing
from ..demo_gestures import click_widget, key_stroke
from ..demo_choices import choose_combo
from .fixtures import SEARCH, TEMPLATE, FEATURE, DATASET, CASES
from .overlay import CanvasTarget
from .recording import image_digest
from .visibility import PositionedTarget, VisibleTarget, clipped_rect, input_point, reveal_target, target_widget


class CanvasSteps:
    def _required(self, kind, name, parent=None):
        widget = (parent or self.selector).findChild(kind, name)
        if widget is None:
            raise RuntimeError(f'Контрол отсутствует: {name}')
        return widget

    def _point(self, widget, seconds=None):
        adaptive = seconds is None
        seconds = max(seconds or 0, self.timing.pointer_move)
        yield from reveal_target(self, widget)
        base = target_widget(widget)
        target = base.objectName() or type(base).__name__
        rectangle = clipped_rect(widget, self.host).translated(base.mapTo(self.host, QPoint()))
        self.overlay.avoid(rectangle)
        destination = rectangle.center()
        origin = self.cursor.position
        travel_s = self.cursor.point(lambda: VisibleTarget(widget, self.host), round(seconds*1000),
                                     reduced_motion=self.parameters['reduced_motion'],
                                     adaptive=adaptive) / 1000
        emit_timing(self, "pointer_start", target=target, planned_s=round(travel_s, 3),
                    from_xy=[round(origin.x()), round(origin.y())],
                    to_xy=[destination.x(), destination.y()],
                    distance_px=round(hypot(destination.x()-origin.x(), destination.y()-origin.y())))
        yield self._settle(travel_s)
        input_point(widget, self.host)
        self.cursor.finish_point()
        emit_timing(self, "pointer_end", target=target)

    def _point_canvas(self, x, y, seconds=None):
        adaptive = seconds is None
        if getattr(self, 'panel_focus', None) is not None:
            yield from self.panel_focus.restore()
        seconds = max(seconds or 0, self.timing.pointer_move)
        target = CanvasTarget(self.scene, x, y)
        rectangle = target.rect().translated(target.mapTo(self.host, QPoint()))
        self.overlay.avoid(rectangle)
        destination = rectangle.center()
        origin = self.cursor.position
        travel_s = self.cursor.point(lambda: target, round(seconds*1000),
                                     reduced_motion=self.parameters['reduced_motion'],
                                     adaptive=adaptive) / 1000
        emit_timing(self, "pointer_start", target="Canvas", x=x, y=y,
                    planned_s=round(travel_s, 3), from_xy=[round(origin.x()), round(origin.y())],
                    to_xy=[destination.x(), destination.y()],
                    distance_px=round(hypot(destination.x()-origin.x(), destination.y()-origin.y())))
        yield self._settle(travel_s)
        self.cursor.finish_point()
        emit_timing(self, "pointer_end", target="Canvas", x=x, y=y)

    def _click_widget(self, widget, *, position=None,
                      modifiers=Qt.KeyboardModifier.NoModifier, feedback=True):
        move = (self._point if position is None else
                lambda target: self._point(PositionedTarget(target, position)))
        yield from click_widget(self, widget, move=move,
                                position=position, modifiers=modifiers, feedback=feedback)

    def _press_key(self, widget, key, *, modifiers=Qt.KeyboardModifier.NoModifier):
        yield from key_stroke(self, widget, key, modifiers=modifiers)

    def _choose_widget(self, widget, value, *, role=Qt.ItemDataRole.UserRole):
        yield from choose_combo(self, widget, value, move=self._point, role=role)

    def _choose_processing_method(self, key):
        from ..processing_choices import choose_method
        yield from choose_method(self, self.panel, key, move=self._point)

    def _choose_processing_view(self, key):
        from ..processing_choices import choose_view
        yield from choose_view(self, self.panel, key, move=self._point)

    def _type_widget(self, editor, text):
        """Gradual Unicode editing of a visible Qt field without OS input."""
        yield from click_widget(self, editor, move=self._point, feedback=False)
        if self.cancel_requested:
            return
        self.cursor.plan_action("key", editor, action_seconds=(sum(
            self.timing.typing_space if character.isspace() else self.timing.typing_character
            for character in text)+self.timing.feedback))
        emit_timing(self, "typing_start", target=editor.objectName() or type(editor).__name__, characters=len(text))
        editor.selectAll()
        for character in text:
            if hasattr(editor, 'insertPlainText'):
                editor.insertPlainText(character)
            else:
                editor.insert(character)
            yield self._settle(self.timing.typing_space if character.isspace()
                               else self.timing.typing_character)
        yield self._settle(self.timing.feedback)
        emit_timing(self, "typing_end", target=editor.objectName() or type(editor).__name__)

    def _drag(self, start, end, *, changing=False):
        with self.cursor.intent("drag", lead_seconds=self.timing.before_click,
                                action_seconds=self.timing.drag+self.timing.feedback):
            return (yield from self._drag_gesture(start, end, changing=changing))

    def _drag_gesture(self, start, end, *, changing):
        yield from self._point_canvas(*start)
        yield self._settle(self.timing.before_click)
        self.gesture_active = True
        self.held_point = tuple(start)
        self.cursor.click_pulse()
        emit_timing(self, "drag_start", start=list(start), end=list(end))
        self.scene.press(*start)
        try:
            def move(progress):
                point = tuple(a + (b-a)*progress for a, b in zip(start, end))
                self.scene.move(*point, held=True)
                self.held_point = point
            # Highlight tracking outlives the held mouse button. Resolve the
            # geometric path, not the temporary input-cleanup state.
            self.cursor.trace(lambda progress: CanvasTarget(
                                  self.scene, *(a + (b-a)*progress for a, b in zip(start, end))),
                              round(self.timing.drag * 1000), on_progress=move,
                              reduced_motion=self.parameters['reduced_motion'])
            yield self._wait(lambda: not self.cursor.tracing, 'Не завершилась анимация рамки', self.timing.drag + 5)
            if self.cursor.trace_error:
                raise RuntimeError(self.cursor.trace_error)
            if changing:
                with self.scene.accept_geometry_change():
                    self.scene.release(*end)
                    self.held_point = None
                    yield self._settle(self.timing.feedback)
            else:
                self.scene.release(*end)
                self.held_point = None
                yield self._settle(self.timing.feedback)
            emit_timing(self, "drag_end", end=list(end))
        finally:
            if self.cursor.tracing:
                self.cursor.stop()
            if self.held_point is not None:
                self.scene.key(Qt.Key.Key_Escape)
                self.scene.release(*self.held_point)
                self.held_point = None
            self.gesture_active = False

    def _go_frame(self, index, expected_path):
        image = QImage(str(expected_path))
        if image.isNull():
            raise RuntimeError('Учебный PNG не декодируется Qt')
        expected = image_digest(image)
        self.selector.screen_capture_widget.go_to_frame(index)
        yield self._wait(lambda: self.scene.canvas.image_source is not None
                         and image_digest(self.scene.canvas.image_source.image) == expected,
                         f'Canvas не получил пиксели кадра {index}', 30)
        self._add_evidence(frame_index=index, rgba_sha256=expected)

    def _act_orient(self):
        if self.selector.centralWidget() is not self.context.central_canvas:
            raise AssertionError('Центральный Canvas был заменён')
        yield self._settle(0.2)
        self._add_evidence(managed_selector=True, initial_screen_recorded=False)

    def _act_import_images(self):
        capture = self.selector.screen_capture_widget.controller
        files = [str(self.images / (name + '.png')) for name in CASES]
        if not capture.source_controller.replace_media_sources(files):
            raise RuntimeError('Capture отклонил учебные изображения')
        yield self._wait(lambda: capture.model.get_frame_count() == 3
                         and not capture.source_controller.is_media_update_pending,
                         'Capture не закончил импорт трёх кадров', 35)
        yield from self._go_frame(0, self.images / 'original.png')
        self.selector.fit_image_action.trigger()
        yield self._settle(0.3)
        self.scene.view.set_scale_factor(min(1.0, (self.scene.view.width()-32)/768,
                                                   (self.scene.view.height()-32)/512))
        yield self._settle(self.timing.feedback)
        self._add_evidence(frame_count=3, source='media_files')
        emit_timing(self, 'action_complete', action='import_images', target='Capture',
                    frame_count=3, frame_index=0)

    def _create_region(self, key, kind, bounds, description=''):
        intent = self._required(QComboBox, 'ToolsPanelCreationIntentCombo')
        yield from self._choose_widget(intent, 'feature_region' if kind == 'feature' else 'element')
        rectangle = self._required(QAbstractButton, 'ToolsPanelShapeButton_rect')
        # The current intent picker activates its remembered creation shape.
        # Repeating that click delays the narrated outline without changing it.
        if not rectangle.isChecked():
            yield from self._click_widget(rectangle)
        canvas = self.scene.canvas
        before = set(canvas.features_map if kind == 'feature' else canvas.elements_map)
        yield from self._drag(bounds[:2], bounds[2:])
        objects = canvas.features_map if kind == 'feature' else canvas.elements_map
        added = set(objects) - before
        if len(added) != 1:
            raise AssertionError(f'Жест создал {len(added)} объектов вместо одного')
        subject = self.scene.subject(kind, next(iter(added)))
        if not same_bounds(self.scene.bounds(subject), bounds):
            raise AssertionError('Геометрия созданной рамки отличается от жеста')
        self.subjects[key] = subject
        if description:
            from screen_selector.selector.ui.info_panel.views.element_properties_widget import ElementPropertiesWidget
            properties = self.selector.findChild(ElementPropertiesWidget)
            if properties is None:
                raise RuntimeError('Панель свойств элемента отсутствует')
            editor = properties.main_annotation_edit
            yield from self._type_widget(editor, description)
            yield self._wait(lambda: canvas.elements_map[subject.id].description_human == description,
                             'Описание не записано в модель')
        self._add_evidence(subject=key, object_id=subject.id, bounds=list(self.scene.bounds(subject)))

    def _act_draw_search(self):
        yield from self._create_region('search', 'ordinary', SEARCH,
                                     'Область поиска учебной детали; не искать вне этой рамки')

    def _act_draw_template(self):
        yield from self._create_region('template', 'ordinary', TEMPLATE,
                                     'Найти эту учебную деталь; при отсутствии не возвращать совпадение')

    def _act_draw_feature(self):
        yield from self._create_region('feature', 'feature', FEATURE)

    def _act_relation(self):
        self.scene.tool('universal')
        self.scene.canvas.set_relation_type('association')
        before = set(self.scene.canvas.edges_map)
        with self.cursor.intent("click", lead_seconds=self.timing.before_click,
                                action_seconds=self.timing.feedback):
            yield from self._point_canvas(356, 236)
        yield self._settle(self.timing.before_click)
        self.scene.click(356, 236)
        yield self._settle(self.timing.feedback)
        emit_timing(self, 'click_end', action='relation_source_select', target='Canvas', x=356, y=236)
        handle = self.scene.view.findChild(QToolButton, 'canvasRelationHandle')
        if handle is None or not handle.isVisible():
            raise AssertionError('Выбранная рамка не показывает кнопку создания связи')
        yield from self._click_widget(handle)
        self.cursor.click_pulse()
        if not self.scene.canvas.edge_controller.relation_pending:
            raise AssertionError('Связь не перешла в состояние выбора цели')
        with self.cursor.intent("click", lead_seconds=self.timing.before_click,
                                action_seconds=self.timing.feedback):
            yield from self._point_canvas(614, 244)
        yield self._settle(self.timing.before_click)
        self.scene.move(614, 244)
        self.scene.click(614, 244)
        self.cursor.click_pulse()
        yield self._settle(self.timing.feedback)
        emit_timing(self, 'click_end', action='relation_target_select', target='Canvas', x=614, y=244)
        added = set(self.scene.canvas.edges_map) - before
        if len(added) != 1:
            raise AssertionError('Не создана одна новая связь')
        edge = self.scene.canvas.edges_map[next(iter(added))]
        if edge.source.id != self.subjects['template'].id or edge.target.id != self.subjects['feature'].id:
            raise AssertionError('Неправильные концы ассоциации')
        self._add_evidence(edge_id=next(iter(added)), source=edge.source.id, target=edge.target.id)
        emit_timing(self, 'action_complete', action='relation', target='Canvas',
                    edge_id=next(iter(added)))

    def _act_dataset(self):
        from ..learning_flows import _create_live_classification_dataset
        from screen_selector.selector.application.dataset_area_policy import is_dataset_area
        self.cv_fixture.prepare()
        store = _create_live_classification_dataset(self.context, name='Учебные детали',
                    class_id='class:tour-part', class_name='Учебная деталь')
        yield self._settle(0.4)
        yield from self._go_frame(0, self.images / 'original.png')
        intent = self._required(QComboBox, 'ToolsPanelCreationIntentCombo')
        yield from self._choose_widget(intent, 'dataset_area')
        yield from self._click_widget(self._required(QAbstractButton, 'ToolsPanelShapeButton_rect'))
        class_combo = self.selector.learning_workspace.dataset_target_bar.class_combo
        yield from self._choose_widget(class_combo, 'class:tour-part')
        before = set(self.scene.canvas.elements_map)
        yield from self._drag(DATASET[:2], DATASET[2:])
        added = set(self.scene.canvas.elements_map) - before
        if len(added) != 1:
            raise AssertionError('Жест не создал область датасета')
        element = self.scene.canvas.elements_map[next(iter(added))]
        self.subjects['dataset'] = self.scene.subject('ordinary', element.id)
        yield self._wait(lambda: len(store.list_samples(limit=10)) == 1,
                         'Learning не принял образец')
        sample = store.list_samples(limit=10)[0]
        if not is_dataset_area(element) or sample.state.label_id != 'class:tour-part':
            raise AssertionError('Область или класс образца не соответствуют выбору')
        # Materialization precedes the durable Canvas binding. Do not capture
        # the intermediate "pending import" projection as the finished result.
        from screen_selector.selector.domain.dataset_relations import dataset_binding
        yield self._wait(lambda: (dataset_binding(self.scene.canvas.elements_map[element.id]) or {}).get('dataset_id')
                         == store.draft_id, 'Образец создан, но область ещё не связана с датасетом', 15)
        from screen_selector.selector.ui.info_panel.views.main_info_panel_view import MainInfoPanelView
        info = self.selector.findChild(MainInfoPanelView)
        if info is None:
            raise RuntimeError('Отсутствует панель информации о разметке')
        yield self._wait(lambda: info.dataset_areas.model.subject_index('dataset', store.draft_id).isValid(),
                         'Дерево датасетов не обновило готовую привязку', 10)
        yield self._settle(self.timing.feedback)
        self._add_evidence(dataset_created_by='existing_lab_fixture', samples_added_by='real_canvas_gesture',
                           sample_count=1, label_id=sample.state.label_id, trained=False)
        emit_timing(self, 'action_complete', action='dataset_binding', target='Canvas',
                    dataset_id=store.draft_id, element_id=element.id)

    def _paste_widget(self, editor, text):
        """The path is pasted as a whole through ordinary editing, without changing the clipboard."""
        yield from click_widget(self, editor, move=self._point, feedback=False)
        if self.cancel_requested:
            return
        self.cursor.plan_action("key", editor, action_seconds=self.timing.feedback)
        emit_timing(self, 'typing_start', target=editor.objectName() or type(editor).__name__, characters=len(text))
        editor.selectAll()
        if hasattr(editor, 'insertPlainText'):
            editor.insertPlainText(text)
        else:
            editor.insert(text)
        yield self._settle(self.timing.feedback)
        emit_timing(self, 'typing_end', target=editor.objectName() or type(editor).__name__)
