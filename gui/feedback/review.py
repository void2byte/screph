"""Context menus on inline message links; no separate attachment panel."""

import json

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QTextCharFormat
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFileDialog, QLabel, QMenu, QPlainTextEdit, QToolTip, QVBoxLayout

from feedback.media_contract import USER_IMAGE_SCHEMA
from feedback.server_support import additional_schemas, for_server
from feedback.store import export_context
from feedback.text_references import observation_id
from feedback.ui_selection import available_fields
from ui_common.context_picker.contracts import MAX_OBSERVATIONS
from ui_common.literal_text import literal_text
from ui_common.support_message_edit import reviewed_limit_text
from .runtime_summary import computer_summary


def _shown_to_agent(row):
    """By ``target`` the program finds the object again; an agent does not get it."""
    row = {name: value for name, value in row.items() if name != "target"}
    if "members" in row:
        row["members"] = [_shown_to_agent(member) for member in row["members"]]
    return row


class ContextReview(QObject):
    pick_requested = Signal()
    region_requested = Signal()
    status_changed = Signal(str)
    images_busy_changed = Signal(bool)

    def __init__(self, workspace, editor, parent=None, *, for_agent=False):
        super().__init__(parent or editor)
        self.workspace = workspace
        self.editor = editor
        self.for_agent = for_agent  # who gets the whole list, not only what the text refers to
        # Only a chat with the developer has a session; the editor of an Agent task has no server.
        self._session = getattr(parent, "session", None)
        self._images = workspace.media_capture.user_images
        self._images.busy_changed.connect(self.images_busy_changed)
        self.last_status = ""
        self._menu = None
        self.compose = None  # gives the message to an agent when it goes to one
        editor.viewport().installEventFilter(self)
        editor.reference_menu_requested.connect(self.open_menu)
        editor.standard_menu_requested.connect(self.extend_menu)
        workspace.status_changed.connect(self._status)
        if self._session is not None:
            for signal in (self._session.draft_changed, self._session.delivery_changed, self._session.busy_changed):
                signal.connect(self._take_plain_file)

    def extend_menu(self, menu):
        """Recover saved snapshots after deleting their link or a full-text draft."""
        from feedback.text_references import reference_ids
        linked = reference_ids(self.workspace.draft.text)
        available = [item for item in self.workspace.draft.objects if item.id not in linked]
        if available:
            submenu = QMenu(self.tr("Вставить ссылку на выбранный объект"), menu)
            menu.addMenu(submenu)
            submenu.setObjectName("feedbackUnlinkedReferences")
            for index, item in enumerate(available):
                self._action(submenu, item.label.replace("&", "&&"), "feedbackRestoreReference_" + str(index),
                             lambda _=False, identity=item.id: self._insert_existing(identity))

    def _insert_existing(self, identity):
        item = self.workspace.draft.attached(identity)
        if item is not None:
            self.editor.capture_context_cursor()
            self.editor.insert_context_references((item,))

    def _delivered_context(self):
        """The projection of the frozen message, reduced to what the server of this chat accepts."""
        context = self._outgoing()[0]
        support = self._server("context_support")
        return context if support is None else for_server(context, support)

    def _server(self, name):
        return (self._session.thread or {}).get(name) if self._session is not None else None

    @property
    def accepts_images(self):
        try:
            return USER_IMAGE_SCHEMA in additional_schemas(self._server("context_media_support"))
        except ValueError:
            return False

    @property
    def images_busy(self):
        return self._images.busy

    def attach_images(self, sources):
        """Add local files and QImage objects to the message; False for a server that takes one plain file."""
        if not self.accepts_images:
            return False
        self._images.add(sources, self._insert_new)
        return True

    def _insert_new(self, objects):
        # Images come one after another; without a space their links would read as one word.
        cursor = self.editor.textCursor()
        cursor.clearSelection()
        if not (cursor.atBlockStart() or self.editor.document().characterAt(cursor.position() - 1).isspace()):
            cursor.insertText(" ", QTextCharFormat())
            self.editor.setTextCursor(cursor)
        self.editor.capture_context_cursor()
        return self.editor.insert_context_references(objects)

    def _take_plain_file(self, *_args):
        """A file chosen before the server answered joins the objects as soon as that is possible."""
        path = self.workspace.draft.image_file_path
        if path and self.editor.isVisible() and self.accepts_images and not self._session.sending:
            self._images.take_file(path, self._insert_new, lambda: not self._session.sending)

    def _status(self, text):
        self.last_status = text
        self.status_changed.emit(text)

    def open_menu(self, url, position):
        identity = observation_id(url)
        if identity is not None:
            self.open_menu_for(identity, position)

    def open_menu_for(self, identity, position):
        menu = self.menu_for(identity)
        self._menu = menu
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(position)

    def menu_for(self, identity):
        """Bind actions to the clicked ID, never to the previous selection."""
        menu = QMenu(self.editor)
        menu.setObjectName("feedbackReferenceMenu")
        attached = self.workspace.draft.attached(identity)
        if attached is None:
            menu.addAction(self.tr("Снимок этой ссылки отсутствует в черновике")).setEnabled(False)
            return menu
        observation = attached.observations[0]
        menu.addAction(attached.label.replace("&", "&&")).setEnabled(False)
        menu.addAction(self.tr("На момент выбора: {time}").format(time=observation.captured_at)).setEnabled(False)
        fields = available_fields(observation) if observation.target.kind == "ui" else ()
        if fields:
            properties = json.loads(observation.properties_json)
            rect = observation.rect
            yes, no = self.tr("да"), self.tr("нет")
            labels = {
                "caption": self.tr("Надпись: «{caption}»").format(
                    caption=str(properties.get("caption", "")).replace("&", "&&")),
                "size": self.tr("Размер: {width} × {height} (лог. пикс.)").format(width=f"{rect.width:g}", height=f"{rect.height:g}"),
                "position": self.tr("Положение на экране: x={x}, y={y}").format(x=f"{rect.x:g}", y=f"{rect.y:g}"),
                "enabled": self.tr("Доступен: {value}").format(value=yes if properties.get("enabled") else no),
                "checked": self.tr("Выбран / включён: {value}").format(value=yes if properties.get("checked") else no),
            }
            menu.addSeparator()
            menu.addAction(self.tr("Данные, которые будут приложены")).setEnabled(False)
            selected = self.workspace.draft.selected_fields(identity)
            for field in fields:
                action = menu.addAction(labels[field])
                action.setObjectName("feedbackField_" + field)
                action.setCheckable(True)
                action.setChecked(field in selected)
                action.toggled.connect(lambda checked, key=field: self._select_field(identity, key, checked))
            menu.addAction(self.tr("Название, тип и время выбора прилагаются всегда")).setEnabled(False)
        else:
            menu.addAction(self.tr("Данные этого объекта прилагаются одним снимком")).setEnabled(False)
        menu.addSeparator()
        self._action(menu, self.tr("Посмотреть отправляемые данные…"), "feedbackExactContext",
                     lambda: self.show_details(identity))
        if any(item.observation_id == identity for item in self.workspace.draft.media):
            self._action(menu, self.tr("Просмотреть изображение…"), "feedbackPreviewImage",
                         lambda: self.workspace.media_capture.show_attachment(identity))
        reveal, refresh = self.workspace.picker.actions.capabilities(observation)
        # A set has no single source to show or to look at again.
        for name, label, enabled in () if attached.is_set else (
                ("reveal", self.tr("Показать исходный объект"), reveal),
                ("refresh", self.tr("Обновить снимок"), refresh)):
            action = self._action(menu, label, "feedback" + name.title() + "Source",
                                  lambda _=False, operation=name: self.workspace.observation_actions.execute(identity, operation))
            action.setEnabled(enabled)
            action.setToolTip(self.workspace.observation_actions.hint(observation))
        menu.addSeparator()
        self._action(menu, self.tr("Приложить ещё объекты…"), "feedbackAttachContext", self.pick_requested.emit)
        self._action(menu, self.tr("Приложить изображение области окна…"), "feedbackAttachRegion", self.region_requested.emit)
        self._action(menu, self.tr("Сохранить контекст сообщения…"), "feedbackExportContext", self._export)
        menu.addSeparator()
        self._action(menu, self.tr("Удалить объект из сообщения"), "feedbackRemoveReference",
                     lambda: self.workspace.draft.remove(identity))
        return menu

    @staticmethod
    def _action(menu, title, name, callback):
        action = menu.addAction(title)
        action.setObjectName(name)
        action.triggered.connect(callback)
        return action

    def _select_field(self, identity, field, selected):
        try:
            fields = set(self.workspace.draft.selected_fields(identity))
            fields.add(field) if selected else fields.discard(field)
            self.workspace.draft.set_selected_fields(identity, fields)
        except ValueError:
            self.workspace.status_changed.emit(self.tr("Состав вложения изменился. Откройте меню ссылки ещё раз."))

    def _agent_message(self):
        """None when the message goes elsewhere."""
        return self.compose() if self.compose is not None else None

    def details_for(self, identity):
        message = self._agent_message()
        if message is not None:
            attached = self.workspace.draft.attached(identity)
            return next((_shown_to_agent(item) for item in message.objects
                         if attached and item["number"] == attached.number), {})
        try:
            context, media = self._delivered_context(), self._outgoing()[1]
        except ValueError:
            return {"error": reviewed_limit_text(self.workspace.draft, for_task=self.for_agent)
                    or self.tr("Снимок одной из ссылок отсутствует. Исправьте ссылки перед отправкой.")}
        attached = self.workspace.draft.attached(identity)
        ids = {item.id for item in attached.observations} if attached is not None else set()
        seen = [item.to_dict() for item in context.observations if item.id in ids]
        data = {"observations": seen} if len(seen) > 1 else {"observation": seen[0] if seen else None}
        if context.runtime is not None:
            data["runtime"] = context.runtime.to_dict()
        media = [item.to_dict() for item in media if item.observation_id == identity]
        if media:
            data["media"] = media
        return data

    def _outgoing(self):
        """What leaves the draft; ValueError when nothing can."""
        draft = self.workspace.draft
        return (draft.task_context, draft.media) if self.for_agent else (draft.delivery_context, draft.delivery_media)

    def computer_text(self):
        if self._agent_message() is not None:
            return ""  # An agent gets the objects without the computer.
        try:
            runtime = self._delivered_context().runtime
        except ValueError:
            return ""
        facts = computer_summary(runtime)
        return self.tr("О компьютере: {facts}").format(facts=facts) if facts else ""

    def _refused_text(self, identity):
        """Name what stays here, so that the person does not count on it."""
        try:
            local, delivered = self._outgoing()[0], self._delivered_context()
        except ValueError:
            return ""
        refused = []
        if local.runtime != delivered.runtime:
            refused.append(self.tr("сведения о компьютере"))
        if [item for item in local.observations if item.id == identity] != [
                item for item in delivered.observations if item.id == identity]:
            refused.append(self.tr("надпись"))
        return self.tr("Этот сервер пока не принимает: {facts}. Без них сообщение уйдёт как обычно.").format(
            facts=", ".join(refused)) if refused else ""

    def show_details(self, identity):
        dialog = QDialog(self.editor)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle(self.tr("Данные ссылки"))
        dialog.resize(550, 420)
        layout = QVBoxLayout(dialog)
        hint = QLabel(self.tr("Так объект описан сейчас. Агент получит его вместе с сообщением.")
                      if self._agent_message() is not None else
                      self.tr("Сохранённые данные на момент выбора. Состав можно изменить в меню ссылки."), dialog)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        for name, text in (("feedbackComputerFacts", self.computer_text()),
                           ("feedbackRefusedFacts", self._refused_text(identity))):
            if text:
                label = QLabel(dialog)
                label.setObjectName(name)
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setWordWrap(True)
                label.setText(text)
                layout.addWidget(label)
        details = QPlainTextEdit(dialog)
        details.setObjectName("feedbackExactContext")
        details.setReadOnly(True)
        details.setPlainText(json.dumps(self.details_for(identity), ensure_ascii=False, indent=2))
        layout.addWidget(details)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, dialog)
        buttons.rejected.connect(dialog.close)
        layout.addWidget(buttons)
        dialog.show()

    def _export(self):
        # The same projection as a message, before a server reduces it to what it accepts.
        try:
            envelope, media = self._outgoing()
        except ValueError:
            self.workspace.status_changed.emit(
                self.tr("В файл помещается до {limit} объектов, рамки набора считаются по одной.").format(
                    limit=MAX_OBSERVATIONS) if len(self.workspace.draft.observations) > MAX_OBSERVATIONS else
                self.tr("Снимок одной из ссылок отсутствует. Исправьте ссылки перед сохранением."))
            return
        if media:
            path, _ = QFileDialog.getSaveFileName(self.editor, self.tr("Сохранить контекст и изображения"),
                                                 "feedback-context.zip", "ZIP (*.zip)")
            if path:
                self.workspace.media_capture.export(path, envelope, media)
            return
        path, _ = QFileDialog.getSaveFileName(self.editor, self.tr("Сохранить контекст"), "feedback-context.json", "JSON (*.json)")
        if not path:
            return
        try:
            export_context(envelope, path)
        except (OSError, ValueError):
            self.workspace.status_changed.emit(self.tr("Не удалось сохранить контекст. Черновик сохранён в памяти."))
        else:
            self.workspace.status_changed.emit(self.tr("Контекст сохранён в выбранный файл."))

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.ToolTip:
            identity = observation_id(self.editor.anchorAt(event.pos()))
            attached = self.workspace.draft.attached(identity)
            if attached is not None:
                text, item = attached.label, attached.observations[0]
                if item.target.kind == "ui":
                    text += self.tr("\nРазмер при выборе: {width} × {height} лог. пикс.").format(
                        width=f"{item.rect.width:g}", height=f"{item.rect.height:g}")
                text += self.tr("\nПравый клик — данные и действия. Shift+F10 — с клавиатуры.")
                QToolTip.showText(event.globalPos(), literal_text(text), self.editor)
                return True
        return super().eventFilter(watched, event)
