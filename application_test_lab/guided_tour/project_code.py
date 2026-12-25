"""Continue a copy of the saved Canvas demo in the real Screph Code composer."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractItemView, QApplication
from shiboken6 import isValid

from ..journeys.base import PrerequisiteUnavailable
from .io_utils import digest
from .project_code_evidence import inspect_delivery, prepare_code_task, verify_outputs, verify_unchanged
from .visibility import reveal_item, input_point


class _TreeTarget:
    def __init__(self, view, path):
        self.widget, self.view, self.path = view.viewport(), view, str(path)

    def rect(self):
        # QFileSystemModel loads and sorts folders asynchronously. Resolve the
        # path for every animation frame instead of retaining a transient row.
        return self.view.visualRect(self.view.model().index(self.path))

    def mapTo(self, widget, point):
        return self.widget.mapTo(widget, point)


class ProjectCodeChapter:
    def __init__(self, tour):
        self.t = tour
        self.window = None
        self.workers = []
        self.components_before = None

    def open(self):
        from ide_interaction.codegen.editor_host.monaco_widget import inspect_monaco_widget_prerequisites
        from ide_interaction.codegen.gui.codegen_window import CodegenWindow
        from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file

        t = self.t
        if any(isinstance(w, CodegenWindow) for w in QApplication.topLevelWidgets()):
            raise PrerequisiteUnavailable('Перед демонстрацией закройте другое окно Screph Code')
        if not inspect_monaco_widget_prerequisites().ready_for_runtime:
            raise PrerequisiteUnavailable('Для демонстрации нужен готовый редактор Monaco')
        from .saved_project import copy_snapshot, select_snapshot
        self.source_manifest = select_snapshot(t.context.workspace_root, t.parameters['saved_project_path'])
        self.descriptor, self.snapshot = copy_snapshot(
            self.source_manifest, t.output / 'projects/canvas_tutorial')
        t.cv_records = deepcopy(self.snapshot['cv_records'])
        self.delivery = inspect_delivery(self.descriptor, t.cv_records)
        self.root = self.delivery['root']
        self.task_path, self.hashes = prepare_code_task(self.delivery)
        self.entry = self.root / 'main.py'
        if self.entry.exists():
            raise AssertionError('До запуска агента программа уже существует')
        self.window = open_codegen_workspace_file(
            self.root, self.descriptor, project_json=self.descriptor,
            settings_manager=t.selector.settings_manager)
        self.widget = self.window.codegen_widget
        self.window.showMaximized()
        t.set_host(self.window)
        yield t._wait(self.window.isMaximized, 'Screph Code не развернулся на весь экран', 10)
        yield t._settle(t.timing.feedback)
        available = self.window.screen().availableGeometry()
        if not available.contains(self.window.geometry()):
            raise AssertionError('Часть окна Screph Code находится за границами экрана')
        editor = self.widget.editor_session_controller
        yield t._wait(lambda: editor.host.bridge.is_ready and editor.host.bridge.applied_configuration,
                      'Редактор Monaco не готов', 45)
        yield t._wait(lambda: editor.is_bound_to_path(self.descriptor), 'Открыт другой проект', 20)
        if Path(self.widget._output_dir).resolve() != self.root:
            raise AssertionError('Screph Code открыл другой workspace')
        yield t._settle(t.timing.result_hold)
        t._add_evidence(project=str(self.descriptor), canonical=str(self.delivery['canonical']),
                        same_canvas_project=True, saved_project_manifest=str(self.source_manifest),
                        source_manifest_sha256=digest(self.source_manifest.read_bytes()),
                        source_provenance=self.snapshot['provenance'], workspace=str(self.root), copied_input_sha256={
                            name: sha for name, sha in self.hashes.items() if name.startswith('test-images/')})

    def show_file(self, path):
        """Open by a paced real Explorer double-click, including ancestor scrolling."""
        t, explorer = self.t, self.widget.file_explorer
        view, model = explorer._view, explorer._model
        path = Path(path).resolve(strict=True)
        if not path.is_relative_to(self.root):
            raise AssertionError('Показываемый файл вне проекта')
        yield t._wait(lambda: model.index(str(path)).isValid(), 'Проводник не нашёл файл проекта')
        ancestors, parent = [], path.parent
        while parent != self.root:
            ancestors.append(parent)
            parent = parent.parent
        for parent in reversed(ancestors):
            view.expand(model.index(str(parent)))
            yield t._settle(.1)
            yield t._wait(lambda: view.state() == QAbstractItemView.State.NoState,
                          'Проводник не закончил раскрытие папки', 5)
        yield t._wait(lambda: not view.visualRect(model.index(str(path))).isEmpty(),
                      'Проводник ещё не раскрыл папку файла', 15)
        yield from reveal_item(t, view, lambda: model.index(str(path)))
        target = _TreeTarget(view, path)
        yield from t._point(target)
        t.cursor.click_pulse()
        point = input_point(target, t.host)
        # QTest.mouseDClick sends only the double-click event; QAbstractItemView
        # requires the preceding press/release on the same index to activate it.
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseDClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
        yield t._wait(lambda: self.widget.editor_session_controller.is_bound_to_path(path),
                      'Редактор не открыл ' + path.name, 20)
        yield t._settle(t.timing.result_hold)
        t._add_evidence(opened_in_editor=str(path.relative_to(self.root)), sha256=digest(path.read_bytes()))

    def rules(self):
        yield from self.show_file(self.root / 'AGENT_INSTRUCTIONS.md')

    def project_json(self):
        yield from self.show_file(self.descriptor)

    def canonical_data(self):
        yield from self.show_file(self.delivery['canonical'])

    def cv_files(self):
        yield from self.show_file(self.root / 'CV_METHODS.md')

    def saved_result(self):
        yield from self.show_file(self.delivery['result_manifest'])

    def delivery_index(self):
        yield from self.show_file(self.root / 'cv_delivery.json')

    def processing_source(self):
        yield from self.show_file(self.root / self.delivery['modules']['template'])

    def task_file(self):
        yield from self.show_file(self.task_path)

    def _return_to_code_window(self):
        """Restore the real editor after an asynchronous agent turn changes Qt focus."""
        window = self.window
        if window is None or not isValid(window) or not window.isVisible():
            raise RuntimeError('Окно Screph Code закрылось во время демонстрации')

        def editor_is_current():
            active = QApplication.activeModalWidget() or QApplication.activeWindow()
            # The observation owner captures the expected host when Qt has no
            # active managed window; another active window must be corrected.
            return window.isVisible() and not window.isMinimized() \
                and (active is None or active is window)

        if not editor_is_current():
            window.raise_()
            window.activateWindow()
        yield self.t._wait(editor_is_current, 'Screph Code снова показан после работы агента', 8)
        yield self.t._settle(self.t.timing.feedback)
        if not editor_is_current():
            raise RuntimeError('Окно Screph Code потеряло фокус перед показом результата')

    def _require_final_code_runtime(self):
        """Block before model dispatch when the eventual Python launch has no runtime."""
        selected = str(self.t.parameters['script_runtime_path'] or '').strip()
        if selected:
            try:
                executable = Path(selected).expanduser().resolve(strict=True)
            except (OSError, RuntimeError) as exc:
                raise PrerequisiteUnavailable('Выбранный Python для демонстрации не найден') from exc
            if not executable.is_file():
                raise PrerequisiteUnavailable('Выбранный Python для демонстрации не найден')
            return

        from screen_selector.selector.persistence.project_python_environment_adapter import (
            ProjectPythonEnvironmentError, project_python_command_for_path,
        )
        try:
            if project_python_command_for_path(self.entry) is not None:
                return
        except ProjectPythonEnvironmentError as exc:
            raise PrerequisiteUnavailable('Среда Python проекта не готова: ' + str(exc)) from exc

        from runtime.dependencies import RuntimeDependencyService
        from runtime.dependencies.service import RuntimeDependencyServiceError
        try:
            RuntimeDependencyService(
                settings_manager=self.t.selector.settings_manager,
            ).python_command_for_component('script.runtime')
        except RuntimeDependencyServiceError as exc:
            raise PrerequisiteUnavailable('script.runtime не готов до запуска агента: ' + str(exc)) from exc

    def generate(self):
        if self.t.parameters['code_response_mode'] == 'prepared':
            yield from self.prepared_response()
        else:
            yield from self.record_response()

    def prepared_response(self):
        from .project_code_recording import load, recording_inputs, recording_path
        from ..recorded_agent_demo.code_chat import present_code_reply
        t, widget = self.t, self.widget
        try:
            document, sha256 = load(recording_path(t.parameters['code_recording_path']), recording_inputs(self))
        except (OSError, ValueError, SyntaxError) as exc:
            raise PrerequisiteUnavailable('Подготовленный ответ Code не готов: ' + str(exc)) from exc
        self._require_final_code_runtime()
        if self.entry.exists():
            raise AssertionError('До воспроизведения программа уже существует')
        self.entry.write_bytes(document['program'].encode('utf-8'))
        self.entry_sha256 = digest(self.entry.read_bytes())
        label = present_code_reply(widget, prompt=document['prompt'], answer=document['answer'],
                                   model=document['provenance']['model'])
        yield t._wait(lambda: label in widget.chat_view.toPlainText(), 'Записанный ответ и название модели показаны', 10)
        yield from t._point(widget.chat_view)
        verify_unchanged(self.root, self.hashes)
        t._add_evidence(agent_dispatched=False, mode='prepared', model_requests=0,
            recording_sha256=sha256, label=label, provenance=document['provenance'],
            origin_receipt=document['origin_receipt'], entry_sha256=self.entry_sha256)
        yield t._settle(t.timing.result_hold)
        yield from self.show_file(self.entry)

    def record_response(self):
        from ide_interaction.codegen.agent_core.workspace_actions import get_codegen_llm_status
        from llm.core.execution_policy import current_execution_policy

        t, widget = self.t, self.widget
        self.status = get_codegen_llm_status(settings_manager=t.selector.settings_manager)
        if not self.status.get('available'):
            t._add_evidence(agent_dispatched=False, reason=self.status.get('details', ''))
            raise PrerequisiteUnavailable('Настройте подключение и модель роли Codegen: ' +
                                          str(self.status.get('details') or 'модель не выбрана'))
        policy = current_execution_policy()
        if policy is not None and not policy.active:
            raise PrerequisiteUnavailable('Лаборатория не открыла сессию учёта обращений к модели')
        self._require_final_code_runtime()
        yield from t._choose_widget(widget.agent_tool_policy_combo, 'edit')
        from .project_code_recording import PROMPT, capture
        message = PROMPT
        yield from t._type_widget(widget.chat_input, message)
        # Connect before yielding back to Qt: a fast provider rejection must
        # not disappear between the click feedback animation and subscription.
        yield from t._point(widget.chat_send_btn)
        t.cursor.click_pulse()
        QTest.mouseClick(widget.chat_send_btn, Qt.MouseButton.LeftButton,
                         pos=input_point(widget.chat_send_btn, t.host))
        worker = widget.agent_chat_controller.state.worker
        if worker is None:
            raise RuntimeError('Кнопка отправки не запустила встроенного агента')
        self.workers.append(worker)
        request = worker.request
        results = []
        worker.finished_signal.connect(results.append)
        t.metadata['external_requests_dispatched_by_tour'] += 1
        budget = getattr(t.context, 'model_budget', None)
        agent_seconds = budget.limits.native_request_seconds if budget is not None else 1800
        yield t._wait(lambda: bool(results) and (not isValid(worker) or not worker.isRunning()),
                       'Встроенный агент не завершил генерацию', agent_seconds + 60)
        result = results[-1]
        payload = dict(getattr(result, 'payload', {}) or {})
        metrics = dict(payload.get('llm_metrics') or {})
        t._add_evidence(agent_dispatched=True, backend=payload.get('runtime_backend'),
                        selected_profile=self.status.get('profile_id'), selected_model=self.status.get('model'),
                        llm_metrics=metrics, workspace_changes=payload.get('workspace_changes'),
                        recovery=payload.get('recovery'))
        if not result.success:
            raise RuntimeError(str(result.error or payload.get('error') or 'Ошибка встроенного агента'))
        if metrics.get('model') != self.status.get('model'):
            raise AssertionError('Агент использовал другую модель')
        if not self.entry.is_file() or not payload.get('workspace_changes'):
            raise AssertionError('Агент не создал программу в проекте')
        compile(self.entry.read_text(encoding='utf-8'), str(self.entry), 'exec')
        verify_unchanged(self.root, self.hashes)
        self.entry_sha256 = digest(self.entry.read_bytes())
        self.recorded_document = capture(self, payload, request)
        t._add_evidence(generated_by_agent=True, entry=str(self.entry), entry_sha256=self.entry_sha256)
        yield from self._return_to_code_window()
        yield from self.show_file(self.entry)

    def execute(self):
        from runtime.dependencies import RuntimeDependencyService

        t, widget = self.t, self.widget
        yield from self._return_to_code_window()
        settings = t.selector.settings_manager
        selected = str(t.parameters['script_runtime_path'] or '').strip()
        if selected:
            executable = Path(selected).expanduser().resolve(strict=True)
            if not executable.is_file():
                raise PrerequisiteUnavailable('Выбранный Python не найден')
            self.components_before = deepcopy(settings.get_setting('runtime_dependencies.components', {}))
            components = RuntimeDependencyService(settings_manager=settings).load_policy()
            components['script.runtime'].update(enabled=True, selected_source='custom', custom_path=str(executable))
            settings.set_setting('runtime_dependencies.components', components)
        verify_unchanged(self.root, self.hashes)
        if digest(self.entry.read_bytes()) != self.entry_sha256:
            raise AssertionError('Код изменился после генерации')
        yield from self.show_file(self.entry)
        manager = widget._file_runner_manager
        before = len(manager.collect_recent_history_entries())
        dock = self.window.runtime_console_dock
        button = dock.footer.widgetForAction(dock.output_actions[widget._tools_runtime_index])
        if not dock.isVisible() or widget.workspace_tools_tabs.currentIndex() != widget._tools_runtime_index:
            yield from t._click_widget(button)
        yield from t._click_widget(widget.run_btn)
        yield t._wait(lambda: len(manager.collect_recent_history_entries()) > before
                      and not manager.active_status()['is_running'], 'Программа не завершилась', 90)
        receipt = manager.collect_recent_history_entries()[-1]
        if receipt.get('exit_code') != 0 or receipt.get('state') != 'completed':
            raise AssertionError('Программа завершилась с ошибкой: ' +
                                 str(manager.collect_active_debug_context().get('log_tail') or receipt))
        verify_unchanged(self.root, self.hashes)
        evidence = verify_outputs(self.root, t.cv_records)
        t._add_evidence(runtime_receipt=receipt, **evidence)
        if t.parameters['code_response_mode'] == 'record':
            from .project_code_recording import publish
            t._add_evidence(recorded_code_reply=publish(self, self.recorded_document))
        yield t._settle(t.timing.result_hold)

    def results(self):
        yield from self.show_file(self.root / 'agent-output/summary.json')
        yield from self._return_to_canvas_for_results()
        self.t.result_dir = self.root / 'agent-output'
        yield from self.t._act_show_results()

    def _return_to_canvas_for_results(self):
        """Reveal the actual Capture output, then close our hidden editor in cleanup."""
        window, selector = self.window, self.t.selector
        if window is None or not isValid(window) or not window.isVisible():
            raise RuntimeError('Окно Screph Code недоступно перед показом результатов')
        window.hide()
        self.t.set_host(selector)
        selector.showMaximized()
        selector.raise_()
        selector.activateWindow()

        def canvas_is_current():
            active = QApplication.activeModalWidget() or QApplication.activeWindow()
            return (not window.isVisible() and selector.isVisible() and not selector.isMinimized()
                    and (active is None or active is selector))

        yield self.t._wait(canvas_is_current, 'Canvas открыт для трёх результатов программы', 8)
        yield self.t._settle(self.t.timing.feedback)
        if not canvas_is_current():
            raise RuntimeError('Окно Screph Code перекрывает результаты на Canvas')

    def run(self, identity):
        yield from {'GT-601': self.open, 'GT-602': self.rules, 'GT-603': self.project_json,
                    'GT-604': self.cv_files, 'GT-605': self.generate, 'GT-606': self.execute,
                    'GT-607': self.results, 'GT-608': self.canonical_data,
                    'GT-609': self.saved_result, 'GT-610': self.delivery_index,
                    'GT-611': self.processing_source, 'GT-612': self.task_file}[identity]()

    def close(self):
        for worker in self.workers:
            if isValid(worker) and worker.isRunning():
                worker.requestInterruption()
                if not worker.wait(15_000):
                    self.t.context.session_tainted = True
                    raise RuntimeError('Агент не остановился перед закрытием редактора')
        self.t.set_host(self.t.selector)
        if self.window is not None and isValid(self.window):
            self.widget._file_runner_manager.shutdown_active(timeout_seconds=15)
            self.window.close()
        if self.components_before is not None:
            self.t.selector.settings_manager.set_setting('runtime_dependencies.components', self.components_before)
            self.components_before = None
