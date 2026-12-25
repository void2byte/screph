"""Recorded, reversible contextual feedback demonstration."""

import os

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QPlainTextEdit
from shiboken6 import isValid

from feedback.text_references import link_text, observation_url, reference_ids

from ..feedback_fixture import FeedbackHTTPFixture
from ..feedback_scope import FeedbackTestScope
from ..guided_tour.clock import ActiveClock
from ..guided_tour.introduction import show_introduction
from ..guided_tour.recording import TourRecording
from ..journeys.agent_demo_presentation import DemoPresentation
from ..journeys.base import PrerequisiteUnavailable
from ..journeys.custom_method_demo import CustomMethodDemoExecution
from ..narration import finish_speaking
from .content import (BUG_TEMPLATE, DESCRIPTIONS, PROPOSAL_AFTER_LINKS,
                      PROPOSAL_INSERTION_TAIL, PROPOSAL_PREFIX, SCENARIO_ID, TITLE)
from .interaction import menu_action, open_reference_menu, select_widget


class FeedbackDemoExecution(CustomMethodDemoExecution):
    def __init__(self, context, *, parameters, parent=None):
        super().__init__(context, scenario_id=SCENARIO_ID, parameters=parameters,
                         journey=feedback_demo, parent=parent, prepare=False,
                         before_selector=self._preconditions)

    def _preconditions(self, _run):
        app = QApplication.instance()
        if not os.environ.get("SCREPH_CONFIG_DIR") or app.property("screph.test_mode") is not True:
            raise PrerequisiteUnavailable("The feedback demo requires managed Test Lab isolated configuration")
        main = self.context.application.main_window
        if not getattr(main, "_feedback_binding", None):
            raise PrerequisiteUnavailable("The settings window has no contextual feedback binding")
        selector = self.context.ensure_selector()
        if not getattr(selector, "_feedback_binding", None):
            raise PrerequisiteUnavailable("The Selector has no contextual feedback binding")
        if main._feedback_binding.workspace is not selector._feedback_binding.workspace:
            raise PrerequisiteUnavailable("The windows do not share a feedback workspace")
        geometry, state, visible = selector.saveGeometry(), selector.windowState(), selector.isVisible()
        self.defer(selector.setVisible, visible)
        self.defer(selector.setWindowState, state)
        self.defer(selector.restoreGeometry, geometry)

    def start(self):
        try:
            super().start()
        except PrerequisiteUnavailable as error:
            self._finish(str(error), blocked=True)
        except Exception as error:
            self._finish(str(error))

    def set_host(self, widget):
        self.host = widget
        self.presentation.set_host(widget)

    def screenshot(self, name):
        host = getattr(self, "host", None) or self.selector
        path = self.output / f"{name}.png"
        if not host.grab().save(str(path)):
            raise RuntimeError("Could not save feedback demo screenshot")
        return str(path)


