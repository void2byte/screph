"""From an error, a report or the assistant to a prepared message. Nothing here may send it."""

from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QListWidgetItem, QMainWindow, QMessageBox, QPushButton, QWidget

from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters.account_crash_support import CrashSupportAgentAdapter
from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.settings_access import AIAgentSettingsAccess
from feedback.draft import MAX_DELIVERY_TEXT
from gui import support_request
from gui.docs import data as help_data
from gui.feedback.composition import install_feedback
from ui_common import notifications
from utils import crash_reporting, diagnostics_upload

SITE = "https://screph.com"
prepare = support_request.prepare_support_request


@pytest.fixture
def window(qtbot, monkeypatch, tmp_path):
    """A window with the real draft, chat window and chat session, but without a network helper."""
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("auth.chat.controller.SupportChatController.start_polling", lambda *_a, **_k: None)
    monkeypatch.setattr(diagnostics_upload, "_upload_of_this_run", None)
    settings = SimpleNamespace(get_setting=lambda _key, default=None, **_: default)
    window = QMainWindow()
    window.setObjectName("mainWindow")
    window.settings_manager = settings
    window.account_page = SimpleNamespace(support_available=True)
    button = QPushButton("Private caption", window)
    button.setObjectName("runButton")
    window.setCentralWidget(button)
    qtbot.addWidget(window)
    workspace = install_feedback(window, settings, surface_id="test")
    workspace.configure_support(None, available=True)
    window.show()
    support_request.install_error_window_actions(window)
    try:
        yield window
    finally:
        notifications.set_error_actions(None)
        workspace.cleanup()


def _draft(window):
    return window._feedback_binding.workspace.draft


def _saved_report(tmp_path, monkeypatch, *, session_id="session-1", exception_type="ValueError"):
    report_dir = tmp_path / "crash_reports" / session_id
    report_dir.mkdir(parents=True)
    (report_dir / "session.json").write_text(json.dumps({
        "session_id": session_id, "state": "python_exception",
        "last_exception": {"exception_type": exception_type, "message": "private message"},
    }), encoding="utf-8")
    monkeypatch.setattr(crash_reporting, "get_crash_reports_dir", lambda: tmp_path / "crash_reports")
    monkeypatch.setattr(crash_reporting, "_iter_runtime_log_files", lambda *_: [])
    return report_dir


# --- The draft ----------------------------------------------------------------------------------

def test_error_text_is_added_after_the_typed_text_and_nothing_is_sent(window):
    draft = _draft(window)
    draft.set_text("Я открывал проект.")
    assert prepare(window, text="Не удалось открыть проект", place="mainWindow/runButton")
    typed, added = draft.text.split("\n\n")
    assert typed == "Я открывал проект."
    assert added.splitlines()[:2] == ["Не удалось открыть проект", "Где: mainWindow/runButton"]
    assert added.splitlines()[2].startswith("Версия: ") and added.endswith("\n")
    dialog = window._feedback_binding.workspace._dialog
    assert dialog.isVisible() and dialog.is_support_destination
    assert dialog.chat.message_edit.message_text() == draft.text
    assert dialog.chat.session.controller._process is None

    revision = draft.revision
    assert prepare(window, text="Не удалось открыть проект", place="mainWindow/runButton")
    assert draft.revision == revision, "The same error is not added twice"


def test_a_message_for_an_empty_draft_needs_no_review_of_the_recipient(window):
    assert prepare(window, text="Ошибка")
    assert not window._feedback_binding.workspace.support_session().scope_review_required


def test_long_error_is_cut_but_the_facts_stay(window):
    draft = _draft(window)
    draft.set_text("т" * 3000)
    assert prepare(window, text="Ошибка " + "x" * 5000, place="mainWindow")
    assert len(draft.text) <= MAX_DELIVERY_TEXT and draft.text.startswith("т" * 3000 + "\n\nОшибка x")
    assert "x…\nГде: mainWindow\nВерсия: " in draft.text


def test_full_draft_is_left_alone_with_a_reason(window):
    draft = _draft(window)
    typed = "т" * (MAX_DELIVERY_TEXT - 40)
    draft.set_text(typed)
    assert not prepare(window, text="Ошибка " + "x" * 500)
    assert draft.text == typed
    assert "не хватает места" in window._feedback_binding.workspace._dialog.status_label.text()


