"""From an error to help or to a message for the developer. A person always sends the message."""

import logging
from pathlib import Path
import re
import unicodedata
import weakref

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import Qt as GuiQt, QTextCursor, QTextDocumentFragment
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from feedback.draft import MAX_DELIVERY_TEXT
from ui_common import notifications
from ui_common.context_picker.widget_names import widget_path
from ui_common.literal_text import literal_text
from ui_common.notifications import NotificationAction
from utils.app_version import get_app_version
from utils.diagnostics_upload import UploadedReport
from utils.runtime_detection import is_packaged_runtime

logger = logging.getLogger(__name__)

# Generated desktop-section-N anchors are positional. Match the canonical English heading, as
# gui/docs/demo_topics.py does. «How to fix» opens the page itself when the section is renamed.
ERROR_HELP_TOPICS = {
    "project_open": ("user_manual", "Project manager and automatic saving"),
    "project_save": ("user_manual", "Saving and Loading"),
    "models": ("cv_gui_manual", "Models and dependencies"),
    "capture_source": ("capture_manual", "Supported sources"),
}
_SHORTEST_CUT = 80  # A shorter piece of an error does not explain it.


# --- Help ---------------------------------------------------------------------------------------

def find_help_section(help_topic: str | None):
    """The page key and the section of the saved help, or None if this copy has no such section."""
    if help_topic is None:
        return None
    if help_topic not in ERROR_HELP_TOPICS:
        logger.warning("Unknown help topic of an error: %s", help_topic)
        return None
    try:
        from gui.docs.data import load_doc_pages
    except ImportError:
        return None  # This edition has no help pages.
    key, heading = ERROR_HELP_TOPICS[help_topic]
    page = next((page for page in load_doc_pages() if page.key == key), None)
    section = next((item for item in page.sections if item.titles.get("en") == heading), None) if page else None
    return (key, section) if section is not None else None


def _can_open_help(window) -> bool:
    from gui.agent_settings_navigation import registered_pages

    return any(page["page_id"] == "documentation_tab" for page in registered_pages(window))


def open_help_topic(window, help_topic: str) -> None:
    from gui.agent_settings_navigation import open_registered_page

    found = find_help_section(help_topic)
    open_registered_page(window, "documentation_tab")
    window.documentation_tab.open_topic(ERROR_HELP_TOPICS[help_topic][0], found[1].anchor if found else None)


# --- Message ------------------------------------------------------------------------------------

def support_available(window) -> bool:
    """Whether this window can open the chat with the developer."""
    return (getattr(window, "_feedback_binding", None) is not None
            and bool(getattr(getattr(window, "account_page", None), "support_available", False)))


def _plain(text: str) -> str:
    """Literal text of an error: no markup, no hidden characters, no name of the home folder."""
    if GuiQt.mightBeRichText(text):
        text = QTextDocumentFragment.fromHtml(text).toPlainText()
    text = "\n".join(
        "".join(char for char in line if char == "\t" or unicodedata.category(char)[0] != "C").rstrip()
        for line in text.splitlines()
    ).strip()
    home = r"[\\/]+".join(re.escape(part.strip("\\/")) for part in Path.home().parts)
    text = re.sub(home + r"(?!\w)", "~", text, flags=re.IGNORECASE)
    # The message format would turn «[label](address)» into a link or into a broken attachment.
    return text.replace("](", "] (")


def _facts(place: str, help_topic: str | None, report: UploadedReport | None) -> str:
    source = (QCoreApplication.translate("SupportRequest", "сборка")
              if is_packaged_runtime(module_globals=globals())
              else QCoreApplication.translate("SupportRequest", "исходный код"))
    lines = [QCoreApplication.translate("SupportRequest", "Версия: {version} ({source})").format(
        version=get_app_version(), source=source)]
    if place:
        lines.insert(0, QCoreApplication.translate("SupportRequest", "Где: {place}").format(place=place))
    found = find_help_section(help_topic)
    if found is not None:
        from i18n.translation_manager import get_translation_manager

        title = found[1].title_for_language(get_translation_manager().get_current_language())
        lines.append(QCoreApplication.translate("SupportRequest", "Раздел справки: {title}").format(title=title))
    if report is not None:
        lines.append(QCoreApplication.translate("SupportRequest", "Отчёт {number}").format(number=report.reference))
    return "\n".join(lines)