class FeedbackScenes:
    def __init__(self, ex):
        self.ex = ex
        self.main = ex.context.application.main_window
        self.workspace = ex.selector._feedback_binding.workspace
        ex.feedback_workspace = self.workspace
        ex.audit.watch("feedback_draft_restored", lambda: self.workspace.draft.to_dict())
        ex.audit.watch("support_session_restored", lambda: id(self.workspace._session))
        self.fixture = FeedbackHTTPFixture(dropped_replies=0)
        ex.defer(self.fixture.close)
        self.scope = FeedbackTestScope(self.workspace, ex.output, self.fixture.base_url,
                                       self.fixture.guest_token)
        ex.defer(self.scope.close)
        ex.final_evidence["feedback_cleanup"] = self.scope.cleanup_evidence
        geometry, state, visible = self.main.saveGeometry(), self.main.windowState(), self.main.isVisible()
        ex.defer(self.main.setVisible, visible)
        ex.defer(self.main.setWindowState, state)
        ex.defer(self.main.restoreGeometry, geometry)
        available = ex.selector.screen().availableGeometry()
        self.main.showNormal()
        self.main.setGeometry(available.x() + 16, available.y() + 24,
                              min(1280, available.width() - 32), min(900, available.height() - 48))
        self.main.raise_()
        self.main.activateWindow()
        self.main._feedback_binding.header_controls.refresh()
        self.ex.set_host(self.main)
        self.dialog = None
        self.first_ids = ()
        self.third_id = None

    def entry(self):
        binding = self.main._feedback_binding.header_controls
        button = binding._main_button() if binding._main_button is not None else None
        if button is None or not isValid(button) or not button.isVisible():
            raise PrerequisiteUnavailable("The quick feedback button is unavailable in the settings header")
        yield from self.ex.presentation.click(button)
        self.ex.check("Быстрая кнопка открыла выбор", "selecting", self.workspace.picker.state,
                      matches=self.workspace.picker.state == "selecting")

    def pick(self):
        picker = self.workspace.picker
        row = self.main.nav_list.currentRow()
        first = yield from select_widget(self.ex, self.main.nav_list.viewport(), key="settings.navigation")
        second = yield from select_widget(self.ex, self.main.search_widget, key="settings.search")
        self.ex.check("Два независимых элемента", ("settings.navigation", "settings.search"),
                      (first.target.key, second.target.key),
                      matches=(first.target.key, second.target.key) == ("settings.navigation", "settings.search")
                      and first.id != second.id)
        self.ex.check("Выбор не изменил рабочую страницу", row, self.main.nav_list.currentRow(),
                      matches=row == self.main.nav_list.currentRow())
        yield from self.ex.presentation.click(picker._panel.done_button)
        self.ex.check("Выбор завершён", "idle", picker.state, matches=picker.state == "idle")
        self.first_ids = (first.id, second.id)
        self.dialog = self.workspace._dialog
        if self.dialog is not None:
            self.scope.mark_dialog()
        if self.dialog is None or self.dialog.chat is None:
            raise AssertionError("The controlled support composer did not open")
        self.dialog.fit_to_available_screen()
        self.ex.feedback_dialog = self.dialog
        self.ex.set_host(self.dialog)
        self.ex.check("Ссылки встроены в черновик", sorted(self.first_ids),
                      sorted(reference_ids(self.workspace.draft.text)),
                      matches=reference_ids(self.workspace.draft.text) == set(self.first_ids))

    def proposal(self):
        editor = self.dialog.chat.message_edit
        original = self.workspace.draft.text
        editor.moveCursor(QTextCursor.MoveOperation.Start)
        editor.insertPlainText(QCoreApplication.translate('ApplicationTestLabCatalog', PROPOSAL_PREFIX))
        editor.moveCursor(QTextCursor.MoveOperation.End)
        editor.insertPlainText(QCoreApplication.translate('ApplicationTestLabCatalog', PROPOSAL_AFTER_LINKS) + QCoreApplication.translate('ApplicationTestLabCatalog', PROPOSAL_INSERTION_TAIL))
        text = self.workspace.draft.text
        expected = QCoreApplication.translate('ApplicationTestLabCatalog', PROPOSAL_PREFIX) + original + QCoreApplication.translate('ApplicationTestLabCatalog', PROPOSAL_AFTER_LINKS) + QCoreApplication.translate('ApplicationTestLabCatalog', PROPOSAL_INSERTION_TAIL)
        valid = text == expected and reference_ids(text) == set(self.first_ids)
        self.ex.check("Предложение содержит проблему, желаемое поведение и две ссылки", True, valid,
                      matches=valid)
        self.ex.final_evidence["proposal_draft"] = text
        yield self.ex.settle(.5)

    def metadata(self):
        first, second = self.first_ids
        editor = self.dialog.chat.message_edit
        fields_first = self.workspace.draft.selected_fields(first)
        fields_second = self.workspace.draft.selected_fields(second)
        self.ex.check("Сразу передаются размер и надпись каждого элемента, но не положение", "size without position",
                      (fields_first, fields_second),
                      matches=all("size" in fields and "position" not in fields
                                  for fields in (fields_first, fields_second)))
        menu = open_reference_menu(self.ex, editor, first)
        size = next((item for item in menu.actions() if item.objectName() == "feedbackField_size"), None)
        position = next((item for item in menu.actions() if item.objectName() == "feedbackField_position"), None)
        self.ex.check("Меню содержит размер и положение первого элемента", True,
                      bool(size and size.isChecked() and position and not position.isChecked()),
                      matches=bool(size and size.isChecked() and position and not position.isChecked()))
        yield from menu_action(self.ex, menu, "feedbackField_position")
        self.ex.check("Положение добавлено только первому элементу", True,
                      "position" in self.workspace.draft.selected_fields(first)
                      and self.workspace.draft.selected_fields(second) == fields_second,
                      matches="position" in self.workspace.draft.selected_fields(first)
                      and self.workspace.draft.selected_fields(second) == fields_second)
        menu = open_reference_menu(self.ex, editor, first)
        yield from menu_action(self.ex, menu, "feedbackField_position")
        menu = open_reference_menu(self.ex, editor, second)
        self.ex.check("Вторая ссылка сохранила независимый набор полей", fields_second,
                      self.workspace.draft.selected_fields(second),
                      matches=self.workspace.draft.selected_fields(first) == fields_first
                      and self.workspace.draft.selected_fields(second) == fields_second)
        yield from menu_action(self.ex, menu, "feedbackExactContext")
        details = editor.findChild(QPlainTextEdit, "feedbackExactContext")
        if details is None or not details.window().isVisible():
            raise AssertionError("The exact local context preview did not open")
        preview = details.window()
        self.ex.host = preview
        try:
            yield self.ex.settle(2)
            if self.ex.parameters["screenshots"]:
                self.ex.final_evidence.setdefault("popup_screenshots", []).append(
                    self.ex.screenshot("feedback-context-preview"))
            self.ex.check("Локальный просмотр относится ко второй ссылке", True,
                          second in details.toPlainText() and first not in details.toPlainText(),
                          matches=second in details.toPlainText() and first not in details.toPlainText())
            buttons = preview.findChild(QDialogButtonBox)
            QTest.mouseClick(buttons.button(QDialogButtonBox.StandardButton.Close),
                             Qt.MouseButton.LeftButton)
        finally:
            self.ex.host = self.dialog
        self.ex.final_evidence["selected_fields"] = {first: self.workspace.draft.selected_fields(first),
                                                       second: self.workspace.draft.selected_fields(second)}

    def repick(self):
        editor = self.dialog.chat.message_edit
        plain = editor.toPlainText()
        marker = QCoreApplication.translate("ApplicationTestLabCatalog", PROPOSAL_INSERTION_TAIL)
        position = plain.index(marker)
        cursor = editor.textCursor()
        cursor.setPosition(position)
        editor.setTextCursor(cursor)
        before_dialog = self.dialog
        self.dialog.ensure_control_visible(self.dialog.chat.context_button)
        yield from self.ex.presentation.point(self.dialog.chat.context_button)
        QTest.mouseClick(self.dialog.chat.context_button, Qt.MouseButton.LeftButton)
        self.ex.set_host(self.main)
        yield self.ex.settle(.2)
        self.ex.check("Повторный выбор запущен из открытого чата", "selecting",
                      self.workspace.picker.state, matches=self.workspace.picker.state == "selecting")
        third = yield from select_widget(self.ex, self.main.connections_help_button)
        picker = self.workspace.picker
        yield from self.ex.presentation.click(picker._panel.done_button)
        self.third_id = third.id
        self.ex.check("Возврат в тот же чат", True,
                      self.workspace._dialog is before_dialog and before_dialog.isVisible(),
                      matches=self.workspace._dialog is before_dialog and before_dialog.isVisible())
        self.ex.set_host(self.dialog)
        text = self.workspace.draft.text
        self.ex.check("Новая ссылка вставлена к запомненному курсору", True,
                      reference_ids(text) == set(self.first_ids) | {third.id}
                      and observation_url(third.id) in text
                      and text.index(observation_url(third.id)) < text.index(marker),
                      matches=reference_ids(text) == set(self.first_ids) | {third.id}
                      and observation_url(third.id) in text
                      and text.index(observation_url(third.id)) < text.index(marker))

    def bug(self):
        item = self.workspace.draft.attached(self.third_id)
        reference = link_text(item.label, observation_url(item.id))
        bug = QCoreApplication.translate("ApplicationTestLabCatalog", BUG_TEMPLATE).format(reference=reference)
        editor = self.dialog.chat.message_edit
        editor.set_message_text(bug)
        editor.textChanged.emit()
        text = self.workspace.draft.text
        valid = text == bug and reference_ids(text) == {item.id}
        self.ex.check("Пример ошибки содержит шаги, ожидаемое, фактическое и ссылку", True,
                      valid, matches=valid)
        self.ex.final_evidence["bug_draft"] = text
        self.ex.final_evidence["transport"] = self.fixture.evidence()
        self.ex.check("Учебный черновик не отправлен", 0, self.fixture.counts["post"],
                      matches=self.fixture.counts["post"] == 0)
        yield self.ex.settle(.6)

    def return_to_work(self):
        yield from self.ex.presentation.point(self.dialog.close_button)
        QTest.mouseClick(self.dialog.close_button, Qt.MouseButton.LeftButton)
        self.ex.set_host(self.main)
        yield self.ex.settle(.2)
        self.ex.check("Черновик закрыт и рабочее окно доступно", True,
                      not self.dialog.isVisible() and self.main.isVisible()
                      and self.workspace.picker.state == "idle",
                      matches=not self.dialog.isVisible() and self.main.isVisible()
                      and self.workspace.picker.state == "idle")
        self.main.raise_()
        self.main.activateWindow()