def test_message_on_its_way_is_not_changed(window, monkeypatch):
    draft = _draft(window)
    draft.set_text("Уходит")
    monkeypatch.setattr("auth.chat.session.SupportChatSession.sending", property(lambda _self: True))
    assert not prepare(window, text="Ошибка")
    assert draft.text == "Уходит"


def test_unavailable_chat_changes_nothing(window):
    window._feedback_binding.workspace.configure_support(None, available=False)
    assert not prepare(window, text="Ошибка")
    assert _draft(window).text == ""


def test_text_of_an_error_stays_literal_and_hides_the_home_folder():
    home = str(Path.home())
    text = support_request.support_request_text(
        f"<b>Сбой</b> [вложение](screph-context:1)<br>{home}\\a.json\u200b и '{home!r}'")
    assert text.startswith("Сбой [вложение] (screph-context:1)\n~\\a.json и ")
    assert Path.home().name not in text


# --- Error windows ------------------------------------------------------------------------------

def _names(dialog):
    return {button.objectName() for button in dialog.buttons()} - {"", "qt_msgbox_buttonbox"}


def test_error_window_prepares_a_message(window, qtbot):
    dialog = notifications.critical(window.centralWidget(), "Ошибка", "Не удалось сохранить")
    assert dialog.objectName() == "screphNotification"
    assert dialog.defaultButton() is dialog.button(QMessageBox.StandardButton.Ok)
    button = dialog.findChild(QPushButton, "errorSupportButton")
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(_draft(window).text))
    assert _draft(window).text.startswith("Ошибка: Не удалось сохранить\nГде: mainWindow/runButton\nВерсия: ")


def test_ok_and_ordinary_messages_offer_nothing_more(window, qtbot):
    dialog = notifications.critical(window, "Ошибка", "Не удалось сохранить")
    dialog.button(QMessageBox.StandardButton.Ok).click()
    assert _draft(window).text == ""
    assert not _names(notifications.warning(window, "Внимание", "Проверьте поле"))
    assert not _names(notifications.information(window, "Готово", "Сохранено"))


@pytest.mark.parametrize("provider", [None, lambda *_: (), lambda *_: 1 / 0])
def test_error_window_is_shown_unchanged_without_an_offer(qtbot, provider):
    parent = QWidget()
    qtbot.addWidget(parent)
    notifications.set_error_actions(provider)
    try:
        dialog = notifications.critical(parent, "Ошибка", "Текст", help_topic="models")
        assert dialog.isVisible() and len(dialog.buttons()) == 1
        assert notifications.critical(parent, "Ошибка", "Текст") is dialog
    finally:
        notifications.set_error_actions(None)


def test_no_offer_when_the_chat_could_not_be_used(window, qtbot):
    window.account_page.support_available = False
    assert not _names(notifications.critical(window, "Ошибка", "Нет чата"))
    window.account_page.support_available = True
    modal = QDialog()
    qtbot.addWidget(modal)
    modal.setModal(True)
    modal.show()
    assert not _names(notifications.critical(modal, "Ошибка", "Открыто модальное окно"))


# --- Help ---------------------------------------------------------------------------------------

@pytest.fixture
def bundled_help(monkeypatch, tmp_path):
    monkeypatch.setattr(help_data, "DOC_CACHE_PATH", tmp_path / "cache.json")
    help_data.write_doc_cache_payload(json.loads(
        Path("runtime/docs/documentation_cache.json").read_text(encoding="utf-8")))
    help_data.reload_doc_pages()
    yield
    help_data.reload_doc_pages()


def _add_help_page(window, opened):
    window._page_specs = [{"attr": "documentation_tab"}]
    item = QListWidgetItem("Документация")
    window._nav_items = [(item, 0)]
    window.nav_list = SimpleNamespace(currentRow=lambda: 0, setCurrentRow=lambda _row: None, item=lambda _row: item)
    window._select_page_index = lambda _index: None
    window.documentation_tab = SimpleNamespace(open_topic=lambda *target: opened.append(target))


def test_every_topic_opens_an_existing_section_of_the_shipped_help(bundled_help):
    for topic, (page_key, heading) in support_request.ERROR_HELP_TOPICS.items():
        found = support_request.find_help_section(topic)
        assert found is not None, topic
        assert found[0] == page_key and found[1].titles["en"] == heading and found[1].anchor


