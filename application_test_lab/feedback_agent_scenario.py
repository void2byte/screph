"""Real picker, review and handoff to Screph Code, without transport fixtures or model sends."""
from __future__ import annotations

from hashlib import sha256
import os
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from .feedback_interaction import choose_at, click
from .journeys.base import LiveJourneyExecution, PrerequisiteUnavailable
from .runtime_cleanup import register_runtime_cleanup, runtime_cleanup_result


SCENARIO_ID = "app.feedback.agent-tasks"
DEFAULTS = {"step_delay_ms": 80, "screenshots": True, "support_roundtrip": True, "latency_budget_ms": 1000}


def create(context, parameters=None, parent=None):
    return FeedbackAgentExecution(context, parameters=parameters, parent=parent)


def _select(combo, index, name):
    """Use the real keyboard selection signal, independent of translated labels."""
    if index < 0 or not combo.isVisible() or not combo.isEnabled():
        raise AssertionError("Required context choice is unavailable: " + name)
    combo.setFocus()
    QTest.keyClick(combo, Qt.Key.Key_Home)
    for _ in range(index):
        QTest.keyClick(combo, Qt.Key.Key_Down)
    if combo.currentIndex() != index:
        raise AssertionError("The real combo gesture did not select " + name)


def _new_dialogue(combo):
    """The place of the new dialogue of the Screph agent: Screph Code is offered beside it."""
    rows = [combo.itemData(index) for index in range(combo.count())]
    return next((index for index, row in enumerate(rows)
                 if getattr(row, "own", False) and not row.conversation_id), -1)


def _pixel_digest(image):
    if image.isNull():
        raise ValueError("The reviewed image is empty")
    rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return sha256(f"{rgba.width()}x{rgba.height()}:".encode() + bytes(rgba.constBits())).hexdigest()


def _assert_packet_binding(prepared, expected):
    """Check the actual worker DTO against the exact draft approved in the UI."""
    receipt, payload, images = prepared.values()
    for key in ("draft_id", "revision", "text", "context", "media"):
        if payload[key] != expected[key]:
            raise AssertionError("Reviewed packet differs from its approved draft: " + key)
    if receipt["media_count"] != len(expected["media"]) or len(images) != len(expected["media"]):
        raise AssertionError("Reviewed packet lost an approved image")
    return receipt, payload, images


def _verify_pixels(prepared, expected_pixel_digest):
    """Worker-only read: verify the public package, then exact decoded pixels."""
    from feedback.agent_context import prepare_context_task

    verified = prepare_context_task(prepared.receipt)
    receipt, payload, paths = verified.values()
    digests = []
    for path, descriptor in zip(paths, payload["media"], strict=True):
        data = Path(path).read_bytes()
        if sha256(data).hexdigest() != descriptor["sha256"]:
            raise AssertionError("Approved PNG changed before pixel verification")
        digests.append(_pixel_digest(QImage.fromData(data, "PNG")))
    if digests != [expected_pixel_digest]:
        raise AssertionError("Published PNG pixels differ from the approved review")
    return {"document_sha256": receipt["document_sha256"],
            "image_sha256": [item["sha256"] for item in payload["media"]],
            "pixel_sha256": digests, "verified": True}


