"""Chapter on capturing a single window. --fixture starts only the material, not the capture backend."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from time import monotonic
from uuid import uuid4

SIZE = (512, 288)
MAX_SECONDS = 10.0
MAX_FRAMES = 48


def markers(token):
    data = bytes.fromhex(token)
    if len(data) != 16:
        raise ValueError('Неверная идентичность учебного окна')
    return [(40 + data[i] % 176, 40 + data[i + 4] % 176, 40 + data[i + 8] % 176)
            for i in range(4)]


def require_source(metadata, target, size):
    wanted = dict(kind='window', coordinate_space='screen_physical_px',
                  provider=target.reference.provider, source_id=target.reference.source_id,
                  window_hint=target.hint.to_dict())
    actual = metadata.get('capture_target', {})
    rect = actual.get('rect', {})
    if (any(type(value) is not int or value <= 0 for value in size)
            or metadata.get('capture_provenance') != 'native_capture_frame'
            or metadata.get('capture_scope_mode') != 'selected_window'
            or metadata.get('capture_target_error')
            or any(actual.get(k) != v for k, v in wanted.items())
            or any(k in actual for k in ('window_hwnd', 'window_process_id', 'window_title', 'window_class_name'))
            or metadata.get('device_pixel_ratio') != 1.0
            or metadata.get('capture_origin') != dict(x=rect.get('x'), y=rect.get('y'))
            or metadata.get('raw_size_px') != dict(w=size[0], h=size[1])
            or set(rect) != {'x', 'y', 'w', 'h'} or any(type(value) is not int for value in rect.values())
            or (rect.get('w'), rect.get('h')) != tuple(size)
            or any(type(actual.get(k)) is not int or actual[k] <= 0
                   for k in ('geometry_revision', 'sequence', 'captured_at_ns'))
            or metadata.get('captured_at_ns') != actual.get('captured_at_ns')):
        raise AssertionError('Записан не подтверждённый кадр выбранного учебного окна')


def matching_fixture_window(windows, fixture):
    """Only an actual catalogue row can become this owned fixture's capture claim."""
    from screph_capture.window_contracts import WindowInfo
    matches = [window for window in windows if isinstance(window, WindowInfo)
               and window.reference.provider == 'win32'
               and window.reference.native_id == fixture['hwnd']
               and window.process_id == fixture['process_id'] and window.title == fixture['title']]
    if len(matches) != 1:
        raise AssertionError('Список окон не содержит ровно одно собственное учебное окно')
    return matches[0]


def acquisition_stopped(diagnostics, session, target):
    backend = diagnostics.get('backend', {})
    acquisition = backend.get('acquisition', {})
    state = session.snapshot()
    return (backend.get('state') == 'active' and backend.get('selected') is True
            and not backend.get('capture_pending') and not backend.get('error_code')
            and not backend.get('cleanup_error_code') and state['state'] == 'active'
            and acquisition.get('users') == 0 and acquisition.get('suspend_pending') is False
            and not acquisition.get('suspend_error')
            and state['selected_reference'] == target.reference)


def restore_window_selection(session, original, owner, evidence):
    """Queue the original live claim; observe teardown ACK without native waits."""
    from PySide6.QtCore import QTimer
    reference = original['selected_reference']
    evidence.update(status='pending', error_code='', selected=reference is not None)
    epoch_changed = reference is not None and original['epoch'] != session.snapshot()['epoch']
    if epoch_changed:
        evidence.update(status='unbound', selected=session.snapshot()['selected_reference'] is not None,
                        error_code='window_epoch_changed')
        context = getattr(owner, 'context', None)
        if context is not None:
            context.session_tainted = True
        return evidence
    ticket = session.select(reference)
    deadline = monotonic() + 3.0
    timer = QTimer(owner)
    timer.setInterval(25)

    def poll():
        result = ticket.poll()
        if result is None and monotonic() < deadline:
            return
        state = session.snapshot()
        error = ('window_restore_timeout' if result is None else
                 result.error_code if not result.ok else
                 'window_selection_changed' if state['selected_reference'] != reference else '')
        if error:
            if (state['epoch'] == ticket.epoch and state['selection_revision'] == ticket.selection_revision):
                session.select(None)
            evidence.update(status='unbound', selected=session.snapshot()['selected_reference'] is not None,
                            error_code=error)
            context = getattr(owner, 'context', None)
            if context is not None:
                context.session_tainted = True
        else:
            evidence['status'] = 'restored'
        timer.stop()
        timer.deleteLater()

    timer.timeout.connect(poll)
    poll()
    if evidence['status'] == 'pending':
        timer.start()
    return evidence


