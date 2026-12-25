"""Explicit Canvas or bounded Sequence samples for the next task."""

from __future__ import annotations

from dataclasses import replace
from threading import Event

from PySide6.QtCore import QEvent, QThreadPool, Qt, Slot, Signal
from PySide6.QtGui import QAction, QImage, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from ui_common.agent_chat.controls import ChatIconButton
from ui_common.icons import themed_icon
from ..chat.transient_images import AgentImageError, approved_image_refs, is_message_picture


class AgentFrameAttachment(QWidget):
    changed = Signal(bool)
    def __init__(self, runtime, parent=None, *, compact=False):
        super().__init__(parent)
        self._compact = compact
        self.runtime = runtime
        self.frame = None
        self.frames = ()
        self._sequence_generation = 0
        self._sequence_cancelled = None
        self._sequence_loading = False
        self._sequence_jobs = {}
        jobs = self._sequence_jobs
        self.destroyed.connect(lambda _obj=None: [cancelled.set() for cancelled, _signals in jobs.values()])
        self._error_code = ""
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.capture_button = QPushButton(self)
        self.capture_button.setObjectName("agentAttachCanvasFrame")
        self.sequence_button = QPushButton(self)
        self.sequence_button.setObjectName("agentAttachSequenceFrames")
        self.capture_action = QAction(self)
        self.capture_action.setObjectName("agentAttachCanvasFrameAction")
        self.capture_action.setIcon(themed_icon("image"))
        self.sequence_action = QAction(self)
        self.sequence_action.setObjectName("agentAttachSequenceFramesAction")
        self.sequence_action.setIcon(themed_icon("gallery"))
        self.preview = QWidget(self)
        preview_layout = QHBoxLayout(self.preview)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        self.thumbnail = QLabel(self)
        self.description = QLabel(self)
        self.description.setWordWrap(True)
        self.description.setTextFormat(Qt.TextFormat.PlainText)
        self.remove_button = ChatIconButton("close", self)
        self.remove_button.setObjectName("agentRemoveCanvasFrame")
        layout.addWidget(self.capture_button)
        layout.addWidget(self.sequence_button)
        layout.addWidget(self.preview, 1)
        preview_layout.addWidget(self.thumbnail)
        preview_layout.addWidget(self.description, 1)
        preview_layout.addWidget(self.remove_button)
        self.capture_button.setVisible(not compact)
        self.sequence_button.setVisible(not compact)
        self.capture_button.clicked.connect(self.capture)
        self.sequence_button.clicked.connect(self.capture_sequence)
        self.capture_action.triggered.connect(self.capture)
        self.sequence_action.triggered.connect(self.capture_sequence)
        self.remove_button.clicked.connect(self.clear)
        self.retranslate_ui()

    def capture(self):
        self._cancel_sequence_decode()
        self.frame, self.frames = None, ()
        self.thumbnail.clear()
        try:
            frame = self.runtime.capture_canvas_frame()
            image = QImage(frame.rgba, frame.width, frame.height, frame.width * 4, QImage.Format.Format_RGBA8888)
            preview = QPixmap.fromImage(image).scaled(
                128, 72, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
            )
            self.frame = frame
            self.frames = (frame,)
            self._error_code = ""
            self.thumbnail.setPixmap(preview)
        except (AgentImageError, AttributeError) as exc:
            self._error_code = str(exc)
        self.retranslate_ui()
        self.changed.emit(bool(self.frames))

    def capture_sequence(self):
        self._cancel_sequence_decode()
        self.frame, self.frames = None, ()
        self.thumbnail.clear()
        try:
            prepared = self.runtime.prepare_sequence_frames()
            from .sequence_attachment_worker import SequenceAttachmentSignals, SequenceAttachmentWorker
            self._sequence_cancelled = Event()
            self._sequence_loading = True
            self._error_code = ""
            signals = SequenceAttachmentSignals(self)
            signals.completed.connect(self._sequence_decoded)
            signals.finished.connect(self._sequence_worker_finished)
            cancelled = self._sequence_cancelled
            self._sequence_jobs[self._sequence_generation] = (cancelled, signals)
            QThreadPool.globalInstance().start(SequenceAttachmentWorker(
                prepared, self._sequence_generation, cancelled, signals))
        except (AgentImageError, ValueError, RuntimeError, AttributeError, KeyError) as exc:
            self._error_code = str(exc)
        self.retranslate_ui()
        self.changed.emit(bool(self.frames))

    @Slot(int)
    def _sequence_worker_finished(self, generation):
        job = self._sequence_jobs.pop(generation, None)
        if job is not None:
            job[1].deleteLater()

    @Slot(int, object, str)
    def _sequence_decoded(self, generation, images, error):
        if generation != self._sequence_generation:
            return
        self._sequence_loading = False
        try:
            if error:
                raise AgentImageError(error)
            self.frames = self.runtime.accept_sequence_frames(images)
            self.frame = self.frames[0]
            image = QImage(self.frame.rgba, self.frame.width, self.frame.height, self.frame.width * 4,
                           QImage.Format.Format_RGBA8888)
            self.thumbnail.setPixmap(QPixmap.fromImage(image).scaled(
                128, 72, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            self._error_code = ""
        except (AgentImageError, ValueError, RuntimeError, AttributeError, KeyError) as exc:
            self._error_code = str(exc)
        self.retranslate_ui()
        self.changed.emit(bool(self.frames))

    def _cancel_sequence_decode(self):
        self._sequence_generation += 1
        if self._sequence_cancelled is not None:
            self._sequence_cancelled.set()
        self._sequence_loading = False

    def _require_ready(self):
        if self._sequence_loading:
            raise ValueError(self.tr("Кадры последовательности ещё подготавливаются. Дождитесь окончания перед отправкой запроса."))

    def clear(self):
        self._cancel_sequence_decode()
        self.frame = None
        self.frames = ()
        self._error_code = ""
        self.thumbnail.clear()
        self.retranslate_ui()
        self.changed.emit(False)

    def snapshot_draft(self):
        """Keep prepared image bytes in memory without granting transfer consent."""
        return tuple(self.frames)

    def restore_draft(self, frames):
        """Restore a local draft; freshness and consent are checked on submission."""
        self.clear()
        self.frames = tuple(frames)
        self.frame = self.frames[0] if self.frames else None
        if self.frame is not None:
            image = QImage(self.frame.rgba, self.frame.width, self.frame.height,
                           self.frame.width * 4, QImage.Format.Format_RGBA8888)
            self.thumbnail.setPixmap(QPixmap.fromImage(image).scaled(
                128, 72, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))
        self.retranslate_ui()
        self.changed.emit(bool(self.frames))

    def consent_context(self, context: dict, frames=None) -> dict:
        """``frames``: those of a message sent earlier instead of the draft here."""
        refs = [ref for frame in self._ready(frames) if not is_message_picture(ref := frame.reference())]
        if not refs:
            return context
        # Metadata participates in existing per-turn consent, but is not passed
        # to the filesystem attachment materializer.
        return {**context, "agent_frame": {"artifact_refs": refs}}

    def attach_to(self, request, frames=None):
        frames = self._ready(frames)
        if not frames:
            return request
        if request.invocation_context.get("competence") == "model_training":
            raise AgentImageError("agent.images_disabled")
        attachment = request.as_dict()["attachment_context"]
        refs = [frame.reference() for frame in frames]
        if len(approved_image_refs({**attachment, "image_refs": refs})) < len(refs):
            return replace(request, attachment_context={
                **attachment, "blocked_image_ref_count": attachment.get("blocked_image_ref_count", 0) + len(frames),
            })
        return replace(request, transient_images=frames, attachment_context={
            **attachment, "image_refs": [*attachment.get("image_refs", []), *refs],
        })

    def _ready(self, frames):
        if frames is None:
            self._require_ready()
            frames = self.frames
        try:
            for frame in frames:
                self.runtime.require_current_canvas_frame(frame)
        except AgentImageError as exc:
            self._error_code = str(exc)
            self.retranslate_ui()
            raise ValueError(self.description.text()) from exc
        return frames

    def retranslate_ui(self):
        self.capture_button.setText(self.tr("Прикрепить кадр Canvas"))
        self.capture_button.setToolTip(self.tr("Добавить исходный кадр Canvas к следующему запросу."))
        self.sequence_button.setText(self.tr("Прикрепить кадры последовательности"))
        self.sequence_button.setToolTip(self.tr("Добавить до трёх кадров выбранного диапазона: начало, середину и конец. Остальные кадры модели не передаются."))
        self.sequence_button.setEnabled(not self._sequence_loading)
        for action, button in ((self.capture_action, self.capture_button),
                               (self.sequence_action, self.sequence_button)):
            action.setText(button.text())
            action.setToolTip(button.toolTip())
            action.setEnabled(button.isEnabled())
        self.remove_button.set_label(self.tr("Убрать кадр"))
        self.remove_button.setVisible(self.frame is not None or self._sequence_loading)
        self.thumbnail.setVisible(self.frame is not None)
        if self._sequence_loading:
            message = self.tr("Подготовка кадров последовательности… Передача — при отправке запроса и согласии на изображения.")
        elif self._error_code:
            if self._error_code == "agent.images_disabled":
                message = self.tr("Разрешите изображения и контекст с изображениями в настройках агента.")
            elif self._error_code == "agent.competence_disabled":
                message = self.tr("Эта компетенция отключена в настройках.")
            elif self._error_code == "canvas.frame_pixel_limit":
                message = self.tr("Кадр превышает 24 миллиона пикселей. Выберите изображение меньшего размера.")
            else:
                message = self.tr("Кадр недоступен или изменился. Выберите кадр в Canvas и прикрепите его снова.")
        elif self.frames and self.frame.source.get("kind") == "sequence_frame":
            message = self.tr("Прикреплено кадров последовательности: {count}. Начальная рамка задаётся в координатах исходного кадра; передача — при отправке запроса.").format(count=len(self.frames))
        elif self.frame:
            message = self.tr("Исходный кадр: {width} × {height}. Передача — при отправке запроса.").format(
                width=self.frame.width, height=self.frame.height,
            )
        else:
            message = self.tr("Кадр не прикреплён.")
        self.description.setText(message)
        self.preview.setVisible(not self._compact or bool(self.frame or self._sequence_loading or self._error_code))

    def closeEvent(self, event):
        self._cancel_sequence_decode()
        for cancelled, _signals in self._sequence_jobs.values():
            cancelled.set()
        super().closeEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
