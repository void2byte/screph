"""Message composer shared by online and offline support, without auth imports."""

from PySide6.QtCore import QCoreApplication, QPoint, Qt, Signal, QSignalBlocker
from PySide6.QtGui import QDesktopServices, QImage, QPalette, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QInputDialog, QTextEdit
from PySide6.QtCore import QUrl

from feedback.draft import MAX_DELIVERY_TEXT, MAX_TEXT
from feedback.text_references import links, link_text, observation_id, observation_url, supported_url

from .context_picker.contracts import MAX_OBSERVATIONS
from .keyboard_keys import command_key


def reviewed_limit_text(draft, *, for_task=False):
    """What to take out before support, or a new task of Screph Code, gets the draft; nothing is cut for them."""
    try:
        objects = draft.outgoing(everything=for_task)
    except ValueError:  # a link without its object is another trouble, named by the recipient
        return ""
    translate = QCoreApplication.translate
    name = "Screph Code" if for_task else translate("SupportMessageEdit", "Поддержка")
    count, characters = sum(len(item.observations) for item in objects), len(draft.delivery_text.strip())
    text = []
    if count > MAX_OBSERVATIONS:
        text.append(translate("SupportMessageEdit", "{recipient} принимает до {limit} объектов, сейчас {count}."))
        if any(item.is_set for item in objects):
            text.append(translate("SupportMessageEdit", "Рамки набора считаются по одной: "
                                  "уберите набор или вложите меньше рамок."))
        elif for_task:
            text.append(translate("SupportMessageEdit", "Уберите из списка лишние {extra}."))
        else:
            text.append(translate("SupportMessageEdit", "Удалите из текста ссылки на лишние {extra}."))
    else:
        try:
            draft.task_context if for_task else draft.delivery_context
        except ValueError:
            text.append(translate("SupportMessageEdit", "{recipient} не примет столько данных об объектах. "
                                  "Уберите часть объектов."))
    text = " ".join(text).format(recipient=name, limit=MAX_OBSERVATIONS, count=count, extra=count - MAX_OBSERVATIONS)
    if characters > MAX_DELIVERY_TEXT:
        longer = (translate("SupportMessageEdit", "Текст — до {limit} знаков, сократите его на {extra}.") if text else
                  translate("SupportMessageEdit", "{recipient} принимает до {limit} знаков. Сократите текст на {extra}."))
        text += (" " if text else "") + longer.format(
            recipient=name, limit=MAX_DELIVERY_TEXT, extra=characters - MAX_DELIVERY_TEXT)
    return text