def support_request_text(text: str, *, place: str = "", help_topic: str | None = None,
                         report: UploadedReport | None = None, room: int = MAX_DELIVERY_TEXT) -> str:
    """Exactly what is added to the message, or an empty string if it does not fit."""
    words, facts = _plain(text), _facts(place, help_topic, report)
    if not words:
        return facts if len(facts) <= room else ""
    room -= len(facts) + 1
    if len(words) > room:
        if room < _SHORTEST_CUT:
            return ""
        words = words[:room - 1].rstrip() + "…"
    return f"{words}\n{facts}"


def draft_with_request(draft_text: str, text: str, **details) -> tuple[str, str] | None:
    """The new message and the part added to it. The typed text stays as it is; None: no room."""
    added = support_request_text(text, **details)
    if added and added in draft_text:
        return draft_text, added
    head = f"{draft_text}\n\n" if draft_text.strip() else ""
    # The person goes on typing on a line of its own, not after the number of a report.
    added = support_request_text(text, room=MAX_DELIVERY_TEXT - len(head) - 1, **details)
    return (f"{head}{added}\n", added) if added else None


def prepare_support_request(window, *, text: str, place: str = "", help_topic: str | None = None,
                            report: UploadedReport | None = None) -> bool:
    """Open the chat with the developer and add the text to the message. Nothing is sent."""
    workspace = window._feedback_binding.workspace
    # The chat takes a draft that existed before it for a letter to another recipient and asks to
    # review it. So the chat opens first, and the text is added to its message.
    workspace.show_support(window)
    session = workspace.support_session()
    if session is None:
        return False  # The window says itself that the chat is not available.
    if session.sending:
        workspace.status_changed.emit(QCoreApplication.translate(
            "SupportRequest", "Сообщение ещё отправляется. Повторите, когда отправка закончится."))
        return False
    result = draft_with_request(workspace.draft.text, text, place=place, help_topic=help_topic, report=report)
    if result is None:
        workspace.status_changed.emit(QCoreApplication.translate(
            "SupportRequest", "В сообщении не хватает места. Сократите текст и повторите."))
        return False
    workspace.draft.set_text(result[0])
    workspace.status_changed.emit("")
    chat = workspace.ensure_review().chat
    if chat is not None:
        chat.message_edit.moveCursor(QTextCursor.MoveOperation.End)
        chat.message_edit.setFocus()
    return True


# --- Offers in messages -------------------------------------------------------------------------

def install_error_window_actions(main_window) -> None:
    """Offer help and a message to the developer in the error windows of the whole program."""
    host = weakref.ref(main_window)

    def actions(parent, title, text, help_topic):
        window = host()
        # A modal dialog would block the window that the button opens.
        if window is None or not isValid(window) or QApplication.activeModalWidget() is not None:
            return []
        offered = []
        # The section is looked up after a click: the first reading of the help takes seconds.
        if help_topic in ERROR_HELP_TOPICS and _can_open_help(window):
            offered.append(NotificationAction(
                "errorHelpButton", QCoreApplication.translate("SupportRequest", "Как исправить"),
                lambda: open_help_topic(window, help_topic)))
        if support_available(window):
            words = f"{title}: {text}" if title else text
            place = widget_path(parent) if isinstance(parent, QWidget) else ""
            origin = _chat_owner(parent, window)
            offered.append(NotificationAction(
                "errorSupportButton", QCoreApplication.translate("SupportRequest", "Написать разработчику"),
                lambda: prepare_support_request(origin() or window, text=words, place=place,
                                                help_topic=help_topic)))
        return offered

    notifications.set_error_actions(actions)


def _chat_owner(parent, window):
    """The window with the error keeps the chat on its screen and is the first choice of the picker."""
    shown = parent.window() if isinstance(parent, QWidget) else window
    reference = weakref.ref(shown if getattr(shown, "_feedback_binding", None) is not None else window)

    def owner():
        value = reference()
        return value if value is not None and isValid(value) else None

    return owner


def announce_uploaded_report(window, title: str, message: str, report: UploadedReport | None) -> None:
    """Tell the number of a report that was sent on the person's request."""
    message = literal_text(message)  # It contains words of the site.
    if report is None or not support_available(window):
        notifications.information(window, title, message)
        return
    notifications.information(window, title, message, actions=(NotificationAction(
        "reportSupportButton", QCoreApplication.translate("SupportRequest", "Написать разработчику"),
        lambda: prepare_support_request(window, text="", report=report)),))