def test_help_button_opens_the_section(window, qtbot, bundled_help):
    opened = []
    _add_help_page(window, opened)
    dialog = notifications.warning(window, "Модель", "Не удалось проверить", help_topic="models")
    assert _names(dialog) == {"errorHelpButton", "errorSupportButton"}
    qtbot.mouseClick(dialog.findChild(QPushButton, "errorHelpButton"), Qt.MouseButton.LeftButton)
    section = support_request.find_help_section("models")[1]
    assert opened == [("cv_gui_manual", section.anchor)]


def test_an_error_window_does_not_wait_for_the_help_to_be_read(window, monkeypatch):
    """The help takes seconds to read, and the person must learn about the error at once."""
    monkeypatch.setattr(help_data, "load_doc_pages", lambda: pytest.fail("The help is read too early"))
    assert _names(notifications.critical(window, "1", "Нет вкладки справки", help_topic="models")) == {
        "errorSupportButton"}
    _add_help_page(window, [])
    assert _names(notifications.critical(window, "2", "Есть вкладка", help_topic="models")) == {
        "errorHelpButton", "errorSupportButton"}
    assert _names(notifications.critical(window, "3", "Нет темы", help_topic="unknown")) == {"errorSupportButton"}


def test_a_renamed_section_still_opens_its_page(window, bundled_help, monkeypatch):
    opened = []
    _add_help_page(window, opened)
    monkeypatch.setitem(support_request.ERROR_HELP_TOPICS, "models", ("cv_gui_manual", "Renamed section"))
    dialog = notifications.critical(window, "Модель", "Раздел переименован", help_topic="models")
    dialog.findChild(QPushButton, "errorHelpButton").click()
    assert opened == [("cv_gui_manual", None)]


# --- The number of a sent report ----------------------------------------------------------------

class _Response:
    headers = {}

    def __init__(self, status_code, payload):
        self.status_code, self._raw = status_code, json.dumps(payload).encode()

    def iter_content(self, **_kwargs):
        yield self._raw

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        pass


@pytest.fixture
def site(monkeypatch, tmp_path):
    state = SimpleNamespace(answers=[], sent=[])
    monkeypatch.setattr(diagnostics_upload, "_upload_of_this_run", None)
    monkeypatch.setattr(diagnostics_upload, "get_api_base_url", lambda: SITE)

    def post(_self, _url, *, files, **_kwargs):
        state.sent.append(files["bundle"][1])
        return _Response(*state.answers.pop(0))

    monkeypatch.setattr(diagnostics_upload.NoRedirectSession, "post", post)
    state.bundle = tmp_path / "bundle.zip"
    state.bundle.write_bytes(b"PK exact bytes")
    return state


def _upload(site, report_dir=None, **options):
    return diagnostics_upload.upload_diagnostics_bundle(
        bundle_path=site.bundle, report_dir=report_dir, **options)


def test_number_is_kept_beside_the_report_and_no_second_report_is_made(site, tmp_path, monkeypatch):
    import hashlib

    report_dir = _saved_report(tmp_path, monkeypatch)
    site.answers = [(503, {"error": "later"}), (201, {"ok": True, "report_id": 77})]
    assert not _upload(site, report_dir).ok
    assert diagnostics_upload.get_uploaded_report(report_dir) is None

    first = _upload(site, report_dir)
    known = diagnostics_upload.get_uploaded_report(report_dir)
    assert known == first.uploaded and not first.already_uploaded
    assert (known.report_id, known.origin) == (77, SITE)
    assert known.bundle_sha256 == hashlib.sha256(site.sent[-1]).hexdigest()

    site.bundle.write_bytes(b"PK other bytes")
    second = _upload(site, report_dir)
    assert second.ok and second.already_uploaded and second.report_id == 77 and len(site.sent) == 2
    assert diagnostics_upload.latest_uploaded_report() == known

    site.answers = [(201, {"ok": True, "report_id": 5})]
    other = _upload(site, report_dir, base_url="https://example.test")
    assert other.report_id == 5 and not other.already_uploaded, "Another site does not know the number"


@pytest.mark.parametrize("damage", [b"{", b"[]", b'{"schema": "screph.diagnostics-upload.v1", "report_id": true}'])
def test_unreadable_number_is_not_trusted(site, tmp_path, monkeypatch, damage):
    report_dir = _saved_report(tmp_path, monkeypatch)
    (report_dir / diagnostics_upload.RECEIPT_NAME).write_bytes(damage)
    assert diagnostics_upload.get_uploaded_report(report_dir) is None
    site.answers = [(201, {"ok": True, "report_id": 8})]
    assert _upload(site, report_dir).report_id == 8
    assert diagnostics_upload.get_uploaded_report(report_dir).report_id == 8


