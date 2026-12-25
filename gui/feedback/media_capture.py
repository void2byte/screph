"""Single bounded image approval job owned by the feedback workspace."""

import weakref

from PySide6.QtCore import QObject, QThreadPool, Slot
from PySide6.QtWidgets import QDialog

from feedback.media_contract import MAX_MEDIA
from ui_common.context_picker.candidates import alive
from ui_common.context_picker.region import RegionPicker

from .media_io import MediaIO
from .media_jobs import DecodeImage, EncodeImage, ReadOrExport, StoreApproved
from .media_review import MediaReview
from .region_capture import capture_region
from .user_images import UserImages


class MediaCapture(QObject):
    def __init__(self, workspace):
        super().__init__(workspace)
        self.workspace = workspace
        self.region = RegionPicker(self)
        self.region.selected.connect(self._region_selected)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._io = MediaIO(self)
        self._io.finished.connect(self._io_finished)
        self._generation = 0
        self._active = None
        self._review = None
        self._capture = None
        self._window = None
        self._draft_revision = None
        self._closed = False
        self._io_job = None
        self._io_generation = 0
        self._store_generation = 0
        self._decode_active = None
        self._preview = None
        self.user_images = UserImages(workspace)

    @property
    def busy(self):
        return (self.region.active or self._review is not None or self._active is not None
                or self._io_job is not None or self._decode_active is not None)

    def begin(self, window):
        if self._closed or self.busy or not self.workspace.picker.can_start_for(window):
            return False
        if self.workspace.free_places < 1 or len(self.workspace.draft.media) >= MAX_MEDIA:
            self.workspace.status_changed.emit(self.tr("Достигнут лимит вложений. Удалите объект или изображение."))
            return False
        self._window = weakref.ref(window)
        return self.region.start(window)

    def _region_selected(self, window, bounds):
        try:
            surface_id = self.workspace.picker.surface_id(window)
            self._capture = capture_region(window, bounds, surface_id)
        except (ValueError, RuntimeError):
            self.workspace.status_changed.emit(self.tr("Не удалось безопасно получить изображение. Выберите меньшую область обычного окна Qt; встроенный браузер и нативные поверхности не поддержаны."))
            self.workspace._region_cancelled(show_fallback=True)
            return
        self._review = MediaReview(self._capture)
        self._review.approve_requested.connect(self._approve)
        self._review.finished.connect(self._review_closed)
        self._review.show()
        self._review.raise_()

    def _approve(self, image, mask_count):
        if self._active is not None or self._io_job is not None or self._closed:
            return
        self._generation += 1
        self._draft_revision = (self.workspace.draft.draft_id, self.workspace.draft.revision)
        self._active = EncodeImage(self._generation, self._capture, image, mask_count, self)
        self._active.result.finished.connect(self._encoded)
        self._pool.start(self._active)

    @Slot(int, object)
    def _encoded(self, generation, result):
        self.sender().deleteLater()
        self._active = None
        if self._closed or generation != self._generation or self._review is None:
            return
        current = (self.workspace.draft.draft_id, self.workspace.draft.revision)
        if result is None or current != self._draft_revision:
            self._approved(generation, None)
            return
        observation, data = result
        self._store_generation = generation
        self._io_generation += 1
        self._io_job = StoreApproved(observation, data)
        self._io.submit(self._io_generation, self._io_job)

    def _approved(self, generation, result):
        if self._closed or generation != self._generation or self._review is None:
            return
        current = (self.workspace.draft.draft_id, self.workspace.draft.revision)
        if result is not None and current == self._draft_revision:
            observation, descriptor = result
            try:
                self.workspace.draft.add_observations((observation,), media=(descriptor,))
            except ValueError:
                result = None
            else:
                self._review.accept()
                self.workspace._region_collected(observation)
                return
        self._review.set_busy(False)
        self._review.status.setText(self.tr("Изображение не добавлено: черновик изменился, превышен лимит или запись недоступна. Проверьте состав и повторите добавление."))

    def _review_closed(self, result):
        self._generation += 1
        review, self._review = self._review, None
        self._capture = None
        if alive(review):
            review.deleteLater()
        if result != QDialog.DialogCode.Accepted:
            self.workspace._region_cancelled()

    def cancel(self):
        self.region.cancel()
        self.user_images.cancel()
        if alive(self._review):
            self._review.reject()

    def show_attachment(self, observation_id):
        if self._closed or self._io_job is not None:
            return
        descriptor = next((item for item in self.workspace.draft.media
                           if item.observation_id == observation_id), None)
        if descriptor is None:
            return
        self.show_descriptor(descriptor)

    def show_received(self, image):
        """Show an image that a delivered message returned; it is not a draft attachment."""
        if self._closed or self.busy:
            return
        from .media_preview import MediaPreview

        if alive(self._preview):
            self._preview.close()
            self._preview.deleteLater()
        self._preview = MediaPreview()
        self._preview.show_image(image)
        self._preview.show()

    def show_descriptor(self, descriptor):
        if self._closed or self.busy:
            return
        from .media_preview import MediaPreview

        if alive(self._preview):
            self._preview.close()
            self._preview.deleteLater()
        self._preview = MediaPreview()
        self._preview.show()
        self._io_generation += 1
        self._io_job = ReadOrExport(descriptor=descriptor)
        self._io.submit(self._io_generation, self._io_job)

    def export(self, path, context, media):
        if self._closed or self.busy:
            self.workspace.status_changed.emit(self.tr("Дождитесь текущей проверки изображения и повторите сохранение."))
            return
        self._io_generation += 1
        self._io_job = ReadOrExport(context=context, media=media, path=path)
        self._io.submit(self._io_generation, self._io_job)

    @Slot(int, object)
    def _io_finished(self, generation, result):
        job, self._io_job = self._io_job, None
        if self._closed or generation != self._io_generation or job is None:
            return
        if isinstance(job, StoreApproved):
            self._approved(self._store_generation, result)
        elif job.path is not None:
            self.workspace.status_changed.emit(self.tr("Контекст и изображения сохранены.") if result else
                                               self.tr("Не удалось сохранить вложения. Черновик не изменён."))
        elif alive(self._preview) and self._preview.isVisible():
            if result is None:
                self._preview.show_error()
            else:
                self._decode_active = DecodeImage(generation, result, self)
                self._decode_active.result.finished.connect(self._decoded)
                self._pool.start(self._decode_active)

    @Slot(int, object)
    def _decoded(self, generation, image):
        self.sender().deleteLater()
        self._decode_active = None
        if self._closed or generation != self._io_generation:
            return
        if alive(self._preview) and self._preview.isVisible():
            if image is None:
                self._preview.show_error()
            else:
                self._preview.show_image(image)

    def cleanup(self):
        self._closed = True
        self._io.close()
        self.user_images.close()
        self.cancel()
        if alive(self._preview):
            self._preview.close()
            self._preview.deleteLater()
        # Only bounded, value-only image codecs run in this pool. Filesystem
        # work has no Qt owner to join and discards callbacks after close.
        self._pool.waitForDone(1500)
