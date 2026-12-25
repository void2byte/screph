"""What this conversation is about, shown next to the field where the question is typed."""

from __future__ import annotations

from PySide6.QtCore import QTimer, Qt, Slot
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..conversations.subject import (
    SUBJECT_MISSING, concerns_canvas, follows_selection, refresh_subject, same_subject, selection_context,
    subject_object,
)


class ConversationSubjectLine(QWidget):
    """States the subject the next message will carry; offers the selection when it is another one."""

    def __init__(self, workspace) -> None:
        super().__init__(workspace.views.composer_frame)
        self.workspace = workspace
        self.setObjectName("agentConversationSubject")
        self._last_name = (None, "")
        self.subject_label = QLabel(self)
        self.notice_label = QLabel(self)
        for label in (self.subject_label, self.notice_label):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
        self.notice_label.hide()
        self.take_button = QPushButton(self)
        self.take_button.setObjectName("agentTakeSelection")
        self.take_button.setFlat(True)
        self.take_button.clicked.connect(self._take_selection)
        row = QHBoxLayout()
        row.addWidget(self.subject_label, 1)
        row.addWidget(self.take_button, 0, Qt.AlignmentFlag.AlignTop)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addLayout(row)
        layout.addWidget(self.notice_label)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.refresh)
        self._canvas = getattr(workspace.runtime, "selector_canvas", None)
        if self._canvas is not None:
            for name in ("selection_subject_changed", "selection_set_changed", "elements_changed_signal",
                         "features_changed_signal", "edges_changed_signal", "project_data_loaded"):
                getattr(self._canvas, name).connect(self.schedule)
        workspace._chat_execution.idle.connect(self.schedule)
        workspace._chat_execution.drain_changed.connect(self.schedule)

    def text(self) -> str:
        return self.subject_label.text()

    def explain(self, text: str) -> None:
        """Say why the subject stayed, for as long as the unfinished task holds it."""
        self.notice_label.setText(text)
        self.refresh()

    @Slot()
    def schedule(self, *_) -> None:
        if not self._timer.isActive() and self.workspace.isVisible():
            self._timer.start(0)

    @Slot()
    def refresh(self) -> None:
        workspace = self.workspace
        live = workspace.has_live_task()
        if not live:
            self.notice_label.clear()
        self.notice_label.setVisible(bool(self.notice_label.text()))
        # History opened for reading has no next message to name a subject for.
        read_only = (getattr(workspace, "history_read_only", False)
                     or getattr(workspace, "_coordination_history_read_only", False))
        stated = self._canvas is not None and concerns_canvas(workspace.context) and not read_only
        self.subject_label.setVisible(stated)
        self.take_button.setVisible(False)
        self.setVisible(stated or bool(self.notice_label.text()))
        if not stated:
            return
        # The same call that prepares a message, so the line cannot promise another subject.
        context = refresh_subject(workspace.context, self._canvas, adopt_selection=not live)
        self.subject_label.setText(self.tr("О чём: {subject}").format(subject=self._describe(context, live)))
        chosen = selection_context(self._canvas)
        self.take_button.setText(self.tr("Взять текущее выделение") if chosen.subject_id
                                 else self.tr("Спросить обо всём проекте"))
        self.take_button.setToolTip(self.tr(
            "Дальше говорить о том, что выделено на Canvas, вместо прежнего предмета."))
        self.take_button.setVisible(not live and not follows_selection(context) and self._differs(context, chosen))

    @staticmethod
    def _differs(context, chosen) -> bool:
        if not chosen.subject_id:
            # There is nothing to take, but a hint or a deleted object must not hold the conversation.
            return bool(context.metadata.get(SUBJECT_MISSING)) or context.source != "selector"
        frames = context.metadata.get("selected_element_ids") or (context.subject_id,)
        return not (same_subject(context, chosen) and (
            chosen.subject_type != "element" or set(frames) == set(chosen.metadata["selected_element_ids"])))

    @Slot()
    def _take_selection(self) -> None:
        if not self.workspace.has_live_task():
            self.workspace.set_invocation_context(selection_context(self._canvas))

    def _describe(self, context, live) -> str:
        if follows_selection(context):
            if not context.subject_id:
                return self.tr("весь проект")
            name = self._name(context)
            return name if live else self.tr("{subject} — текущее выделение").format(subject=name)
        if context.metadata.get(SUBJECT_MISSING):
            return self.tr("{subject} — такого предмета в открытом проекте уже нет").format(
                subject=self._name(context))
        return self._name(context)

    def _name(self, context) -> str:
        """The person's own name of the object; a deleted object keeps the name it was last shown with."""
        identity = (context.subject_type, context.subject_id)
        missing = bool(context.metadata.get(SUBJECT_MISSING))
        if missing and self._last_name[0] == identity:
            return self._last_name[1]
        text = self._object_name(context, None if missing else subject_object(self._canvas, context))
        frames = len(context.metadata.get("selected_element_ids") or ())
        if context.subject_type == "element" and frames > 1:
            text = self.tr("{subject} и ещё {count}").format(subject=text, count=frames - 1)
        self._last_name = (identity, text)
        return text

    def _object_name(self, context, found) -> str:
        kind = context.subject_type
        name = str(getattr(found, "name", "") or context.subject_id)
        if kind == "element":
            return self.tr("рамка «{name}»").format(name=name)
        if kind == "feature":
            return self.tr("признак «{name}»").format(name=name)
        if kind == "match":
            feature = self._canvas.features_cache.get(getattr(found, "feature_id", ""))
            return self.tr("совпадение признака «{name}»").format(name=getattr(feature, "name", "") or name)
        if kind == "image_series_entry":
            return (self.tr("изображение из серии рамки «{name}»").format(name=name) if found is not None
                    else self.tr("изображение из серии"))
        if kind == "edge":
            return (self.tr("связь «{source}» → «{target}»").format(
                        source=self._endpoint_name(found.source), target=self._endpoint_name(found.target))
                    if found is not None else self.tr("связь"))
        if kind == "measurement":
            return self.tr("измерение")
        return self.tr("подсказка агента")

    def _endpoint_name(self, endpoint) -> str:
        kind = getattr(endpoint.kind, "value", endpoint.kind)
        items = {"element": self._canvas.elements_cache, "feature": self._canvas.features_cache}.get(kind, {})
        return str(getattr(items.get(endpoint.id), "name", "") or endpoint.id)
