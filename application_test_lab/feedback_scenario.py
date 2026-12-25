"""Managed application feedback journey; transport is explicitly a local fixture."""

import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QContextMenuEvent, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from .journeys.base import LiveJourneyExecution, PrerequisiteUnavailable
from .feedback_fixture import FeedbackHTTPFixture
from .feedback_interaction import PaintProbe, choose_at, click


class FeedbackJourneyExecution(LiveJourneyExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, scenario_id="app.feedback.journey", parameters=parameters,
                         journey=feedback_journey, parent=parent, before_selector=self._preconditions)

    def _preconditions(self, _run):
        if (not os.environ.get("SCREPH_CONFIG_DIR") or QApplication.instance().property("screph.test_mode") is not True
                or not hasattr(self.context, "model_budget")):
            raise PrerequisiteUnavailable("A managed Test Lab process with isolated configuration is required")
        screens = QApplication.screens()
        index = self.parameters["screen_index"]
        if index >= len(screens):
            raise PrerequisiteUnavailable(f"Requested screen {index} is unavailable; connected screens: {len(screens)}")
        self.final_evidence["displays"] = {"requested_screen": index,
            "available": [{"index": number, "geometry": list(screen.geometry().getRect()),
                           "available_geometry": list(screen.availableGeometry().getRect()),
                           "dpr": screen.devicePixelRatio()} for number, screen in enumerate(screens)],
            "multi_monitor_crossing": "untested; this run qualifies only the requested screen"}
        selector = self.context.ensure_selector()
        original_geometry, original_state, visible = selector.saveGeometry(), selector.windowState(), selector.isVisible()
        self.defer(selector.setVisible, visible)
        self.defer(selector.setWindowState, original_state)
        self.defer(selector.restoreGeometry, original_geometry)

    def start(self):
        try:
            super().start()
        except PrerequisiteUnavailable as error:
            self._finish(str(error), blocked=True)
        except Exception as error:
            self._finish(str(error))


def _save_window(run, widget, name):
    frame, available = widget.frameGeometry(), widget.screen().availableGeometry()
    if not available.contains(frame):
        raise AssertionError(f"Feedback window exceeds its work area: {frame.getRect()} / {available.getRect()}")
    accessible = []
    for button in (widget.chat.context_button, widget.chat.send_button,
                   widget.chat.delivery_panel.retry, widget.close_button):
        if not button.isVisible():
            continue
        widget.ensure_control_visible(button)
        position = button.mapTo(widget, button.rect().center())
        if not widget.rect().contains(position) or widget.childAt(position) is not button:
            raise AssertionError("A feedback action is not accessible after scrolling: " + button.objectName())
        accessible.append(button.objectName() or button.text())
    editor = widget.chat.message_edit
    widget.ensure_control_visible(editor)
    if not editor.isVisible():
        raise AssertionError("The inline feedback composer is not reachable")
    accessible.append(editor.objectName())
    widget.content_scroll.verticalScrollBar().setValue(0)
    path = run.output / (name + ".png")
    if run.parameters["screenshots"] and not widget.grab().save(str(path)):
        raise RuntimeError("Could not preserve feedback visual evidence")
    return {"path": str(path) if run.parameters["screenshots"] else None,
            "size": list(widget.size().toTuple()), "minimum_hint": list(widget.minimumSizeHint().toTuple()),
            "dpr": widget.devicePixelRatioF(), "frame": list(frame.getRect()),
            "available_geometry": list(available.getRect()), "reachable_controls": accessible}


