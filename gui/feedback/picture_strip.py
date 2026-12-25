"""The pictures that go to the agent with the message. Exactly the ones the person sees here are sent."""

from dataclasses import replace
import logging
from threading import Event

from PySide6.QtCore import QEvent, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QHBoxLayout, QLabel, QLayout, QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget)

from screen_selector.cv.widgets.flow_layout import FlowLayout
from ui_common.compact_icons import set_compact_icon
from ui_common.context_picker.candidates import alive
from ui_common.worker_result import WorkerResult
from .media_preview import MediaPreview
from .message_pictures import THUMBNAIL, PictureSource, PreparedPictures, message_pictures

logger = logging.getLogger(__name__)


class _Job(QRunnable):
    def __init__(self, epoch, sources, removed, deliver):
        super().__init__()
        self.epoch, self.sources, self.removed = epoch, sources, removed
        self.outdated = Event()
        self.result = WorkerResult(deliver)

    def run(self):
        prepared = PreparedPictures(failed=len(self.sources))
        try:
            prepared = message_pictures(self.sources, self.removed, self.outdated.is_set)
        except Exception as error:  # the text of an error may quote what the picture shows
            logger.error("message_pictures.broken error=%s", type(error).__name__)
        self.sources = ()
        self.result.deliver(self.epoch, prepared)


class _Row(QScrollArea):
    def __init__(self, parent):
        super().__init__(parent)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the buttons take it
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget(self)
        layout = QHBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)
        self.setWidget(content)
        for widget in (self.viewport(), content):
            widget.setAutoFillBackground(False)

    def fit(self):
        self.setVisible(self.widget().layout().count() > 0)
        self.setFixedHeight(self.widget().layout().sizeHint().height() + self.horizontalScrollBar().sizeHint().height())


