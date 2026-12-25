"""Thin Code UI integration; the bound main process alone owns its draft."""

from datetime import datetime, timezone
import hashlib
import json
import weakref
from uuid import uuid4

from PySide6.QtCore import QEvent, QObject, QPoint, QTimer
from PySide6.QtGui import QAction
from shiboken6 import isValid

from feedback.code_policy import validate_code_metadata
from feedback.ui_selection import available_fields
from ui_common.context_picker.contracts import Observation, Rect, TargetRef, canonical_bytes
from ui_common.context_picker.picker import ContextPicker
from .transport import (FeedbackPublisher, FeedbackReceiver, canonical_ui_observation,
                        lease_identity, validate_draft_context)


def accept_observation(workspace, observation, expected_context):
    """Idempotence belongs to immutable observations, not a second draft store."""
    if workspace._closed:
        raise ValueError("The feedback workspace is closed")
    validate_code_metadata(observation.to_dict(), json.loads(observation.properties_json))
    for existing in workspace.draft.observations:
        if existing.id == observation.id:
            if canonical_bytes(existing.to_dict()) != canonical_bytes(observation.to_dict()):
                raise ValueError("Conflicting feedback observation identity")
            return "already_accepted"
    if expected_context != {"draft_id": workspace.draft.draft_id, "revision": workspace.draft.revision}:
        raise ValueError("The feedback draft changed during capture")
    _attach(workspace, (observation,))
    return "accepted"


def accept_ui_observations(workspace, observations, expected_context):
    if workspace._closed:
        raise ValueError("The feedback workspace is closed")
    for observation in observations:
        available_fields(observation)
    existing = {item.id: item for item in workspace.draft.observations}
    for observation in observations:
        if observation.id in existing and canonical_bytes(existing[observation.id].to_dict()) != canonical_bytes(observation.to_dict()):
            raise ValueError("Conflicting feedback observation identity")
    additions = tuple(item for item in observations if item.id not in existing)
    if not additions:
        return "already_accepted"
    if expected_context != {"draft_id": workspace.draft.draft_id, "revision": workspace.draft.revision}:
        raise ValueError("The feedback draft changed during capture")
    _attach(workspace, additions)
    return "accepted"


def _attach(workspace, observations):
    """What does not get into the message is taken back, except what had been attached before."""
    before = {item.number for item in workspace.draft.objects}
    workspace.draft.add_observations(observations)
    try:
        if not workspace.present_observations(tuple(item.id for item in observations)):
            raise ValueError("The references could not be inserted into the message")
    except Exception:
        for item in workspace.draft.objects:
            if item.number not in before:
                workspace.draft.remove(item.id)
        raise


def install_codegen_feedback_receiver(window, workspace):
    window_ref = weakref.ref(window)

    def accept(observation, expected_context):
        current = window_ref()
        if (current is None or not isValid(current)
                or observation.target.project_id != current.canvas_controller.data_manager.current_project_id):
            raise ValueError("The feedback project changed")
        return accept_observation(workspace, observation, expected_context)

    accept.feedback_context = lambda: {"draft_id": workspace.draft.draft_id, "revision": workspace.draft.revision}
    accept.feedback_workspace = workspace
    def accept_ui(observations, expected_context):
        current = window_ref()
        binding = getattr(current, "_code_navigation_session_binding", None) if current is not None else None
        if (current is None or not isValid(current) or binding is None
                or current.canvas_controller.data_manager.current_project_id != binding.project_id):
            raise ValueError("The feedback project changed")
        return accept_ui_observations(workspace, observations, expected_context)

    def open_chat(expected_context):
        current = window_ref()
        binding = getattr(current, "_code_navigation_session_binding", None) if current is not None else None
        if (current is None or not isValid(current) or binding is None
                or current.canvas_controller.data_manager.current_project_id != binding.project_id or workspace._closed
                or expected_context != accept.feedback_context()):
            raise ValueError("The feedback owner or draft changed")
        if not workspace.quick.present(()):
            raise ValueError("The feedback chat is unavailable")
        return "opened"

    accept.accept_ui = accept_ui
    accept.open_chat = open_chat
    window._code_feedback_sink = accept
    binding = getattr(window, "_code_navigation_session_binding", None)
    if binding is not None:
        bind_feedback_receiver(window, binding)


def bind_feedback_receiver(window, binding):
    accept = getattr(window, "_code_feedback_sink", None)
    if not callable(accept):
        workspace = getattr(getattr(window, "_feedback_binding", None), "workspace", None)
        if workspace is not None:
            install_codegen_feedback_receiver(window, workspace)
        return
    if callable(accept) and getattr(binding, "_feedback_receiver", None) is None:
        binding._feedback_context = accept.feedback_context
        binding._feedback_receiver = FeedbackReceiver(binding, accept,
            accept_ui=accept.accept_ui, open_chat=accept.open_chat)
        binding._publish(force=True)