class SupportMessageEdit(QTextEdit):
    reference_menu_requested = Signal(str, QPoint)
    standard_menu_requested = Signal(object)
    limit_exceeded = Signal()
    insertion_position_lost = Signal()
    # A list of local paths or one QImage. The owner decides whether they become attachments.
    image_offered = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptRichText(False)
        self.setObjectName("supportChatMessageEdit")
        self._insertion_cursor = None
        self._insertion_stale = False
        self.accept_images = False

    def _link_format(self, url):
        format_ = QTextCharFormat()
        format_.setAnchor(True)
        format_.setAnchorHref(url)
        format_.setFontUnderline(True)
        format_.setForeground(self.palette().brush(QPalette.ColorRole.Link))
        return format_

    def message_text(self):
        """Serialize anchors, not just their displayed labels, into draft.text."""
        blocks = []
        block = self.document().begin()
        while block.isValid():
            runs = []
            iterator = block.begin()
            while not iterator.atEnd():
                fragment = iterator.fragment()
                if fragment.isValid():
                    text = fragment.text().replace("\u2028", "\n")
                    href = fragment.charFormat().anchorHref()
                    if runs and runs[-1][1] == href:
                        runs[-1] = (runs[-1][0] + text, href)
                    else:
                        runs.append((text, href))
                iterator += 1
            blocks.append("".join(link_text(text, href) if href and supported_url(href) and "\n" not in text else text
                                  for text, href in runs))
            block = block.next()
        return "\n".join(blocks)

    def set_message_text(self, text):
        if self.message_text() == text:
            return
        old_text = self.toPlainText()
        new_text, start = [], 0
        for link in links(text):
            new_text.extend((text[start:link.start], link.label))
            start = link.end
        new_text.append(text[start:])
        new_text = "".join(new_text)
        position = self._mapped_position(self.textCursor().position(), old_text, new_text)
        insertion_position = None
        if self._insertion_cursor is not None:
            insertion_position = self._mapped_position(self._insertion_cursor.position(), old_text, new_text)
            self._insertion_stale = insertion_position is None
        self._insertion_cursor = None
        with QSignalBlocker(self):
            self.clear()
            cursor = self.textCursor()
            start = 0
            for link in links(text):
                cursor.insertText(text[start:link.start], QTextCharFormat())
                cursor.insertText(link.label, self._link_format(link.url))
                start = link.end
            cursor.insertText(text[start:], QTextCharFormat())
            cursor.setPosition(min(position or 0, self.document().characterCount() - 1))
            self.setTextCursor(cursor)
            self.setCurrentCharFormat(QTextCharFormat())
            self.document().clearUndoRedoStacks()
            if insertion_position is not None:
                self._insertion_cursor = QTextCursor(self.document())
                self._insertion_cursor.setPosition(insertion_position)

    @staticmethod
    def _mapped_position(position, old, new):
        """Transform a Qt UTF-16 position; refuse a bookmark inside replaced text."""
        prefix = 0
        while prefix < min(len(old), len(new)) and old[prefix] == new[prefix]:
            prefix += 1
        suffix = 0
        while suffix < min(len(old), len(new)) - prefix and old[-suffix - 1] == new[-suffix - 1]:
            suffix += 1
        units = lambda text: len(text.encode("utf-16-le")) // 2
        start = units(old[:prefix])
        old_end = units(old[:len(old) - suffix])
        new_end = units(new[:len(new) - suffix])
        if position >= old_end:
            return position + new_end - old_end
        if position <= start:
            return position
        return None

    def capture_context_cursor(self):
        self._insertion_cursor = QTextCursor(self.textCursor())
        self._insertion_cursor.clearSelection()
        self._insertion_stale = False

    def insert_context_references(self, objects):
        if self._insertion_stale:
            self._insertion_stale = False
            self.insertion_position_lost.emit()
            return False
        cursor = self._insertion_cursor or self.textCursor()
        self._insertion_cursor = None
        # A QTextCursor follows edits made while focus is in another surface.
        return self._insert_links(cursor, [(item.label.replace("\n", " ").replace("\r", " "),
                                            observation_url(item.id)) for item in objects])

    def _insert_links(self, cursor, values):
        if not values:
            return True
        with QSignalBlocker(self):
            cursor.beginEditBlock()
            for index, (label, url) in enumerate(values):
                if index:
                    cursor.insertText(" ", QTextCharFormat())
                cursor.insertText(label, self._link_format(url))
            cursor.endEditBlock()
            self.setTextCursor(cursor)
            self.setCurrentCharFormat(QTextCharFormat())
            too_long = len(self.message_text()) > MAX_TEXT
            if too_long:
                self.undo()
        if too_long:
            self.limit_exceeded.emit()
            return False
        self.textChanged.emit()
        return True

    def contextMenuEvent(self, event):
        keyboard = event.reason() == event.Reason.Keyboard
        cursor = self.textCursor() if keyboard else self.cursorForPosition(event.pos())
        href = self._href_at(cursor)
        position = self.mapToGlobal(self.cursorRect(cursor).bottomLeft()) if keyboard else event.globalPos()
        if observation_id(href) is not None:
            self.reference_menu_requested.emit(href, position)
            event.accept()
            return
        menu = self.createStandardContextMenu()
        menu.setParent(self)
        menu.addSeparator()
        action = menu.addAction(self.tr("Вставить ссылку…"))
        action.setObjectName("supportInsertLink")
        action.triggered.connect(self.insert_link)
        if supported_url(href):
            action = menu.addAction(self.tr("Открыть ссылку"))
            action.triggered.connect(lambda: QDesktopServices.openUrl(QUrl(href)))
        self.standard_menu_requested.emit(menu)
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(position)

    @staticmethod
    def _href_at(cursor):
        probe = QTextCursor(cursor)
        # The character under a mouse cursor is the one to its right.
        if probe.position() < probe.document().characterCount() - 1:
            probe.movePosition(QTextCursor.MoveOperation.NextCharacter, QTextCursor.MoveMode.KeepAnchor)
            href = probe.charFormat().anchorHref()
            if href:
                return href
        return cursor.charFormat().anchorHref()

    def insert_link(self):
        cursor = QTextCursor(self.textCursor())
        label = cursor.selectedText().replace("\u2029", " ")
        url, accepted = QInputDialog.getText(self, self.tr("Вставить ссылку"), self.tr("Адрес https:// или http://"))
        if accepted and supported_url(url) and observation_id(url) is None:
            self._insert_links(cursor, [(label or url, url)])

    def canInsertFromMimeData(self, source):
        return self._offered_image(source) is not None or super().canInsertFromMimeData(source)

    def _offered_image(self, source):
        """The image that the user pasted or dropped, only for an owner that shows it before sending."""
        if not self.accept_images:
            return None
        if source.hasUrls():
            return [url.toLocalFile() for url in source.urls() if url.isLocalFile()] or None
        # Copied text may carry a rendered picture of itself; the text is what was meant.
        if source.hasImage() and not source.hasText():
            image = source.imageData()
            return image if isinstance(image, QImage) and not image.isNull() else None
        return None

    def insertFromMimeData(self, source):
        # Pasted HTML and arbitrary URI schemes never become attachments.
        image = self._offered_image(source)
        if image is not None:
            self.image_offered.emit(image)
            return
        self.insertPlainText(source.text())

    def insertPlainText(self, text):
        # QTextEdit otherwise inherits the anchor at the insertion cursor, even
        # for plain clipboard text. Only explicit link insertion creates links.
        cursor = self.textCursor()
        cursor.insertText(text, QTextCharFormat())
        self.setTextCursor(cursor)
        self.setCurrentCharFormat(QTextCharFormat())

    def _prepare_text_input(self):
        cursor = self.textCursor()
        position = cursor.position()

        def href_at(position):
            if not 0 <= position < self.document().characterCount() - 1:
                return ""
            probe = QTextCursor(self.document())
            probe.setPosition(position)
            probe.movePosition(QTextCursor.MoveOperation.NextCharacter,
                               QTextCursor.MoveMode.KeepAnchor)
            return probe.charFormat().anchorHref()

        # Keep deliberate label editing inside a link; either edge, a selection
        # replacement, or the boundary between different links is plain text.
        left, right = href_at(position - 1), href_at(position)
        if cursor.hasSelection() or not left or left != right:
            self.setCurrentCharFormat(QTextCharFormat())

    def inputMethodEvent(self, event):
        cursor = self.textCursor()
        grouped = cursor.hasSelection()
        if grouped:
            cursor.beginEditBlock()
        try:
            self._prepare_text_input()
            super().inputMethodEvent(event)
        finally:
            if grouped:
                cursor.endEditBlock()

    def keyPressEvent(self, event):
        if command_key(event) == Qt.Key.Key_K and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.insert_link()
            event.accept()
            return
        inserts_text = (bool(event.text()) and event.text().isprintable()
                        or event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter))
        modifiers = event.modifiers()
        shortcut = bool(modifiers & Qt.KeyboardModifier.MetaModifier) or (
            bool(modifiers & Qt.KeyboardModifier.ControlModifier)
            and not modifiers & Qt.KeyboardModifier.AltModifier)
        inserts_text = inserts_text and not shortcut
        cursor = self.textCursor()
        grouped = inserts_text and cursor.hasSelection()
        if grouped:
            cursor.beginEditBlock()
        try:
            if inserts_text:
                self._prepare_text_input()
            super().keyPressEvent(event)
        finally:
            if grouped:
                cursor.endEditBlock()