class PictureStrip(QWidget):
    confirmed = Signal(object)  # the shown pictures: nothing has changed since the person saw them
    outdated = Signal(str)  # why the message has to wait for the person
    waiting = Signal(bool)  # for the answer to ``confirm``

    def __init__(self, workspace, parent, *, one_row=False):
        """``one_row``: the pictures are scrolled aside and never take more height."""
        super().__init__(parent)
        self.workspace = workspace
        self.preview = None
        self._agent, self._takes = "", True
        self._objects = None
        self._sources = ()
        self._seen = ((), frozenset())  # what the shown pictures, or those being made, are made of
        self._prepared = PreparedPictures()
        self._epoch = self._shown_epoch = 0
        self._job = None
        self.checking = False  # ``confirm`` has not answered yet
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        self.switch = QCheckBox(self)
        self.switch.setObjectName("feedbackSendPictures")
        self.switch.clicked.connect(self._switched)
        head.addWidget(self.switch)
        self.summary = QLabel(self)
        self.summary.setWordWrap(True)
        head.addWidget(self.summary, 1)
        self.return_button = QPushButton(self)
        self.return_button.setObjectName("feedbackReturnPictures")
        self.return_button.clicked.connect(lambda: self._choose(True))
        head.addWidget(self.return_button)
        layout.addLayout(head)
        self._row = _Row(self) if one_row else None
        if self._row is not None:
            self._flow = self._row.widget().layout()
            layout.addWidget(self._row)
        else:
            self._flow = FlowLayout()
            layout.addLayout(self._flow)
        workspace.changed.connect(self._draft_changed)
        self.retranslate_ui()

    @property
    def shown(self):
        return self._prepared.pictures

    @property
    def preparing(self):
        return self._shown_epoch != self._epoch

    @property
    def refused(self):
        """There are pictures, and the settings of the agent do not let them go."""
        return bool(self._sources) and self.workspace.draft.with_pictures and not self._takes

    def set_agent(self, name, takes=True):
        """Who gets the pictures; empty when the message does not go to an agent."""
        if (name, takes) != (self._agent, self._takes):
            self._agent, self._takes = name, takes
            self.refresh()

    def _draft_changed(self):
        if self._objects is not self.workspace.draft.objects:  # not for every letter of the text
            self.refresh()

    def refresh(self):
        """Asks the owners for the pictures and draws them again when something has changed."""
        draft = self.workspace.draft
        self._objects = draft.objects
        self.switch.setChecked(draft.with_pictures and self._takes)
        self.switch.setEnabled(self._takes)
        self._sources = self._read() if self._agent else ()
        sources = self._sources if draft.with_pictures and self._takes else ()
        seen = tuple(item.seen for item in sources), draft.removed_pictures
        if seen != self._seen:
            self._seen = seen
            self._epoch += 1
            if self._job is not None:
                self._job.outdated.set()  # the newest sources are taken when it has stopped
            elif sources:
                self._start()
            if not sources:
                self._accept(PreparedPictures())
        self._update()

    def _read(self):
        draft = self.workspace.draft
        approved = {item.observation_id: item for item in draft.media}
        pictures = iter(self.workspace.owners.pictures([item.target for item in draft.observations]))
        sources = [PictureSource(item.number, item.is_set,
                                 tuple(found for _member in item.observations if (found := next(pictures)) is not None),
                                 approved.get(item.id)) for item in draft.objects]
        return tuple(item for item in sources if item.pictures or item.approved)

    def _start(self):
        self._job = _Job(self._epoch, self._sources, self.workspace.draft.removed_pictures, self._finished)
        QThreadPool.globalInstance().start(self._job, -1)

    @Slot(object)
    def _finished(self, values):
        epoch, prepared = values
        self._job = None
        if epoch == self._epoch:
            self._accept(prepared)
        elif self.preparing:
            self._start()

    def confirm(self):
        """Before sending. Drawn from the same objects, the pictures come out the same byte for byte."""
        self.checking = True
        self.refresh()
        if self.checking and self.preparing:
            self.waiting.emit(True)
        elif self.checking:
            self._accept(self._prepared)

    def _accept(self, prepared):
        same = prepared.pictures == self._prepared.pictures
        self._prepared, self._shown_epoch = prepared, self._epoch
        if not same:
            self._fill()
        self._update()
        if self.checking:
            self.checking = False
            self.waiting.emit(False)
            if same:
                self.confirmed.emit(prepared.pictures)
            else:
                self.outdated.emit(self.tr("Картинки обновились. Посмотрите на них и отправьте сообщение ещё раз."))

    def _switched(self, enabled):
        self._choose(enabled)  # switched on again, the strip has them all

    def _remove(self, picture):
        now = replace(self._prepared, pictures=tuple(item for item in self.shown if item is not picture),
                      removed=self._prepared.removed + 1)
        if not now.pictures and not now.left:
            self._choose(False)
            return
        self._prepared = now
        self._fill()
        self._choose(True, self.workspace.draft.removed_pictures | {picture.key})

    def _choose(self, enabled, removed=()):
        self.workspace.draft.choose_pictures(enabled, removed)
        self.refresh()

    def _open(self, picture):
        self._close_preview()
        self.preview = MediaPreview(self.window())
        self.preview.show_image(QImage.fromData(picture.data))
        self.preview.show()

    def _close_preview(self):
        if alive(self.preview):
            self.preview.close()
            self.preview.deleteLater()
        self.preview = None

    def _fill(self):
        while self._flow.count():
            widget = self._flow.itemAt(0).widget()
            self._flow.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        previous = self.return_button
        for picture in self.shown:
            thumbnail = self._thumbnail(picture)
            self._flow.addWidget(thumbnail)
            thumbnail.show()  # the height of the row is asked at once, and a hidden widget has none
            for button in thumbnail.findChildren(QToolButton):  # by Tab they come before what is below them
                self.setTabOrder(previous, button)
                previous = button
        if self._row is not None:
            self._row.fit()

    def _thumbnail(self, picture):
        numbers = ", ".join(map(str, picture.objects))
        if picture.kind == "overview":
            name, about = self.tr("Кадр"), self.tr("Кадр с номерами объектов: {numbers}").format(numbers=numbers)
        else:
            name, about = self.tr("№ {number}").format(number=numbers), self.tr("Объект № {number}").format(number=numbers)
        thumbnail = QWidget(self)
        layout = QVBoxLayout(thumbnail)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        image = QToolButton(thumbnail)
        image.setObjectName("feedbackMessagePicture")
        image.setAutoRaise(True)
        image.setIcon(QIcon(QPixmap.fromImage(picture.thumbnail)))
        image.setIconSize(THUMBNAIL / 2)
        image.setToolTip(self.tr("{picture}\n{width} × {height}, нажмите, чтобы посмотреть").format(
            picture=about, width=picture.width, height=picture.height))
        image.setAccessibleName(about)
        image.clicked.connect(lambda: self._open(picture))
        layout.addWidget(image)
        row = QHBoxLayout()
        row.addWidget(QLabel(name, thumbnail), 1)
        remove = QToolButton(thumbnail)
        remove.setObjectName("feedbackRemovePicture")
        remove.setAutoRaise(True)
        set_compact_icon(remove, self.tr("Не отправлять эту картинку"), glyph="close")
        remove.clicked.connect(lambda: self._remove(picture))
        row.addWidget(remove)
        layout.addLayout(row)
        return thumbnail

    def _update(self):
        self.setVisible(bool(self._sources))
        count, enabled = len(self.shown), self.workspace.draft.with_pictures
        self.return_button.setVisible(enabled and bool(self._prepared.removed))
        if not self._takes:
            text = self.tr("не уйдут: картинки не разрешены в настройках агента Screph")
        elif not enabled:
            text = self.tr("не уйдут")
        elif self.preparing and not count:
            text = self.tr("готовятся…")
        else:
            text = self.tr("{count}, получит {agent}").format(count=count, agent=self._agent)
            if self._prepared.left:
                text += self.tr(", ещё {count} не поместились").format(count=self._prepared.left)
            if self._prepared.failed:
                text += self.tr(", не удалось подготовить: {count}").format(count=self._prepared.failed)
            if self._prepared.removed:
                text += self.tr(", убрано: {count}").format(count=self._prepared.removed)
        self.summary.setText(text)

    def hideEvent(self, event):
        super().hideEvent(event)
        self._close_preview()

    def retranslate_ui(self):
        self.switch.setText(self.tr("Картинки:"))
        self.switch.setToolTip(self.tr("Отправлять агенту картинки вложенных объектов"))
        self.return_button.setText(self.tr("Вернуть"))
        self.return_button.setToolTip(self.tr("Вернуть убранные картинки"))
        self._fill()
        self._update()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "_flow"):
            self.retranslate_ui()
