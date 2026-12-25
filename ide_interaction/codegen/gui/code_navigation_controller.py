"""Compose object owners, source indexing and explicit editor/Selector jumps."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer

from runtime.qt_jobs import QtJobController
from ..navigation.contracts import CodeAnchor, CodeLink, NavigationOutcome, ObjectCatalog, ObjectRef, OwnerCodeAnchor, SourceRange, text_digest
from ..navigation.history import NavigationHistory, NavigationPoint
from ..navigation.index import NavigationIndex, build_index, contained_path, is_project_artifact_path, range_excerpt, resolve_anchor
from ..navigation.registry import selector_for_project
from .navigation_widgets import CodeLocationsDialog
from .navigation_markers import current_file_links, inline_links


def offset_position(text: str, offset: int) -> tuple[int, int]:
    prefix = text.encode("utf-16-le")[:max(0, offset) * 2].decode("utf-16-le")
    return prefix.count("\n") + 1, len(prefix.rsplit("\n", 1)[-1].encode("utf-16-le")) // 2 + 1


class CodeNavigationController(QObject):
    def __init__(self, widget):
        super().__init__(widget)
        self.widget = widget
        self.panel = widget.objects_panel
        self.root: Path | None = None
        self.project_path: Path | None = None
        self.index: NavigationIndex | None = None
        self.adapter = None
        self._adapter_signals = []
        self.client = None
        self._epoch = 0
        self._closed = False
        self._refresh_again = False
        self._pending_object = None
        self._pending_context = None
        self._pending_reveal = None
        self._pending_remote = {}
        self._object_origin = None
        self._inline_current = False
        self._inline_publications = {}
        self._document_versions = {}
        self.watcher = QFileSystemWatcher(self)
        self.watcher.fileChanged.connect(self._files_changed)
        self.watcher.directoryChanged.connect(self._files_changed)
        self.history = NavigationHistory()
        self.dialog = CodeLocationsDialog(widget)
        self.dialog.link_activated.connect(self.open_code)
        self.dialog.reveal_requested.connect(self.reveal_object)
        self.dialog.remove_link_requested.connect(self.remove_manual_link)
        self.panel.links_requested.connect(self.show_object)
        self.panel.reveal_requested.connect(self.reveal_object)
        self.panel.link_selection_requested.connect(self.link_selection)
        self.panel.refresh_requested.connect(self.refresh)
        self.debounce = QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.setInterval(400)
        self.debounce.timeout.connect(self.refresh)
        self.jobs = QtJobController(self, current_context_revision=lambda: str(self._epoch))
        self.jobs.finished.connect(self._indexed)
        self.jobs.idle.connect(self._idle)
        widget.editor_session_controller.host.qt_bridge.event_received.connect(self._editor_event)
        from .explorer.file_operations import file_operation_dispatcher
        file_operation_dispatcher().changed.connect(self._files_changed)
        widget.navigation_back_action.triggered.connect(lambda: self.go_history(-1))
        widget.navigation_forward_action.triggered.connect(lambda: self.go_history(1))
        self._update_history_actions()

    def configure(self, root, project_path, *, adapter=None):
        root = Path(root).resolve() if root is not None else None
        project_path = Path(project_path).resolve() if project_path else None
        if adapter is not None:
            self.adapter = adapter
            self._watch_adapter()
        if (root, project_path) != (self.root, self.project_path):
            self._clear_inline_links()
            if adapter is None:
                self.adapter = None
                self._watch_adapter()
            self.close_client()
            self._epoch += 1
            self.root, self.project_path = root, project_path
            self.index = None
            self._pending_reveal = None
            self._pending_object = self._pending_context = self._object_origin = None
            self.history = NavigationHistory()
            self.dialog.hide()
            self.panel.set_index(NavigationIndex(ObjectCatalog("", ())))
            self._update_history_actions()
        self.refresh()

    def set_adapter(self, adapter):
        self.adapter = adapter
        self._watch_adapter()
        self.refresh()

    def _watch_adapter(self):
        for signal in self._adapter_signals:
            try:
                signal.disconnect(self._files_changed)
            except (RuntimeError, TypeError):
                pass
        self._adapter_signals.clear()
        canvas = getattr(getattr(self.adapter, "main_window", None), "canvas_controller", None)
        for name in ("elements_changed_signal", "features_changed_signal", "edges_changed_signal"):
            signal = getattr(canvas, name, None)
            if signal is not None:
                signal.connect(self._files_changed)
                self._adapter_signals.append(signal)

    def refresh(self):
        if self._closed:
            return
        self._clear_inline_links()
        self._epoch += 1
        if self.jobs.is_running:
            self._refresh_again = True
            self.jobs.cancel("A newer navigation snapshot is needed")
            return
        self._refresh_again = False
        root, project_path = self.root, self.project_path
        if root is None or (project_path is None and self.adapter is None):
            self.panel.set_status(self.tr("Откройте проект Selector, чтобы увидеть его объекты."))
            return
        catalog = None
        try:
            adapter = self.adapter or (selector_for_project(self.index.catalog.project_id) if self.index else None)
            if adapter is not None:
                catalog = adapter.catalog()
                if self.index is not None and catalog.project_id != self.index.catalog.project_id:
                    self.adapter = None
                    catalog = None
        except (OSError, ValueError, RuntimeError) as error:
            self.panel.set_status(str(error))
        buffers = {}
        self._document_versions = {}
        for snapshot in self.widget._document_store.snapshots():
            self._document_versions[snapshot.document_id] = (snapshot.file_path, snapshot.version)
            if snapshot.file_path and Path(snapshot.file_path).is_relative_to(root):
                buffers[Path(snapshot.file_path).relative_to(root).as_posix()] = snapshot.current_text
        cache = dict(self.index.source_cache) if self.index else {}
        self.panel.set_status(self.tr("Поиск связей…"))
        def execute(_request, token):
            current = catalog
            if current is None:
                from screen_selector.selector.application.code_navigation_catalog import load_project_catalog
                current = load_project_catalog(project_path)
            token.checkpoint()
            return build_index(root, current, buffers=buffers, checkpoint=token.checkpoint, source_cache=cache)
        self.jobs.start("object_code_index", execute, context_revision=str(self._epoch), timeout_seconds=20)

    def _indexed(self, result):
        if self._closed or self._refresh_again:
            return
        if not result.ok:
            self.panel.set_status(self.tr("Связи недоступны: {error}").format(error=result.error.message if result.error else ""))
            return
        self.index = result.value
        self._inline_current = True
        self.panel.set_index(self.index)
        self._publish_inline_links()
        self._watch_sources()
        self._scope_status()
        self._ensure_client()
        if self._pending_object is not None:
            ref, self._pending_object = self._pending_object, None
            self.show_object(ref)
        elif self._pending_context is not None:
            context, self._pending_context = self._pending_context, None
            self._show_context(context)

    def _idle(self, _request):
        if self._refresh_again and not self._closed:
            QTimer.singleShot(0, self.refresh)

    def _scope_status(self):
        if self.index:
            message = self.tr("Найденные связи: генерация, Python CV и ручные. Файлов: {count}. Динамический код может быть не охвачен.").format(count=self.index.files_scanned)
            if self.index.issues:
                message += "\n" + self.tr("Есть устаревшие или недоступные связи: {count}.").format(count=len(self.index.issues))
            self.panel.set_status(message)
            self.panel.setToolTip("\n".join(self.index.issues[:30]))

    def show_object(self, ref: ObjectRef):
        if self._closed:
            return
        self.widget.project_panel.show()
        self.widget.project_tabs.setCurrentWidget(self.panel)
        if self.index is None or self.jobs.is_running or self.debounce.isActive():
            self._pending_object = ref
            self.debounce.stop()
            if not self.jobs.is_running:
                self.refresh()
            return
        if ref.project_id != self.index.catalog.project_id:
            self.panel.set_status(self.tr("Объект относится к другому проекту."))
            return
        self.panel.select_object(ref)
        node = next((node for node in self.index.catalog.nodes if node.ref == ref), None)
        if node is None:
            self.panel.set_status(self.tr("Объект больше не доступен в этом проекте."))
            return
        self.dialog.set_links(self.index.for_object(ref.key), self.index.catalog, title=node.label)
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def show_from_selector(self, ref):
        self._object_origin = NavigationPoint(object_ref=ref)
        self.show_object(ref)

    def _editor_event(self, event):
        if self._closed:
            return
        if event.kind == "documentChanged":
            snapshot = self.widget._document_store.document_snapshot(event.payload.get("documentId", ""))
            if snapshot is not None:
                self._document_versions[snapshot.document_id] = (snapshot.file_path, snapshot.version)
            self._epoch += 1
            self._clear_inline_links()
            self.debounce.start()
        elif event.kind == "snapshot":
            # Open, tab activation, Save As and checkpoint reconciliation all
            # publish a snapshot with the current model binding.
            snapshot = self.widget._document_store.document_snapshot(event.payload.get("documentId", ""))
            if snapshot is not None:
                version = (snapshot.file_path, snapshot.version)
                if self._document_versions.get(snapshot.document_id) != version:
                    self._document_versions[snapshot.document_id] = version
                    self._files_changed()
            self._publish_inline_links()
        elif event.kind == "domainNavigationRequested":
            self._object_origin = None
            if self._inline_current and not self.jobs.is_running and not self.debounce.isActive():
                self._show_context(event.payload)
            else:
                self._pending_context = dict(event.payload)
                self.refresh()
        elif event.kind == "rangeRevealed" and self._pending_reveal:
            pending = self._pending_reveal
            if event.payload.get("requestId") != pending[0]:
                return
            self._pending_reveal = None
            if event.payload.get("success") is True:
                self._commit(pending[1], pending[2], pending[3])
                self.dialog.hide()
            else:
                self.panel.set_status(self.tr("Переход отменён: документ изменился или закрыт."))

    def _show_context(self, payload):
        if not self.index or not self.root:
            return
        snapshot = self.widget._document_store.document_snapshot(payload.get("documentId", ""))
        if snapshot is None or snapshot.version != payload.get("documentVersion") or not snapshot.file_path:
            self.panel.set_status(self.tr("Документ изменился; повторите поиск связанных объектов."))
            return
        try:
            relative = Path(snapshot.file_path).relative_to(self.root).as_posix()
        except ValueError:
            return
        links = current_file_links(self.index, relative, snapshot.current_text)
        line, column = payload["line"], payload["column"]
        if payload.get("inline") is True:
            links = tuple(link for link in links if link.anchor.range.start_line == line)
        else:
            links = tuple(link for link in links if link.anchor.range.contains(line, column))
        self._object_origin = NavigationPoint(anchor=CodeAnchor(
            relative, SourceRange(line, column, line, column), text_digest(snapshot.current_text)))
        self.dialog.set_links(links, self.index.catalog, title=self.tr("Связанные объекты"), reverse=True)
        self.dialog.show()
        self.dialog.raise_()

    def _publish_inline_links(self):
        if self._closed or not self._inline_current or self.index is None or self.root is None:
            return
        host = self.widget.editor_session_controller.host
        live = set()
        for snapshot in self.widget._document_store.snapshots():
            live.add(snapshot.document_id)
            binding = host.bridge.document_binding(snapshot.document_id)
            if binding is None or binding["documentVersion"] != snapshot.version:
                continue
            markers = []
            if snapshot.file_path:
                try:
                    relative = Path(snapshot.file_path).relative_to(self.root).as_posix()
                except ValueError:
                    pass
                else:
                    links = current_file_links(self.index, relative, snapshot.current_text)
                    markers = inline_links(links, self.index.catalog, self.tr)
            publication = (binding, markers)
            if self._inline_publications.get(snapshot.document_id) == publication:
                continue
            host.set_navigation_links(snapshot.document_id, markers, expected_version=snapshot.version)
            self._inline_publications[snapshot.document_id] = publication
        for document_id in self._inline_publications.keys() - live:
            del self._inline_publications[document_id]

    def _clear_inline_links(self):
        self._inline_current = False
        host = self.widget.editor_session_controller.host
        for document_id in self._inline_publications:
            snapshot = self.widget._document_store.document_snapshot(document_id)
            binding = host.bridge.document_binding(document_id)
            if snapshot is not None and binding is not None and binding["documentVersion"] == snapshot.version:
                host.set_navigation_links(document_id, [], expected_version=snapshot.version)
        self._inline_publications.clear()

    def _origin(self):
        if self._object_origin:
            # A failed reveal leaves the chooser open for retry. Preserve its
            # explicit origin until an acknowledged jump commits the history.
            return self._object_origin
        snapshot = self.widget.editor_session_controller.active_snapshot()
        if snapshot is None or not snapshot.file_path or self.root is None:
            return None
        try:
            path = Path(snapshot.file_path).relative_to(self.root).as_posix()
            selection = snapshot.selection
            start = offset_position(snapshot.current_text, selection.start or 0) if selection else (1, 1)
            end = offset_position(snapshot.current_text, selection.end or 0) if selection else start
            return NavigationPoint(anchor=CodeAnchor(path, SourceRange(*start, *end), text_digest(snapshot.current_text)))
        except (ValueError, UnicodeError):
            return None

    def _navigation_status(self, message):
        self.panel.set_status(message)
        if self.dialog.isVisible():
            self.dialog.set_status(message)

    def open_code(self, link: CodeLink, *, history_position=None):
        if not self.root or not self.index or link.object_ref.project_id != self.index.catalog.project_id:
            return
        if isinstance(link.anchor, OwnerCodeAnchor):
            self.reveal_object(link.anchor.owner_ref, history_position=history_position)
            return
        origin = self._origin()
        try:
            path = contained_path(self.root, link.anchor.path)
            existing = self.widget._document_store.find_by_file_path(path)
            if existing is not None:
                text = existing.current_text
            else:
                from ..editor_documents import read_editor_file
                text = read_editor_file(path)
            anchor = resolve_anchor(link.anchor, text, relocate=link.provenance == "manual")
            if anchor is None:
                self._navigation_status(self.tr("Связь устарела. Обновите список мест; текст сохранён без изменений."))
                self.refresh()
                return
            session = self.widget.editor_session_controller
            snapshot = session.open_path(path)
            if snapshot is None:
                return
            span = anchor.range
            request_id = session.host.reveal_range(snapshot.document_id, span.start_line, span.start_column,
                                                  span.end_line, span.end_column, expected_version=snapshot.version)
            self._pending_reveal = (request_id, origin, NavigationPoint(anchor=anchor), history_position)
        except (OSError, ValueError, KeyError, RuntimeError) as error:
            self._navigation_status(self.tr("Переход недоступен: {error}").format(error=error))

    def open_debug_location(self, path, line, expected_digest):
        """Reveal a version-bound stack location through the existing editor owner."""
        from ..navigation.contracts import text_digest
        from ..editor_documents import read_editor_file
        path = Path(path).resolve()
        try:
            existing = self.widget._document_store.find_by_file_path(path)
            text = existing.current_text if existing is not None else read_editor_file(path)
            if text_digest(text) != expected_digest:
                return False
            if type(line) is not int or not 0 < line <= len(text.splitlines()):
                return False
            session = self.widget.editor_session_controller
            snapshot = session.open_path(path)
            if snapshot is None or text_digest(snapshot.current_text) != expected_digest:
                return False
            session.host.reveal_range(snapshot.document_id, line, 1, line,
                len(text.splitlines()[line - 1].encode('utf-16-le')) // 2 + 1,
                expected_version=snapshot.version, focus=False)
            return True
        except (OSError, ValueError, KeyError, RuntimeError):
            return False

    def reveal_object(self, ref, *, history_position=None):
        if not self.index or ref.project_id != self.index.catalog.project_id:
            return
        origin = self._origin()
        adapter = self.adapter or selector_for_project(ref.project_id)
        if adapter is not None:
            try:
                outcome = adapter.reveal(ref)
                if outcome.succeeded:
                    self._commit(origin, NavigationPoint(object_ref=ref), history_position)
                    self.dialog.hide()
                else:
                    self._navigation_status(outcome.message or outcome.status)
            except (OSError, ValueError, RuntimeError) as error:
                self._navigation_status(str(error))
        elif self.client is not None:
            try:
                request_id = self.client.request_reveal(ref)
                self._pending_remote[request_id] = (origin, NavigationPoint(object_ref=ref), history_position)
                self._navigation_status(self.tr("Ожидание Selector…"))
            except (OSError, ValueError, RuntimeError) as error:
                self._navigation_status(str(error))
        else:
            self._navigation_status(self.tr("Живое окно Selector для этого проекта не подключено. Откройте проект в Selector и Screph Code из него."))

    def _commit(self, origin, destination, history_position):
        self._object_origin = None
        if history_position is None:
            self.history.record(origin, destination)
        else:
            self.history.acknowledge(history_position)
        self._update_history_actions()

    def go_history(self, direction):
        target = self.history.target(direction)
        if not target or self.index is None:
            return
        position, point = target
        if point.object_ref:
            self.reveal_object(point.object_ref, history_position=position)
        elif point.anchor:
            placeholder = ObjectRef(self.index.catalog.project_id, "operation", "navigation-history")
            self.open_code(CodeLink(placeholder, point.anchor, "history", "history"), history_position=position)

    def _update_history_actions(self):
        self.widget.navigation_back_action.setEnabled(self.history.target(-1) is not None)
        self.widget.navigation_forward_action.setEnabled(self.history.target(1) is not None)

    def link_selection(self, ref):
        snapshot = self.widget.editor_session_controller.active_snapshot()
        if snapshot is None or not snapshot.file_path or self.root is None:
            self.panel.set_status(self.tr("Сначала сохраните файл и выделите связанный участок кода."))
            return
        try:
            self.widget.editor_session_controller.host.checkpoints.capture(
                [snapshot.document_id], lambda request, error: self._link_captured(ref, request, error), owner=self)
        except (ValueError, RuntimeError) as error:
            self.panel.set_status(str(error))

    def _link_captured(self, ref, request, error):
        if error:
            self.panel.set_status(error)
            return
        try:
            request.assert_current()
            if self._closed or not self.index or ref.key not in {node.key for node in self.index.catalog.nodes}:
                return
            self._save_selection_link(ref, request.snapshots[0])
        except (OSError, ValueError, RuntimeError, UnicodeError) as error:
            self.panel.set_status(str(error))
        finally:
            request.release()

    def _save_selection_link(self, ref, snapshot):
        selection = snapshot.selection
        if selection is None or selection.start is None or selection.end is None or selection.start == selection.end:
            self.panel.set_status(self.tr("Выделите участок кода для ручной связи."))
            return
        try:
            relative = Path(snapshot.file_path).relative_to(self.root).as_posix()
            span = SourceRange(*offset_position(snapshot.current_text, selection.start), *offset_position(snapshot.current_text, selection.end))
            excerpt = range_excerpt(snapshot.current_text, span)
            if selection.version != snapshot.version or excerpt != selection.selected_text:
                raise ValueError(self.tr("Выделение изменилось. Выделите участок ещё раз и повторите привязку."))
            anchor = CodeAnchor(relative, span, text_digest(snapshot.current_text), excerpt)
            from ..navigation.manual_links import save_manual_link
            save_manual_link(self.root, CodeLink(ref, anchor, "manual", "manual"))
            self.refresh()
        except (OSError, ValueError, RuntimeError, UnicodeError) as error:
            self.panel.set_status(str(error))

    def remove_manual_link(self, link):
        if link.provenance != "manual" or not self.root:
            return
        from ..navigation.manual_links import save_manual_link
        try:
            save_manual_link(self.root, link, remove=True)
            self._pending_object = link.object_ref
            self.refresh()
        except (OSError, ValueError, RuntimeError) as error:
            self.panel.set_status(str(error))

    def _files_changed(self, *_result):
        if self._closed:
            return
        self._epoch += 1
        self._clear_inline_links()
        self.debounce.start()

    def _watch_sources(self):
        if self.root is None or self.index is None:
            return
        paths = {str(self.root)}
        if self.project_path and self.project_path.exists():
            paths.add(str(self.project_path))
        for relative in (*self.index.source_paths, "cv_delivery.json", "manifest.json",
                         ".screph/object_links.json", ".screph/source_maps/main.py.json"):
            if is_project_artifact_path(relative):
                continue
            target = self.root / relative
            if target.is_file():
                paths.add(str(target))
            if target.parent.is_dir():
                paths.add(str(target.parent))
        current = set(self.watcher.files()) | set(self.watcher.directories())
        retired = current - paths
        if retired:
            self.watcher.removePaths(sorted(retired))
        added = paths - current
        if added:
            self.watcher.addPaths(sorted(added))

    def _ensure_client(self):
        if self.client is not None or self.index is None or self.root is None:
            return
        from ..session_runtime import get_codegen_session_from_env
        session = get_codegen_session_from_env()
        if session is None:
            return
        from ..navigation.session_transport import NavigationSessionClient
        instance = getattr(self.widget.window(), '_runtime_instance', None)
        self.client = NavigationSessionClient(session_id=session.session_id, workspace=self.root,
                                              project_id=self.index.catalog.project_id, parent=self,
                                              instance_reference=instance.reference() if instance is not None else None,
                                              open_object_handler=self._remote_open_object)
        if instance is not None:
            from ..editor_documents.session_transport import EditorSessionServer
            self.client.editor_documents = EditorSessionServer(
                self.client, self.widget.editor_session_controller.agent_documents
            )
        self.client.outcome_received.connect(self._remote_outcome)

    def _remote_open_object(self, ref):
        if ref is None:
            self.widget.window().show_agent()
            return NavigationOutcome("revealed")
        if self._closed or self.index is None or self.jobs.is_running or self.debounce.isActive():
            return NavigationOutcome("unavailable", self.tr("Индекс обновляется; повторите переход через несколько секунд."))
        if ref.key not in {node.key for node in self.index.catalog.nodes}:
            return NavigationOutcome("missing", self.tr("Объект отсутствует в открытом проекте."))
        self.show_from_selector(ref)
        self.widget.window().show()
        self.widget.window().raise_()
        self.widget.window().activateWindow()
        return NavigationOutcome("revealed")

    def _remote_outcome(self, request_id, outcome):
        pending = self._pending_remote.pop(request_id, None)
        if pending is None:
            return
        if outcome.succeeded:
            self._commit(*pending)
            self.dialog.hide()
        else:
            self._navigation_status(outcome.message or outcome.status)

    def close_client(self):
        if self.client is not None:
            self.client.close()
            self.client.deleteLater()
            self.client = None
        self._pending_remote.clear()

    def retranslate_ui(self):
        self.widget.editor_session_controller.host.retranslate_ui()
        self.panel.retranslate_ui()
        self.dialog.retranslate_ui()
        self._inline_publications.clear()
        self._publish_inline_links()
        self._scope_status()

    def close(self):
        self._clear_inline_links()
        self._closed = True
        self._epoch += 1
        self.debounce.stop()
        self.adapter = None
        self._watch_adapter()
        paths = self.watcher.files() + self.watcher.directories()
        if paths:
            self.watcher.removePaths(paths)
        self.jobs.cancel("Navigation owner closed")
        self.close_client()
        self.dialog.close()
