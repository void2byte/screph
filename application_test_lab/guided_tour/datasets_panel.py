"""One chapter of the ClassificationDatasetPanel panel; all changes go through its GUI."""
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QRect, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFileDialog,
                               QInputDialog, QLabel, QLineEdit, QMessageBox, QWizard,
                               QBoxLayout, QGridLayout, QWidget)
from shiboken6 import isValid

from learning_data import CLASSIFICATION_TASK_REF, ClassificationDraftStore, ReviewState
from learning_workspace.dataset_wizard import DatasetSourceChoice, LearningDatasetWizard
from learning_workspace.sample_preview_dialog import DatasetSamplePreviewDialog
from .datasets_fixture import NAMES, prepare
from .io_utils import digest


class _RectTarget:
    """The position of the tab/item is computed anew, without screen coordinates."""
    def __init__(self, widget, rect):
        self.widget, self.rectangle = widget, rect
    def isVisible(self):
        return self.widget.isVisible()
    def isEnabled(self):
        return self.widget.isEnabled()
    def objectName(self):
        return self.widget.objectName()
    def rect(self):
        return QRect(0, 0, self.rectangle().width(), self.rectangle().height())
    def mapTo(self, parent, point):
        return self.widget.mapTo(parent, self.rectangle().topLeft() + point)