def _reference_action(dialog, identity, name):
    """Open the actual composer link menu for one exact captured object."""
    from feedback.text_references import observation_url

    editor = dialog.chat.message_edit
    if not editor.isEnabled():
        raise AssertionError("The feedback composer is disabled while support is busy")
    url = observation_url(identity)
    cursor = QTextCursor(editor.document())
    block = editor.document().begin()
    while block.isValid():
        fragment_iterator = block.begin()
        while not fragment_iterator.atEnd():
            fragment = fragment_iterator.fragment()
            if fragment.isValid() and fragment.charFormat().anchorHref() == url:
                cursor.setPosition(fragment.position() + min(1, fragment.length() - 1))
                editor.setTextCursor(cursor)
                editor.ensureCursorVisible()
                dialog.ensure_control_visible(editor)
                point = editor.cursorRect(cursor).center()
                hit = editor._href_at(editor.cursorForPosition(point))
                QApplication.sendEvent(
                    editor.viewport(),
                    QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point,
                                      editor.viewport().mapToGlobal(point)),
                )
                menu = dialog.chat.context_review._menu
                if menu is None or not menu.isVisible():
                    raise AssertionError(
                        "The clicked context link did not open its menu: "
                        f"hit_exact={hit == url}, anchor_exact={editor.anchorAt(point) == url}, "
                        f"menu_created={menu is not None}, "
                        f"point=({point.x()}, {point.y()}), viewport={editor.viewport().rect().getRect()}, "
                        f"editor_visible={editor.isVisible()}, dialog_visible={dialog.isVisible()}"
                    )
                action = menu.findChild(QAction, name)
                if action is None:
                    raise AssertionError("The clicked context link has no action: " + name)
                return menu, action
            fragment_iterator += 1
        block = block.next()
    raise AssertionError("The selected context link is absent from the composer")


def _trigger_reference_action(dialog, identity, name):
    menu, action = _reference_action(dialog, identity, name)
    if not action.isEnabled():
        raise AssertionError("The selected context action is unavailable: " + name)
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())