def test_report_that_cannot_be_marked_is_still_sent(site, tmp_path):
    site.answers = [(201, {"ok": True, "report_id": 9})]
    result = _upload(site, tmp_path / "removed meanwhile")
    assert result.ok and diagnostics_upload.latest_uploaded_report() == result.uploaded


def test_number_does_not_hide_a_newer_unsent_report(site, tmp_path, monkeypatch):
    import os

    sent = _saved_report(tmp_path, monkeypatch, session_id="sent")
    newer = _saved_report(tmp_path, monkeypatch, session_id="newer")
    os.utime(sent, (1_000_000, 1_000_000))
    os.utime(newer, (2_000_000, 2_000_000))
    site.answers = [(201, {"ok": True, "report_id": 77})]
    assert _upload(site, sent).ok and diagnostics_upload.get_uploaded_report(sent) is not None
    assert crash_reporting.get_latest_saved_crash_report().report_dir.name == "newer"


def test_running_session_can_be_sent_again_and_is_not_marked_on_disk(site, tmp_path, monkeypatch):
    monkeypatch.setattr(crash_reporting, "get_crash_reports_dir", lambda: tmp_path / "none")
    site.answers = [(201, {"ok": True, "report_id": 1}), (201, {"ok": True, "report_id": 2})]
    _upload(site)
    assert _upload(site).report_id == 2
    assert diagnostics_upload.latest_uploaded_report().report_id == 2
    assert not list(tmp_path.rglob(diagnostics_upload.RECEIPT_NAME))


def test_request_carries_only_the_report_named_in_its_text(site, tmp_path, monkeypatch):
    for number in (77, 7):
        site.answers = [(201, {"ok": True, "report_id": number})]
        _upload(site, _saved_report(tmp_path, monkeypatch, session_id=f"session-{number}"))
    older = diagnostics_upload.uploaded_report_named_in("Сбой\nОтчёт D-77")
    assert older.report_id == 77 and older.reference in support_request.support_request_text("", report=older)
    assert diagnostics_upload.uploaded_report_named_in("Сбой\nОтчёт D-7").report_id == 7
    # The site numbers requests as well, and the chat shows them as «№ 77».
    for text in ("Сбой", "Осталось 77 кадров", "Отчёт D-777", "Плата 3D-77", "Дополнение к запросу № 77"):
        assert diagnostics_upload.uploaded_report_named_in(text) is None


def test_sent_report_offers_a_message_with_its_number(window, qtbot):
    report = diagnostics_upload.UploadedReport(77, "a" * 64, "2026-12-24T10:00:00+00:00", SITE)
    support_request.announce_uploaded_report(window, "Отчёт", "Отправлен", report)
    dialog = next(item for item in window._non_blocking_dialogs if item.windowTitle() == "Отчёт")
    qtbot.mouseClick(dialog.findChild(QPushButton, "reportSupportButton"), Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(_draft(window).text))
    assert _draft(window).text.endswith("Отчёт D-77\n")


def test_words_of_the_site_about_a_report_are_shown_literally(window):
    support_request.announce_uploaded_report(window, "Отчёт", "<img src='file:///C:/x.png'>", None)
    dialog = next(item for item in window._non_blocking_dialogs if item.windowTitle() == "Отчёт")
    assert "&lt;img src=" in dialog.text()


# --- The assistant ------------------------------------------------------------------------------

KIND = "support.open_with_bundle_context"
SPEC = build_default_action_registry().get(KIND)


def _assistant(window):
    return CrashSupportAgentAdapter(settings_manager=None, host_main_window=window)


def _request(**values):
    return ActionRequest(kind=KIND, input_payload={"summary": "Программа закрылась при записи", **values})


def _confirmed(request, preview):
    return replace(request, confirmed=True, preview_token=preview.preview_token)


