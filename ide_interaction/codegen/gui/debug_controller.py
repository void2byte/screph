"""GUI session owner. The worker owns DAP; this controller owns presentation."""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal, QTimer
from PySide6.QtGui import QAction, QTextCursor
from PySide6.QtWidgets import QListWidgetItem, QTreeWidgetItem

from ..debugger.launch import build_debug_launch, DebugOptions
from ..debugger.session import PythonDebugSession
from ..debugger.sources import DebugSources, action_comment
from ..runtime_launch import snapshot_runtime_dependency_settings, snapshot_python_final_code_environment
from .debug_panel import CodeDebugPanel


class CodeDebugController(QObject):
    event = Signal(int, object)

    def __init__(self, widget):
        super().__init__(widget)
        self.widget = widget
        self.panel = CodeDebugPanel(widget)
        widget.workspace_tools_tabs.addTab(self.panel, self.tr('Отладка'))
        self.session = None
        self.preparing = False
        self.generation = 0
        self.epoch = 0
        self.sources = None
        self.frame = None
        self.breakpoints = {}
        self.variable_items = {}
        self._link_labels = {}
        self._close_callbacks = []
        self._closed = False
        self._terminal = None
        self._execution_location = None
        self._poll = QTimer(self)
        self._poll.setInterval(30)
        self._poll.timeout.connect(self._drained)
        self.event.connect(self._event, Qt.ConnectionType.QueuedConnection)
        self.panel.command.connect(self.command)
        self.panel.stack.currentItemChanged.connect(self._select_frame)
        self.panel.variables.itemExpanded.connect(self._expand)
        self.panel.links.itemActivated.connect(self._reveal_object)
        self.panel.timeline.itemActivated.connect(self._timeline_location)
        self.panel.breakpoints.itemDoubleClicked.connect(self._remove_breakpoint)
        self.panel.evaluate.clicked.connect(self._evaluate)
        self.panel.expression.returnPressed.connect(self._evaluate)
        self.widget.editor_session_controller.host.qt_bridge.event_received.connect(self._editor_event)
        self.actions = []
        for name, key in (('start', 'F6'), ('continue', 'F8'), ('toggle', 'F9'), ('next', 'F10'),
                          ('stepIn', 'F11'), ('stepOut', 'Shift+F11')):
            action = QAction(widget)
            action.setShortcut(key)
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            action.triggered.connect(lambda checked=False, n=name: self.command(n))
            widget.addAction(action)
            self.actions.append(action)

    @property
    def active(self):
        return self.preparing or self.session is not None

    def show(self):
        self.widget.workspace_tools_tabs.setCurrentWidget(self.panel)
        dock = getattr(self.widget, '_runtime_console_dock', None)
        if dock is not None:
            dock.show()

    def command(self, name):
        if self._closed:
            return
        if name == 'start':
            self.start()
        elif name == 'toggle':
            self.toggle_breakpoint()
        elif name == 'stop':
            self.stop()
        elif self.session is not None:
            if self.session.command(name):
                label = self.panel.buttons[name].text() if name in self.panel.buttons else name
                QListWidgetItem(self.tr('Команда: {name}').format(name=label), self.panel.timeline)
                if self.panel.timeline.count() > 1000:
                    self.panel.timeline.takeItem(0)

    def start(self):
        transition = getattr(self.widget, 'desktop_transition', None)
        if self._closed or (transition is not None and transition.busy):
            return
        runtime = self.widget.runtime_execution_controller
        if self.active or runtime.preparing or self.widget._file_runner_manager.active_status().get('is_running'):
            self.panel.status.setText(self.tr('Дождитесь завершения текущего запуска.'))
            self.show()
            return
        if self.widget._tasks.any_running():
            self.panel.status.setText(self.tr('Сначала завершите текущую работу агента с кодом.'))
            self.show()
            return
        path = self.widget._get_active_editor_file_path()
        if path is None or Path(path).suffix.casefold() != '.py':
            self.panel.status.setText(self.tr('Откройте и сохраните Python-файл для отладки.'))
            self.show()
            return
        try:
            arguments = json.loads(self.panel.arguments.text().strip() or '[]')
            if not isinstance(arguments, list) or any(not isinstance(arg, str) for arg in arguments):
                raise ValueError(self.tr('Аргументы должны быть JSON-массивом строк.'))
        except ValueError as error:
            self.panel.status.setText(str(error))
            return
        self.preparing = True
        self.generation += 1
        generation = self.generation
        self._terminal = None
        self.panel.set_status('starting')
        self.show()
        runtime.refresh_controls()

        def prepared(success):
            if generation != self.generation or not self.preparing:
                return
            self.preparing = False
            if not success:
                self.panel.set_status('idle')
                runtime.refresh_controls()
                return
            try:
                navigation = self.widget.code_navigation_controller
                self.sources = DebugSources(navigation.root, navigation.index)
                self._link_labels = {node.ref.key: node.label for node in navigation.index.catalog.nodes} if navigation.index else {}
                settings = snapshot_runtime_dependency_settings(self.widget.settings_manager)
                environment = snapshot_python_final_code_environment()
                options = DebugOptions(self.panel.entry.isChecked(), self.panel.own_code.isChecked(), self.panel.exceptions.isChecked())
                self.panel.stack.clear()
                self.panel.variables.clear()
                self.panel.timeline.clear()
                self.panel.output.clear()
                self.panel.links.clear()
                self.epoch = 0
                self.frame = None
                self.session = PythonDebugSession(
                    lambda: build_debug_launch(path, settings_manager=settings, environment_source=environment,
                                               script_arguments=arguments, options=options),
                    on_event=lambda event: self.event.emit(generation, event),
                    breakpoints={p: sorted(lines) for p, lines in self.breakpoints.items()})
                self.session.start()
            except Exception as error:
                self.session = None
                self.panel.status.setText(str(error))
            runtime.refresh_controls()
            self.widget._update_generate_button()
        try:
            self.widget._prepare_editor_for_run(Path(path), prepared)
        except Exception as error:
            prepared(False)
            self.panel.status.setText(str(error))

    def stop(self):
        if self.preparing:
            self.preparing = False
            self.generation += 1
            self.widget.editor_session_controller.cancel_pending()
        if self.session is not None:
            self.session.stop()
            self.panel.set_status('stopping')
        else:
            self.panel.set_status('ended')
        self._poll.start()

    def close(self, done=None):
        self._closed = True
        if done:
            self._close_callbacks.append(done)
        self.stop()
        self._drained()

    def _drained(self):
        if self.preparing or (self.session is not None and self.session.is_active):
            return
        self._poll.stop()
        self.session = None
        self.frame = None
        self.panel.set_status('ended')
        if self._terminal:
            self.panel.status.setText(self._terminal)
        self.widget.runtime_execution_controller.refresh_controls()
        self.widget._update_generate_button()
        callbacks, self._close_callbacks = self._close_callbacks, []
        for callback in callbacks:
            callback()

    def _event(self, generation, event):
        if generation != self.generation:
            return
        kind = event['kind']
        if self._closed and kind not in ('status', 'terminal'):
            return
        if kind == 'status':
            self.panel.set_status(event['status'])
            if event['status'] != 'paused':
                self.frame = None
                self.panel.stack.clear()
                self.panel.variables.clear()
                self.panel.links.clear()
                self.variable_items.clear()
        elif kind == 'launch':
            self.sources.bind_program(event['path'], event['text_sha256'])
        elif kind == 'output':
            cursor = self.panel.output.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            cursor.insertText(str(event['output'])[:65536])
            self.panel.output.setTextCursor(cursor)
        elif kind in ('error', 'request_error'):
            self.panel.status.setText(event['message'])
            self.panel.output.appendPlainText(event['message'])
        elif kind == 'stopped':
            details = event['details']
            if details.get('description') or details.get('text'):
                self.panel.output.appendPlainText(str(details.get('description') or details['text']))
        elif kind == 'exited':
            self._terminal = self.tr('Программа завершилась с кодом {code}.').format(code=event['details'].get('exitCode', '?'))
        elif kind == 'stack':
            self.epoch = event['epoch']
            self.panel.stack.clear()
            for frame in event['frames']:
                path = frame.get('source', {}).get('path', '')
                item = QListWidgetItem(f"{frame['name']} — {Path(path).name}:{frame['line']}", self.panel.stack)
                item.setData(Qt.ItemDataRole.UserRole, frame)
            if event['frames']:
                frame = event['frames'][0]
                path = frame.get('source', {}).get('path', '')
                item = QListWidgetItem(f"{self.panel.timeline.count()+1}. {event['reason']} — {frame['name']} ({Path(path).name}:{frame['line']})", self.panel.timeline)
                item.setData(Qt.ItemDataRole.UserRole, frame)
                if self.panel.timeline.count() > 1000:
                    self.panel.timeline.takeItem(0)
                self.panel.stack.setCurrentRow(0)
        elif kind == 'scopes' and event['epoch'] == self.epoch and self.frame and event['frame_id'] == self.frame['id']:
            self.panel.variables.clear()
            self.variable_items.clear()
            for scope in event['scopes']:
                item = QTreeWidgetItem(self.panel.variables, [scope['name']])
                self._variable_node(item, scope.get('variablesReference', 0))
                if not scope.get('expensive'):
                    item.setExpanded(True)
        elif kind == 'variables' and event['epoch'] == self.epoch:
            item = self.variable_items.get(event['reference'])
            if item is not None:
                item.takeChildren()
                for variable in event['variables']:
                    child = QTreeWidgetItem(item, [str(variable.get('name', '')), str(variable.get('value', ''))[:8192], str(variable.get('type', ''))])
                    self._variable_node(child, variable.get('variablesReference', 0))
        elif kind == 'evaluation' and event['epoch'] == self.epoch:
            self.panel.output.appendPlainText(f"> {event['expression']}\n{event['result'].get('result', '')}")
        elif kind == 'breakpoints':
            for bp in event['breakpoints']:
                if not bp.get('verified'):
                    self.panel.output.appendPlainText(self.tr('Точка не подтверждена: {path}:{line} {message}').format(path=event['path'], line=bp.get('line', '?'), message=bp.get('message', '')))
        elif kind == 'terminal':
            receipt = event.get('receipt') or {}
            self._terminal = event.get('error') or self._terminal
            if receipt.get('process_tree_cleanup_error'):
                self._terminal = self.tr('Ошибка завершения процессов: {details}').format(details=receipt['process_tree_cleanup_error'])
            if not self._terminal and receipt.get('exit_code') not in (None, 0):
                self._terminal = self.tr('Адаптер завершился с ошибкой. См. вывод; проверьте среду codegen.runtime.')
            self._poll.start()
        if kind == 'status' and event['status'] != 'paused':
            self._execution_location = None
            self._refresh_decorations()

    def _editor_text(self, path):
        snapshot = self.widget._document_store.find_by_file_path(Path(path))
        return snapshot.current_text if snapshot is not None else None

    def _select_frame(self, item, previous=None):
        if item is None or self.session is None:
            return
        self.frame = item.data(Qt.ItemDataRole.UserRole)
        self.session.command('frame', frame_id=self.frame['id'])
        self._location(self.frame)

    def _location(self, frame):
        self.panel.links.clear()
        self.panel.context.clear()
        path = frame.get('source', {}).get('path')
        if not path or self.sources is None:
            return
        text = self.sources.verified_text(path, self._editor_text(path))
        if text is None:
            self.panel.context.setPlainText(self.tr('Версия исходника не подтверждена. Переходы в редактор и Canvas/CV недоступны.'))
            return
        self.panel.context.setPlainText(action_comment(text, frame['line']))
        self.widget.code_navigation_controller.open_debug_location(path, frame['line'], self.sources.digests[str(Path(path).resolve())])
        if self.frame == frame and self.session and self.session.status == 'paused':
            self._execution_location = (str(Path(path).resolve()), frame['line'])
            self._refresh_decorations()
        for link in self.sources.at_line(path, frame['line'], text):
            label = self._link_labels.get(link.object_ref.key, link.object_ref.object_id)
            item = QListWidgetItem(f'{label} · {link.object_ref.kind}', self.panel.links)
            item.setToolTip(self.tr('Открыть связанный объект в Canvas / панели CV'))
            item.setData(Qt.ItemDataRole.UserRole, link)

    def _reveal_object(self, item):
        if not self.frame or self.session is None or self.session.status != 'paused':
            return
        path = self.frame.get('source', {}).get('path')
        link = item.data(Qt.ItemDataRole.UserRole)
        if link in self.sources.at_line(path, self.frame['line'], self._editor_text(path)):
            self.widget.code_navigation_controller.reveal_object(link.object_ref)

    def _timeline_location(self, item):
        # History can reveal source, never select a stale DAP frame or evaluate it.
        frame = item.data(Qt.ItemDataRole.UserRole)
        if self.sources and isinstance(frame, dict):
            self._location(frame)

    def _variable_node(self, item, reference):
        if reference:
            item.setData(0, Qt.ItemDataRole.UserRole, reference)
            item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
            self.variable_items[reference] = item

    def _expand(self, item):
        reference = item.data(0, Qt.ItemDataRole.UserRole)
        if reference and self.session and self.frame:
            self.session.command('variables', reference=reference)

    def _evaluate(self):
        if self.session and self.frame and self.session.status == 'paused' and self.panel.expression.text().strip():
            self.session.command('evaluate', expression=self.panel.expression.text(), frame_id=self.frame['id'])

    def toggle_breakpoint(self):
        snapshot = self.widget.editor_session_controller.active_snapshot()
        if snapshot is None or not snapshot.file_path or Path(snapshot.file_path).suffix.casefold() != '.py':
            return
        if self.session and self.sources and self.sources.verified_text(snapshot.file_path, snapshot.current_text) is None:
            self.panel.status.setText(self.tr('Исходник изменён или не привязан к сеансу. Перезапустите отладку перед изменением точек.'))
            return
        selection = snapshot.selection
        if selection is not None and selection.version != snapshot.version:
            return
        offset = (selection.start or 0) if selection else 0
        prefix = snapshot.current_text.encode('utf-16-le')[:offset * 2].decode('utf-16-le', errors='ignore')
        self._toggle_at(str(Path(snapshot.file_path).resolve()), prefix.count('\n') + 1)

    def _remove_breakpoint(self, item):
        self._toggle_at(*item.data(Qt.ItemDataRole.UserRole))

    def _toggle_at(self, path, line):
        lines = self.breakpoints.setdefault(path, set())
        lines.symmetric_difference_update({line})
        if self.session:
            self.session.command('breakpoints', path=path, lines=sorted(lines))
        self.panel.breakpoints.clear()
        for file, numbers in sorted(self.breakpoints.items()):
            for number in sorted(numbers):
                item = QListWidgetItem(f'{file}:{number}', self.panel.breakpoints)
                item.setData(Qt.ItemDataRole.UserRole, (file, number))
        self.show()
        self._refresh_decorations()

    def _editor_event(self, event):
        if self._closed:
            return
        if event.kind == 'debugBreakpointToggled':
            snapshot = self.widget._document_store.document_snapshot(event.payload['documentId'])
            if snapshot.file_path and Path(snapshot.file_path).suffix.casefold() == '.py':
                if self.session and self.sources and self.sources.verified_text(snapshot.file_path, snapshot.current_text) is None:
                    self.panel.status.setText(self.tr('Исходник изменён или не привязан к сеансу. Перезапустите отладку перед изменением точек.'))
                    return
                self._toggle_at(str(Path(snapshot.file_path).resolve()), event.payload['line'])
        elif event.kind == 'documentChanged':
            snapshot = self.widget._document_store.document_snapshot(event.payload['documentId'])
            if snapshot.file_path:
                path = str(Path(snapshot.file_path).resolve())
                if self.breakpoints.get(path):
                    # A new source version is not the version loaded in Python.
                    # Do not silently rebind existing line numbers to new actions.
                    for line in tuple(self.breakpoints[path]):
                        self._toggle_at(path, line)
                    self.panel.status.setText(self.tr('Исходник изменён: точки этого файла сняты. Поставьте их на нужные строки заново.'))
                self._execution_location = None
                self.panel.links.clear()
                self._refresh_decorations()
        elif event.kind == 'selectionChanged':
            self._refresh_decorations()

    def _refresh_decorations(self):
        host = self.widget.editor_session_controller.host
        for snapshot in host.documents():
            if not snapshot.file_path:
                continue
            path = str(Path(snapshot.file_path).resolve())
            decorations = [dict(item) for item in snapshot.decorations if item.get('owner') != 'debugger']
            for line in sorted(self.breakpoints.get(path, ())):
                decorations.append(dict(owner='debugger', range=[line, 1, line, 1], options=dict(
                    isWholeLine=True, glyphMarginClassName='screph-debug-breakpoint',
                    overviewRuler=dict(color='#e23e48', position=1))))
            if self._execution_location and self._execution_location[0] == path:
                line = self._execution_location[1]
                decorations.append(dict(owner='debugger', range=[line, 1, line, 1], options=dict(
                    isWholeLine=True, className='screph-debug-line', glyphMarginClassName='screph-debug-arrow')))
            if tuple(decorations) != snapshot.decorations:
                host.set_decorations(snapshot.document_id, decorations)

    def retranslate_ui(self):
        self.panel.retranslate_ui()
        self.widget.workspace_tools_tabs.setTabText(self.widget.workspace_tools_tabs.indexOf(self.panel), self.tr('Отладка'))