def require_series(rows):
    if not 8 <= len(rows) <= MAX_FRAMES:
        raise AssertionError('Ожидалось от 8 до 48 реально записанных кадров')
    times = [datetime.fromisoformat(r['stored_at']) for r in rows]
    observed = [r['observed_monotonic'] for r in rows]
    if (any(b <= a for a, b in zip(times, times[1:]))
            or any(b <= a for a, b in zip(observed, observed[1:]))):
        raise AssertionError('Время сохранения/наблюдения кадров не возрастает')
    if (len({r['timeline_id'] for r in rows}) != 1
            or [r['index'] for r in rows] != list(range(len(rows)))
            or any(b['timeline_revision'] <= a['timeline_revision'] for a, b in zip(rows, rows[1:]))
            or any(b['native_sequence'] <= a['native_sequence'] for a, b in zip(rows, rows[1:]))):
        raise AssertionError('Нарушены идентичность серии, ordinal или ревизии')
    if len({r['sha256'] for r in rows}) < 3 or rows[0]['sha256'] == rows[1]['sha256']:
        raise AssertionError('Последовательные кадры не показали изменения рисунка')
    return dict(frames=len(rows), stored_span_s=(times[-1] - times[0]).total_seconds(),
                different_frames=len({r['sha256'] for r in rows}))


def stop_reason(now, started, paused, frames):
    if started is None:
        return ''
    if paused:
        return 'Пауза во время записи: запись остановлена; повторите главу.'
    if now - started >= MAX_SECONDS:
        return 'Превышен предел записи 10 секунд; попытка прервана.'
    if frames > MAX_FRAMES:
        return 'Превышен предел 48 кадров; попытка прервана.'
    return ''


def _write(path, value):
    temporary = path.with_suffix('.new')
    with temporary.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False)
    temporary.replace(path)


def _fixture(root, token, parent_pid, seed):
    """A separate opaque Qt window; capture is not performed here."""
    import ctypes
    from ctypes import wintypes
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtGui import QColor, QPainter
    from PySide6.QtWidgets import QApplication, QWidget

    colors = markers(token)
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    api.OpenProcess.restype = wintypes.HANDLE
    api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    api.WaitForSingleObject.restype = wintypes.DWORD
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    handles = []
    # With a venv the launcher PID and the real Python PID may differ.
    for pid in {parent_pid, os.getppid()}:
        handle = api.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE, no writing.
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        handles.append(handle)
    app = QApplication([])

    class SourceWindow(QWidget):
        def __init__(self):
            super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
            self.setWindowTitle('Screph Capture Lesson ' + token)
            self.setFixedSize(*SIZE)
            self.tick = seed % 128

        def paintEvent(self, event):
            painter = QPainter(self)
            painter.fillRect(self.rect(), QColor(24, 40, 56))
            for i, color in enumerate(colors):
                painter.fillRect(16 + i * 28, 16, 20, 20, QColor(*color))
            painter.setPen(QColor(240, 240, 240))
            painter.drawText(16, 66, 'УЧЕБНОЕ ОКНО — только синтетические данные')
            painter.drawText(16, 94, f'Изменение: {self.tick}')
            painter.fillRect(20 + self.tick % 200, 128, 60, 90, QColor(230, 170, 60))
            painter.end()

    window = SourceWindow()
    window.move(app.primaryScreen().availableGeometry().center() - window.rect().center())
    window.showMinimized()
    lifetime = monotonic() + 1800

    def tick():
        expired = monotonic() >= lifetime or (root / 'stop').exists()
        lease = root / 'recording.json'
        if lease.exists():
            expired |= monotonic() >= json.loads(lease.read_text('utf-8'))['deadline']
        if expired or any(api.WaitForSingleObject(h, 0) != 258 for h in handles):
            app.quit()
            return
        window.tick += 1
        window.update()

    timer = QTimer(window)
    timer.setInterval(80)
    timer.timeout.connect(tick)
    timer.start()
    geometry = window.geometry()
    _write(root / 'ready.json', dict(token=token, title=window.windowTitle(),
        hwnd=int(window.winId()), process_id=os.getpid(), dpr=window.devicePixelRatioF(),
        logical_geometry=[geometry.x(), geometry.y(), geometry.width(), geometry.height()]))
    try:
        return app.exec()
    finally:
        for handle in handles:
            api.CloseHandle(handle)