class FeedbackAgentExecution(LiveJourneyExecution):
    def __init__(self, context, *, parameters=None, parent=None):
        super().__init__(context, scenario_id=SCENARIO_ID, parameters={**DEFAULTS, **(parameters or {})},
                         journey=_journey, parent=parent, prepare=False, manage_canvas=False,
                         before_selector=self._preconditions)
        self._verification = None
        self._drain_deadline = None
        self._task_windows = []

    def _preconditions(self, _run):
        app = QApplication.instance()
        if (not os.environ.get("SCREPH_CONFIG_DIR") or app.property("screph.test_mode") is not True
                or not hasattr(self.context, "model_budget")):
            raise PrerequisiteUnavailable("An isolated managed Application Test Lab process is required")
        selector = self.context.ensure_selector()
        binding = getattr(selector, "_feedback_binding", None)
        if binding is None:
            raise PrerequisiteUnavailable("Selector feedback composition is unavailable")
        workspace = binding.workspace
        if (workspace.draft.text or workspace.draft.observations or workspace.draft.media
                or workspace.picker.state != "idle" or workspace.media_capture.busy
                or workspace.agent_handoff.busy or workspace._session is not None):
            raise PrerequisiteUnavailable("Use an empty isolated feedback draft with no active support session")
        self.defer(selector.restoreGeometry, selector.saveGeometry())
        self.defer(selector.setWindowState, selector.windowState())
        self.defer(selector.setVisible, selector.isVisible())

    def start(self):
        try:
            super().start()
        except PrerequisiteUnavailable as error:
            self._finish(str(error), blocked=True)
        except Exception as error:
            self._finish(str(error))

    def _finish(self, error="", details="", *, blocked=False):
        if self.done:
            return
        # Runtime leases precede base cleanup: settings and draft restoration
        # must not race a late native close callback of Screph Code.
        outcome = runtime_cleanup_result(self, error, details, blocked=blocked)
        if any(lease.timed_out for lease in self._task_windows):
            self.context.session_tainted = True
        if outcome is None:
            return
        error, details, blocked = outcome
        if any(lease.timed_out or lease.error for lease in self._task_windows):
            self.context.session_tainted = True
            error = (error + "; owned task window cleanup failed or exceeded its deadline").lstrip("; ")
            blocked = False
        # Keep both owners alive until their filesystem jobs drain, including
        # cancellation and failures. No nested event loop or blocking join.
        from PySide6.QtCore import QTimer
        controller = self._verification
        workspace = getattr(self, "feedback_workspace", None)
        pending = bool(controller is not None and controller.is_running)
        pending = pending or bool(workspace is not None and (
            workspace.agent_handoff.busy or workspace.media_capture._active is not None
            or workspace.media_capture._io.busy))
        if pending:
            if self._drain_deadline is None:
                self._drain_deadline = monotonic() + 25
            if workspace is not None:
                workspace.agent_handoff.cancel()
                workspace.media_capture.cancel()
            if controller is not None:
                controller.cancel("Feedback scenario is finishing")
            if monotonic() < self._drain_deadline:
                self.timer.stop()
                QTimer.singleShot(25, lambda: self._finish(error, details, blocked=blocked))
                return
            self.context.session_tainted = True
            error = (error + "; feedback filesystem owner did not drain within 25 seconds").lstrip("; ")
            blocked = False
        super()._finish(error, details, blocked=blocked)


def _new_task_windows(baseline):
    from ide_interaction.codegen.gui.codegen_window import CodegenWindow

    return [window for window in QApplication.topLevelWidgets()
            if isinstance(window, CodegenWindow) and id(window) not in baseline and window.isVisible()]


class _OwnedTaskWindow:
    """Keep the plan alive through the production close."""
    def __init__(self, window, *, timeout_seconds=45):
        self.window = window
        self.timeout_seconds = timeout_seconds
        self.deadline = None
        self.timed_out = False
        self.error = ""

    @property
    def complete(self):
        return not isValid(self.window)

    def cleanup_ready(self):
        if self.deadline is None:
            self.deadline = monotonic() + self.timeout_seconds
            if isValid(self.window):
                try:
                    # Code's production close is asynchronous and owns its
                    # status/LSP/plugin acknowledgement. A hidden widget is not
                    # proof that it has finished.
                    self.window.close()
                except Exception as error:
                    self.error = type(error).__name__
        if not self.complete and monotonic() >= self.deadline:
            self.timed_out = True
        # A timeout is evidence of failure, never permission to restore settings
        # while a native owner is alive. The managed Lab owns a stuck process.
        return self.complete

    def cleanup_evidence(self):
        return {"owner": "feedback.agent_task",
                "cleanup_complete": self.complete,
                "window_destroyed": not isValid(self.window),
                "timed_out": self.timed_out, "error": self.error}


def _clear_owned_draft(workspace):
    workspace.picker.cancel()
    workspace.media_capture.cancel()
    dialog = workspace._dialog
    if dialog is not None and isValid(dialog):
        dialog.local.draft_actions.clear_action.trigger()
        dialog.close()
    else:
        workspace.clear_draft()


