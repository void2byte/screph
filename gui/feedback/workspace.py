"""Process-local feedback composition; picker never constructs the network chat."""

import json
import logging
import weakref

from PySide6.QtCore import QCoreApplication, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from feedback.draft import MAX_OBJECTS, FeedbackDraft
from feedback.paths import get_feedback_dir
from feedback.runtime_identity import collect_runtime_identity
from feedback.store import FeedbackStore
from feedback.text_references import reference_ids
from gui.program_changes.controller import program_changes_controller
from ui_common.context_picker.contracts import MAX_OBSERVATIONS
from ui_common.context_picker.objects import DELETED, object_owners
from ui_common.context_picker.picker import ContextPicker

from .agent_delivery import AgentDelivery
from .persistence import DraftPersistence
from .media_capture import MediaCapture
from .observation_actions import FeedbackObservationActions
from .quick_feedback import QuickFeedback

logger = logging.getLogger(__name__)
MAX_APART = 4  # objects of one selection with a number and a picture each


class FeedbackWorkspace(QObject):
    changed = Signal()
    status_changed = Signal(str)
    unread_replies_changed = Signal(int)

    def __init__(self, settings_manager, *, store=None, parent=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self.store = store or FeedbackStore(get_feedback_dir() / "draft.json")
        self.owners = object_owners()
        self._load_failed = False
        try:
            self.draft = self.store.load()
        except FileNotFoundError:
            self.draft = FeedbackDraft()
        except (OSError, ValueError):
            self.draft = FeedbackDraft()
            self._load_failed = True
        self._describe_computer()
        self.draft.subscribe(self._draft_changed)
        self.picker = ContextPicker(self)
        self.picker.finished.connect(self._collected)
        self.picker.cancelled.connect(self._selection_cancelled)
        self.picker.capture_failed.connect(self.status_changed)
        self.media_capture = MediaCapture(self)
        self.media_capture.region.cancelled.connect(self._region_cancelled)
        self.observation_actions = FeedbackObservationActions(self)
        self.persistence = DraftPersistence(self.store, self)
        self.persistence.saved.connect(self._saved)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(400)
        self._save_timer.timeout.connect(self.save)
        self._session = None
        self._support = None
        self._dialog = None
        self._last_window = None
        self._selector = None
        self._selection_origin = None
        self._selection_return = None
        self._selection_dialog_was_visible = False
        self._region_origin = None
        self._region_return = None
        self._region_dialog_was_visible = False
        self._unsent_waits = False  # a message has not left while the person was choosing
        self._closed = False
        self.quick = QuickFeedback(self)
        from .agent_handoff import AgentTaskHandoff

        self.agent_handoff = AgentTaskHandoff(self)
        self.agent_delivery = AgentDelivery(self)
        self.agent_setup = None
        self.application_controls = None
        self.program_changes = program_changes_controller()

    def configure_support(self, auth_manager, *, available):
        # The account composition configures the factory; no helper is started.
        self._support = (auth_manager, bool(available))
        self.program_changes.set_request_opener(self.show_request if available else None)

    def configure_agent_setup(self, open_settings, connect):
        """Opens the settings of the Screph agent and the connection of another one."""
        self.agent_setup = open_settings, connect

    def use_selector(self, window):
        """Its microphone writes into the message, and the dialogues with agents open over it."""
        self._selector = weakref.ref(window)

    @property
    def selector(self):
        """The open Selector window: it may close and open again while the draft lives on."""
        window = self._selector() if self._selector is not None else None
        return window if window is not None and isValid(window) and window.isVisible() else None

    def support_is_sending(self):
        """The draft goes to one recipient at a time."""
        if self._session is None or not self._session.busy:
            return False
        self.status_changed.emit(self.tr("Дождитесь завершения отправки в поддержку."))
        return True

    def support_session(self):
        if not self._support or not self._support[1] or self._closed:
            return None
        if self._session is None:
            from auth.chat.session import SupportChatSession

            self._session = SupportChatSession(
                auth_manager=self._support[0], settings_manager=self.settings_manager,
                draft=self.draft, parent=self,
            )
            self._session.unread_replies_changed.connect(self.unread_replies_changed)
            self.program_changes.attach(self._session)
        return self._session

    @property
    def unread_replies(self):
        """Never creates the session: without an opened chat there is nothing to count."""
        return self._session.unread_replies if self._session is not None else 0

    def show_support(self, window=None):
        self.show_review(window)
        if self._dialog is not None and isValid(self._dialog):
            self._dialog.set_recipient("support")

    def show_request(self, request_sha256, window=None):
        self.show_support(window)
        chat = self._dialog.chat if self._dialog is not None and isValid(self._dialog) else None
        if chat is not None:
            chat.history.show_request(request_sha256)

    def register_surface(self, window, surface_id, can_start=None):
        self.picker.register_surface(window, surface_id, can_start=can_start)

    def quick_feedback(self, surface):
        return self.quick.begin(surface)

    @property
    def free_places(self):
        return MAX_OBJECTS - len(self.draft.observations)

    def _describe_computer(self):
        """The first object fixes the facts; until then the screens and the theme may still change."""
        if not self.draft.observations:
            self.draft.set_runtime(collect_runtime_identity())

    def begin(self, window=None, *, origin_chat=None, return_to_origin=None):
        if self._closed or self.media_capture.busy:
            return False
        self._describe_computer()
        if self.free_places < 1:
            if origin_chat is None:
                self.show_review(window)
            self.status_changed.emit(self.tr("В черновике уже {limit} объектов. Уберите лишние перед новым выбором.").format(limit=MAX_OBJECTS))
            return False
        if origin_chat is not None:
            if not isValid(origin_chat) or not callable(return_to_origin):
                return False
            capture_cursor = getattr(origin_chat, "capture_context_cursor", None)
            if callable(capture_cursor):
                capture_cursor()
        if window is not None:
            self._last_window = weakref.ref(window)
        if self._dialog is not None:
            was_visible = self._dialog.isVisible()
            self._dialog.hide()
        else:
            was_visible = False
        if window is None and self._last_window is not None:
            window = self._last_window()
        started = self.picker.start(
            max_observations=min(MAX_OBSERVATIONS, self.free_places), primary_surface=window,
        )
        if not started:
            if was_visible:
                self.show_review()
            self.status_changed.emit(self.tr("Завершите текущее действие и закройте модальное окно перед выбором объектов."))
        else:
            self._selection_origin = weakref.ref(origin_chat) if origin_chat is not None else None
            self._selection_return = return_to_origin if origin_chat is not None else None
            self._selection_dialog_was_visible = was_visible
        return started

    def _choice_over(self):
        if self._unsent_waits:
            self._unsent_waits = False
            QTimer.singleShot(0, self, self.show_unsent)  # wherever the chosen objects go

    def _selection_cancelled(self):
        self._choice_over()
        origin_ref = self._selection_origin
        return_to_origin = self._selection_return
        was_visible = self._selection_dialog_was_visible
        self._selection_origin = None
        self._selection_return = None
        self._selection_dialog_was_visible = False
        self.picker.actions.retain(self.draft.observations)
        origin = origin_ref() if origin_ref is not None else None
        if (origin is not None and isValid(origin) and return_to_origin is not None):
            try:
                if return_to_origin(()):
                    return
            except (RuntimeError, ReferenceError):
                pass
        if was_visible:
            self.show_review()

    def begin_region(self, window=None, *, origin_chat=None, return_to_origin=None):
        if self._closed:
            return False
        self._describe_computer()
        if window is None and self._last_window is not None:
            window = self._last_window()
        if origin_chat is not None:
            if not isValid(origin_chat) or not callable(return_to_origin):
                return False
            capture_cursor = getattr(origin_chat, "capture_context_cursor", None)
            if callable(capture_cursor):
                capture_cursor()
        if not self.media_capture.begin(window):
            self.status_changed.emit(self.tr("Завершите текущий выбор и закройте модальное окно перед выбором области."))
            return False
        self._last_window = weakref.ref(window)
        self._region_origin = weakref.ref(origin_chat) if origin_chat is not None else None
        self._region_return = return_to_origin if origin_chat is not None else None
        self._region_dialog_was_visible = False
        if self._dialog is not None and isValid(self._dialog):
            self._region_dialog_was_visible = self._dialog.isVisible()
            self._dialog.hide()
        # The review may have been the active top-level window. Keep focus in
        # the chosen owner when it is hidden, otherwise ApplicationDeactivate
        # correctly cancels the just-started region gesture.
        window.raise_()
        window.activateWindow()
        return True

    def _region_cancelled(self, *, show_fallback=False):
        self._choice_over()
        origin_ref = self._region_origin
        return_to_origin = self._region_return
        was_visible = self._region_dialog_was_visible
        self._region_origin = None
        self._region_return = None
        self._region_dialog_was_visible = False
        if self._closed:
            return
        origin = origin_ref() if origin_ref is not None else None
        if (origin is not None and isValid(origin) and return_to_origin is not None):
            try:
                if return_to_origin(()):
                    return
            except (RuntimeError, ReferenceError):
                pass
        if was_visible or show_fallback:
            self.show_review()

    def _region_collected(self, observation):
        self._choice_over()
        origin_ref = self._region_origin
        return_to_origin = self._region_return
        self._region_origin = None
        self._region_return = None
        self._region_dialog_was_visible = False
        self._deliver_references((observation.id,), origin_ref, return_to_origin)

    def _collected(self, observations):
        self._choice_over()
        origin_ref = self._selection_origin
        return_to_origin = self._selection_return
        self._selection_origin = None
        self._selection_return = None
        self._selection_dialog_was_visible = False
        try:
            self.draft.add_observations(observations)
        except ValueError:
            self.status_changed.emit(self.tr("Набор превышает допустимый размер. Ранее сохранённый черновик не изменён."))
            return
        finally:
            self.picker.actions.retain(self.draft.observations)
        self._deliver_references(tuple(item.id for item in observations), origin_ref, return_to_origin)

    def _deliver_references(self, ids, origin_ref, return_to_origin):
        origin = origin_ref() if origin_ref is not None else None
        if (origin is not None and isValid(origin) and not getattr(origin, "_detached", False)
                and return_to_origin is not None):
            try:
                if return_to_origin(ids):
                    return self._all_linked(ids)
            except (RuntimeError, ReferenceError):
                pass
        self.show_review()
        if ids and self._dialog is not None and isValid(self._dialog):
            missing = tuple(identity for identity in ids if identity not in reference_ids(self.draft.text))
            if missing:
                self._dialog.insert_context_references(missing)
        return self._all_linked(ids)

    def present_observations(self, identities):
        """Complete an explicit attachment from an external owner such as Code."""
        return self.quick.present(identities)

    def _all_linked(self, ids):
        """An object that did not get into the text stays attached: the person sees it in the list."""
        if set(ids) <= reference_ids(self.draft.text):
            return True
        self.status_changed.emit(self.tr(
            "Объекты вложены, но не вставлены в текст: он изменился или слишком длинный. "
            "Вставьте их из меню поля сообщения: «Вставить ссылку на выбранный объект»."
        ))
        return False

    def message_recipient(self, window):
        """Whom a message from a menu of this window reaches: the row of an agent, ``support``, None for nobody."""
        if (chat := self._chat_for(window)) is not None:
            return chat.recipient
        messages = self.agent_delivery.messages
        return self._begun_for or next(iter(messages.rows if messages is not None else ()), None)

    @property
    def _begun_for(self):
        return self._dialog.begun_for if self._dialog is not None and isValid(self._dialog) else None

    def _chat_for(self, window):
        """The chat of this Selector that takes a message about its objects. None: the window of this draft does,
        because the person writes to support or there is no agent at all."""
        chat, messages = getattr(window, "agent_chat_tab", None), self.agent_delivery.messages
        if chat is None or chat.in_sight():
            return chat
        nobody = messages is None or messages.ready and not messages.rows
        return None if nobody or self._begun_for == "support" else chat

    def message(self, window, references):
        """Begins a message about the objects of a menu, or adds them to the begun one. What is selected stays."""
        if (chat := self._chat_for(window)) is not None:
            chat.message(references)
            return
        dialog = self.ensure_review()
        if dialog is None:
            return
        if dialog.begun_for is None:
            dialog.choose_agent()
        self.attach_current(window, references)
        dialog.write()

    def attach_current(self, window=None, references=None):
        """What is selected in the window, or the objects which a menu names."""
        if self._closed:
            return False
        if self.ensure_review().leaving:
            self.show_review(window)
            self.status_changed.emit(self.tr(
                "Предыдущее сообщение ещё отправляется. Приложите объекты, когда оно уйдёт."))
            return False
        self._describe_computer()
        if window is None and self._last_window is not None:
            window = self._last_window()
        try:
            objects = selected_objects(self.picker.capture_current(
                window, references, max_observations=self.free_places))
            self.draft.attach(objects)
        except (ValueError, RuntimeError, TypeError, KeyError):
            self.show_review(window)
            self.status_changed.emit(self.tr("Не удалось приложить выделение: завершите текущий жест и проверьте выбранные объекты. В черновик входит до {limit}.").format(limit=MAX_OBJECTS))
            return False
        finally:
            self.picker.actions.retain(self.draft.observations)
        self.show_review(window)
        ids = tuple(observations[0].id for _name, observations in objects)
        if ids and self._dialog is not None and isValid(self._dialog):
            missing = tuple(identity for identity in ids if identity not in reference_ids(self.draft.text))
            if missing:
                self._dialog.insert_context_references(missing)
        return self._all_linked(ids)

    def ensure_review(self):
        if self._closed:
            return None
        if self._dialog is None or not isValid(self._dialog):
            from .window import FeedbackWindow

            self._dialog = FeedbackWindow(self)
        return self._dialog

    def show_review(self, window=None):
        if self._closed:
            return
        if window is not None:
            self._last_window = weakref.ref(window)
        self.ensure_review()
        self._dialog.show()
        self._dialog.raise_()
        self._dialog.activateWindow()
        if self._load_failed:
            self.status_changed.emit(self.tr("Сохранённый черновик повреждён или недоступен. Новый черновик остаётся в памяти; используйте сохранение контекста в отдельный файл."))

    def show_unsent(self):
        """The person may have closed the window without waiting: it comes back, and their work keeps the focus."""
        dialog = self.ensure_review()
        if dialog is None or dialog.isVisible():
            return
        if self.picker.state != "idle" or self.media_capture.region.active:
            self._unsent_waits = True
            return
        dialog.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        dialog.show()
        dialog.raise_()
        dialog.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)

    def _draft_changed(self, _draft):
        if not self._closed:
            self.picker.actions.retain(self.draft.observations)
            self.changed.emit()
            if not self._load_failed:
                self._save_timer.start()

    def save(self):
        if not self._load_failed:
            self.persistence.save(self.draft)

    def _saved(self, success):
        if not success:
            self.status_changed.emit(self.tr("Не удалось записать черновик. Данные остаются в памяти; повторите сохранение."))

    def remove_gone(self):
        drop_gone(self.draft, self.owners)

    def clear_draft(self):
        self.media_capture.cancel()
        self.draft.clear()

    def cleanup(self):
        if self._closed:
            return
        self._closed = True
        self.program_changes.cleanup()
        self.agent_handoff.cleanup()
        if self.application_controls is not None:
            self.application_controls.cleanup()
        self._selection_origin = None
        self._selection_return = None
        self._selection_dialog_was_visible = False
        self._region_origin = None
        self._region_return = None
        self._region_dialog_was_visible = False
        self.media_capture.cleanup()
        self.picker.cleanup()
        if self._save_timer.isActive():
            self._save_timer.stop()
            self.save()
        if not self.persistence.close():
            logger.warning("Feedback draft could not finish saving during shutdown")
            self._saved(False)
        if self._dialog is not None and isValid(self._dialog):
            self._dialog.close()
            self._dialog.deleteLater()
            self._dialog = None
        if self._session is not None:
            self._session.cleanup()
        self.draft.unsubscribe(self._draft_changed)


