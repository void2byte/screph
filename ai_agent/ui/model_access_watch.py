"""Whether the Screph agent can answer in the dialogue on the screen, and why not."""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QWidget

from ai_agent.backends.contracts import CODEX, SCREPH_BACKENDS
from ai_agent.model_access import READY, REFUSED, UNCHECKED, ModelAccess, model_access
from llm.core.errors import LLMError
from runtime.qt_jobs import QtJobController

logger = logging.getLogger(__name__)

LOOK_AGAIN_MS = 2_000  # while the agent cannot answer: the person repairs it in another window


class ModelAccessWatch(QObject):
    """Asks the ChatGPT account for its models as soon as a dialogue that needs them is on the screen.

    It takes no room in the chat: the button of the settings shows its answer.
    """

    changed = Signal()  # another state, or the account has told its models

    def __init__(self, settings, page: QWidget) -> None:
        super().__init__(page)
        self._page = page
        self._settings = settings
        self._of = None  # what ``model_access`` is asked about; None: this dialogue needs no model of Screph
        self.access = ModelAccess(READY, "")
        self._asked = None  # the account and its revision at the last check
        self._job = QtJobController(self)
        self._job.finished.connect(self._checked)
        self._timer = QTimer(self)
        self._timer.setInterval(LOOK_AGAIN_MS)
        self._timer.timeout.connect(self._look_again)

    def follow(self, binding, *, role: str, applies: bool) -> None:
        backend = next((item for item in SCREPH_BACKENDS if item.id == binding["backend_id"]), None)
        self._of = None
        if applies and backend is not None:
            chosen = binding["profile_id"]
            self._of = (backend, {"source": chosen or "chatgpt"} if backend is CODEX else
                        {"profile_id": chosen if backend.id == "openhands" else "", "role": role})
        self.access = self._read()
        if self.access.state == READY:
            self._timer.stop()
            return
        self._timer.start()
        if self.access.state == UNCHECKED:
            self._check()

    @property
    def problem(self) -> str:
        """Why there will be no answer and what helps; "" while the agent can answer or is being asked."""
        if self.access.state != REFUSED:
            return ""
        way = (self.tr("Войдите в ChatGPT либо добавьте ключ API или локальную модель и смените исполнителя под полем.")
               if self._of[0] is CODEX else self.tr("Добавьте ключ API, подключите поставщика или локальную модель."))
        return "\n".join((self.tr("Агент Screph недоступен."), self.access.text, way))

    def came_on_screen(self) -> None:
        """A check that failed is worth another one, but only when the person comes back."""
        self._asked = None
        self._look_again()
        if self.access.account and self.access.failed:
            self._check()

    def _read(self) -> ModelAccess:
        if self._of is None:
            return ModelAccess(READY, "")
        return model_access(self._settings, self._of[0], **self._of[1])

    def _look_again(self) -> None:
        if not self._page.isVisible():
            return
        if self._read() != self.access:
            self.changed.emit()  # comes back through ``follow``
        elif self.access.state == UNCHECKED:
            self._check()

    def _check(self) -> None:
        if not self.access.account or self._job.is_running or not self._page.isVisible():
            return
        from llm.core.chatgpt import get_chatgpt_service

        service = get_chatgpt_service(self._settings)
        now = (service, service.snapshot.revision)
        if now == self._asked:
            return  # that check ended without an answer; the next one waits for a sign-in or for the person
        self._asked = now

        def ask(_request, token):
            try:
                return service.refresh(cancelled=lambda: token.is_cancelled).status
            except LLMError as exc:  # the service keeps the code for ``model_access``
                logger.warning("ChatGPT account check failed: code=%s", exc.code)
                return "error"

        self._job.start("agent.models.check", ask, timeout_seconds=60)

    def _checked(self, _result) -> None:
        self.changed.emit()