def feedback_journey(run):
    try:
        from .feedback_scope import FeedbackTestScope
    except ImportError as error:
        raise PrerequisiteUnavailable("The support component is not available in this profile") from error
    main = run.context.application.main_window
    workspace = run.selector._feedback_binding.workspace
    if main._feedback_binding.workspace is not workspace:
        raise AssertionError("Settings and Selector do not share the actual feedback owner")
    # The helper repeats one lost reply itself, so the person sees a problem only after the second.
    fixture = FeedbackHTTPFixture(dropped_replies=2)
    run.defer(fixture.close)
    run.audit.watch("feedback_draft_restored", lambda: workspace.draft.to_dict())
    run.audit.watch("support_session_restored", lambda: id(workspace._session))
    scope = FeedbackTestScope(workspace, run.output, fixture.base_url, fixture.guest_token)
    run.defer(scope.close)
    run.final_evidence["feedback_cleanup"] = scope.cleanup_evidence
    run.audit.watch("feedback_owner_restored", lambda: id(main._feedback_binding.workspace))
    session = scope.session
    transport_errors, helper_states = [], []
    session.error_occurred.connect(lambda operation, error: transport_errors.append(
        {"operation": operation, "code": error.get("code")}))
    session.controller.helper_state_changed.connect(helper_states.append)
    run.final_evidence["transport_errors"] = transport_errors
    run.final_evidence["helper_states"] = helper_states
    old_main_geometry, old_main_state, visible = main.saveGeometry(), main.windowState(), main.isVisible()
    run.defer(main.setVisible, visible)
    run.defer(main.setWindowState, old_main_state)
    run.defer(main.restoreGeometry, old_main_geometry)
    settings_index = next(index for index, spec in enumerate(main._page_specs) if spec["attr"] == "settings_tab")
    main._ensure_page_widget(settings_index)
    theme = main.settings_tab.theme_combo
    run.audit.watch("theme", theme.currentIndex)
    run.defer(theme.setCurrentIndex, theme.currentIndex())
    selected_screen = QApplication.screens()[run.parameters["screen_index"]]
    available = selected_screen.availableGeometry()
    for window in (main, run.selector):
        window.showNormal()
        window.windowHandle().setScreen(selected_screen)
        window.setGeometry(available.x() + 16, available.y() + 24,
                           min(1280, available.width() - 32), min(900, available.height() - 48))
    run.final_evidence["screenshots"] = []
    probe = PaintProbe(run.selector.canvas_view, run.performance, run.parameters["latency_budget_ms"], run)
    run.defer(probe.close)
    subject = run.scene.add("feature", (90, 80, 230, 175), name="Feedback fixture")
    for theme_index, theme_name in ((1, "light"), (2, "dark")):
        if theme_index >= theme.count():
            raise PrerequisiteUnavailable("Both standard light and dark themes are required")
        theme.setCurrentIndex(theme_index)
        main.raise_()
        main.activateWindow()
        yield run.settle(.15)
        row_before = main.nav_list.currentRow()
        old = choose_at(run, main, main.nav_list.viewport(), main.nav_list.viewport().rect().center(), key="settings.navigation")
        scope.mark_dialog()
        run.check("Выбор не выполняет навигацию", row_before, main.nav_list.currentRow(),
                  matches=main.nav_list.currentRow() == row_before)
        dialog = workspace._dialog
        dialog.resize(min(900, available.width() - 32), min(600, available.height() - 64))
        dialog.fit_to_available_screen()
        yield run.wait(
            lambda: session.thread is not None and not session.busy
            and dialog.chat.message_edit.isEnabled(),
            "Helper loaded the support thread and enabled the composer", 15,
        )
        _trigger_reference_action(dialog, old.id, "feedbackRefreshSource")
        # In the second theme the same section keeps the place and number it got in the first one.
        new = next(item for item in workspace.draft.observations if item.target == old.target)
        run.check("Явное обновление карточки", "same entity, new observation", new.id,
                  matches=new.id != old.id and new.target == old.target)
        yield run.wait(lambda: not session.busy and dialog.chat.message_edit.isEnabled(),
                       "Feedback composer is ready for the second link action", 15)
        _trigger_reference_action(dialog, new.id, "feedbackRevealSource")
        yield run.settle(.1)
        dialog.show()
        dialog.raise_()
        run.final_evidence["screenshots"].append({"theme": theme_name, "review": _save_window(run, dialog, theme_name + "-feedback")})
        for _ in range(2):
            count = len(workspace.draft.observations)
            main._feedback_binding.attach_action.trigger()
            run.check("Повторный вход", "selecting", workspace.picker.state, matches=workspace.picker.state == "selecting")
            QTest.keyClick(main.nav_list, Qt.Key.Key_Escape)
            run.check("Отмена сохраняет черновик", count, len(workspace.draft.observations),
                      matches=workspace.picker.state == "idle" and len(workspace.draft.observations) == count)
        run.selector.raise_()
        run.selector.activateWindow()
        yield run.settle(.15)
        selection_before = run.canvas.selection_subject
        current = choose_at(run, run.selector, run.scene.view, run.scene.point(140, 125), owner="selector")
        run.check("Выбор не меняет рабочий объект", str(selection_before), str(run.canvas.selection_subject),
                  matches=run.canvas.selection_subject == selection_before)
        run.check("Canvas даёт предметный снимок", "domain", current.level, matches=current.level == "domain")
        yield run.wait(lambda: not session.busy and workspace._dialog.chat.message_edit.isEnabled(),
                       "Feedback composer is ready for the stale-source action", 15)
        # Remove only the disposable fixture through its owner map: a stale card
        # must not silently reveal/capture the newest current selection instead.
        feature = run.canvas.features_map.pop(subject.id)
        run.scene.publish()
        try:
            _trigger_reference_action(workspace._dialog, current.id, "feedbackRefreshSource")
            kept = next(item for item in workspace.draft.observations if item.target == current.target)
            run.check("Удалённый owner не заменяется текущим", current.id, kept.id, matches=kept == current)
        finally:
            run.canvas.features_map[subject.id] = feature
            run.scene.publish()
        workspace._dialog.hide()
        run.selector.raise_()
        samples = len(probe.samples)
        probe.arm()
        yield run.wait(lambda: len(probe.samples) > samples, "Реальная перерисовка Canvas", 3)
    workspace.show_review(run.selector)
    scope.mark_dialog()
    dialog = workspace._dialog
    session.controller.stop_polling()
    dialog.chat.message_edit.moveCursor(QTextCursor.MoveOperation.Start)
    dialog.chat.message_edit.insertPlainText("Application Test Lab controlled feedback journey ")
    before_count = len(workspace.draft.observations)
    def composer_ready():
        state = {
            "busy": session.busy,
            "pending_request": bool(session.controller._pending),
            "scope_review_required": session.scope_review_required,
            "context_status": session.context_status,
            "has_context": session.has_context,
            "draft_chars": len(session.draft.text.strip()),
            "editor_enabled": dialog.chat.message_edit.isEnabled(),
            "send_enabled": dialog.chat.send_button.isEnabled(),
        }
        run.final_evidence["send_readiness"] = state
        return not state["busy"] and state["editor_enabled"] and state["send_enabled"]

    yield run.wait(composer_ready, "Feedback composer can send the controlled draft", 15)
    if not dialog.chat.send_button.isEnabled():
        raise AssertionError("The actual chat send button is unavailable: " + session.context_status)
    click(run, dialog.chat.send_button)
    yield run.wait(lambda: session.pending_context_submission is not None and not session.busy
                   and fixture.counts["accepted"] == 1, "Потерянный ответ сохраняет frozen pending", 15)
    pending = session.pending_context_submission
    run.check("Неизвестный исход не очищает черновик", before_count, len(workspace.draft.observations),
              matches=len(workspace.draft.observations) == before_count)
    for notification in dialog.findChildren(QMessageBox, "screphNotification"):
        button = notification.button(QMessageBox.StandardButton.Ok)
        if button is not None:
            click(run, button)
    click(run, dialog.chat.delivery_panel.retry)
    yield run.wait(lambda: session.pending_context_submission is None and not session.busy
                   and session._delivery.record is not None and session._delivery.record[1],
                   "Проверенный receipt того же frozen запроса", 15)
    evidence = fixture.evidence()
    run.check("Retry не создаёт дубликат", "one acceptance and same-key replay", evidence["counts"],
              matches=evidence["counts"]["accepted"] == 1 and evidence["counts"]["replayed"] == 2
              and session._delivery.record[0].wire_bytes == pending.wire_bytes)
    run.final_evidence["delivery"] = evidence
    process = session.controller._process
    run.final_evidence["helper"] = {"pid": int(process.processId()), "protocol_ready": session.controller._helper_ready}
    run.check("Только ожидаемая потеря ответа, без перезапуска helper",
              "one network_error, one helper start", {"errors": transport_errors, "states": helper_states},
              matches=transport_errors == [{"operation": "chat.submit-context", "code": "network_error"}]
              and helper_states.count("starting") == 1 and helper_states.count("running") == 1
              and "error" not in helper_states and "stopped" not in helper_states)
    run.check("Подтверждённый черновик очищен", 0, len(workspace.draft.observations), matches=not workspace.draft.observations)
    click(run, dialog.close_button)
    run.selector.raise_()
    run.selector.activateWindow()
    yield run.settle(.1)
    run.scene.click(140, 125)
    run.check("Рабочий Canvas продолжает работу", str(subject), str(run.canvas.selection_subject),
              matches=run.canvas.selection_subject == subject)
    report = run.performance.report()
    metrics = [item for item in report["metrics"] if item["name"].startswith("feedback.")]
    run.final_evidence["latency"] = {"timing": "input callback and Paint event, excludes step_delay_ms",
                                     "metrics": metrics}
    run.check("Бюджет отзывчивости", "p95 within configured budget", metrics,
              matches=bool(metrics) and all(item["within_budget"] for item in metrics))
