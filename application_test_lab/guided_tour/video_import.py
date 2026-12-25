"""Local video → event frame. No injection of frames into Capture/Canvas."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic

import cv2
import numpy as np
from PySide6.QtCore import QEvent, QObject

SIZE, FPS, COUNT, EVENT = (640, 360), 10, 40, 20


def pixels_hash(image):
    return sha256(np.ascontiguousarray(image).tobytes()).hexdigest()


class _VideoImportDialogFilter(QObject):
    """Observe only expected dialog creation during this lab chapter."""

    def __init__(self, chapter, parent=None):
        super().__init__(parent)
        self.chapter = chapter

    def eventFilter(self, widget, event):
        if not isinstance(event, QEvent) or not isinstance(widget, QObject):
            return False
        chapter = self.chapter
        if event.type() == QEvent.Type.Show and chapter.expecting:
            kind, parent = chapter.expecting
            if isinstance(widget, kind) and widget.parentWidget() is parent:
                chapter.expecting = None
                chapter.seen = widget
                chapter.dialogs.append(widget)
                try:
                    chapter.t.context.dialog_guard.defer_dialog(widget, 180)
                except Exception as error:
                    chapter.fail('Lab dialog guard: ' + str(error))
        return False


def frame_pixels(index, seed):
    if type(index) is not int or not 0 <= index < COUNT:
        raise ValueError('Неверный ordinal кадра')
    if type(seed) is not int or not 0 <= seed <= 2147483647:
        raise ValueError('Неверный seed')
    image = np.full((SIZE[1], SIZE[0], 3), 210 + seed % 9, np.uint8)
    cv2.line(image, (320, 105), (320, 285), (110, 110, 110), 3)
    x = 80 + 12 * index
    cv2.rectangle(image, (x - 24, 180), (x + 24, 228), (35, 35, 35), -1)
    cv2.circle(image, (x, 204), 6, (245, 245, 245), -1)
    cv2.putText(image, f'{index + 1:02d}/{COUNT}   {index / FPS:.1f} s',
                (18, 55), cv2.FONT_HERSHEY_SIMPLEX, 1, (20, 20, 20), 2)
    # An ordinal mark that stays reliable under MJPEG; it is part of the video, not the decoder's answer.
    for bit in range(6):
        value = 240 if index & (1 << bit) else 20
        cv2.rectangle(image, (20 + bit * 28, 312), (39 + bit * 28, 331),
                      (value, value, value), -1)
    return image


def marker(image):
    return sum((1 << bit) for bit in range(6)
               if float(image[317:327, 25 + bit * 28:35 + bit * 28].mean()) > 128)


def make_video(path, seed, checkpoint):
    """Called before the show through the existing QtJobController, not from paint/GUI."""
    if path.exists() or path.is_symlink():
        raise FileExistsError(path)
    writer = cv2.VideoWriter(str(path), cv2.CAP_OPENCV_MJPEG,
                            cv2.VideoWriter_fourcc(*'MJPG'), FPS, SIZE)
    try:
        if not writer.isOpened():
            raise RuntimeError('В OpenCV недоступен встроенный writer MJPEG/AVI')
        writer_name = writer.getBackendName()
        for i in range(COUNT):
            checkpoint()
            writer.write(frame_pixels(i, seed))
    finally:
        writer.release()
    capture = cv2.VideoCapture(str(path))  # The same auto policy as in the selected importer.
    rows = []
    try:
        if not capture.isOpened():
            raise RuntimeError('OpenCV auto не декодирует созданный AVI; установки запрещены')
        decoder = capture.getBackendName()
        observed = tuple(capture.get(p) for p in (cv2.CAP_PROP_FRAME_COUNT,
                         cv2.CAP_PROP_FPS, cv2.CAP_PROP_FRAME_WIDTH, cv2.CAP_PROP_FRAME_HEIGHT))
        if observed != (COUNT, FPS, *SIZE):
            raise RuntimeError(f'Writer/decoder изменил параметры видео: {observed}')
        for i in range(COUNT):
            checkpoint()
            if abs(capture.get(cv2.CAP_PROP_POS_FRAMES) - i) > 1e-6:
                raise RuntimeError('Decoder не подтвердил ordinal')
            ok, image = capture.read()
            if (not ok or image is None or image.shape != (SIZE[1], SIZE[0], 3)
                    or marker(image) != i):
                raise RuntimeError(f'Не прочитан ожидаемый кадр {i + 1}')
            rows.append(pixels_hash(cv2.cvtColor(image, cv2.COLOR_BGR2RGB)))
        if capture.read()[0] or len(set(rows)) != COUNT:
            raise RuntimeError('Неверное окончание либо порядок видеопоследовательности')
    finally:
        capture.release()
    checkpoint()
    return dict(format='screph.video-tour-fixture.v1', seed=seed, frames=COUNT, fps=FPS,
                size=list(SIZE), event_ordinal=EVENT, frame_rgb_sha256=rows,
                file_sha256=sha256(path.read_bytes()).hexdigest(), writer=writer_name,
                verifier_decoder=decoder, time_basis='ordinal / fixture CFR; not native PTS')


def verify_binding(spec, requests, path):
    if (spec.kind != 'video_file' or Path(spec.path).resolve() != path.resolve()
            or (spec.frame_count, spec.fps, spec.width, spec.height) != (COUNT, FPS, *SIZE)
            or abs(spec.duration_seconds - COUNT / FPS) > 1e-6
            or spec.source_start_frame != 0 or spec.segment_frame_count not in (0, COUNT)
            or not all((spec.asset_id, spec.asset_revision_id, spec.clip_id))
            or len(requests) != COUNT):
        raise AssertionError('Источник/геометрия/длительность импорта не соответствуют ролику')
    for i, request in enumerate(requests):
        if (not request or Path(request['source_path']).resolve() != path.resolve()
                or request['local_frame_index'] != i or request['global_frame_index'] != i
                or request['clip_id'] != spec.clip_id or request['asset_id'] != spec.asset_id
                or request['asset_revision_id'] != spec.asset_revision_id):
            raise AssertionError(f'Нарушена привязка video ordinal {i}')


def qrgb(image):
    from PySide6.QtGui import QImage
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    return np.frombuffer(image.constBits(), np.uint8).reshape(
        image.height(), image.bytesPerLine())[:, :image.width() * 3].copy().reshape(
            image.height(), image.width(), 3)


class _ModalClick:
    """Only two modal-opening clicks through the common helper; not a new scenario executor."""
    def __init__(self, chapter, widget, *, feedback=True):
        from PySide6.QtCore import QTimer
        self.c, self.flow = chapter, chapter.t._click_widget(widget, feedback=feedback)
        self.done = self.busy = self.cancelled = False
        self.waiting = None
        self.last = monotonic()
        self.timer = QTimer(chapter.t)
        self.timer.setInterval(25)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    def tick(self):
        if self.busy or self.done or self.cancelled:
            return
        now, previous = monotonic(), self.last
        self.last = now
        if self.c.t.clock.paused:
            if self.waiting:
                pred, message, deadline = self.waiting
                self.waiting = pred, message, deadline + now - previous
            return
        self.busy = True
        try:
            self.c.check()
            if self.waiting:
                pred, message, deadline = self.waiting
                if not pred():
                    if now > deadline:
                        raise TimeoutError(message)
                    return
            self.waiting = next(self.flow)
        except StopIteration:
            self.done = True
            self.timer.stop()
        except Exception as error:
            self.done = True
            self.timer.stop()
            self.c.fail(str(error))
        finally:
            self.busy = False
            if self.cancelled:
                self.flow.close()

    def stop(self):
        self.cancelled = True
        self.timer.stop()
        if not self.busy:
            self.flow.close()


class VideoImportChapter:
    def __init__(self, tour):
        from PySide6.QtCore import QTimer
        from runtime.qt_jobs import QtJobController
        self.t, self.widget = tour, tour.selector.screen_capture_widget
        self.c, self.fm = self.widget.controller, self.widget.controller.model.frame_manager
        self.source, self.s = self.c.source_controller, self.c.model.capture_settings
        self.ui = self.c.view.ui_manager
        self.error, self.blocked, self.closed = '', False, False
        self.dialogs, self.clicks, self.links, self.probes = [], [], [], []
        self.expecting = self.seen = self.fixture_result = self.import_result = None
        self.original = None
        self.job = QtJobController(tour)
        self.links.append(self.job.finished.connect(self._fixture_finished))
        self.filter = _VideoImportDialogFilter(self, tour)
        self.timer = QTimer(tour)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self.poll)

    @staticmethod
    def missing(message):
        from ..journeys.base import PrerequisiteUnavailable
        raise PrerequisiteUnavailable('video_import: ' + message)

    def need(self, owner, name):
        value = getattr(owner, name, None)
        if value is None:
            self.missing(f'{type(owner).__name__}.{name} отсутствует')
        return value

    def check(self):
        if self.error:
            if self.blocked:
                self.missing(self.error)
            raise RuntimeError(self.error)

    def fail(self, message, *, blocked=False):
        if self.closed or self.error:
            return
        self.error, self.blocked = str(message), blocked
        for click in self.clicks:
            click.stop()
        self.job.cancel('video_import остановлен')
        if self.original is not None:
            self.source.cancel_active_media_import(timeout_ms=0)
        from shiboken6 import isValid
        for dialog in reversed(self.dialogs):
            if isValid(dialog) and dialog.isVisible():
                dialog.reject()

    def recover_scene(self, error):
        self.t.set_host(self.t.selector)
        self.fail(str(error))

    def poll(self):
        if self.closed:
            return
        try:
            if self.t.cancel_requested:
                self.fail('Глава отменена')
            for probe in self.probes:
                if not probe['done']:
                    probe['done'] = bool(probe['predicate']())
                    if not probe['done'] and monotonic() >= probe['deadline']:
                        raise TimeoutError(probe['message'])
        except Exception as error:
            self.fail(str(error))

    def wait(self, predicate, message, seconds=15):
        # The worker deadline does not stop together with the scenario clock.
        probe = dict(predicate=predicate, message=message, deadline=monotonic() + seconds, done=False)
        self.probes.append(probe)
        try:
            yield self.t._wait(lambda: bool(self.error) or probe['done'], message, seconds)
            self.check()
        finally:
            self.probes.remove(probe)

    def _fixture_finished(self, result):
        if self.closed:
            return
        self.fixture_result = result
        if not result.ok:
            self.fail('Подготовка AVI: ' + str(result.error), blocked=True)

    def _import_finished(self, result):
        if self.closed:
            return
        self.import_result = result
        if not result.success:
            self.fail('Importer: ' + result.error_message, blocked=True)

    def prepare(self):
        from PySide6.QtWidgets import QApplication
        if not hasattr(self.t.context.dialog_guard, 'defer_dialog'):
            self.missing('нужна существующая отсрочка Lab для конкретного диалога')
        if (self.fm.get_frame_count() or self.widget.has_pending_media_import()
                or self.c.is_recording() or self.c.playback_controller.is_playing
                or self.source.is_stream_active or self.s.source_settings.auto_start_stream):
            self.missing('требуется свежий неактивный managed workspace')
        if self.s.source_settings.backend != 'auto':
            self.missing('данный пример проверяет выбранную политику OpenCV auto, без подмены backend')
        self.original = deepcopy(self.s.get_settings_dict())
        self.t.selector.ensure_capture_ui(show=True)
        tabs = self.t.selector.capture_tabs
        page = next((tabs.widget(i) for i in range(tabs.count()) if tabs.widget(i) is self.widget
                     or tabs.widget(i).isAncestorOf(self.widget)), None)
        if page is None:
            self.missing('не найдена Capture-вкладка')
        tabs.setCurrentWidget(page)  # Preparation before the show, not a user operation.
        self.sp = self.need(self.ui, 'source_panel')
        self.root = self.t.output / 'video-input'
        self.root.mkdir(exist_ok=False)
        self.path = self.root / 'gate.avi'
        QApplication.instance().installEventFilter(self.filter)
        self.timer.start()
        self.job.start('guided_tour.video_fixture', lambda _request, token:
                       make_video(self.path, self.t.parameters['seed'], token.checkpoint), timeout_seconds=15)
        yield from self.wait(lambda: self.fixture_result is not None and not self.job.is_running,
                             'Подготовка ролика не завершилась', 20)
        self.fixture = self.fixture_result.value
        (self.root / 'fixture.json').write_text(json.dumps(self.fixture, ensure_ascii=False, indent=2), 'utf-8')
        self.t.metadata['video_import_fixture'] = self.fixture
        self.links.append(self.source._media_import_jobs.finished.connect(self._import_finished))
        self.links.append(self.source.error_occurred.connect(lambda text: self.fail(text, blocked=True)))

    def reveal(self, widget):
        from .visibility import reveal_target
        yield from reveal_target(self.t, widget)

    def click(self, widget):
        yield from self.reveal(widget)
        yield from self.t._click_widget(widget)
        self.check()

    def visual_wait(self, predicate, message, seconds=15):
        yield self.t._wait(lambda: bool(self.error) or predicate(), message, seconds)
        self.check()

    def finish_dialog(self, button, next_host):
        from PySide6.QtCore import QObject, Qt
        # Before the Qt dialog is destroyed, remove the common card and cursor from it.
        connection = button.clicked.connect(lambda *_: self.t.set_host(next_host),
                                            Qt.ConnectionType.DirectConnection)
        try:
            yield from self.click(button)
        finally:
            QObject.disconnect(connection)

    def open_dialog(self, button, kind, parent):
        yield from self.reveal(button)
        self.expecting, self.seen = (kind, parent), None
        click = _ModalClick(self, button)
        self.clicks.append(click)
        yield from self.visual_wait(lambda: self.seen is not None, 'Не открылся ожидаемый диалог', 15)
        self.t.set_host(self.seen)
        yield self.t._settle(self.t.timing.feedback)
        return self.seen, click

    def picker_ready(self, picker):
        if picker._validation_jobs.is_running or picker._pending_validation:
            return False
        if picker.source_list.count() != 1:
            raise AssertionError('Выбран не один видеофайл')
        from PySide6.QtCore import Qt
        row = picker.source_list.item(0).data(Qt.ItemDataRole.UserRole)
        result = picker._validations.get(row)
        if result is None:
            return False
        if (not result.is_usable or (result.frame_count, result.fps, result.width, result.height)
                != (COUNT, FPS, *SIZE)):
            self.missing('Проверка видео в picker: ' + result.message)
        if [Path(p).resolve() for p in picker.selected_paths()] != [self.path.resolve()]:
            raise AssertionError('Picker проверил другой путь')
        return True

    def release_decoders(self):
        from shiboken6 import isValid
        scheduler = self.source.video_scheduler
        threads = (scheduler._video_decode_thread, scheduler._video_prefetch_decode_thread)
        scheduler.cancel(timeout_ms=1000, emit_state=False)
        yield from self.wait(lambda: not any(isValid(th) and th.isRunning() for th in threads if th is not None),
                             'Decoder не освободился перед завершением сцены', 5)

    def current_binding(self):
        specs = self.fm.get_timeline_media_source_specs()
        if len(specs) != 1 or self.fm.get_frame_count() != COUNT or not self.fm.has_video_external_source():
            raise AssertionError('Не подключён один полный video source')
        spec = specs[0]
        requests = [self.fm.video_frame_request_for_index(i) for i in range(COUNT)]
        verify_binding(spec, requests, self.path)
        if any(r['source_generation'] != self.fm.external_source_generation for r in requests):
            raise AssertionError('Frame request относится к другой generation источника')
        return dict(source=spec.to_dict(), timeline_id=self.fm.timeline_id,
                    timeline_revision=self.fm.timeline_revision, generation=self.fm.external_source_generation)

    def audit_frame(self, index):
        image = self.fm.get_cached_external_frame_image(index)
        if image is None or image.isNull():
            pixmap = self.fm.get_cached_external_frame(index)
            if pixmap is None or pixmap.isNull():
                return False
            image = pixmap.toImage()
        pixels = qrgb(image)
        if (pixels.shape != (SIZE[1], SIZE[0], 3) or marker(pixels) != index
                or pixels_hash(pixels) != self.fixture['frame_rgb_sha256'][index]):
            raise AssertionError(f'Production decoder вернул другой кадр {index + 1}')
        state = self.source.video_scheduler.get_external_frame_state(index)
        if state.get('state') != 'ready' or state.get('source_generation') != self.binding['generation']:
            raise AssertionError('Устаревший/непринятый кадр decoder')
        return True

    def canvas_matches(self, index):
        source = self.t.selector.canvas_controller.image_source
        if source is None or self.fm.get_current_frame_number() != index or not self.audit_frame(index):
            return False
        return pixels_hash(qrgb(source.image)) == self.fixture['frame_rgb_sha256'][index]

    def run(self, identity):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QFileDialog, QDialogButtonBox, QLineEdit, QSpinBox
        from screen_selector.capture.ui.media_source_picker import _MediaSourcePickerDialog
        self.check()
        self.t.set_host(self.t.selector)
        if identity == 'GT-401':
            yield self.t._settle(self.t.timing.chapter_lead)
            combo = self.need(self.sp, 'source_type_combo')
            yield from self.reveal(combo)
            yield from self.t._choose_widget(combo, 'media_files')
            picker, outer = yield from self.open_dialog(self.need(self.sp, 'browse_btn'),
                                                       _MediaSourcePickerDialog, self.sp)
            chooser, inner = yield from self.open_dialog(picker.add_files_btn, QFileDialog, picker)
            field = chooser.findChild(QLineEdit, 'fileNameEdit')
            if field is None:
                self.missing('ожидался настоящий Qt QFileDialog с fileNameEdit')
            yield from self.reveal(field)
            yield from self.t._paste_widget(field, '"' + self.path.as_posix() + '"')
            if [Path(p).resolve() for p in chooser.selectedFiles()] != [self.path.resolve()]:
                raise AssertionError('В файловом диалоге указан другой файл')
            box = chooser.findChild(QDialogButtonBox)
            if box is None:
                self.missing('у QFileDialog нет QDialogButtonBox')
            yield from self.finish_dialog(box.button(QDialogButtonBox.StandardButton.Open), picker)
            yield from self.visual_wait(lambda: inner.done, 'Не завершился выбор файла', 10)
            self.t.set_host(picker)
            yield from self.wait(lambda: self.picker_ready(picker), 'Проверка файла не завершилась', 25)
            yield from self.reveal(picker.summary_label)
            yield from self.t._point(picker.summary_label)
            yield self.t._settle(self.t.timing.result_hold)
            yield from self.finish_dialog(picker.button_box.button(QDialogButtonBox.StandardButton.Ok), self.t.selector)
            yield from self.visual_wait(lambda: outer.done, 'Менеджер источников не закрылся', 10)
            self.t.set_host(self.t.selector)
            yield from self.wait(lambda: self.import_result is not None and not self.source.is_media_update_pending
                                 and not self.source.has_active_media_import(), 'Импорт не завершился', 30)
            if not self.import_result.success or self.import_result.first_frame is None:
                raise AssertionError('Нет результата настоящего media importer')
            self.binding = self.current_binding()
            yield from self.wait(lambda: self.canvas_matches(0), 'Первый кадр не опубликован на Canvas')
            # Read-only audit through the same production decoder. Not a user seek.
            for index in range(COUNT):
                self.source.video_scheduler.request_external_thumbnail_frame(index)
                yield from self.wait(lambda i=index: self.audit_frame(i), f'Не декодирован кадр {index + 1}', 10)
            if self.current_binding() != self.binding or not self.canvas_matches(0):
                raise AssertionError('Аудит изменил источник либо показанный кадр')
            yield from self.release_decoders()
            self.t._add_evidence(import_job_id=self.import_result.job_id, **self.binding,
                                 verified_decoder_frames=COUNT, hidden_audit_read_only=True)
            label = self.need(self.sp, 'source_selection_label')
            yield from self.reveal(label)
            yield from self.t._point(label)
            yield self.t._settle(self.t.timing.result_hold)
        elif identity == 'GT-402':
            if self.current_binding() != self.binding:
                raise AssertionError('Источник изменился между сценами')
            spin = self.ui.capture_bar.findChild(QSpinBox, 'timelineFrameNumber')
            if spin is None:
                self.missing('не найден настоящий timelineFrameNumber')
            field = spin.findChild(QLineEdit)
            if field is None:
                self.missing('у timelineFrameNumber нет поля ввода')
            yield from self.reveal(field)
            yield from self.t._type_widget(field, str(EVENT + 1))
            # A click on Canvas finishes numeric input with keyboardTracking=False.
            # In a fresh setup the selection tool is active, no geometry is created.
            view = self.t.selector.active_canvas_view
            yield from self.click(view)
            yield from self.wait(lambda: self.canvas_matches(EVENT), 'Кадр события не дошёл до Canvas')
            from screen_selector.cv.timeline.frame_badge import FrameBadge
            badge = self.ui.capture_bar.findChild(FrameBadge)
            expected_time = f'00:00:{int(EVENT / FPS):02}.000'
            if badge is None or badge.timestamp_label.text() != expected_time:
                raise AssertionError('Время на шкале не соответствует частоте исходного видео')
            if self.current_binding() != self.binding or sha256(self.path.read_bytes()).hexdigest() != self.fixture['file_sha256']:
                raise AssertionError('Изменился ролик или его привязка')
            # A point next to the target; image coordinates, not screen pixels.
            yield from self.t._point_canvas(385, 170)
            from PySide6.QtCore import QPoint, QRect
            event_rect = QRect(self.t.scene.point(290, 165), self.t.scene.point(352, 244))
            self.t.overlay.avoid(event_rect.translated(view.mapTo(self.t.host, QPoint())))
            yield self.t._settle(self.t.timing.feedback)
            yield self.t._settle(self.t.timing.result_hold)
            self.t._add_evidence(selected_ordinal=EVENT, ui_frame_number=EVENT + 1,
                source_mapping=self.fm.video_frame_request_for_index(EVENT), canvas_equals_decoder=True,
                rgb_sha256=self.fixture['frame_rgb_sha256'][EVENT], file_sha256=self.fixture['file_sha256'],
                video_time_s=EVENT / FPS, timeline_timestamp=badge.timestamp_label.text(),
                time_basis=self.fixture['time_basis'], user_export=False)
            yield from self.release_decoders()
        else:
            raise ValueError('Неизвестная сцена video_import: ' + identity)
        self.check()

    def close(self):
        """Bounded cleanup of owners; completion of native calls is verified, not simulated."""
        from PySide6.QtCore import QEventLoop, QObject, QTimer
        from PySide6.QtWidgets import QApplication
        from shiboken6 import isValid
        if self.closed:
            return
        self.closed = True
        errors = []

        def attempt(label, operation):
            try:
                return operation()
            except Exception as error:
                errors.append(label + ': ' + str(error))

        self.timer.stop()
        QApplication.instance().removeEventFilter(self.filter)
        self.t.set_host(self.t.selector)
        if self.original is None:
            for connection in self.links:
                QObject.disconnect(connection)
            return  # Do not cancel someone else's work if preflight did not accept a fresh workspace.
        jobs = [self.job] + [d._validation_jobs for d in self.dialogs
                            if isValid(d) and hasattr(d, '_validation_jobs')]
        threads = [getattr(j, '_thread', None) for j in jobs]
        scheduler = self.source.video_scheduler
        threads += [scheduler._video_decode_thread, scheduler._video_prefetch_decode_thread]
        for click in self.clicks:
            click.stop()
        for dialog in reversed(self.dialogs):
            attempt('Отсрочка диалога', lambda d=dialog: self.t.context.dialog_guard.release_dialog(d))
            if isValid(dialog) and dialog.isVisible():
                attempt('Закрытие диалога', dialog.reject)
        for job in jobs:
            if isValid(job):
                attempt('Отмена job', lambda j=job: j.cancel('Учебная глава завершена'))
        attempt('Отмена импорта', lambda: self.source.cancel_active_media_import(timeout_ms=0))
        attempt('Отмена decoder', lambda: scheduler.cancel(timeout_ms=1000, emit_state=False))
        attempt('Очистка временного источника', self.widget.clear_project_timeline)
        loop, poll, deadline = QEventLoop(), QTimer(), monotonic() + 5
        poll.setInterval(25)

        def drained():
            return (not any(isValid(th) and th.isRunning() for th in threads if th is not None)
                    and not self.source.has_active_media_import())

        def check():
            if drained() or monotonic() >= deadline:
                loop.quit()

        poll.timeout.connect(check)
        poll.start()
        QTimer.singleShot(0, check)
        loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
        poll.stop()
        for connection in self.links:
            QObject.disconnect(connection)
        if not drained():
            errors.append('Владельцы не завершились за 5 секунд')
        if self.original is not None:
            attempt('Восстановление настроек', lambda: self.s.load_from_dict(self.original))
            if self.s.get_settings_dict() != self.original:
                errors.append('Настройки Capture восстановлены не полностью')
        report = dict(error=self.error, cleanup_errors=errors,
                      cancelled=bool(self.t.cancel_requested), import_workers_stopped=drained(),
                      modal_unwind_pending=any(c.busy for c in self.clicks))
        if hasattr(self, 'root'):
            (self.root / 'lifecycle.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf-8')
        self.t.metadata['video_import_cleanup'] = report
        if errors:
            self.t.context.session_tainted = True
            raise RuntimeError('; '.join(errors))
