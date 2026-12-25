"""Latest-only, bounded preview jobs; no widgets cross the worker boundary."""
from __future__ import annotations

from copy import deepcopy

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal, Slot
from PySide6.QtGui import QImage

from runtime.qt_jobs import QtJobController
from vision.cv_algorithms.lighting import LIGHTING_DEFAULTS, apply_lighting, analyze_lighting, recommend_lighting


class LightingPreviewController(QObject):
    ready = Signal(object)
    failed = Signal(str)
    pending = Signal()

    def __init__(self, image: np.ndarray, parent=None):
        super().__init__(parent)
        self._image = image
        self._revision = 0
        self._draft = {}
        self._strategy = None
        self._closed = False
        self._queued = False
        self._original_stats = None
        self.jobs = QtJobController(self, current_context_revision=lambda: str(self._revision))
        self.jobs.finished.connect(self._finished)
        self.jobs.idle.connect(self._dispatch)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(120)
        self.timer.timeout.connect(self._dispatch)

    def request(self, draft: dict, *, strategy=None):
        if self._closed:
            return
        # Invalidate immediately, including the interval before debounce dispatch.
        self._revision += 1
        self._draft = deepcopy(draft)
        self._strategy = strategy
        self._queued = True
        self.jobs.cancel()
        self.pending.emit()
        self.timer.start()

    def invalidate(self):
        self._revision += 1
        self._queued = False
        self.timer.stop()
        self.jobs.cancel()

    def set_image(self, image: np.ndarray):
        """Switch only this window's inspection input, discarding old work/statistics."""
        self.invalidate()
        self._image = image
        self._original_stats = None

    @Slot()
    def _dispatch(self, *_args):
        if self._closed or not self._queued or self.timer.isActive() or self.jobs.is_running:
            return
        self._queued = False
        draft, strategy = deepcopy(self._draft), self._strategy
        image, stats = self._image, self._original_stats
        revision = self._revision

        def compute(request, token):
            effective = deepcopy(draft)
            token.checkpoint()
            original = stats if stats is not None else analyze_lighting(image)
            token.checkpoint()
            recommendation = recommend_lighting(image, strategy=strategy) if strategy else None
            if recommendation and recommendation['params']:
                # Recommendations describe the frozen original. Replace the whole
                # tone pass so prior manual tone does not get applied twice.
                for name in ('brightness', 'contrast', 'gamma', 'black_point', 'white_point'):
                    effective[name] = LIGHTING_DEFAULTS[name]
                effective.update(recommendation['params'])
                effective = {key: round(value, 4) if isinstance(value, float) else value
                             for key, value in effective.items()}
            output, metrics = apply_lighting(image, **effective)
            token.checkpoint()
            shadow = output == 0 if output.ndim == 2 else (output == 0).any(axis=2)
            highlight = output == 255 if output.ndim == 2 else (output == 255).any(axis=2)
            rgba = np.zeros((*output.shape[:2], 4), dtype=np.uint8)
            rgba[shadow] = [30, 120, 255, 180]
            rgba[highlight] = [255, 145, 20, 180]
            clipping = QImage(rgba.data, rgba.shape[1], rgba.shape[0], rgba.strides[0],
                              QImage.Format.Format_RGBA8888).copy()
            token.checkpoint()
            output.setflags(write=False)
            return {'image': output, 'original': original, 'result': analyze_lighting(output),
                    'params': metrics['params'], 'recommendation': recommendation, 'revision': revision,
                    'clipping': clipping}

        try:
            self.jobs.start('lighting_preview', compute, context_revision=str(revision))
        except Exception as error:
            self.failed.emit(str(error))

    @Slot(object)
    def _finished(self, result):
        if self._closed or result.request.context_revision != str(self._revision):
            return
        if result.ok:
            self._original_stats = result.value['original']
            self.ready.emit(result.value)
        else:
            self.failed.emit(result.error.message if result.error else self.tr('Предпросмотр не выполнен'))

    def shutdown(self):
        if self._closed:
            return
        self._closed = True
        self._queued = False
        self.timer.stop()
        self.jobs.shutdown()