def test_assistant_shows_the_exact_text_and_a_person_sends_it(window, tmp_path, monkeypatch):
    report_dir = _saved_report(tmp_path, monkeypatch)
    _draft(window).set_text("Мой личный текст")
    adapter, request = _assistant(window), _request()
    assert SPEC.permission_required and SPEC.risk_level.value == "medium" and not SPEC.can_apply_directly
    preview = adapter.preview(request, SPEC)
    assert preview.status is ActionStatus.PREVIEW
    payload = preview.preview_payload
    assert payload["message_text"].startswith("Программа закрылась при записи\nОшибка при сбое: ValueError\nВерсия: ")
    assert [item["archive_path"] for item in payload["bundle_files"]] == ["session-1/session.json"]
    assert payload["keeps_typed_text"] and not payload["sends_message"] and not payload["uploads_to_backend"]
    seen = json.dumps(payload, ensure_ascii=False)
    assert "Мой личный текст" not in seen and "private message" not in seen and str(report_dir) not in seen
    assert _draft(window).text == "Мой личный текст"

    applied = adapter.apply(_confirmed(request, preview), SPEC)
    assert applied.status is ActionStatus.APPLIED
    assert _draft(window).text == "Мой личный текст\n\n" + payload["message_text"] + "\n"
    assert window._feedback_binding.workspace.support_session().controller._process is None
    assert adapter.apply(_confirmed(request, preview), SPEC).status is ActionStatus.BLOCKED, "One use"


def test_assistant_refuses_a_preview_of_another_state(window, tmp_path, monkeypatch, site):
    report_dir = _saved_report(tmp_path, monkeypatch)
    adapter, request = _assistant(window), _request()

    def typed():
        _draft(window).set_text("Дописал")

    def sent():
        site.answers = [(201, {"ok": True, "report_id": 77})]
        assert _upload(site, report_dir).ok

    for change in (typed, sent):
        preview = adapter.preview(request, SPEC)
        change()
        before = _draft(window).text
        result = adapter.apply(_confirmed(request, preview), SPEC)
        assert result.status is ActionStatus.BLOCKED and result.error_code == "agent.platform_preview_stale"
        assert _draft(window).text == before
    preview = adapter.preview(request, SPEC)
    assert preview.preview_payload["report_number"] == 77
    assert [item["archive_path"] for item in preview.preview_payload["bundle_files"]] == ["session-1/session.json"]
    assert preview.preview_payload["message_text"].endswith("Отчёт D-77")


def test_assistant_explains_why_a_message_cannot_be_prepared(window, tmp_path, monkeypatch):
    _saved_report(tmp_path, monkeypatch)
    adapter = _assistant(window)

    def refusal(request):
        result = adapter.preview(request, SPEC)
        assert result.status is ActionStatus.BLOCKED and not result.preview_token
        return result.error_code

    assert refusal(_request(session_id="unknown")) == "agent.support.report_missing"
    assert refusal(_request(summary=" ")) == "agent.support.message_empty"
    _draft(window).set_text("т" * (MAX_DELIVERY_TEXT - 10))
    assert refusal(_request()) == "agent.support.message_too_long"
    window.account_page.support_available = False
    assert refusal(_request()) == "agent.support.chat_unavailable"
    adapter = CrashSupportAgentAdapter(settings_manager=None, host_main_window=None)
    assert refusal(_request()) == "agent.support.chat_unavailable"


def test_assistant_works_without_a_saved_report(window, tmp_path, monkeypatch):
    monkeypatch.setattr(crash_reporting, "get_crash_reports_dir", lambda: tmp_path / "none")
    for request in (_request(), _request(include_report=False)):
        payload = _assistant(window).preview(request, SPEC).preview_payload
        assert payload["bundle_files"] == [] and payload["report_number"] is None


def test_approval_card_shows_the_text_and_the_files(window, tmp_path, monkeypatch, qtbot):
    from ai_agent.ui.action_card import AgentActionRecordCard

    _saved_report(tmp_path, monkeypatch)
    preview = _assistant(window).preview(_request(summary="<b>Сбой</b>"), SPEC).preview_payload
    card = AgentActionRecordCard()
    qtbot.addWidget(card)
    card.show_record({"action_kind": KIND, "status": "preview", "metadata": {"preview_payload": preview}})
    card.show()
    shown = card.command_details.toPlainText()
    assert card.command_details.isVisible() and card.title_label.text() == "Подготовить сообщение разработчику"
    assert preview["message_text"] in shown and "session-1/session.json" in shown
    assert "Отчёт о сбое не отправляется" in shown


def test_switch_of_the_account_and_crash_actions_works():
    key = "ai_agent.competencies.account_crash_support.enabled"
    values = {}
    access = AIAgentSettingsAccess(SimpleNamespace(
        get_setting=lambda name, default=None, **_: values.get(name, default)))
    assert access.competence_enabled(SPEC.competence)
    values[key] = False
    assert not access.competence_enabled(SPEC.competence) and access.competence_enabled("canvas")
