"""Receipt-bound presentation of real Agent changes; never an execution engine."""
from __future__ import annotations

from dataclasses import replace
import logging

from PySide6.QtCore import QEvent, QObject, QTimer, Signal
from PySide6.QtWidgets import QScrollArea, QWidget
from shiboken6 import isValid

from ai_agent.contracts import ActionStatus
from ai_agent.settings_access import AIAgentSettingsAccess
from ui_common.action_presentation import ActionPresentation, ActionPresentationStep
from .capture_action_presentation import CaptureActionPresentation
from .cv_action_presentation import CVActionPresentation
from .sequence_action_presentation import SequenceActionPresentation
from .selector_action_navigation import SelectorActionNavigation

logger = logging.getLogger(__name__)


class AgentActionPresentationController(QObject):
    """The manual and delegated approval paths use the same observed change.

    ``full`` paces the task continuation until the receipt has been shown.
    ``optimized`` never holds the continuation: the presentation runs while the
    agent works and the next applied action interrupts an unfinished one.
    """

    # Emitted when the optimized mode cut an unfinished presentation short.
    interrupted = Signal(str)

    def __init__(self, workspace):
        super().__init__(workspace)
        self.workspace = workspace
        self.presenter = ActionPresentation(self)
        self.presenter.finished.connect(self._presentation_finished)
        self._restores = []
        self._generation = 0
        self._pending_present = False
        self._idle_callbacks = []
        self._scheduled_callbacks = []
        self._display_mode = self._read_display_mode()
        # SettingsManager is Qt-free. Observe persisted changes only while a
        # receipt is active; this also covers external settings pages/reset.
        self._settings_watch = QTimer(self)
        self._settings_watch.setInterval(33)
        self._settings_watch.timeout.connect(self.apply_settings)
        self.last_action = ""
        workspace.installEventFilter(self)

    def eventFilter(self, watched, event):
        # Qt can deliver teardown events while Python is clearing a collected
        # workspace/controller cycle. There is then no live projection to stop.
        workspace = getattr(self, "workspace", None)
        if watched is workspace and event.type() in (QEvent.Type.Close, QEvent.Type.LanguageChange):
            self.cancel(continue_task=event.type() == QEvent.Type.LanguageChange)
        return False

    def cancel(self, *, continue_task=False):
        callbacks = (self._idle_callbacks + [callback for callback, _ in self._scheduled_callbacks]
                     if continue_task else [])
        previous_generation = self._generation
        self._generation += 1
        generation = self._generation
        self._pending_present = False
        self._idle_callbacks = []
        self._scheduled_callbacks = []
        self._settings_watch.stop()
        self.presenter.cancel()
        self._restore()
        compact_chat = getattr(self.workspace, "_compact_chat", None)
        if compact_chat is not None:
            compact_chat.presentation_finished(previous_generation)
        if callbacks and generation == self._generation:
            # Retranslation drops obsolete captions without revoking the task.
            self._idle_callbacks = callbacks
            self._presentation_finished()

    def _read_display_mode(self):
        return AIAgentSettingsAccess(self.workspace.runtime.settings_manager).action_display_mode()

    @property
    def show_actions(self):
        return self._read_display_mode() != "quiet"

    @property
    def paces_continuation(self):
        return self._read_display_mode() == "full"

    def apply_settings(self):
        """Drop old feedback without issuing authority or reviving a Stop."""
        compact_chat = getattr(self.workspace, "_compact_chat", None)
        if compact_chat is not None:
            compact_chat.apply_settings()
        mode = self._read_display_mode()
        if mode == self._display_mode:
            return
        self._display_mode = mode
        if mode == "quiet":
            self.cancel(continue_task=True)
        elif mode == "optimized" and self._idle_callbacks:
            # The presentation keeps running; only the held task continues.
            callbacks, self._idle_callbacks = self._idle_callbacks, []
            generation = self._generation
            for callback in callbacks:
                self._scheduled_callbacks.append((callback, generation))
                QTimer.singleShot(0, self, lambda callback=callback: self._continue(callback, generation))

    @property
    def active(self):
        """Include the deferred layout turn before the presenter has started."""
        return self._pending_present or self.presenter.active

    def defer_until_idle(self, callback):
        """Pace an owner's continuation, never repeat an applied operation."""
        if not self.active or not self.paces_continuation:
            return False
        self._idle_callbacks.append(callback)
        return True

    def _presentation_finished(self):
        generation = self._generation
        self._restore()
        if generation != self._generation:
            return
        callbacks, self._idle_callbacks = self._idle_callbacks, []
        for callback in callbacks:
            self._scheduled_callbacks.append((callback, generation))
            QTimer.singleShot(0, self, lambda callback=callback: self._continue(callback, generation))
        self._settings_watch.stop()
        compact_chat = getattr(self.workspace, "_compact_chat", None)
        if compact_chat is not None:
            compact_chat.presentation_finished(generation)

    def _continue(self, callback, generation):
        try:
            self._scheduled_callbacks.remove((callback, generation))
        except ValueError:
            return
        if generation == self._generation and isValid(self.workspace):
            callback()

    def execute(self, request, operation):
        """Call the authoritative operation exactly once, even if display fails."""
        interrupted = (self.last_action if self.active and self.show_actions and not self.paces_continuation
                       else "")
        self.cancel()
        if interrupted:
            self.interrupted.emit(interrupted)
        self.apply_settings()
        if not self.show_actions:
            return operation()
        generation = self._generation
        provider = None
        before = None
        try:
            adapters = self._adapters()
            panel = getattr(adapters.get("cv"), "cv", None)
            if request.kind.startswith("cv.") and isinstance(panel, QWidget) and isValid(panel):
                provider = (SequenceActionPresentation(panel) if request.kind.startswith("cv.sequence.")
                            else CVActionPresentation(panel))
            capture = getattr(adapters.get("capture"), "capture_widget", None)
            if request.kind.startswith("capture.") and isinstance(capture, QWidget) and isValid(capture):
                provider = CaptureActionPresentation(capture)
            if provider is not None:
                before = provider.capture(request.kind)
        except Exception:
            logger.warning("agent.presentation.capture_failed kind=%s", request.kind)
        result = operation()
        if (result.status != ActionStatus.APPLIED or generation != self._generation
                or not self.show_actions):
            return result
        try:
            # Bind all delayed work to this exact chat/project and presentation.
            context = self.workspace.context
            session_id = self.workspace.store.session_id
            captured_project = str(getattr(context, "project_path", ""))
            project = captured_project
            if request.kind == "project.save_current":
                # The receipt advances task/project identity before the queued
                # cue starts. Bind this cue to that exact saved destination.
                project = str(result.output_payload.get("saved_project_path") or project)
            def context_current(expected_project):
                return (isValid(self.workspace) and generation == self._generation
                        and session_id == self.workspace.store.session_id
                        and expected_project == str(getattr(self.workspace.context, "project_path", "")))
            def current():
                return context_current(project)
            adapter = self._routed_adapter(request)
            describe = getattr(adapter, "presentation_steps", None)
            steps = (describe(request, result) if callable(describe)
                     else provider.describe(request.kind, before, result) if provider is not None else [])
            if callable(describe) and steps is None:
                # An asynchronous owner will supply its acknowledged receipt.
                return result
            if not context_current(captured_project) or not self.show_actions:
                return result
            if not steps:
                steps = self._surface_steps(request, result)
            guarded = []
            for step in steps:
                guard, reveal = step.is_current, step.reveal
                guarded.append(replace(
                    step,
                    is_current=lambda guard=guard: current() and (guard is None or guard()),
                    reveal=lambda step=step, reveal=reveal: self._reveal(step, reveal),
                ))
            self.last_action = request.kind
            # Parameter owners can rebuild their controls during apply. Let Qt
            # mount the new widgets before resolving the visual targets.
            self._pending_present = True
            self._settings_watch.start()
            QTimer.singleShot(0, self, lambda: self._present(guarded, generation, request.kind))
        except Exception:
            # A painting/visibility failure must not change the mutation receipt.
            self.cancel()
            logger.warning("agent.presentation.display_failed kind=%s", request.kind)
        return result

    def _present(self, steps, generation, kind):
        self.apply_settings()
        if generation != self._generation:
            return
        self._pending_present = False
        try:
            self.presenter.present(steps)
        except Exception:
            # Unavailable feedback does not strand an otherwise valid task.
            # Explicit Stop still discards every queued continuation in cancel.
            if generation == self._generation:
                self.presenter.cancel()
                self._presentation_finished()
            logger.warning("agent.presentation.display_failed kind=%s", kind)

    def _adapters(self):
        return getattr(getattr(self.workspace.runtime, "action_router", None), "adapters", {})

    def _routed_adapter(self, request):
        """Use the action registry route, never infer an owner from its prefix."""
        router = getattr(self.workspace.runtime, "action_router", None)
        registry = getattr(router, "registry", None)
        spec = registry.get(request.kind) if registry is not None else None
        return self._adapters().get(spec.adapter_key) if spec is not None else None

    def _surface_steps(self, request, result):
        adapters = self._adapters()
        target = None
        if request.kind.startswith("capture."):
            capture = getattr(adapters.get("capture"), "capture_widget", None)
            if isinstance(capture, QWidget):
                target = capture
                # Capture's own bar is the visible projection of timeline edits.
                ui = getattr(getattr(getattr(capture, "controller", None), "view", None), "ui_manager", None)
                bar = getattr(ui, "capture_bar", None)
                if "timeline" in request.kind and isinstance(bar, QWidget):
                    target = bar.timeline_widget() if callable(getattr(bar, "timeline_widget", None)) else bar
        elif request.kind.startswith("canvas."):
            canvas = getattr(adapters.get("selector_commands"), "canvas", None)
            target = getattr(canvas, "view", None)
        elif request.kind.startswith("project."):
            panel = getattr(adapters.get("cv"), "cv", None)
            selector = getattr(panel, "mw", None)
            tools = getattr(selector, "tools_panel", None)
            name = "recording_codegen_btn" if request.kind == "project.handoff_to_code" else "save_btn"
            target = getattr(tools, name, None)
        if not isinstance(target, QWidget) or not isValid(target):
            # Other owners still show their actual receipt on the Agent surface.
            target = self.workspace.views.status_label
        text = self.tr("Изменение применено") + "\n" + str(result.message or request.kind)[:420]
        return [ActionPresentationStep(target.window(), lambda: target, text)]

    def _reveal(self, step, reveal):
        generation = self._generation
        def current():
            return isValid(self) and generation == self._generation and self.show_actions

        target = step.resolve()
        widget = target if isinstance(target, QWidget) else getattr(target, "widget", None)
        if not isinstance(widget, QWidget) or not isValid(widget):
            return
        panel = getattr(self._adapters().get("cv"), "cv", None)
        navigation = SelectorActionNavigation(panel)
        if not navigation.reveal(widget, current=current, remember=self._restores.append):
            return False
        ancestors = []
        node = widget.parentWidget()
        while node is not None:
            ancestors.append(node)
            node = node.parentWidget()
        for node in reversed(ancestors):
            if not current() or not isValid(node) or not isValid(widget):
                return False
            if isinstance(node, QScrollArea):
                node.ensureWidgetVisible(widget, 16, 16)
        if current() and reveal is not None:
            restored_view = reveal()
            if callable(restored_view):
                if current():
                    self._restores.append(restored_view)
                else:
                    # Stop may arrive from a visibility signal before the
                    # callback returns its cleanup. Do not retain it in a new
                    # generation or leave this temporary view revealed.
                    restored_view()
            if restored_view is False:
                return False
        if current():
            compact_chat = getattr(self.workspace, "_compact_chat", None)
            if compact_chat is not None:
                compact_chat.present_target(step.resolve(), generation=generation)
        return current()

    def _restore(self):
        restores, self._restores = self._restores, []
        for restore in reversed(restores):
            try:
                restore()
            except (RuntimeError, ReferenceError):
                pass
