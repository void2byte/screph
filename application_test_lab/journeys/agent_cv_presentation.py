"""Model-free qualification of receipt-bound Agent feedback in the real CV UI."""

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication

from .cv import configure


SCENARIO_ID = "agent.cv-action-presentation"


def agent_cv_presentation(ex):
    from ai_agent.contracts import ActionRequest, ActionStatus
    from ai_agent.ui.selector_integration import open_selector_agent_workspace
    from ui_common.highlight_overlay import visible_widget_global_rect

    # Existing scene/configuration fixtures own restoration and suppress jobs.
    yield from configure(ex)
    ex.preserve_setting("ai_agent.enabled", True)
    ex.preserve_setting("ai_agent.action_display_mode", "full")
    window = open_selector_agent_workspace(ex.selector)
    ex.defer(window.close)
    yield ex.wait(lambda: not window.is_chat_busy(), "Agent workspace is idle", 15)
    previous_session = window.store.session_id
    window.views.history_panel.new_button.click()
    yield ex.wait(lambda: window.store.session_id != previous_session and not window.is_chat_busy(),
                  "Agent created an isolated model-free conversation", 10)
    controller = window._action_presentation
    presenter = controller.presenter
    ex.defer(controller.cancel)
    ex.selector.raise_()
    ex.selector.activateWindow()
    yield ex.settle()

    editor = ex.panel.method_params_editor
    field = lambda: editor.parameter_widget("threshold1")
    label = lambda: field().accessibleName() or "threshold1"
    actual = lambda: (editor.get_params()["threshold1"], field().value())
    baseline = actual()
    ex.check("Canny fixture has the real lower-threshold field", (45, 45), baseline,
             matches=baseline == (45, 45))
    cues, cue_errors, snapshots = [], [], []

    def settled(index, step):
        # Capture synchronously in the production signal's visible hold. The
        # cooperative Lab timer can otherwise arrive after a short caption.
        try:
            target = step.resolve()
            caption, cursor = presenter.caption, presenter.cursor
            if target is not field() or caption is None or cursor is None:
                raise AssertionError("Receipt presentation did not resolve the actual CV field")
            expected = visible_widget_global_rect(target, step.host).translated(-step.host.mapToGlobal(QPoint()))
            center = expected.center()
            if (not caption.isVisible() or not cursor.isVisible()
                    or cursor.target_rect != expected or expected.isEmpty()
                    or abs(cursor.position.x()-center.x()) > 1
                    or abs(cursor.position.y()-center.y()) > 1
                    or not step.is_current() or caption.text() != step.text
                    or not caption.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                    or not cursor.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                    or caption.focusPolicy() != Qt.FocusPolicy.NoFocus):
                raise AssertionError("Agent caption/highlight is invisible, stale, or accepts input")
            path = ex.screenshot(f"cv-agent-receipt-{len(cues)+1}")
            compact = window._compact_chat
            cues.append({"index": index, "text": step.text, "values": list(actual()),
                         "target_rect": list(expected.getRect()),
                         "cursor_position": [cursor.position.x(), cursor.position.y()], "screenshot": path,
                         "compact_visible": bool(compact.compact and compact.overlay is not None
                                                 and compact.overlay.isVisible()),
                         "full_chat_visible": window.isVisible()})
            snapshots.append(step)
        except Exception as error:
            # A Qt signal callback must not escape into the global exception
            # handler. Fail the owning scenario at the next cooperative step.
            cue_errors.append(str(error))

    presenter.step_settled.connect(settled)
    ex.defer(presenter.step_settled.disconnect, settled)

    def approve(value):
        request = ActionRequest(kind="cv.apply_param_patch",
                                input_payload={"patch": {"threshold1": value}}, context=window.context)
        before = actual()
        count = len(cues)
        preview = window.runtime.preview_action(request)
        ex.check("Typed parameter preview retains the owner value", "preview, unchanged, no cue",
                 {"status": preview.status.value, "values": list(actual()), "cue_count": len(cues)},
                 matches=preview.status is ActionStatus.PREVIEW and actual() == before
                         and len(cues) == count and not presenter.active)
        record = window._append_action_result(phase="preview", result=preview,
                                             source_record={}, request=request)
        focus = QApplication.focusWidget()
        result = window._approve_action_record(record)
        ex.check("Workspace approval applies the typed CV mutation", value,
                 {"status": getattr(getattr(result, "status", None), "value", None),
                  "values": list(actual()), "errors": list(cue_errors)},
                 matches=result is not None and result.status is ActionStatus.APPLIED
                         and actual() == (value, value) and not cue_errors)
        ex.check("Receipt feedback preserves input focus", "same focus widget",
                 QApplication.focusWidget() is focus, matches=QApplication.focusWidget() is focus)
        applied = next(row for row in reversed(window.store.load_actions(limit=30))
                       if row["status"] == "applied"
                       and row["action_kind"] == request.kind
                       and row.get("metadata", {}).get("phase") == "approve_apply")
        return applied, count

    applied, first = approve(71)
    yield ex.wait(lambda: bool(cue_errors) or len(cues) > first,
                  "Applied receipt presents the actual CV parameter", 5)
    ex.check("Caption records the actual before and after values", f"{label()}: 45 → 71", cues,
             matches=not cue_errors and cues[-1]["text"] == f"{label()}: 45 → 71"
                     and cues[-1]["values"] == [71, 71])
    compact = window._compact_chat
    compact_session = window.store.session_id
    yield ex.wait(lambda: not controller.active, "The first CV presentation finishes", 6)
    if compact.compact:
        compact.overlay.restore_button.click()
    yield ex.wait(lambda: window.isVisible() and not compact.compact,
                  "The full Agent chat remains accessible after the owner action", 5)
    # Deterministic model-free display data, stored by the same transcript owner.
    window.store.append_message(role="assistant", content="Previous model answer must stay in history.",
                                metadata={"chat_request_id": "lab-display-previous"})
    latest_answer = "Начало длинного ответа. " + "Проверено поле и его значение. " * 35 + "Последняя строка ответа."
    window.store.append_message(role="assistant", content=latest_answer,
                                metadata={"chat_request_id": "lab-display-latest"})
    window.store.append_message(role="assistant", content="Technical apply receipt",
                                metadata={"action_kind": "cv.apply_param_patch"})
    window._refresh_transcript_view()
    window.views.compact_chat_btn.click()
    yield ex.wait(lambda: compact.compact and compact.overlay is not None and compact.overlay.isVisible(),
                  "The real chat control opens the Selector-owned compact view", 5)
    overlay = compact.overlay
    yield ex.settle(0.15)
    scrollbar = overlay.text_view.verticalScrollBar()
    ex.check("The newly shown compact answer follows the bottom after layout",
             "latest text visible", {"value": scrollbar.value(), "maximum": scrollbar.maximum()},
             matches=scrollbar.maximum() > 0 and scrollbar.value() == scrollbar.maximum())
    target_rect = visible_widget_global_rect(field(), ex.selector)
    compact_shot = ex.output / "compact-agent-chat.png"
    saved = overlay.grab().save(str(compact_shot))
    shown_text = overlay.text_view.toPlainText()
    ex.check("Compact chat shows only the bounded latest model answer", "latest 400 characters including ellipsis",
             {"characters": len(shown_text), "ends_with_latest": shown_text.endswith("Последняя строка ответа.")},
             matches=shown_text == "…" + latest_answer[-399:] and len(shown_text) == 400)
    ex.check("Compact chat leaves the actual CV field and restore control accessible",
             "full chat hidden, target unobstructed, compact controls visible",
             {"chat_visible": window.isVisible(), "overlay_rect": list(overlay.geometry().getRect()),
              "target_rect": list(target_rect.getRect()), "screenshot": str(compact_shot)},
             matches=not window.isVisible() and overlay.restore_button.isVisible()
                     and overlay.stop_button.isVisible() and saved
                     and not target_rect.isEmpty() and not overlay.geometry().intersects(target_rect)
                     and overlay.screen().availableGeometry().contains(overlay.geometry()))
    card_image = overlay.grab().toImage()
    background_point = QPoint(card_image.width() // 2, card_image.height() - 4)
    card_alpha = card_image.pixelColor(background_point).alpha()
    overlay.transparency_button.click()
    yield ex.settle(0.15)
    transparent_shot = ex.output / "compact-agent-chat-text-only.png"
    text_only_image = overlay.grab().toImage()
    text_only_saved = text_only_image.save(str(transparent_shot))
    ex.check("Transparency control removes the backdrop and preserves text and controls",
             "no backdrop, same bounded response, visible controls",
             {"card_alpha": card_alpha, "transparent_alpha": text_only_image.pixelColor(background_point).alpha(),
              "screenshot": str(transparent_shot)},
             matches=overlay.transparent and overlay.transparency_button.isChecked()
                     and card_alpha > 0 and text_only_image.pixelColor(background_point).alpha() == 0
                     and overlay.text_view.toPlainText() == shown_text and text_only_saved
                     and overlay.restore_button.isVisible() and overlay.stop_button.isVisible())
    overlay.restore_button.click()
    yield ex.wait(lambda: window.isVisible() and not compact.compact and not overlay.isVisible(),
                  "Expand restores the same Agent chat", 5)
    ex.check("Compact/expand preserves the conversation and CV owner value", [71, 71], list(actual()),
             matches=window.store.session_id == compact_session and actual() == (71, 71))
    ex.final_evidence["compact_chat"] = {"screenshot": str(compact_shot),
                                         "text_only_screenshot": str(transparent_shot),
                                         "response_characters": len(shown_text),
                                         "target_unobstructed": True,
                                         "model_requests": 0}
    old_step = snapshots[-1]
    window._revert_action_record(applied)
    yield ex.wait(lambda: bool(cue_errors) or (actual() == baseline and len(cues) > first+1),
                  "Agent Undo restores the owner field and presents its reverse receipt", 5)
    ex.check("Undo invalidates the old caption and shows the reverse change", "71 → 45", cues,
             matches=not cue_errors and actual() == baseline and not old_step.is_current()
                     and cues[-1]["text"] == f"{label()}: 71 → 45")
    yield ex.wait(lambda: not presenter.active, "Undo receipt finishes without stale feedback", 6)

    applied, second = approve(72)
    yield ex.wait(lambda: bool(cue_errors) or len(cues) > second,
                  "Second receipt is visible before Stop", 5)
    second_step = snapshots[-1]
    count = len(cues)
    window.stop_task()
    ex.check("Stop cancels only presentation and leaves the applied value", (72, 72), actual(),
             matches=actual() == (72, 72) and not presenter.active
                     and presenter.caption is None and presenter.cursor is None
                     and not second_step.is_current())
    yield ex.settle(0.5)
    ex.check("Cancelled receipt emits no late cue", count, len(cues), matches=len(cues) == count)
    window._revert_action_record(applied)
    yield ex.wait(lambda: actual() == baseline, "Agent Undo after Stop restores the field", 5)
    window.stop_task()
    yield ex.settle(0.2)
    ex.check("Final Undo and cancellation leave no stale visuals", "restored and idle", actual(),
             matches=actual() == baseline and not presenter.active
                     and presenter.caption is None and presenter.cursor is None and not cue_errors)

    # Use the real settings control and its persistence/apply signal. Display
    # mode changes never substitute for preview, confirmation or owner apply.
    tabs = window.views.tabs
    settings = window.views.settings_view
    tabs.setCurrentWidget(settings)
    combo = settings.action_display_mode_combo
    yield ex.wait(lambda: combo.isVisible() and combo.isEnabled(),
                  "Agent display mode is available in its settings", 5)
    ex.check("Full action display is the configured mode", "full", combo.currentData(),
             matches=combo.currentData() == "full" and controller.show_actions)
    combo.setCurrentIndex(combo.findData("quiet"))
    yield ex.wait(lambda: not controller.show_actions,
                  "Quiet mode applies through the live settings control", 5)
    capture_tabs = ex.selector.capture_tabs
    previous_page = capture_tabs.currentWidget()
    ex.defer(capture_tabs.setCurrentWidget, previous_page)
    capture_tabs.setCurrentWidget(ex.selector.screen_capture_widget)
    quiet_page = capture_tabs.currentWidget()
    quiet_count = len(cues)
    silent, _ = approve(74)
    yield ex.settle(0.5)
    ex.check("Quiet approval changes data without revealing CV or drawing cues", (74, 74), actual(),
             matches=actual() == (74, 74) and len(cues) == quiet_count
                     and capture_tabs.currentWidget() is quiet_page and not controller.active
                     and presenter.caption is None and presenter.cursor is None)
    window._revert_action_record(silent)
    yield ex.settle(0.2)
    ex.check("Quiet Undo restores data without animation", baseline, actual(),
             matches=actual() == baseline and len(cues) == quiet_count and not controller.active)
    combo.setCurrentIndex(combo.findData("full"))
    yield ex.wait(lambda: controller.show_actions, "Full display can be restored live", 5)
    capture_tabs.setCurrentWidget(previous_page)
    shown, before_shown = approve(73)
    yield ex.wait(lambda: bool(cue_errors) or len(cues) > before_shown,
                  "Restored display presents the next actual change", 5)
    ex.check("Restored display targets the changed value", [73, 73], cues[-1]["values"],
             matches=not cue_errors and cues[-1]["values"] == [73, 73])
    window._revert_action_record(shown)
    yield ex.wait(lambda: actual() == baseline and not controller.active,
                  "Both display modes finish with restored owner data", 6)
    ex.final_evidence.update(agent_session_id=window.store.session_id, model_requests=0,
                             parameter="threshold1", receipts=cues, baseline=list(baseline),
                             display_modes=["full", "quiet", "full"],
                             coverage="real CV field → typed preview → Workspace approval → receipt cue/screenshot → Agent Undo → Stop → live quiet/full settings")
