"""A short tutorial scenario of regular Windows capture; an independent Codex variant."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from time import monotonic
from uuid import uuid4

import numpy as np
from PySide6.QtCore import QObject, QProcess, QTimer, Qt
from PySide6.QtWidgets import QLineEdit, QScrollArea

from ..journeys.base import PrerequisiteUnavailable
from .recording import image_digest, rgba_bytes
from .fixture_presentation import present_fixture
from .capture_admission import require_empty_capture
from .screen_capture import (
    acquisition_stopped, matching_fixture_window, require_source, restore_window_selection,
)


def verify_frame_source(metadata, target, size=None):
    raw = metadata.get('raw_size_px', {})
    require_source(metadata, target, size or (raw.get('w'), raw.get('h')))


class CaptureWallGuard(QObject):
    """The Qt clock is not paused together with the tour: native recording is always bounded."""
    def __init__(self, tour, capture, *, now=monotonic):
        super().__init__(tour)
        self.tour, self.capture = tour, capture
        self.now = now
        self.deadline = None
        self.error = ''
        self.auto_paused = False
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self.tick)

    def arm(self):
        self.error = ''
        self.deadline = self.now() + 20
        self.timer.start()

    def tick(self):
        if self.deadline is None:
            return
        state = self.capture.recording_controller.recording_state
        if self.now() >= self.deadline:
            self.error = 'Превышен лимит учебной записи 20 секунд; повторите главу'
            self.capture.stop_recording()
            self.disarm()
        elif self.tour.clock.paused and state == 'recording':
            self.capture.pause_recording()
            self.auto_paused = True
        elif not self.tour.clock.paused and self.auto_paused and state == 'paused':
            self.capture.resume_recording()
            self.auto_paused = False

    def disarm(self):
        self.timer.stop()
        self.deadline = None
        self.auto_paused = False


class ScreenCaptureCodexChapter:
    def __init__(self, tour):
        self.t = tour
        self.capture = None
        self.process = None
        self.guard = None
        self.settings_snapshot = None
        self.accepted_window = None
        self.closed = False
        self.presentation_links = []
        self.error = ''
        self.blocked = False

    def recover_scene(self, error):
        self.error = str(error)
        self.blocked = isinstance(error, PrerequisiteUnavailable)
        self.t.set_host(self.t.selector)
        if self.guard is not None:
            self.guard.disarm()
        if self.capture is not None and self.capture.recording_controller.recording_state != 'stopped':
            self.capture.stop_recording()

    def prepare(self):
        if sys.platform != 'win32':
            raise PrerequisiteUnavailable('Глава требует реальный Windows capture')
        widget = self.t.selector.screen_capture_widget
        capture = widget.controller
        # A rejection leaves capture=None so close() cannot clear that owner.
        require_empty_capture(widget)
        self.t.selector.ensure_capture_ui(show=True)
        self.t.selector.capture_tabs.setCurrentWidget(widget)
        self.capture = capture
        self.ui = self.capture.view.ui_manager
        self.source = self.ui.source_panel
        self.scope = self.source.scope_picker
        self.transport = self.ui.capture_bar.transport_bar
        self.settings = self.capture.model.capture_settings
        self.settings_snapshot = deepcopy(self.settings.get_settings_dict())
        self.original_window_selection = self.capture.window_capture_session.snapshot()
        yield self.t._settle(self.t.timing.feedback)
        viewport = self.t.scene.view.parentWidget()
        dpr = self.t.selector.devicePixelRatioF()
        self.t.scene.view.set_scale_factor(min(1.0, (viewport.width()-30)/(480*dpr),
                                              (viewport.height()-30)/(280*dpr)))
        self.title = 'Screph Tour Target ' + uuid4().hex[:8]
        self.target_receipt = self.t.output/'capture-target-ready.json'
        self.target_stop_file = self.t.output/'capture-target-stop'
        self.process = QProcess(self.t)
        self.process.setWorkingDirectory(str(Path(__file__).resolve().parents[2]))
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        from ..runtime_commands import helper_command
        command = helper_command('capture-target', [
            '--title', self.title, '--receipt', str(self.target_receipt), '--stop-file', str(self.target_stop_file),
            '--max-lifetime-seconds', str(600 + len(self.t.steps)*self.t.parameters['max_pause_seconds'])])
        self.process.start(command[0], command[1:])
        yield self.t._wait(lambda: self.process.state() == QProcess.ProcessState.Running,
                          'Не запустилось собственное окно захвата', 10)
        yield self.t._wait(self.target_receipt.is_file, 'Учебный процесс не подтвердил запуск окна', 10)
        receipt = json.loads(self.target_receipt.read_text(encoding='utf-8'))
        launcher_pid = int(self.process.processId())
        if (receipt['title'] != self.title or receipt['qt_platform'] != 'windows'
                or launcher_pid not in (receipt['process_id'], receipt['parent_process_id'])):
            raise RuntimeError('Учебное окно не принадлежит запущенному Windows-процессу')
        self.fixture_pid = receipt['process_id']
        self.guard = CaptureWallGuard(self.t, self.capture)
        from screph_capture.win32_targets import get_window_info
        fixture = get_window_info(receipt['hwnd'])
        if fixture.title != self.title or fixture.process_id != self.fixture_pid:
            raise AssertionError('Учебное окно не принадлежит собственному процессу')
        if not fixture.minimized:
            raise AssertionError('Учебное окно должно быть свёрнуто до записи')
        self.fixture_target = dict(hwnd=fixture.hwnd, title=fixture.title, process_id=fixture.process_id)
        rec = self.capture.recording_controller
        self.presentation_links = [rec.recording_starting.connect(self._fixture_starting),
                                   rec.recording_stopped.connect(self._fixture_stopped),
                                   self.scope.window_catalogue.selection_changed.connect(self._window_selected)]
        self.t.selector.raise_()
        self.t.set_host(self.t.selector)
        self.t.metadata['capture_codex_fixture'] = dict(title=self.title, process_id=self.fixture_pid,
            external_process=True, setup_not_user_operation=True, max_recording_wall_seconds=20)

    def _fixture_starting(self):
        try:
            self.check_target()
            present_fixture(self.fixture_target, True)
        except Exception as error:
            self.guard.error = str(error)
            self.capture.stop_recording()

    def _fixture_stopped(self):
        try:
            present_fixture(self.fixture_target, False)
        except Exception as error:
            self.guard.error = str(error)

    def reveal(self, widget):
        from .visibility import reveal_target
        yield from reveal_target(self.t, widget)

    def choose(self, widget, value):
        yield from self.reveal(widget)
        yield from self.t._choose_widget(widget, value)

    def click(self, widget):
        yield from self.reveal(widget)
        yield from self.t._click_widget(widget)

    def check_target(self):
        scope = self.settings.capture_scope_settings
        state = self.capture.window_capture_session.snapshot()
        selected = self.scope.window_catalogue.selected_window
        if (scope.mode != 'selected_window' or scope.window_hint != self.target.hint
                or state['state'] != 'active' or state['selected_reference'] != self.target.reference
                or selected is None or selected.reference != self.target.reference):
            raise AssertionError('Настройки больше не указывают на собственное окно')
        if self.process.state() != QProcess.ProcessState.Running:
            raise RuntimeError('Учебное окно завершилось раньше Capture')

    def _window_selected(self, window):
        if window is not None:
            try:
                self.accepted_window = matching_fixture_window((window,), self.fixture_target)
            except AssertionError:
                pass

    def check_frames(self):
        model = self.capture.model
        count = model.get_frame_count()
        if count < 8 or count > 100:
            raise AssertionError(f'Неожиданное число кадров: {count}')
        timestamps, hashes, sequences = [], [], []
        for i in range(count):
            stored = model.frame_manager.get_frame_storage_state(i)
            if stored['state'] != 'written' or not Path(stored['path']).is_file():
                raise AssertionError('Кадр не сохранён в автоматическую серию изображений')
            stamp = model.frame_manager.get_frame_timestamp(i)
            if stamp is None:
                raise AssertionError('У записанного кадра нет времени')
            timestamps.append(stamp)
            pixmap = model.get_frame(i)
            if pixmap is None or pixmap.isNull():
                raise AssertionError('Записанный кадр не декодируется')
            frame = pixmap.toImage()
            metadata = model.frame_manager.get_frame_metadata(i)
            verify_frame_source(metadata, self.target, (frame.width(), frame.height()))
            sequences.append(metadata['capture_target']['sequence'])
            pixels = np.frombuffer(rgba_bytes(frame), np.uint8).reshape(-1, 4)[:, :3].astype(int)
            for color in ((240, 40, 180), (30, 220, 180)):
                if np.count_nonzero(np.max(np.abs(pixels - color), axis=1) < 20) < 100:
                    raise AssertionError('В кадре отсутствует цветовая метка собственного окна')
            hashes.append(image_digest(frame))
        if (any(a >= b for a, b in zip(timestamps, timestamps[1:]))
                or any(a >= b for a, b in zip(sequences, sequences[1:])) or len(set(hashes)) < 3):
            raise AssertionError('Запись не содержит последовательность меняющихся кадров')
        self.frame_count = count
        self.frame_hashes = hashes
        self.timeline_identity = (model.frame_manager.timeline_id, model.frame_manager.timeline_revision)
        self.t._add_evidence(frame_count=count, distinct_frames=len(set(hashes)),
            first_timestamp=timestamps[0].isoformat(), last_timestamp=timestamps[-1].isoformat(),
            target=self.target.to_dict(), backend=self.acquisition_backend,
            capture_source='real_native_window', storage='automatic',
            stored_frames=count, stopped_by_visible_button=True)

    def current_canvas_matches(self, index):
        model = self.capture.model
        source = self.t.scene.canvas.image_source
        if source is None or model.get_current_frame_number() != index:
            return False
        manager = model.frame_manager
        return ((manager.timeline_id, manager.timeline_revision) == self.timeline_identity
                and image_digest(source.image) == self.frame_hashes[index])

    def present_canvas(self):
        image = self.t.scene.canvas.image_source.image
        yield from self.t._point_canvas(image.width()-8, image.height()/2)

    def owner_stopped(self):
        processor = self.capture.recording_controller.get_current_processor()
        return (self.capture.recording_controller.recording_state == 'stopped'
                and not self.capture.recording_controller._capture_timer.isActive()
                and acquisition_stopped(processor.get_capture_diagnostics(),
                                        self.capture.window_capture_session, self.target))

    def run(self, identity):
        if self.error:
            if self.blocked:
                raise PrerequisiteUnavailable(self.error)
            raise RuntimeError(self.error)
        if identity == 'GT-401':
            yield from self.choose(self.source.source_type_combo, 'screen')
            yield from self.choose(self.source.recording_strategy_combo, 'timed')
            if (self.settings.source_settings.source_type != 'screen'
                    or self.settings.recording_strategy != 'timed' or self.settings.current_mode != 'automatic'):
                raise AssertionError('Панель не применила экранный источник и запись по таймеру')
        elif identity == 'GT-402':
            yield from self.choose(self.scope.scope_combo, 'selected_window')
            yield from self.click(self.scope.refresh_button)
            yield self.t._wait(lambda: not self.scope.window_catalogue.loading,
                              'Список окон не обновился', 10)
            if self.scope.window_catalogue.error:
                raise PrerequisiteUnavailable(self.scope.window_catalogue.error)
            combo = self.scope.target_combo
            try:
                self.target = matching_fixture_window(
                    [combo.itemData(i) for i in range(combo.count())], self.fixture_target)
            except AssertionError as error:
                raise PrerequisiteUnavailable(str(error)) from error
            yield from self.choose(combo, self.target)
            yield self.t._wait(lambda: self.capture.window_capture_session.snapshot()['selected_reference'] == self.target.reference
                              and self.accepted_window is not None and self.accepted_window.reference == self.target.reference
                              and self.scope.get_settings().window_hint == self.target.hint,
                              'Общая сессия не подтвердила выбор окна', 10)
            self.target = self.accepted_window
            if self.scope.cursor_checkbox.isChecked():
                yield from self.click(self.scope.cursor_checkbox)
            self.check_target()
            if self.settings.capture_scope_settings.window_capture_cursor:
                raise AssertionError('Захват указателя мыши не выключен')
            self.t._add_evidence(target=self.target.to_dict(), cursor=False)
        elif identity == 'GT-403':
            spin = self.ui.fps_spinbox
            yield from self.reveal(spin)
            yield from self.t._type_widget(spin.findChild(QLineEdit), '4')
            if self.settings.fps != 4 or spin.value() != 4:
                raise AssertionError('Поле FPS не применило частоту 4')
            self.check_target()
        elif identity == 'GT-404':
            self.check_target()
            self.guard.arm()
            try:
                yield from self.click(self.transport.record_button)
                yield self.t._wait(lambda: self.capture.recording_controller.recording_state == 'recording'
                                  or bool(self.guard.error), 'Windows capture не начал запись', 12)
                if self.guard.error:
                    raise RuntimeError(self.guard.error)
                self.acquisition_backend = self.capture.recording_controller.capture_backend_id
                yield self.t._settle(3)
                yield from self.click(self.transport.record_stop_button)
                yield self.t._wait(self.owner_stopped, 'Захват общей сессии не освобождён', 10)
                if self.guard.error:
                    raise RuntimeError(self.guard.error)
            finally:
                self.guard.disarm()
                if self.capture.recording_controller.recording_state != 'stopped':
                    self.capture.stop_recording()
                present_fixture(self.fixture_target, False)
            yield self.t._wait(lambda: not self.capture.model.frame_manager.storage_pending,
                              'Серия кадров не сохранилась на диск', 15)
            self.check_frames()
            yield self.t._wait(lambda: self.current_canvas_matches(self.frame_count-1),
                              'После остановки Canvas не получил последний кадр', 15)
            self.t._add_evidence(fixture_minimized=True, acquisition_after_stop=
                self.capture.recording_controller.get_current_processor().get_capture_diagnostics()['backend']['acquisition'])
            yield from self.present_canvas()
        else:
            raise ValueError('Неизвестный шаг capture_codex: ' + identity)

    def close(self):
        if self.closed:
            return
        self.closed = True
        errors = []
        if self.guard is not None:
            self.guard.disarm()
        if self.capture is not None:
            try:
                self.t.selector.screen_capture_widget.clear_project_timeline()
                self.capture._capture_recovery.close()
                if self.capture.recording_controller.recording_state != 'stopped':
                    raise RuntimeError('Capture owner не остановлен')
            except Exception as exc:
                errors.append(str(exc))
        for connection in self.presentation_links:
            QObject.disconnect(connection)
        self.presentation_links.clear()
        if self.process is not None:
            if self.process.state() != QProcess.ProcessState.NotRunning:
                self.target_stop_file.touch()
                if not self.process.waitForFinished(2000):
                    self.process.kill()
                    self.process.waitForFinished(1000)
                    errors.append('Fixture не закрылся штатно; остановлен принадлежащий главе процесс')
            log = bytes(self.process.readAllStandardOutput()).decode('utf-8', errors='replace')
            (self.t.output/'capture-target.log').write_text(log, encoding='utf-8')
        if self.settings_snapshot is not None:
            self.settings.load_from_dict(self.settings_snapshot)
            restoration = {}
            restore_window_selection(self.capture.window_capture_session, self.original_window_selection,
                                     self.t, restoration)
            self.t.metadata.setdefault('capture_codex_fixture', {})['live_selection_restoration'] = restoration
        if errors:
            raise RuntimeError('; '.join(errors))