def _journey(run):
    main = run.context.application.main_window
    workspace = run.feedback_workspace = run.selector._feedback_binding.workspace
    if main._feedback_binding.workspace is not workspace:
        raise AssertionError("The real application windows do not share the feedback owner")
    run.defer(_clear_owned_draft, workspace)
    run.defer(main.restoreGeometry, main.saveGeometry())
    run.defer(main.setWindowState, main.windowState())
    run.defer(main.setVisible, main.isVisible())
    run.preserve_setting("ai_agent.enabled", True)
    budget_before = run.context.model_budget.snapshot()
    # No replacement draft, recipient factory, provider, transport or UI owner.
    prepared_values = []
    def observed(_generation, value):
        prepared_values.append(value)
    workspace.agent_handoff.io.finished.connect(observed)
    run.defer(workspace.agent_handoff.io.finished.disconnect, observed)
    main.showNormal()
    main.raise_()
    main.activateWindow()
    yield run.settle(.15)
    previous_row = main.nav_list.currentRow()
    choose_at(run, main, main.nav_list.viewport(), main.nav_list.viewport().rect().center(),
              key="settings.navigation")
    run.check("Реальный picker не выполняет выбранный UI control", previous_row,
              main.nav_list.currentRow(), matches=previous_row == main.nav_list.currentRow())
    dialog = workspace._dialog
    if dialog is None or not dialog.isVisible():
        raise AssertionError("Picker Done did not open the shared reviewed draft")
    run.defer(dialog.close)
    ui = workspace.draft.observations[-1]
    run.check("Выбран реальный UI элемент", "ui/settings.navigation", ui.target.key,
              matches=ui.target.kind == "ui" and ui.target.key == "settings.navigation")
    yield run.wait(lambda: _new_dialogue(dialog.recipient) >= 0, "The new dialogue of the Screph agent is offered", 10)
    _select(dialog.recipient, _new_dialogue(dialog.recipient), "new dialogue")
    dialog.editor.moveCursor(QTextCursor.MoveOperation.Start)
    dialog.editor.insertPlainText("Application Test Lab: improve this reviewed interface. ")
    if run.parameters["support_roundtrip"] and (not workspace._support or not workspace._support[1]):
        before = workspace.draft.to_dict()
        _select(dialog.recipient, dialog.recipient.findData("support"), "support")
        run.check("Получатель Поддержка показывает свою поверхность", True,
                  dialog.is_support_destination, matches=dialog.is_support_destination)
        if dialog.chat is not None:
            forward = next(action for action in dialog.chat.draft_actions_menu.actions()
                           if action.objectName() == "feedbackForwardToAgentAction")
            forward.trigger()
            route = "support_composer_action"
        else:
            route = "offline_support_recipient"
        # The action chooses the agent the person wrote to last.
        _select(dialog.recipient, _new_dialogue(dialog.recipient), "new dialogue")
        run.check("Возврат от Поддержки к Агенту сохраняет общий черновик", before,
                  workspace.draft.to_dict(), matches=workspace.draft.to_dict() == before
                  and dialog.recipient.currentIndex() == _new_dialogue(dialog.recipient))
        run.final_evidence["support_to_agent"] = route
    elif run.parameters["support_roundtrip"]:
        run.final_evidence["support_to_agent"] = {
            "status": "not_run", "reason": "online_support_requires_its_own_transport_qualification"}

    # Explicit real window-region gesture; no Canvas/source identity is invented.
    yield run.wait(lambda: workspace.picker.can_start_for(main), "Region owner is ready after recipient selection", 5)
    click(run, dialog.local.region_button)
    yield run.wait(lambda: workspace.media_capture.region.active, "Real region picker started", 5)
    bounds = main.nav_list.geometry()
    origin = main.nav_list.mapTo(main, QPoint(12, 12))
    end = origin + QPoint(min(180, bounds.width() - 24), min(100, bounds.height() - 24))
    QTest.mousePress(main, Qt.MouseButton.LeftButton, pos=origin)
    QTest.mouseMove(main, end)
    QTest.mouseRelease(main, Qt.MouseButton.LeftButton, pos=end)
    yield run.wait(lambda: workspace.media_capture._review is not None,
                   "Real image approval review is visible", 5)
    review = workspace.media_capture._review
    expected_pixel_digest = _pixel_digest(review.canvas.image)
    click(run, review.approve_button)
    yield run.wait(lambda: not workspace.media_capture.busy and len(workspace.draft.media) == 1,
                   "Approved PNG and descriptor were added through the media owner", 15)
    dialog = workspace._dialog
    dialog.show()
    dialog.raise_()
    run.check("Одобренный снимок ссылается на исходное Qt окно", "widget-render",
              workspace.draft.media[0].capture_kind,
              matches=workspace.draft.media[0].capture_kind == "widget-render"
              and workspace._last_window() is main)
    before = workspace.draft.to_dict()
    _select(dialog.task_kind, dialog.task_kind.findData("code"), "work with code")
    baseline = {id(window) for window in QApplication.topLevelWidgets()}
    expected = {"draft_id": workspace.draft.draft_id, "revision": workspace.draft.revision,
                "text": workspace.draft.text, "context": workspace.draft.task_context.to_dict(),
                "media": [descriptor.to_dict() for descriptor in workspace.draft.media]}
    click(run, dialog.open_task)
    yield run.wait(lambda: prepared_values and not workspace.agent_handoff.busy,
                   "Real worker published the reviewed packet", 20)
    prepared = prepared_values[-1]
    if prepared is None:
        raise AssertionError("The real reviewed context worker failed")
    yield run.wait(lambda: bool(_new_task_windows(baseline)), "A separate real Screph Code window opened", 30)
    windows = _new_task_windows(baseline)
    if len(windows) != 1:
        raise AssertionError("Handoff opened more than one task window")
    window = windows[0]
    lease = _OwnedTaskWindow(window)
    run._task_windows.append(lease)
    register_runtime_cleanup(run, lease)
    receipt, payload, images = _assert_packet_binding(prepared, expected)
    _verify_code(window, receipt, payload, images)
    run.check("Новый draft не отправлен", "draft only", "draft only")
    run.check("Передача не меняет исходный черновик", before,
              workspace.draft.to_dict(), matches=before == workspace.draft.to_dict())
    from runtime.qt_jobs import QtJobController
    results = []
    controller = run._verification = QtJobController(run)
    controller.finished.connect(results.append)
    controller.start("test_lab.feedback_agent.verify_pixels",
                     lambda _request, _token: _verify_pixels(prepared, expected_pixel_digest), timeout_seconds=15)
    yield run.wait(lambda: bool(results), "Worker verified exact approved packet pixels", 20)
    if not results[0].ok:
        raise AssertionError("Approved packet pixel verification failed")
    evidence = {"draft_id": receipt["draft_id"], "revision": receipt["revision"],
                "media_count": receipt["media_count"], "automatic_send": False, **results[0].value}
    if run.parameters["screenshots"]:
        path = run.output / "reviewed-task.png"
        if not window.grab().save(str(path)):
            raise RuntimeError("Could not save the real staged task window")
        evidence["screenshot"] = str(path)
    run.final_evidence["task"] = evidence
    controller.deleteLater()
    run._verification = None
    yield run.wait(lease.cleanup_ready, "Owned task window closed", 50)
    run.check("Подтверждено освобождение окна задачи", True,
              lease.cleanup_evidence(), matches=lease.complete and not lease.timed_out and not lease.error)
    run.final_evidence["scope"] = "Real managed Qt UI; no model send, support submission, Canvas change or plugin activation"
    budget_after = run.context.model_budget.snapshot()
    keys = ("requests", "pending", "actual_tokens", "charged_tokens")
    run.check("Ни один модельный ход не запущен", {key: budget_before[key] for key in keys},
              {key: budget_after[key] for key in keys},
              matches=all(budget_before[key] == budget_after[key] for key in keys))
    run.final_evidence["model_requests_delta"] = budget_after["requests"] - budget_before["requests"]


def _verify_code(window, receipt, payload, images):
    widget = window.codegen_widget
    controller = widget.chat_attachment_controller
    paths = (Path(receipt["path"]) / "context.json", *(Path(path) for path in images))
    expected = {str(paths[0]): receipt["document_sha256"]}
    expected.update({str(path): media["sha256"] for path, media in zip(paths[1:], payload["media"], strict=True)})
    if (widget.chat_input.toPlainText() != payload["text"]
            or widget.agent_chat_controller.state.worker is not None
            or widget.agent_chat_controller.state.pending_request_meta
            or any(message["role"] == "user" for message in widget._chat.messages)
            or controller.pending_paths != paths or controller.expected_hashes_for(paths) != expected):
        raise AssertionError("Code handoff did not preserve an unsent draft and exact approved attachments")
    workspace = Path(widget.code_workspace_owner.binding()[0])
    from feedback.paths import get_feedback_dir
    if not workspace.is_relative_to(get_feedback_dir() / "agent_tasks") or not workspace.name.startswith("code-"):
        raise AssertionError("Code context task did not acquire its own workspace")