class CodeFeedbackBinding(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.widget = window.codegen_widget
        self.host = self.widget.editor_session_controller.host
        self.host_token = uuid4().hex
        self.document_tokens = {}
        self.publisher = None
        self.pending = False
        self.quick_context = None
        self._published_kind = ""
        self.picker = ContextPicker(self)
        self.picker.finished.connect(self._quick_finished)
        self.picker.cancelled.connect(self._quick_cancelled)
        self.action = QAction(self)
        self.action.setObjectName("codegenAttachSelectedCode")
        self.action.triggered.connect(self.capture)
        self.menu = window.menuBar().addMenu("")
        self.menu.setObjectName("codegenFeedbackMenu")
        self.menu.addAction(self.action)
        self.view_action = QAction(self)
        self.view_action.setObjectName("codegenAdjustViewAction")
        self.view_action.triggered.connect(self.adjust_view)
        self.menu.addAction(self.view_action)
        window.installEventFilter(self)
        from gui.feedback.header_controls import install_feedback_header
        install_feedback_header(window, self.quick_feedback)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.menu.setTitle(self.tr("Обратная связь"))
        self.action.setText(self.tr("Приложить выделенный код (текст будет включён)…"))
        self.action.setToolTip(self.tr("Включить до 8 КиБ выделенного текста в черновик обратной связи."))
        self.view_action.setText(self.tr("Настроить вид…"))

    def adjust_view(self):
        from application_plugins.view_adjustments import view_adjustments
        from application_plugins.view_chooser import choose_control

        if not choose_control(self.window, view_adjustments(self.widget.settings_manager)):
            self._status(self.tr("Завершите текущее действие перед выбором элемента."))

    def _status(self, text):
        self.window.statusBar().showMessage(text, 8000)

    def _destination(self):
        navigation = self.widget.code_navigation_controller
        adapter = navigation.adapter
        if adapter is None and navigation.index is not None:
            from ..navigation.registry import selector_for_project
            adapter = selector_for_project(navigation.index.catalog.project_id)
        main = getattr(adapter, "main_window", None)
        if main is not None and isValid(main) and not callable(getattr(main, "_code_feedback_sink", None)):
            workspace = getattr(getattr(main, "_feedback_binding", None), "workspace", None)
            if workspace is not None:
                install_codegen_feedback_receiver(main, workspace)
        sink = getattr(main, "_code_feedback_sink", None)
        if callable(sink) and main is not None and isValid(main):
            project_id = main.canvas_controller.data_manager.current_project_id
            if navigation.index is None or navigation.index.catalog.project_id != project_id:
                raise ValueError("The Code workspace no longer belongs to this project")
            return project_id, sink, None, validate_draft_context(sink.feedback_context()), None
        client = navigation.client
        if client is None:
            raise ValueError("No bound feedback owner")
        selector, code = client._live_controls()
        return (client.project_id, None, client, validate_draft_context(selector.get("feedback_context")),
                lease_identity(selector, code))

    def _picker_surfaces(self, register):
        register(self.window)

    def quick_feedback(self, surface):
        if self.quick_context is not None or self.picker.state != "idle":
            return
        QTimer.singleShot(0, lambda: self._begin_quick_feedback(surface))

    def _begin_quick_feedback(self, surface):
        if (self.quick_context is not None or self.picker.state != "idle"
                or not isValid(self.window) or not isValid(surface)
                or self.publisher is not None and self.publisher.pending is not None):
            return
        try:
            project_id, sink, client, draft_context, lease = self._destination()
            navigation = self.widget.code_navigation_controller
            self.quick_context = (navigation.root, navigation.project_path, project_id,
                                  sink, client, draft_context, lease)
            if sink is not None:
                workspace = getattr(sink, "feedback_workspace", None)
                if workspace is None:
                    raise ValueError("The feedback workspace is unavailable")
                registered = getattr(self, "_shared_picker_registered", set())
                def register(widget):
                    if id(widget) not in registered:
                        workspace.register_surface(widget, "codegen-ui:" + self.host_token)
                        registered.add(id(widget))
                self._picker_surfaces(register)
                self._shared_picker_registered = registered
                self.quick_context = None
                if not workspace.quick_feedback(surface):
                    self._status(self.tr("Завершите текущее действие перед выбором объектов."))
                return
            registered = getattr(self, "_local_picker_registered", set())
            def register(widget):
                if id(widget) not in registered:
                    self.picker.register_surface(widget, "codegen-ui:" + self.host_token)
                    registered.add(id(widget))
            self._picker_surfaces(register)
            self._local_picker_registered = registered
            if not self.picker.start(primary_surface=surface):
                raise ValueError("The feedback picker is unavailable")
        except (ValueError, RuntimeError, TypeError):
            self.quick_context = None
            self._status(self.tr("Откройте Screph Code из связанного Selector и завершите текущее действие."))

    def _quick_finished(self, observations):
        self._finish_quick(observations)

    def _quick_cancelled(self):
        self._finish_quick(())

    def _finish_quick(self, observations):
        context, self.quick_context = self.quick_context, None
        if context is None:
            return
        try:
            project_id, sink, client, draft_context, lease = self._destination()
            navigation = self.widget.code_navigation_controller
            if context != (navigation.root, navigation.project_path, project_id,
                           sink, client, draft_context, lease) or sink is not None:
                raise ValueError("Feedback destination changed")
            publisher = self._publisher(client)
            if observations:
                publisher.publish_ui(tuple(canonical_ui_observation(item) for item in observations),
                                     draft_context, expected_lease=lease)
                self._published_kind = "ui"
            else:
                publisher.open_chat(draft_context, expected_lease=lease)
                self._published_kind = "chat"
            self._status(self.tr("Открываем связанную обратную связь…"))
        except (ValueError, RuntimeError, TypeError, OSError):
            self._status(self.tr("Связанный Selector или черновик изменились. Повторите выбор."))

    def _publisher(self, client):
        if self.publisher is None or self.publisher.client is not client:
            if self.publisher is not None:
                self.publisher.deleteLater()
            self.publisher = FeedbackPublisher(client, self)
            self.publisher.completed.connect(self._published)
        return self.publisher

    def _published(self, outcome):
        kind, self._published_kind = self._published_kind, ""
        if kind == "code":
            self._completed(outcome)
        else:
            self._status(self.tr("Обратная связь открыта в связанном Selector.") if outcome == "accepted"
                         else self.tr("Не удалось открыть обратную связь: связанное окно или черновик изменились."))

    def capture(self):
        if self.pending or (self.publisher is not None and self.publisher.pending is not None):
            return
        try:
            project_id, sink, client, draft_context, lease = self._destination()
            navigation = self.widget.code_navigation_controller
            context = (navigation.root, navigation.project_path, project_id, sink, client, draft_context, lease)
            self.pending = True
            self.action.setEnabled(False)
            self.host.selection_captures.capture(
                lambda result, error: self._captured(context, result, error), owner=self)
        except (ValueError, RuntimeError):
            self.pending = False
            self.action.setEnabled(True)
            self._status(self.tr("Выделите код в текущем документе и откройте Screph Code из связанного Selector."))

    def _captured(self, context, result, error):
        self.pending = False
        self.action.setEnabled(True)
        try:
            if error or result is None:
                raise ValueError("Selection capture failed")
            project_id, sink, client, draft_context, lease = self._destination()
            navigation = self.widget.code_navigation_controller
            if context != (navigation.root, navigation.project_path, project_id, sink, client, draft_context, lease):
                raise ValueError("Feedback destination changed")
            token_key = result["document_id"], result["generation"]
            token = self.document_tokens.setdefault(token_key, uuid4().hex)
            # Keep only live bindings; tokens are local addresses, never paths.
            self.document_tokens = {key: value for key, value in self.document_tokens.items()
                if (binding := self.host.bridge.document_binding(key[0])) is not None
                and binding["generation"] == key[1]}
            properties = {"schema": "editor-feedback.v1", "host_token": self.host_token,
                "document_token": token, "generation": result["generation"],
                "document_version": result["document_version"], "range": result["range"],
                "excerpt": result["excerpt"], "excerpt_sha256": hashlib.sha256(result["excerpt"].encode("utf-8")).hexdigest(),
                "language": result["language"], "revision_status": "exact"}
            target = TargetRef("code", "codegen", json.dumps([self.host_token, token], separators=(",", ":")),
                               f'{result["generation"]}:{result["document_version"]}', project_id)
            view = self.host.editor.widget()
            point = view.mapToGlobal(QPoint())
            observation = Observation(uuid4().hex, target, "codegen:" + self.host_token,
                datetime.now(timezone.utc).isoformat(), self.tr("Выделенный код"),
                Rect(point.x(), point.y(), max(1, view.width()), max(1, view.height())),
                canonical_bytes(properties).decode("utf-8"), level="code")
            validate_code_metadata(observation.to_dict(), properties)
            if sink is not None:
                sink(observation, draft_context)
                self._completed("accepted")
            else:
                self._publisher(client).publish(observation, draft_context, expected_lease=lease)
                self._published_kind = "code"
                self.action.setEnabled(False)
                self._status(self.tr("Ожидание подтверждения добавления в черновик…"))
        except (ValueError, TypeError, RuntimeError, OSError):
            self._completed("unavailable")

    def _completed(self, outcome):
        self.action.setEnabled(True)
        self._status(self.tr("Выделенный код добавлен в черновик обратной связи.") if outcome == "accepted"
                     else self.tr("Добавление не подтверждено: документ или связанное окно изменились. Прежние вложения сохранены."))

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        elif event.type() == QEvent.Type.Close:
            self.host.selection_captures.cancel()
            self.picker.cancel()
            if self.publisher is not None:
                self.publisher.cancel()
        return False


def install_codegen_feedback(window):
    window._code_feedback_binding = CodeFeedbackBinding(window)