def feedback_demo(ex):
    ex.clock = ActiveClock()
    ex.host = ex.selector
    ex.presentation = DemoPresentation(ex, ex.host)
    ex.cursor, ex.overlay = ex.presentation.cursor, ex.presentation.overlay
    ex.overlay.badge.setText(QCoreApplication.translate("ApplicationTestLabCatalog", TITLE))
    ex.recording = TourRecording(ex, video=ex.parameters["record_video"],
                                 viewport=(1600, 1000), fps=int(ex.parameters["video_fps"]))
    ex.defer(ex.recording.close)
    ex.descriptions = {key: (QCoreApplication.translate("ApplicationTestLabCatalog", title),
                             QCoreApplication.translate("ApplicationTestLabCatalog", text))
                       for key, title, text in DESCRIPTIONS}
    ex.final_evidence.update(movie_manifest=str(ex.output / "movie.json"),
                             tour_report=str(ex.output / "tour-report.json"), feedback_scenes=[])
    yield from show_introduction(ex, ex.scenario_id, settle=ex.settle)
    scenes = FeedbackScenes(ex)
    actions = (scenes.entry, scenes.pick, scenes.proposal, scenes.metadata,
               scenes.repick, scenes.bug, scenes.return_to_work)
    for (key, _title, narration), action in zip(DESCRIPTIONS, actions, strict=True):
        from application_test_lab.demo_errors import SceneFailure
        outcome = yield from ex.present_scene(key, action)
        if isinstance(outcome, SceneFailure):
            ex.recording.end_step()
            continue
        if ex.parameters["show_hints"] and not ex.parameters["narration_enabled"]:
            yield ex.settle(max(3, len(narration.split()) / 2.5)
                            * 100 / ex.parameters["speed_percent"])
        screenshot = ex.screenshot("feedback-" + key) if ex.parameters["screenshots"] else ""
        ex.final_evidence["feedback_scenes"].append({"step": key, "screenshot": screenshot})
        ex.recording.end_step()
    ex.recording.close()
