"""Application-owned playback in a working window or an isolated teaching session."""
import logging
from pathlib import Path
import sys

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal
from ui_common.application_shutdown import application_shutdown_barrier

from utils.app_paths import get_project_root
from .controller import LaunchSettings, TestLabController
from .verification_log import temporary_session_root
from .demonstrations import DEMONSTRATIONS, demo_plan
from .model_preferences import ModelLimitsPreferences
from .demonstration_preferences import DemonstrationPreferences
from .launch_notice import LaunchNotice, LaunchNoticeEntry
from .launch_notice_preferences import LaunchNoticePreferences
from .playback_policy import live_application, playback_routes, route_groups
from .live_playback import LivePlaybackController

logger = logging.getLogger(__name__)


class DemonstrationPlayback(QObject):
    state_changed = Signal(bool, str)

    def __init__(self, parent=None, *, preferences=None, notice_preferences=None,
                 notice_factory=LaunchNotice, application_provider=live_application, script_store=None):
        super().__init__(parent)
        self.preferences = preferences or ModelLimitsPreferences()
        self.notice_preferences = notice_preferences or LaunchNoticePreferences()
        self.notice_factory = notice_factory
        self.application_provider = application_provider
        self.controller = None
        self.busy = False
        self.message = ''
        self._closing = False
        self._stopped = False
        self._error_message = ''
        self.report = None
        self.report_path = ''
        self._notice = None
        self._groups = []
        self._ordered = ()
        self._reports = []
        self._group_report = None
        from .demo_authoring import ScriptStore
        self.script_store = script_store if script_store is not None else ScriptStore()
        self._script_documents = {}
        from .narration_preparation import NarrationPreparation
        self._narration_preparation = NarrationPreparation(self)
        self._narration_preparation.progress.connect(self._narration_progress)
        self._narration_preparation.finished.connect(self._narration_prepared)
        application_shutdown_barrier().watch_tasks(self, self.active_task_descriptions,
                                                 window=self._playback_window)

    def _playback_window(self):
        application = getattr(self, '_application', None)
        return getattr(application, 'main_window', None)

    def active_task_descriptions(self) -> list[str]:
        if self.busy or self._narration_preparation.busy:
            return [self.tr('Демонстрации будут остановлены; приложение дождётся завершения учебной сессии.')]
        return []

    def _shutdown_complete(self) -> bool:
        controller = self.controller
        return (not self.busy and not self._narration_preparation.busy
                and (controller is None or not controller.session.is_process_running))

    def _state(self, message):
        self.message = message
        self.state_changed.emit(self.busy, message)

    def start(self, ids, settings_manager):
        if self.busy or self._narration_preparation.busy:
            return
        selected = set(ids)
        ordered = tuple(d.scenario_id for d in DEMONSTRATIONS if d.scenario_id in selected)
        if not ordered or selected != set(ordered):
            self._state(self.tr('Выберите демонстрации из списка.'))
            return
        self._closing = self._stopped = False
        self._error_message = ''
        self.report = None
        self.report_path = ''
        self._reports = []
        self._ordered = ordered
        self._settings_manager = settings_manager
        self._application = self.application_provider()
        manager = getattr(getattr(self._application, "main_window", None), "translation_manager", None)
        from .narration_locales import current_narration_locale, speech_locale_for_ui
        self._narration_locale = (speech_locale_for_ui(manager.current_language) if manager is not None
                                  else current_narration_locale())
        self.busy = True
        application_shutdown_barrier().retain(self, request_stop=self.close,
                                             is_stopped=self._shutdown_complete)
        try:
            presentation_preferences = DemonstrationPreferences(settings_manager)
            self._character_enabled = presentation_preferences.character_enabled()
            self._jokes_enabled = presentation_preferences.jokes_enabled()
            from .demo_authoring import validate_script
            self._script_documents = {}
            for identity in ordered:
                document = validate_script(self.script_store.load(identity))
                if document["scenes"]:
                    self._script_documents[identity] = document
            from .runtime_commands import script_python
            from .journeys.base import PrerequisiteUnavailable
            runtime = ''
            try:
                runtime = str(script_python(settings_manager, sys.executable))
            except PrerequisiteUnavailable:
                # Basic playback does not need a separate Python runtime.
                if 'demo.project-code' in selected:
                    raise
            self._runtime = runtime
            self._session_root = temporary_session_root(get_project_root()) / 'demonstrations'
            routes = playback_routes(ordered, self._application)
            self._groups = list(route_groups(routes))
            self._group_index = 0
            self._routes = routes
            narration_enabled = any(d.narration_enabled for d in DEMONSTRATIONS
                                    if d.scenario_id in selected)
            if narration_enabled:
                self._state(self.tr('Подготавливаем озвучку демонстраций…'))
                narrated_ids = tuple(d.scenario_id for d in DEMONSTRATIONS
                                     if d.scenario_id in selected and d.narration_enabled)
                preparation_options = {"include_launch_notice": self.notice_preferences.should_show(),
                                       "locale": self._narration_locale}
                if self._jokes_enabled:
                    preparation_options["jokes_enabled"] = True
                if self._script_documents:
                    preparation_options["script_documents"] = self._script_documents
                self._narration_preparation.start(narrated_ids, **preparation_options)
            else:
                self._explain_launch(narration_enabled=False)
        except Exception as error:
            logger.exception('Demonstration startup failed')
            self._error(f'{type(error).__name__}: {error}' if str(error) else type(error).__name__)
            self._finished(-1)

    def _narration_progress(self, completed, total):
        if self.busy and not self._stopped:
            self._state(self.tr('Подготавливаем озвучку: {completed} из {total}…').format(
                completed=completed, total=total))

    def _narration_prepared(self, result):
        if not self.busy:
            return
        if self._stopped:
            self._finished(0)
            return
        if not result.ok:
            self._error(result.error.message)
            self._finished(-1)
            return
        self._explain_launch()

    def _explain_launch(self, *, narration_enabled=True):
        """Explain the host and launch when the notice allows proceeding."""
        try:
            if self.notice_preferences.should_show():
                definitions = {d.scenario_id: d for d in DEMONSTRATIONS}
                entries = [LaunchNoticeEntry(
                    QCoreApplication.translate('ApplicationTestLabCatalog', definitions[r.scenario_id].title),
                    r.mode, r.reason) for r in self._routes]
                notice_options = {'parent': getattr(self._application, 'main_window', None)}
                notice_options['narration_locale'] = self._narration_locale
                if not narration_enabled:
                    notice_options['narration_enabled'] = False
                notice = self.notice_factory(entries, **notice_options)
                self._notice = notice
                notice.proceed_requested.connect(self._notice_proceeded)
                notice.cancel_requested.connect(self.stop)
                self._state(self.tr('Объясняем, где пройдёт демонстрация…'))
                notice.open()
                self.notice_preferences.record_shown()
            else:
                self._start_next_group()
        except Exception as error:
            logger.exception('Demonstration startup failed')
            self._error(f'{type(error).__name__}: {error}' if str(error) else type(error).__name__)
            if self.controller is not None and self.controller.session.is_process_running:
                self.stop()
            else:
                self._finished(-1)

    def _notice_proceeded(self):
        if self.sender() is not None and self.sender() is not self._notice:
            return
        notice, self._notice = self._notice, None
        if notice is not None:
            notice.deleteLater()
        if self.busy and not self._stopped:
            QTimer.singleShot(0, self._start_next_group)

    def _start_next_group(self):
        if not self.busy or self._stopped:
            return
        if not self._groups:
            self._finished(0)
            return
        try:
            group = self._groups.pop(0)
            mode = group[0].mode
            ids = tuple(route.scenario_id for route in group)
            if mode == 'current':
                # Do not silently open a new process after announcing a borrowed window.
                current = playback_routes(ids, self._application)
                if any(route.mode != 'current' for route in current):
                    raise RuntimeError(current[0].reason)
            self._group_index += 1
            session_root = self._session_root / str(self._group_index)
            if mode == 'current':
                controller = LivePlaybackController(self._application, session_root=session_root, parent=self)
            else:
                settings = LaunchSettings(get_project_root(), session_root / 'config', session_root / 'workspace',
                                          python_executable=Path(self._runtime or sys.executable))
                controller = TestLabController(settings, session_root=session_root, parent=self)
            self.controller = controller
            self._group_report = None
            self._closing = False
            controller.event_received.connect(self._event)
            controller.report_saved.connect(self._report)
            controller.error_received.connect(self._controller_error)
            controller.process_finished.connect(self._group_finished)
            self._state(self.tr('Запускаем демонстрацию в текущем окне…') if mode == 'current'
                        else self.tr('Открываем учебное окно…'))
            controller.run(demo_plan(ids, {'record_video': False, 'narration_locale': self._narration_locale,
                                          'character_enabled': self._character_enabled,
                                          'jokes_enabled': self._jokes_enabled},
                                     model_limits=self.preferences.load(), script_runtime_path=self._runtime,
                                     script_documents=self._script_documents))
        except Exception as error:
            logger.exception('Demonstration group startup failed')
            self._error(f'{type(error).__name__}: {error}' if str(error) else type(error).__name__)
            if self.controller is not None and self.controller.session.is_process_running:
                self.stop()
            else:
                self._finished(-1)

    def _event(self, event):
        if self.sender() is not None and self.sender() is not self.controller:
            return
        if event.get('event') == 'scenario_started':
            scenario_id = event.get('scenario_id')
            definition = next((d for d in DEMONSTRATIONS if d.scenario_id == scenario_id), None)
            if definition and not self._stopped:
                ids = self._ordered
                title = QCoreApplication.translate('ApplicationTestLabCatalog', definition.title)
                self._state(self.tr('{index} из {total}: {title}').format(
                    index=ids.index(scenario_id) + 1, total=len(ids), title=title))
        if event.get('event') == 'model_usage':
            self._save_limits(event.get('usage') or {})

    def _save_limits(self, usage):
        if any(item.get('action') == 'continue' for item in usage.get('reviews', ()) if isinstance(item, dict)):
            from .model_budget import ModelLimits
            try:
                self.preferences.save(ModelLimits.from_document(usage.get('limits') or {}))
            except Exception as error:
                self._error(str(error))

    def _report(self, report, path):
        if self.sender() is not None and self.sender() is not self.controller:
            return
        self._group_report = report
        self.report, self.report_path = report, path
        self._reports.append({'report': report, 'path': path,
                              'scenario_ids': list(self.controller.plan.scenario_ids)})
        self._save_limits(report.get('model_usage') or {})
        if not self._closing:
            self._closing = True
            # Let report delivery finish before stopping its owning process.
            current = self.controller
            QTimer.singleShot(0, lambda: self._shutdown_if_current(current))

    def _shutdown_if_current(self, controller):
        if controller is not None and controller is self.controller:
            controller.shutdown()

    def _shutdown(self):
        if self.controller is not None:
            self.controller.shutdown()

    def stop(self):
        if self.busy and not self._stopped:
            self._stopped = self._closing = True
            self._groups.clear()
            self._state(self.tr('Останавливаем демонстрации…'))
            if self._narration_preparation.busy:
                self._narration_preparation.cancel()
                return
            if self._notice is not None:
                notice, self._notice = self._notice, None
                notice.reject()
                notice.deleteLater()
            if self.controller is not None:
                self._shutdown()
            else:
                self._finished(0)

    def _error(self, message):
        self._error_message = str(message)
        self._state(self.tr('Ошибка демонстрации: {message}').format(message=message))

    def _controller_error(self, message):
        if self.sender() is self.controller:
            self._error(message)

    def _group_finished(self, exit_code):
        if self.sender() is not None and self.sender() is not self.controller:
            return
        if self.controller is not None:
            self.controller.deleteLater()
            self.controller = None
        if (exit_code == 0 and not self._stopped and not self._error_message
                and self._can_continue_group() and self._groups):
            QTimer.singleShot(0, self._start_next_group)
        else:
            self._finished(exit_code)

    def _can_continue_group(self):
        report = self._group_report
        if (not report or report.get('requires_restart') or report.get('skipped')
                or report.get('model_shutdown_error') or (report.get('model_usage') or {}).get('stopped')):
            return False
        if report.get('status') == 'passed':
            return True
        results = report.get('results') or []
        return report.get('status') == 'failed' and bool(results) and all(
            result.get('status') == 'passed' or (
                result.get('status') == 'failed'
                and (result.get('evidence') or {}).get('demonstration_completed_with_errors') is True)
            for result in results)

    def _finished(self, exit_code):
        self.busy = False
        self._groups.clear()
        if self._notice is not None:
            notice, self._notice = self._notice, None
            notice.reject()
            notice.deleteLater()
        if self.controller is not None:
            self.controller.deleteLater()
            self.controller = None
        if len(self._reports) > 1:
            complete = (not self._error_message and exit_code == 0
                        and all(item['report'].get('status') == 'passed' for item in self._reports)
                        and sum(len(item['scenario_ids']) for item in self._reports) == len(self._ordered))
            self.report = {
                'format': 'screph.demonstration-playback.v1',
                'status': 'cancelled' if self._stopped else 'passed' if complete else 'failed',
                'scenario_ids': list(self._ordered), 'batches': self._reports,
            }
            from .reports import write_document
            path = self._session_root / 'report.json'
            try:
                write_document(path, self.report)
                self.report_path = str(path)
            except Exception as error:
                self._error(str(error))
        if self._error_message:
            self._error(self._error_message)
        elif self._stopped:
            self._state(self.tr('Демонстрации остановлены.'))
        elif exit_code == 0 and self.report and self.report.get('status') == 'passed':
            self._state(self.tr('Демонстрации завершены.'))
        else:
            self._state(self.tr('Не все демонстрации завершены успешно. Отчёт: {path}').format(path=self.report_path))

        application_shutdown_barrier().forget(self)

    def close(self):
        """Request graceful cancellation while controller timers still run."""
        self.stop()
        if not self.busy and self.controller is not None:
            self.controller.shutdown()


def demonstration_playback():
    app = QCoreApplication.instance()
    player = getattr(app, '_demonstration_playback', None)
    if player is None:
        player = DemonstrationPlayback(app)
        app._demonstration_playback = player
        app.aboutToQuit.connect(player.close)
    return player