class DatasetPanelChapter(QObject):
    def __init__(self, tour):
        super().__init__(tour)
        self.t = tour
        self.w = tour.selector.learning_workspace
        self.p = self.w.classification_panel
        self.root = tour.output / 'dataset-inputs'
        self.original_mode = self.w.display_mode_combo.currentData()
        self.preview = None
        self.active = False
        self.error = ''
        self.dialog = None
        self.flow = None
        self.waiting = None
        self.queue = deque()
        self.owned = []
        self.timer = QTimer(self)
        self.timer.setInterval(25)
        self.timer.timeout.connect(self._tick)
        self.guard = tour.context.dialog_guard
        if not hasattr(self.guard, 'defer_dialog'):
            raise RuntimeError('Нужен минимальный patch LiveDialogGuard.defer_dialog')

    def _text(self, source):
        return QCoreApplication.translate('LearningWorkspaceCoordinator', source)

    def _check(self):
        if self.error:
            raise RuntimeError(self.error)
        if self.t.cancel_requested:
            raise RuntimeError('Глава датасетов отменена')
        if self.t.modal_errors:
            raise RuntimeError(self.t.modal_errors[-1])
        self.t.recording.check()
        if self.t.overlay.property('tourLayoutError'):
            raise RuntimeError(str(self.t.overlay.property('tourLayoutError')))

    def _fail(self, error):
        self.error = str(error)
        self.active = False
        self.timer.stop()
        try:
            self.t.set_host(self.t.selector)
        except Exception as error:
            self.error += '; перенос плашки: ' + str(error)
        for dialog in self.owned:
            if isValid(dialog) and dialog.isVisible():
                dialog.reject()  # Refusal, never an implicit confirmation.

    @contextmanager
    def dialogs(self, roles):
        if self.active:
            raise RuntimeError('Пересечение диалоговых операций')
        self.queue, self.owned = deque(roles), []
        self.active, self.error = True, ''
        self.deadline = monotonic() + 180
        self.last_tick = monotonic()
        QApplication.instance().installEventFilter(self)
        self.timer.start()
        try:
            yield
            self._check()
            if self.queue or self.dialog is not None:
                raise AssertionError('Не все ожидаемые GUI-диалоги завершены')
        finally:
            self.active = False
            self.timer.stop()
            QApplication.instance().removeEventFilter(self)
            self.t.set_host(self.t.selector)
            for dialog in self.owned:
                self.guard.release_dialog(dialog)
                if isValid(dialog) and dialog.isVisible():
                    dialog.reject()
            if self.flow is not None:
                self.flow.close()
            self.flow, self.dialog, self.waiting = None, None, None

    def eventFilter(self, obj, event):
        if not isinstance(event, QEvent) or not isinstance(obj, QObject):
            return False
        if (self.active and event.type() == QEvent.Type.Show and self.queue
                and isinstance(obj, QDialog) and obj.parentWidget() is self.t.selector
                and obj not in self.owned):
            role, value = self.queue[0]
            types = {'wizard': LearningDatasetWizard, 'files': QFileDialog,
                     'folder': QFileDialog, 'cancel-files': QFileDialog,
                     'confirm': QMessageBox, 'class': QInputDialog}
            titles = {'files': 'Добавить изображения', 'cancel-files': 'Добавить изображения',
                      'folder': 'Папка с изображениями', 'confirm': 'Проверка импорта', 'class': 'Новый класс'}
            if isinstance(obj, types[role]) and (role == 'wizard' or obj.windowTitle() == self._text(titles[role])):
                try:
                    if self.dialog is not None:
                        raise RuntimeError('Неожиданное наложение ожидаемых диалогов')
                    self.guard.defer_dialog(obj, 180)
                    self.owned.append(obj)
                    self.queue.popleft()
                    self.dialog = obj
                    self.flow = self._dialog_steps(obj, role, value)
                    self.waiting = None
                except Exception as error:
                    self._fail(error)
        return False

    def _tick(self):
        if not self.active:
            return
        now, previous = monotonic(), self.last_tick
        self.last_tick = now
        try:
            self._check()
            if now > self.deadline:
                raise TimeoutError('Диалоговый шаг превысил 180 секунд')
            if self.t.clock.paused:
                if self.t.clock.paused_seconds() > self.t.parameters['max_pause_seconds']:
                    raise TimeoutError('Превышена допустимая пауза')
                if self.waiting:
                    predicate, message, deadline = self.waiting
                    self.waiting = predicate, message, deadline + now - previous
                return
            if self.flow is None:
                return
            if self.waiting:
                predicate, message, deadline = self.waiting
                if not predicate():
                    if now > deadline:
                        raise TimeoutError(message)
                    return
            self.waiting = next(self.flow)
        except StopIteration:
            self.flow, self.waiting = None, None
        except Exception as error:
            self._fail(error)

    def _post_button(self, dialog, button):
        # The finishing click is outside _tick: the next exec() does not hold its stack.
        def commit():
            if not self.active or self.t.cancel_requested:
                if isValid(dialog):
                    dialog.reject()
                return
            if self.t.clock.paused:
                QTimer.singleShot(25, commit)
                return
            try:
                self.t.set_host(self.t.selector)
                self.dialog = None
                if not isValid(button) or not button.isEnabled():
                    raise RuntimeError('Кнопка диалога исчезла или недоступна')
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                self.guard.release_dialog(dialog)
            except Exception as error:
                self._fail(error)
        QTimer.singleShot(0, commit)

    def _edit(self, editor, text):
        if editor is None:
            raise RuntimeError('Поле ввода не найдено')
        edit = self.t._paste_widget if editor.objectName() == 'fileNameEdit' else self.t._type_widget
        yield from edit(editor, text)
        if editor.text() != text:
            raise AssertionError('Поле не приняло текст')

    def _host_dialog(self, dialog):
        if isinstance(dialog, (QMessageBox, QInputDialog)) and self.t.overlay.hints_enabled:
            # QMessageBox calls setFixedSize itself: resize() does not create space.
            # We reserve space in the layout of the real temporary dialog.
            layout = dialog.layout()
            if not isinstance(layout, (QGridLayout, QBoxLayout)):
                raise RuntimeError('Изменилась компоновка учебного диалога')
            width = min(1000, dialog.screen().availableGeometry().width() - 480)
            if width < 760:
                raise RuntimeError('Недостаточно места для подписей диалога')
            overlay = self.t.overlay
            overlay.setFixedWidth(width - 24)
            overlay.layout().activate()
            height = max(overlay.sizeHint().height(), overlay.minimumSizeHint().height())
            margins = layout.contentsMargins()
            gutter = QWidget(dialog)
            gutter.setObjectName('datasetTourCaptionSpace')
            gutter.setMinimumSize(width - margins.left() - margins.right(), 2 * height + 40)
            if isinstance(layout, QGridLayout):
                layout.addWidget(gutter, layout.rowCount(), 0, 1, layout.columnCount())
            else:
                layout.addWidget(gutter)
            layout.activate()
            dialog.adjustSize()
            yield self.t._wait(lambda: dialog.width() >= 724 and dialog.height() >= height / .48,
                              'Диалог не выделил место для подписей', 3)
            if dialog.height() > dialog.screen().availableGeometry().height() - 40:
                raise RuntimeError('Учебный диалог выше доступного экрана')
            overlay._top = False
        elif not isinstance(dialog, (QMessageBox, QInputDialog)):
            dialog.resize(min(1100, self.t.selector.width()), min(860, self.t.selector.height()))
        self.t.set_host(dialog)
        yield self.t._settle(self.t.timing.feedback)

    def _dialog_steps(self, dialog, role, value):
        yield from self._host_dialog(dialog)
        if role == 'wizard':
            yield from self._edit(dialog.goal_page.name_edit, 'Учебные фигуры')
            yield from self.t._click_widget(dialog.goal_page.task_buttons[CLASSIFICATION_TASK_REF])
            yield from self.t._click_widget(dialog.button(QWizard.WizardButton.NextButton))
            if dialog.source_page is None:
                raise AssertionError('Мастер не показал выбор источника')
            yield from self.t._click_widget(dialog.source_page.source_buttons[DatasetSourceChoice.FILES])
            yield from self.t._click_widget(dialog.button(QWizard.WizardButton.NextButton))
            if dialog.currentPage() is not dialog.classes_page:
                raise AssertionError('Мастер не открыл начальные классы')
            button = dialog.button(QWizard.WizardButton.FinishButton)
        elif role in {'files', 'folder', 'cancel-files'}:
            box = dialog.findChild(QDialogButtonBox)
            if box is None:
                raise RuntimeError('Ожидался Qt QFileDialog, не native dialog')
            if role == 'cancel-files':
                button = box.button(QDialogButtonBox.StandardButton.Cancel)
            else:
                paths = [self.root / path for path in value]
                text = ' '.join('"' + path.as_posix() + '"' for path in paths)
                yield from self._edit(dialog.findChild(QLineEdit, 'fileNameEdit'), text)
                if {str(path.resolve()) for path in paths} != {str(Path(path).resolve()) for path in dialog.selectedFiles()}:
                    raise AssertionError('Диалог выбрал другие входные файлы')
                button = box.button(QDialogButtonBox.StandardButton.Open)
        elif role == 'class':
            yield from self._edit(dialog.findChild(QLineEdit), 'Квадрат')
            box = dialog.findChild(QDialogButtonBox)
            button = box.button(QDialogButtonBox.StandardButton.Ok) if box else None
        else:
            expected = self._text('Будет добавлено: {images}\nНовых классов из папок: {classes}\n'
                                  'Дубликатов пропущено: {duplicates}\nФайлов с ошибками: {rejections}\n\n'
                                  'Продолжить импорт?').format(**dict(zip(('images', 'classes', 'duplicates', 'rejections'), value)))
            if dialog.text() != expected:
                raise AssertionError('План импорта отличается от ожидаемого: ' + dialog.text())
            self.t._add_evidence(import_preview=list(value))
            yield self.t._settle(self.t.timing.result_hold)
            button = dialog.button(QMessageBox.StandardButton.Yes)
        if button is None:
            raise RuntimeError('Не найдена ожидаемая кнопка диалога')
        yield from self.t._point(button)
        yield self.t._settle(self.t.timing.before_click)
        self.t.cursor.click_pulse()
        button.setDown(True)
        yield self.t._settle(self.t.timing.click_hold)
        button.setDown(False)
        self._post_button(dialog, button)

    def _rows(self):
        self._check()
        store = self.w.current_store
        if store is None:
            raise AssertionError('Нет активного датасета')
        if not store.database_path.resolve().is_relative_to(self.t.context.workspace_root.resolve()):
            raise RuntimeError('Датасет оказался вне изолированного workspace')
        return {row.original_name: row for row in store.list_samples(limit=20)}

    def _ready(self, count):
        self._check()
        controller, store = self.w._job_controller, self.w.current_store
        checks = dict(dialogs_complete=not self.queue and self.dialog is None,
                      job_idle=not controller.is_running, store_present=store is not None,
                      model_count_matches=self.p.model.rowCount() == count,
                      stored_count_matches=store is not None and len(self._rows()) == count)
        icons = ([not self.p.model.index(row, 0).data(Qt.ItemDataRole.DecorationRole).isNull()
                  for row in range(count)] if all(checks.values()) else None)
        if hasattr(self, '_import_trace'):
            snapshot = dict(checks=checks, thumbnails_ready=icons,
                queue=[role for role, _value in self.queue],
                dialog=type(self.dialog).__name__ if self.dialog is not None else None,
                dialog_visible=bool(self.dialog is not None and isValid(self.dialog) and self.dialog.isVisible()),
                dialog_flow=self.flow is not None, dialog_waiting=self.waiting is not None,
                job_kind=self.w._job_kind,
                active_operation=controller.active_request.operation if controller.active_request else None,
                model_count=self.p.model.rowCount(),
                stored_count=len(self._rows()) if store is not None else None,
                stored_revision=store.revision if store is not None else None)
            if snapshot != self._import_previous:
                self._import_previous = snapshot
                self._import_trace.append(dict(event='readiness', elapsed_s=round(
                    monotonic()-self._import_started, 3), **snapshot))
                from ..demo_timing import emit_timing
                emit_timing(self.t, 'dataset_import_readiness', **{key: item for key, item in self._import_trace[-1].items()
                                                                 if key != 'event'})
        return all(checks.values()) and icons is not None and all(icons)

    @contextmanager
    def import_diagnostics(self):
        """Observe the existing owner; never extend its wait or change its result."""
        self._import_started, self._import_trace, self._import_previous = monotonic(), [], None
        def job_event(event, value):
            request = value.request if event == 'finished' else value
            self._import_trace.append(dict(event=event,
                elapsed_s=round(monotonic()-self._import_started, 3),
                operation=request.operation, job_id=request.job_id,
                status=value.status.value if event == 'finished' else None))
            from ..demo_timing import emit_timing
            emit_timing(self.t, 'dataset_import_job', **{key: item for key, item in self._import_trace[-1].items()
                                                       if key != 'event'}, job_event=event)
        controller = self.w._job_controller
        links = [controller.started.connect(lambda value: job_event('started', value)),
                 controller.finished.connect(lambda value: job_event('finished', value))]
        try:
            yield
        finally:
            for link in links:
                QObject.disconnect(link)
            self.t._add_evidence(dataset_import_observations=list(self._import_trace))
            del self._import_trace

    def _click_rect(self, widget, rectangle, modifiers=Qt.KeyboardModifier.NoModifier, double=False):
        yield from self.t._point(_RectTarget(widget, rectangle))
        from .visibility import input_point
        point = input_point(_RectTarget(widget, rectangle), self.t.host)
        yield self.t._settle(self.t.timing.before_click)
        self.t.cursor.click_pulse()
        method = QTest.mouseDClick if double else QTest.mouseClick
        method(widget, Qt.MouseButton.LeftButton, modifiers, pos=point)
        yield self.t._settle(self.t.timing.feedback)

    def _select(self, names):
        ids = {self._rows()[name].sample_id for name in names}
        from .visibility import reveal_item
        for number, name in enumerate(names):
            sample_id = self._rows()[name].sample_id
            index = self.p.model.index_for_sample(sample_id)
            if not index.isValid():
                raise AssertionError('Миниатюра образца отсутствует')
            yield from reveal_item(self.t, self.p.sample_view, index)
            yield self.t._settle(self.t.timing.feedback)
            modifiers = Qt.KeyboardModifier.ControlModifier if number else Qt.KeyboardModifier.NoModifier
            yield from self._click_rect(self.p.sample_view.viewport(), lambda i=index: self.p.sample_view.visualRect(i), modifiers)
        if set(self.p.selected_sample_ids()) != ids:
            raise AssertionError('GUI выбрал другие изображения')

    def _button(self, button):
        yield from self.t._click_widget(button)
        self._check()

    def _state(self, names, **expected):
        rows = self._rows()
        for name in names:
            for key, value in expected.items():
                if getattr(rows[name].state, key) != value:
                    raise AssertionError(f'{name}: неверное состояние {key}')
        tooltips = {name: self.p.model.index_for_sample(rows[name].sample_id).data(Qt.ItemDataRole.ToolTipRole)
                    for name in names}
        if 'review_state' in expected:
            word = {ReviewState.UNREVIEWED: 'не проверено', ReviewState.NEEDS_REVIEW: 'нужна проверка',
                    ReviewState.APPROVED: 'подтверждено'}[expected['review_state']]
            label = QCoreApplication.translate('ImageSampleListModel', word)
            if any(label not in str(text) for text in tooltips.values()):
                raise AssertionError('Подсказки миниатюр не обновили статус проверки')
        self.t._add_evidence(ui_tooltips=tooltips, samples={name: {'label': rows[name].state.label_id,
            'excluded': rows[name].state.excluded, 'review': rows[name].state.review_state.value} for name in names},
            revision=self.w.current_store.revision, summary=self.p.summary_label.text())

    def _close_preview(self):
        self.t.set_host(self.t.selector)
        if self.preview is not None and isValid(self.preview):
            QTest.keyClick(self.preview, Qt.Key.Key_Escape)
            if isValid(self.preview) and self.preview.isVisible():
                raise AssertionError('Preview не закрылся клавишей Escape')
        self.preview = None

    def run(self, step):
        self._close_preview()
        if step == 'GT-101':
            previous = self.w.current_store
            previous_path = previous.database_path if previous is not None else None
            self.manifest = prepare(self.root, self.t.parameters['seed'])
            tabs = self.t.selector.capture_tabs
            yield from self._click_rect(tabs.tabBar(), lambda: tabs.tabBar().tabRect(tabs.indexOf(self.w.learning_page)))
            yield from self.t._choose_widget(self.w.display_mode_combo, 'advanced')
            with self.dialogs([('wizard', None), ('cancel-files', None)]):
                yield from self._button(self.p.new_dataset_button)
                yield self.t._wait(lambda: self._ready(0), 'Новый датасет не появился', 30)
            if (self.w.current_store.database_path == previous_path
                    or 'Учебные фигуры' not in self.p.dataset_combo.currentText()):
                raise AssertionError('Мастер не создал и не выбрал новый датасет')
            self._state(())
        elif step in {'GT-102', 'GT-103'}:
            files = step == 'GT-102'
            roles = [('files', ['files/square-a.png', 'files/square-b.png'])] if files else [('folder', ['folder'])]
            roles.append(('confirm', (2, 0, 0, 0) if files else (2, 1, 1, 0)))
            with self.import_diagnostics(), self.dialogs(roles):
                yield from self._button(self.p.import_files_button if files else self.p.import_folder_button)
                yield self.t._wait(lambda: self._ready(2 if files else 4), 'Импорт не завершился', 45)
            rows = self._rows()
            if set(rows) != set(NAMES[:2] if files else NAMES):
                raise AssertionError('Импорт изменил состав набора')
            if not files:
                circle = next(c.class_id for c in self.w.current_store.list_classes() if c.name == 'Круг')
                self._state(NAMES[2:], label_id=circle)
            self._state(NAMES[:2], label_id=None)
        elif step == 'GT-104':
            yield from self._select([NAMES[0]])
            index = self.p.sample_view.currentIndex()
            yield from self._click_rect(self.p.sample_view.viewport(), lambda: self.p.sample_view.visualRect(index), double=True)
            previews = [w for w in QApplication.topLevelWidgets() if isinstance(w, DatasetSamplePreviewDialog)
                        and w.isVisible() and w.sample_id == self._rows()[NAMES[0]].sample_id]
            if len(previews) != 1:
                raise AssertionError('Не открылся отдельный preview выбранного sample')
            self.preview = previews[0]
            self.preview.resize(1100, min(800, self.t.selector.height()))
            self.t.set_host(self.preview)
            label = self.preview.findChild(QLabel, 'learningDatasetSamplePreviewSummary')
            if label is None or NAMES[0] not in label.text():
                raise AssertionError('Preview относится к другому файлу')
            self.t._add_evidence(preview_sample_id=self.preview.sample_id, read_only=True)
            yield self.t._settle(0.5)
        elif step == 'GT-105':
            with self.dialogs([('class', None)]):
                yield from self._button(self.p.add_class_button)
            square = next(c.class_id for c in self.w.current_store.list_classes() if c.name == 'Квадрат')
            yield from self._select([NAMES[0]])
            yield from self._button(self.p.class_button(square))
            yield from self._button(self.p.next_button)
            if set(self.p.selected_sample_ids()) != {self._rows()[NAMES[1]].sample_id}:
                raise AssertionError('Следующий без класса выбрал другой sample')
            yield from self._button(self.p.class_button(square))
            self._state(NAMES[:2], label_id=square)
        elif step in {'GT-106', 'GT-107'}:
            names = NAMES[:2] if step == 'GT-106' else NAMES
            yield from self._select(names)
            review = step == 'GT-106'
            yield from self._button(self.p.needs_review_button if review else self.p.approve_button)
            self._state(names, review_state=ReviewState.NEEDS_REVIEW if review else ReviewState.APPROVED)
        elif step in {'GT-108', 'GT-109'}:
            yield from self._select([NAMES[2]])
            excluded = step == 'GT-108'
            yield from self._button(self.p.exclude_button if excluded else self.p.include_button)
            self._state([NAMES[2]], excluded=excluded)
            if self.w.current_store.summary().excluded_sample_count != int(excluded):
                raise AssertionError('Счётчик исключённых неверен')
            if not excluded:
                # By contract, changing excluded resets review_state.
                self._state([NAMES[2]], review_state=ReviewState.UNREVIEWED)
                yield from self._button(self.p.approve_button)
                self._state(NAMES, excluded=False, review_state=ReviewState.APPROVED)
                rows = self._rows()
                classes = {c.name: c.class_id for c in self.w.current_store.list_classes()}
                if set(classes) != {'Квадрат', 'Круг'}:
                    raise AssertionError('Изменился список классов')
                self._state(NAMES[:2], label_id=classes['Квадрат'])
                self._state(NAMES[2:], label_id=classes['Круг'])
                for name in NAMES:
                    original = self.root / self.manifest[name]['relative_path']
                    stored = self.w._artifacts.resolve_ref(rows[name].artifact_ref)
                    if digest(original.read_bytes()) != self.manifest[name]['sha256'] or stored.read_bytes() != original.read_bytes():
                        raise AssertionError('Исходник/управляемая копия изменились')
                if self.w.current_store.summary().labeled_sample_count != 4:
                    raise AssertionError('Не всем изображениям назначен класс')
                with ClassificationDraftStore.open(self.w.current_store.database_path) as saved:
                    persisted = {r.original_name: r for r in saved.list_samples(limit=20)}
                    if set(persisted) != set(NAMES) or any(persisted[n].state != rows[n].state for n in NAMES):
                        raise AssertionError('Повторное чтение SQLite не подтвердило изменения')
                self.t._add_evidence(originals_unchanged=True, managed_copies_verified=4,
                                     independent_sqlite_read=True, training_started=False)
        else:
            raise ValueError('Неизвестный шаг панели датасетов')
        if step != 'GT-104':
            from .visibility import reveal_target
            yield from reveal_target(self.t, self.p.summary_label)
            yield self.t._settle(0.3)

    def close(self):
        self.active = False
        self.timer.stop()
        QApplication.instance().removeEventFilter(self)
        self._close_preview()
        for dialog in self.owned:
            self.guard.release_dialog(dialog)
            if isValid(dialog) and dialog.isVisible():
                dialog.reject()
        self.w.display_mode_combo.setCurrentIndex(self.w.display_mode_combo.findData(self.original_mode))
        if self.w._job_controller.is_running:
            self.w._job_controller.cancel('Учебная глава завершена/отменена')
            self.t.context.session_tainted = True
            raise RuntimeError('Импорт ещё завершается; окончательный shutdown принадлежит Lab')