class ScreenCaptureChapter:
    def __init__(self, tour):
        from PySide6.QtCore import QTimer
        self.t = tour
        self.widget = tour.selector.screen_capture_widget
        self.c = self.widget.controller
        self.rec = self.c.recording_controller
        self.fm = self.c.model.frame_manager
        self.s = self.c.model.capture_settings
        self.ui = self.c.view.ui_manager
        self.links, self.rows = [], []
        self.child = self.log = self.target = self.fixture_target = None
        self.accepted_window = None
        self.original = None
        self.started = self.stopped_at = None
        self.error = ''
        self.blocked = False
        self.armed = self.finished = self.closing = self.closed = False
        self.timer = QTimer(tour)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._guard)
        # Forbid Start until a target is chosen, also during asynchronous preparation.
        self.links.append(self.rec.recording_starting.connect(self._starting))

    @staticmethod
    def missing(text):
        from ..journeys.base import PrerequisiteUnavailable
        raise PrerequisiteUnavailable('screen_capture: ' + text)

    def check(self):
        if self.error and not self.closing:
            if self.blocked:
                self.missing(self.error)
            raise RuntimeError(self.error)

    def need(self, owner, name):
        result = getattr(owner, name, None)
        if result is None:
            self.missing(f'{type(owner).__name__}.{name} отсутствует в текущем UI')
        return result

    def _ready(self):
        from screph_capture.win32_targets import get_window_info
        if self.child.poll() is not None:
            self.missing('учебное окно завершилось: см. fixture/process.log')
        path = self.root / 'ready.json'
        if not path.exists():
            return False
        if path.is_symlink() or path.stat().st_size > 4096:
            raise RuntimeError('Недопустимый ready.json')
        data = json.loads(path.read_text('utf-8'))
        window = get_window_info(data['hwnd'])
        if (data['token'] != self.token or data['title'] != 'Screph Capture Lesson ' + self.token
                or window.title != data['title'] or window.process_id != data['process_id']):
            raise RuntimeError('Не подтверждена идентичность дочернего окна')
        if not window.minimized:
            raise AssertionError('Учебное окно должно быть свёрнуто до записи')
        self.fixture_target = dict(hwnd=window.hwnd, process_id=window.process_id,
                                   class_name=window.class_name, title=window.title)
        self.ready = data
        return True

    def prepare(self):
        """Before the recorded steps: isolation and source material, not frame import."""
        from PySide6.QtCore import QRect
        from PySide6.QtWidgets import QApplication
        if os.name != 'nt' or QApplication.platformName() != 'windows':
            self.missing('необходим настоящий Windows desktop / Qt windows, не offscreen')
        if self.t.selector.width() < 1280 or self.t.selector.height() < 720:
            self.missing('нужно окно не меньше 1280×720')
        if self.rec.recording_state != 'stopped' or self.fm.get_frame_count() != 0:
            self.missing('требуется свежий пустой managed workspace')
        self.t.selector.ensure_capture_ui(show=True)
        tabs = self.t.selector.capture_tabs
        pages = [tabs.widget(i) for i in range(tabs.count())]
        page = next((p for p in pages if p is self.widget or p.isAncestorOf(self.widget)), None)
        if page is None:
            self.missing('не найдена настоящая Capture-вкладка')
        tabs.setCurrentWidget(page)
        self.source = self.need(self.ui, 'source_panel')
        self.scope = self.need(self.source, 'scope_picker')
        self.transport = self.need(self.need(self.ui, 'capture_bar'), 'transport_bar')
        for name in ('scope_combo', 'target_combo', 'refresh_button', 'cursor_checkbox'):
            self.need(self.scope, name)
        self.links.append(self.scope.window_catalogue.selection_changed.connect(self._window_selected))
        for name in ('record_button', 'record_stop_button'):
            self.need(self.transport, name)
        self.original = deepcopy(self.s.get_settings_dict())
        self.original_window_selection = self.c.window_capture_session.snapshot()
        self.original_region = self.rec.capture_region_snapshot()
        if (self.s.source_settings.source_type != 'screen'
                or self.s.source_settings.auto_start_stream
                or self.c.playback_controller.is_playing or self.widget.has_pending_media_import()):
            self.missing('требуется неактивный screen-контекст без playback/import')
        self.s.set_fps(8)  # The fixture's initial value; step GT-303 really changes it to 4.
        self.s.update_buffer_settings(size_mb=128)
        self.s.update_image_series_settings(format='png', png_compression_level=1,
                                           grayscale=False, channel='none', strip_alpha=True)
        self.s.update_export_settings(auto_save=False)
        self.s.update_user_action_logging_settings(enabled=False, provider='disabled')
        self.s.update_action_cv_consumer_settings(delegate_labeling_llm=False,
                                                auto_run_on_recording_stop=False)
        self.root = self.t.output / 'fixture'
        self.root.mkdir(exist_ok=False)
        self.token = uuid4().hex
        self.log = (self.root / 'process.log').open('wb')
        from ..runtime_commands import helper_command, packaged
        command = helper_command('screen-capture', [str(self.root), self.token,
            str(os.getpid()), str(self.t.parameters['seed'])])
        self.child = subprocess.Popen(command, stdin=subprocess.DEVNULL,
            stdout=self.log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        yield self.t._wait(self._ready, 'Учебное Qt-окно не появилось', 12)
        self.t.selector.raise_()
        self.t.selector.activateWindow()
        yield self.t._settle(self.t.timing.feedback)
        # RecordingController precondition; window pixels use the selected live claim.
        self.rec.set_capture_region(QRect(*self.ready['logical_geometry']))
        for signal, callback in ((self.rec.recording_stopped, self._stopped),
                (self.rec.frame_captured, self._frame),
                (self.rec.capture_failed, self._backend_error),
                (self.c.error_occurred, self._capture_error),
                (self.s.capture_scope_settings_changed, self._settings_guard),
                (self.s.source_settings_changed, self._settings_guard),
                (self.s.fps_changed, self._settings_guard)):
            self.links.append(signal.connect(callback))
        self.timer.start()
        self.t.metadata['screen_capture'] = dict(source_setup_not_user_operation=True,
            fixture_control=self.fixture_target, fixture_dpr=self.ready['dpr'], backend_required='win32',
            fixture_entry_kind='compiled-helper' if packaged() else 'python-module',
            fixture_script_sha256=None if packaged() else sha256(Path(__file__).read_bytes()).hexdigest(),
            max_recording_seconds=MAX_SECONDS, pause_policy='stop-and-fail-active-recording',
            timestamps='FrameManager insertion datetime; not native PTS', audio=False)

    def reveal(self, widget):
        from .visibility import reveal_target
        yield from reveal_target(self.t, widget)

    def choose(self, widget, value):
        from screph_capture.window_contracts import WindowInfo
        yield from self.reveal(widget)
        yield from self.t._choose_widget(widget, value)
        self.check()
        if not isinstance(value, WindowInfo) and widget.currentData() != value:
            raise AssertionError('UI не принял выбранное значение')

    def click(self, widget):
        yield from self.reveal(widget)
        yield from self.t._click_widget(widget)
        self.check()

    def _selection(self):
        scope = self.s.capture_scope_settings
        actual = self.scope.get_settings()
        for state in (scope, actual):
            if (state.mode != 'selected_window' or state.window_capture_cursor
                    or state.window_hint != self.target.hint):
                raise AssertionError('Не выбрано только учебное окно без курсора')
        selected = self.c.window_capture_session.snapshot()
        if (selected['state'] != 'active' or selected['selected_reference'] != self.target.reference
                or self.scope.window_catalogue.selected_window is None
                or self.scope.window_catalogue.selected_window.reference != self.target.reference):
            raise AssertionError('Общая сессия не подтверждает выбранное учебное окно')
        if (self.s.source_settings.source_type != 'screen' or self.s.recording_strategy != 'timed'
                or self.s.fps != 4 or self.s.current_mode != 'automatic'
                or self.s.user_action_logging_settings.enabled or self.s.auto_save
                or self.s.action_cv_consumer_settings.auto_run_on_recording_stop):
            raise AssertionError('Изменились разрешённые настройки записи')

    def _window_selected(self, window):
        if window is not None and self.fixture_target is not None:
            try:
                self.accepted_window = matching_fixture_window((window,), self.fixture_target)
            except AssertionError:
                pass

    def _starting(self):
        try:
            if not self.armed or self.started is not None or self.t.clock.paused or self.t.cancel_requested:
                raise RuntimeError('Start вне разрешённого шага')
            self._present_fixture(True)
            self._selection()  # Signal before prepare_capture: a foreign target is not started.
            self.started = monotonic()
            _write(self.root / 'recording.json', {'deadline': self.started + MAX_SECONDS})
        except Exception as error:
            self._abort(str(error))

    def _stopped(self):
        self.stopped_at = monotonic()
        try:
            self._present_fixture(False)
        except Exception as error:
            self._abort(str(error))

    def _present_fixture(self, visible):
        from .fixture_presentation import present_fixture
        present_fixture(self.fixture_target, visible)
        self.t.metadata['screen_capture']['fixture_minimized'] = not visible

    def _backend_error(self, message):
        if not self.closing:
            self.blocked = True
            self._abort('Windows selected_window недоступен: ' + str(message))

    def _capture_error(self, message):
        if not self.closing:
            self._abort('Capture: ' + str(message))

    def _abort(self, message):
        self.error = self.error or message
        if self.rec.recording_state != 'stopped':
            self.rec.stop_recording()  # Safety/Cancel, not a hidden successful UI Stop.

    def recover_scene(self, error):
        self._abort(str(error))
        self.t.set_host(self.t.selector)

    def _settings_guard(self, *_args):
        if self.started is not None and self.stopped_at is None:
            try:
                self._selection()
            except Exception as error:
                self._abort(str(error))

    def _guard(self):
        if self.closing or self.closed:
            return
        try:
            if self.started is not None and self.stopped_at is None:
                reason = ('Глава отменена во время записи' if self.t.cancel_requested else
                          stop_reason(monotonic(), self.started,
                                      self.t.clock.paused or self.t.pause_pending, len(self.rows)))
                if reason:
                    self._abort(reason)
            if self.child is not None and self.child.poll() is not None and not self.finished:
                self._abort('Учебное окно завершилось до окончания главы')
        except Exception as error:
            self._abort(str(error))

    def diagnostics(self):
        processor = self.rec.get_current_processor()
        return processor.get_capture_diagnostics() if processor is not None else {}

    def _frame(self, pixmap):
        from .recording import image_digest
        from PySide6.QtGui import QImage
        try:
            self._selection()
            index = self.fm.get_frame_count() - 1
            if index != len(self.rows) or index >= MAX_FRAMES:
                raise AssertionError('Пропущены кадры, FIFO eviction или превышен лимит')
            image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGB888)
            metadata = self.fm.get_frame_metadata(index)
            require_source(metadata, self.target, (image.width(), image.height()))
            for i, expected in enumerate(markers(self.token)):
                color = image.pixelColor(round((26 + i * 28) * image.width() / SIZE[0]),
                                         round(26 * image.height() / SIZE[1]))
                if max(abs(a - b) for a, b in zip(color.getRgb()[:3], expected)) > 3:
                    raise AssertionError('Пиксели не соответствуют меткам учебного окна')
            stored = self.fm.get_frame(index).toImage().convertToFormat(QImage.Format.Format_RGB888)
            if stored != image:
                raise AssertionError('Кэш кадров не соответствует захваченным пикселям')
            backend = self.diagnostics()['backend']
            if (backend['state'] != 'active' or backend['selected'] is not True
                    or backend['acquisition']['users'] != 1):
                raise AssertionError('Работает другая capture-сессия')
            self.rows.append(dict(index=index, stored_at=self.fm.get_frame_timestamp(index).isoformat(),
                observed_monotonic=monotonic(), sha256=image_digest(image),
                native_sequence=metadata['capture_target']['sequence'], source_metadata=metadata,
                timeline_id=self.fm.timeline_id, timeline_revision=self.fm.timeline_revision))
        except Exception as error:
            self._abort(str(error))

    def owner_stopped(self):
        self.check()
        return (self.rec.recording_state == 'stopped' and not self.rec._capture_timer.isActive()
                and acquisition_stopped(self.diagnostics(), self.c.window_capture_session, self.target))

    def canvas_matches(self, index):
        from PySide6.QtGui import QImage
        self.check()
        source = self.t.selector.canvas_controller.image_source
        pixmap = self.fm.get_frame(index)
        return (self.fm.get_current_frame_number() == index and source is not None and pixmap is not None
                and source.image.convertToFormat(QImage.Format.Format_RGB888)
                == pixmap.toImage().convertToFormat(QImage.Format.Format_RGB888))

    def run(self, identity):
        from PySide6.QtWidgets import QLineEdit
        self.t.set_host(self.t.selector)
        self.check()
        if identity == 'GT-301':
            yield self.t._settle(self.t.timing.chapter_lead)
            yield from self.choose(self.need(self.source, 'source_type_combo'), 'screen')
            yield from self.choose(self.need(self.source, 'recording_strategy_combo'), 'timed')
            self.t._add_evidence(source_type=self.s.source_settings.source_type,
                                 recording_strategy=self.s.recording_strategy)
        elif identity == 'GT-302':
            yield from self.choose(self.scope.scope_combo, 'selected_window')
            yield from self.click(self.scope.refresh_button)
            yield self.t._wait(lambda: not self.scope.window_catalogue.loading,
                              'Список окон не обновился', 10)
            if self.scope.window_catalogue.error:
                self.missing(self.scope.window_catalogue.error)
            combo = self.scope.target_combo
            rows = [combo.itemData(i) for i in range(combo.count())]
            try:
                self.target = matching_fixture_window(rows, self.fixture_target)
            except AssertionError as error:
                self.missing(str(error))
            yield from self.choose(combo, self.target)
            yield self.t._wait(lambda: self.c.window_capture_session.snapshot()['selected_reference'] == self.target.reference
                              and self.accepted_window is not None and self.accepted_window.reference == self.target.reference
                              and self.scope.get_settings().window_hint == self.target.hint,
                              'Общая сессия не подтвердила выбор окна', 10)
            self.target = self.accepted_window
            if self.scope.cursor_checkbox.isChecked():
                yield from self.click(self.scope.cursor_checkbox)
            self.t.metadata['screen_capture']['target'] = self.target.to_dict()
            self.t._add_evidence(selected_target=self.target.to_dict(), cursor_in_capture=False)
        elif identity == 'GT-303':
            spin = self.need(self.ui, 'fps_spinbox')
            edit = spin.findChild(QLineEdit)
            if edit is None:
                self.missing('у FPS нет видимого числового поля')
            yield from self.reveal(edit)
            yield from self.t._type_widget(edit, '4')
            # A real click moves focus and finishes numeric editing.
            # Refresh preserves the accepted claim of the shared session.
            yield from self.click(self.scope.refresh_button)
            self._selection()
            if spin.value() != 4 or self.rec._capture_timer.interval() != 250:
                raise AssertionError('FPS-поле не изменило интервал владельца на 250 мс')
            self.t._add_evidence(fps=self.s.fps, timer_interval_ms=250, user_action_logging=False, audio=False)
        elif identity == 'GT-304':
            self._selection()
            self.armed = True
            try:
                yield from self.click(self.need(self.transport, 'record_button'))
                yield self.t._wait(lambda: self._enough(), 'Capture не дал достаточное число кадров', 10)
                self.t.overlay.set_status('Кадры поступают. Останавливаем запись.')
                yield from self.click(self.need(self.transport, 'record_stop_button'))
                yield self.t._wait(self.owner_stopped, 'Захват общей сессии не освобождён', 4)
                if self.stopped_at is None or self.stopped_at - self.started > MAX_SECONDS:
                    raise AssertionError('Start → завершённый Stop превысил 10 секунд')
                yield self.t._wait(lambda: not self.fm.storage_pending,
                                   'Серия кадров не сохранилась на диск', 15)
                (self.root / 'recording.json').unlink(missing_ok=True)
                count = self.fm.get_frame_count()
                yield self.t._settle(self.t.timing.result_hold)
                if count != self.fm.get_frame_count() or count != len(self.rows):
                    raise AssertionError('После Stop продолжают поступать кадры')
                self.summary = require_series(self.rows)
                if self.s.current_mode != 'automatic' or any(
                        self.fm.get_frame_storage_state(index)['state'] != 'written'
                        for index in range(count)):
                    raise AssertionError('Автоматическое сохранение серии кадров не завершилось')
                self.summary['storage'] = 'automatic'
                self.count, self.revision = count, self.fm.timeline_revision
                yield self.t._wait(lambda: self.canvas_matches(count - 1), 'Последний кадр не дошёл до Canvas', 10)
                _write(self.root / 'capture-evidence.json', dict(target=self.target.to_dict(), frames=self.rows,
                    summary=self.summary, timeline_id=self.fm.timeline_id, revision=self.revision,
                    start_monotonic=self.started, stop_monotonic=self.stopped_at,
                    backend_after_stop=self.diagnostics()))
                self.t._add_evidence(**self.summary, backend='win32', owner_stopped=True,
                                     acquisition_after_stop=self.diagnostics()['backend']['acquisition'])
                path = self.root / 'last-frame-evidence.png'
                if not self.fm.get_frame(count - 1).save(str(path), 'PNG'):
                    raise OSError('Не сохранён служебный PNG')
                self.finished = True
                self.t._add_evidence(user_export_exercised=False, fixture_minimized=True,
                    evidence_png=str(path.relative_to(self.t.output)))
                image = self.t.scene.canvas.image_source.image
                yield from self.t._point_canvas(image.width() - 8, image.height() / 2)
            finally:
                self.armed = False
                if self.rec.recording_state != 'stopped':
                    self.rec.stop_recording()
                self._present_fixture(False)
        else:
            raise ValueError('Неизвестный шаг screen_capture')

    def _enough(self):
        self.check()
        return self.started is not None and len(self.rows) >= 8 and monotonic() - self.started >= 3.5

    def close(self):
        """Only task-owned resources; a bounded Qt loop is used only at teardown."""
        from PySide6.QtCore import QEventLoop, QObject, QTimer
        if self.closed:
            return
        self.closing = True
        self.timer.stop()
        errors = []
        stopped_diagnostics = {}
        try:
            if self.rec.recording_state != 'stopped':
                self.rec.stop_recording()
            if self.started is not None and not self.owner_stopped():
                errors.append('WGC не подтвердил остановку')
            stopped_diagnostics = self.diagnostics()
            self.c._capture_recovery.close()
        except Exception as error:
            errors.append(str(error))
        for connection in self.links:
            QObject.disconnect(connection)
        self.links.clear()
        if self.child is not None:
            from screph_capture.win32_targets import is_window
            try:
                (self.root / 'stop').touch(exist_ok=True)
            except OSError as error:
                errors.append('Не записан stop-маркер: ' + str(error))
            loop = QEventLoop()
            poll = QTimer()
            poll.setInterval(40)
            beginning = monotonic()
            forced = False

            def drain():
                nonlocal forced
                try:
                    dead = self.child.poll() is not None
                    window_gone = self.fixture_target is None or not is_window(self.fixture_target['hwnd'])
                    if dead and window_gone:
                        loop.quit()
                    elif monotonic() - beginning >= 4:
                        errors.append('Дочернее окно не завершилось за deadline')
                        loop.quit()
                    elif monotonic() - beginning >= 2 and not dead and not forced:
                        forced = True
                        self.child.kill()  # Only the task-owned child; its Python watches the parent handle.
                except Exception as error:
                    errors.append('Остановка дочернего окна: ' + str(error))
                    loop.quit()
            poll.timeout.connect(drain)
            poll.start()
            QTimer.singleShot(0, drain)
            loop.exec()
            poll.stop()
            if forced or self.child.poll() != 0:
                errors.append('Учебное окно завершено нештатно')
        if self.log is not None:
            self.log.close()
        if self.original is not None:
            try:
                self.rec.set_capture_region(self.original_region)
                self.s.load_from_dict(self.original)
                restoration = {}
                restore_window_selection(self.c.window_capture_session, self.original_window_selection,
                                         self.t, restoration)
                self.t.metadata.setdefault('screen_capture', {})['live_selection_restoration'] = restoration
                if self.s.get_settings_dict() != self.original:
                    raise AssertionError('Настройки Capture восстановлены не полностью')
            except Exception as error:
                errors.append(str(error))
        self.closed = True
        if hasattr(self, 'root') and self.root.is_dir():
            try:
                _write(self.root / 'capture-lifecycle.json', dict(
                    error=self.error, cancelled=bool(self.t.cancel_requested),
                    cleanup_errors=errors, observed_frames=self.rows,
                    start_monotonic=self.started, stop_monotonic=self.stopped_at,
                    fixture_exit_code=self.child.poll() if self.child else None,
                    native_after_stop=stopped_diagnostics))
            except Exception as error:
                errors.append('Не сохранён lifecycle report: ' + str(error))
        if 'screen_capture' in self.t.metadata:
            self.t.metadata['screen_capture']['cleanup'] = dict(
                fixture_exit_code=self.child.poll() if self.child else None,
                settings_restored=self.original is not None and self.s.get_settings_dict() == self.original,
                errors=errors, owner_diagnostics_after_stop=stopped_diagnostics)
        if errors:
            self.t.context.session_tainted = True
            raise RuntimeError('; '.join(errors))


def fixture_main(argv=None):
    import sys
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 4 or os.name != 'nt':
        raise SystemExit('Только Windows fixture, запускаемый главой screen_capture')
    return _fixture(Path(args[0]), args[1], int(args[2]), int(args[3]))


if __name__ == '__main__':
    raise SystemExit(fixture_main())