def drop_gone(draft, owners):
    """What is no longer in the project. The rest of a set stays under its number."""
    seen = draft.observations
    answers = owners.read([item.target for item in seen])
    draft.drop({item.id for item, (state, _facts) in zip(seen, answers) if state == DELETED}, set_name)


def selected_objects(observations):
    """A few objects stay apart: each has its number, its name and its picture. Many frames are one object, a set."""
    frames, others = [], []
    for item in observations:
        properties = json.loads(item.properties_json)
        is_frame = properties.get("schema") == "selector-feedback.v1" and properties.get("entity_kind") == "element"
        (frames if is_frame else others).append(item)
    if len(observations) <= MAX_APART or len(frames) < 2:
        return [(item.label, (item,)) for item in observations]
    sets = [(set_name(len(frames)), tuple(frames))]
    return sets + [(item.label, (item,)) for item in others]


def set_name(count):
    translate = QCoreApplication.translate
    if count % 10 == 1 and count % 100 != 11:
        name = translate("FeedbackWorkspace", "Набор: {count} рамка")
    elif 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        name = translate("FeedbackWorkspace", "Набор: {count} рамки")
    else:
        name = translate("FeedbackWorkspace", "Набор: {count} рамок")
    return name.format(count=count)


def get_feedback_workspace(settings_manager):
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        raise RuntimeError("Feedback windows require QApplication")
    workspace = getattr(app, "_feedback_workspace", None)
    if workspace is None or not isValid(workspace) or workspace._closed:
        workspace = FeedbackWorkspace(settings_manager, parent=app)
        app._feedback_workspace = workspace
        app.aboutToQuit.connect(workspace.cleanup)
        from .application_controls import FeedbackApplicationControls

        workspace.application_controls = FeedbackApplicationControls(workspace)
    elif workspace.settings_manager is None and settings_manager is not None:
        workspace.settings_manager = settings_manager
    return workspace
