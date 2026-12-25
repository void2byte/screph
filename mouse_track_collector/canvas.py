"""Passive Qt recording surface and procedural arcade artwork."""

from __future__ import annotations

import math
import time
import threading
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    QPointF,
    QRectF,
    QSize,
    QStandardPaths,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from .game import Target, TargetGame
from .arcade_art import ArcadePainter
from .quality import DefectCode, TrackDefect, TrackQualityPolicy
from .rendering import pixmap_for
from .performance import PerformanceMetrics
from screph_input.mouse_tracks import MouseTrack, MouseTrackError, TrackRecorder


@dataclass
class RejectedTrace:
    path: QPainterPath
    end: QPointF
    fragments: tuple[QPointF, ...]
    defect: TrackDefect
    age: float = 0.0


class TrackCanvas(QWidget):
    track_collected = Signal(object)
    progress_changed = Signal()
    recording_error = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("mouseTrackCanvas")
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.game = TargetGame()
        self.arcade_painter = ArcadePainter(self)
        self._backdrop = None
        self._backdrop_key = None
        self.performance = PerformanceMetrics(
            Path(
                QStandardPaths.writableLocation(
                    QStandardPaths.StandardLocation.GenericDataLocation
                )
            )
            / "mouse_track_collector"
            / "performance.jsonl"
        )
        self.recorder = TrackRecorder()
        self.recording = False
        self.capture_enabled = True
        self.status_text = ""
        self.quality = TrackQualityPolicy()
        self.rejected: list[RejectedTrace] = []
        self.preview: list[MouseTrack] = []
        self.preview_labels: list[int] = []
        self._preview_paths: list[QPainterPath] = []
        self._cursor = QPointF()
        self._last_tick = time.monotonic()
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._tick)
        self.retranslate_ui()
        self.configure("cartoons")

    def minimumSizeHint(self):
        unit = self.fontMetrics().height()
        return QSize(unit * 22, unit * 12)

    def sizeHint(self):
        return QSize(760, 360)

    def retranslate_ui(self):
        self.arcade_painter.retranslate_ui()
        self._backdrop_key = None
        self.setAccessibleName(self.tr("Поле сбора треков мыши"))
        self.setAccessibleDescription(
            self.tr(
                "Первый клик по мишени начинает запись без сохранения трека. Esc — управление, пробел — пауза."
            )
        )
        self.update()

    def configure(self, mode: str) -> None:
        self.set_recording(False)
        self.game.reset(self.width(), self.height(), mode)
        self.preview.clear()
        self._update_timer()
        self.update()

    def set_recording(self, enabled: bool) -> None:
        was_recording = self.recording
        self.recorder.cancel()
        self.recording = enabled
        self.performance.reset_mouse_clock()
        if was_recording and not enabled:
            self._log_performance("paused")
        if enabled:
            self.preview.clear()
            self.setFocus(Qt.FocusReason.OtherFocusReason)
        self._update_timer()
        self.update()

    def set_capture_enabled(self, enabled: bool) -> None:
        self.capture_enabled = enabled
        self.set_recording(False)

    def set_status_text(self, text: str) -> None:
        self.status_text = text
        self.update()

    def set_preview(self, entries: list[tuple[int, MouseTrack]]) -> None:
        tracks = [track for _, track in entries]
        if tracks:
            self.set_recording(False)
        self.preview = tracks
        self.preview_labels = [label for label, _ in entries]
        self._preview_paths = []
        for track in tracks:
            path = QPainterPath(QPointF(*track.points[0]))
            for point in track.points[1:]:
                path.lineTo(QPointF(*point))
            self._preview_paths.append(path)
        self._update_timer()
        self.update()

    def _update_timer(self) -> None:
        if (
            self.isVisible()
            and self.window().isActiveWindow()
            and (self.capture_enabled or self.preview or self.rejected)
        ):
            self._last_tick = time.monotonic()
            self.timer.start()
        else:
            self.timer.stop()

    def _tick(self) -> None:
        started = time.perf_counter()
        now = time.monotonic()
        self.performance.measure(
            "animation_interval_ms", (now - self._last_tick) * 1000
        )
        dt = min(now - self._last_tick, 0.1)
        self.game.advance(dt)
        self._last_tick = now
        self._check_quality()
        for effect in self.rejected:
            effect.age += dt
        self.rejected = [effect for effect in self.rejected if effect.age < 1.8]
        if not (self.capture_enabled or self.preview or self.rejected):
            self.timer.stop()
        self.update()
        self.performance.measure(
            "animation_work_ms", (time.perf_counter() - started) * 1000
        )
        if self.performance.due():
            self._log_performance("periodic")

    def _log_performance(self, reason: str) -> None:
        self.performance.flush(
            reason,
            {
                "mode": self.game.mode,
                "field_size": [self.width(), self.height()],
                "dpr": self.devicePixelRatioF(),
                "recording": self.recording,
                "hit_count": self.game.hits,
                "segment_points": len(self.recorder.points),
                "active_timers": sum(
                    timer.isActive() for timer in self.findChildren(QTimer)
                ),
                "python_threads": threading.active_count(),
                "particles": len(self.game.particles),
                "coins": len(self.game.hamster.coins),
                "hamster_popups": len(self.game.hamster.payouts),
                "tank_popups": len(self.game.tank_report.popups),
                "hamster_stamps": len(self.game.hamster.stamps),
                "tank_stamps": len(self.game.tank_report.stamps),
                "raster_cache_bytes": self.arcade_painter.rasters.bytes,
                "backdrop_bytes": (
                    self._backdrop.width() * self._backdrop.height() * 4
                    if self._backdrop
                    else 0
                ),
            },
        )

    def showEvent(self, event):
        super().showEvent(event)
        self._update_timer()
        self._log_performance("shown")

    def hideEvent(self, event):
        self.set_recording(False)
        self.rejected.clear()
        self.timer.stop()
        self._log_performance("hidden")
        self._backdrop = None
        self._backdrop_key = None
        self.arcade_painter.rasters.clear()
        super().hideEvent(event)

    def resizeEvent(self, event):
        self.recorder.cancel()
        self.game.reset(self.width(), self.height(), self.game.mode)
        super().resizeEvent(event)

    def leaveEvent(self, event):
        # Never include excursions through toolbars or another application.
        self.recorder.cancel()
        self.update()
        super().leaveEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Space:
            self.set_recording(False)
            event.accept()
        else:
            super().keyPressEvent(event)

    def mouseMoveEvent(self, event):
        started = time.perf_counter()
        self._cursor = event.position()
        before = len(self.recorder.points)
        if before:
            self.performance.mouse_event(event.timestamp())
        if self.recording:
            try:
                self.recorder.sample((round(self._cursor.x()), round(self._cursor.y())))
            except MouseTrackError:
                self._reject_recording(TrackDefect(DefectCode.INVALID))
            else:
                self._check_quality()
            # Sampling is event-driven; drawing is limited to the animation timer.
            # A repaint on every move lets text/particles starve the input queue.
        super().mouseMoveEvent(event)
        self.performance.count(
            "recorded_points", max(0, len(self.recorder.points) - before)
        )
        self.performance.measure(
            "mouse_handler_ms", (time.perf_counter() - started) * 1000
        )

    def mousePressEvent(self, event):
        started = time.perf_counter()
        try:
            self._handle_press(event)
        finally:
            self.performance.measure(
                "click_handler_ms", (time.perf_counter() - started) * 1000
            )

    def _handle_press(self, event):
        if (
            event.button() != Qt.MouseButton.LeftButton
            or not self.capture_enabled
            or self.preview
        ):
            return super().mousePressEvent(event)
        self._cursor = event.position()
        point = (round(event.position().x()), round(event.position().y()))
        target = self.game.target_at(*point)
        if target is None:
            # A miss is not part of a successful pointing trajectory.
            if self.game.mode == "hamster" and self.recorder.points:
                self.game.hamster.lose(point)
            self.recorder.cancel()
            self.update()
            return
        if not self.recording:
            self.set_recording(True)
        track = None
        rejected = False
        if self.recorder.points:
            try:
                self.recorder.sample(point)
                rejected = self._check_quality(finished=True)
                if not rejected:
                    track = self.recorder.finish(point, target.rect())
            except MouseTrackError:
                self._reject_recording(TrackDefect(DefectCode.INVALID))
                rejected = True
        if track is not None:
            self.performance.count("accepted_tracks")
            self.track_collected.emit(track)
        self.game.hit(target, point, reward=not rejected)
        if not rejected:
            self.recorder.begin(point)
            self.performance.reset_mouse_clock()
        self.progress_changed.emit()
        self.update()
        event.accept()

    def _check_quality(self, *, finished: bool = False) -> bool:
        if not self.recording or not self.recorder.points:
            return False
        defect = self.quality.inspect(
            self.recorder.points,
            self.recorder.times,
            field_diagonal=math.hypot(self.width(), self.height()),
            elapsed_ms=self.recorder.elapsed_ms,
            finished=finished,
        )
        if defect is None:
            return False
        self._reject_recording(defect)
        return True

    def _reject_recording(self, defect: TrackDefect) -> None:
        self.performance.count("rejected_" + defect.code.value)
        points = self.recorder.points
        end = QPointF(*points[-1]) if points else self._cursor
        path = QPainterPath(QPointF(*points[0]) if points else end)
        for point in points[1:]:
            path.lineTo(QPointF(*point))
        fragments = tuple(QPointF(*p) for p in points[:: max(1, len(points) // 12)])
        self.rejected.append(RejectedTrace(path, end, fragments, defect))
        self.rejected = self.rejected[-3:]
        if self.game.mode == "hamster":
            self.game.hamster.lose((end.x(), end.y()))
        self.recorder.cancel()
        self.recording_error.emit(self._defect_text(defect))
        self._update_timer()
        self.update()

    def _defect_text(self, defect: TrackDefect) -> str:
        if defect.code == DefectCode.DURATION:
            return self.tr(
                "Трек удалён: длительность {value} мс, предел {limit} мс."
            ).format(value=round(defect.measured), limit=round(defect.limit))
        if defect.code == DefectCode.PAUSE:
            return self.tr(
                "Трек удалён: пауза {value} мс между точками, предел {limit} мс."
            ).format(value=round(defect.measured), limit=round(defect.limit))
        if defect.code == DefectCode.JUMP:
            return self.tr(
                "Трек удалён: скачок {value} px между точками, предел {limit} px."
            ).format(value=round(defect.measured), limit=round(defect.limit))
        if defect.code == DefectCode.SPARSE:
            return self.tr("Трек удалён: слишком мало точек для траектории.")
        return self.tr("Трек удалён: некорректная траектория.")

    def _draw_rejections(self, painter: QPainter) -> None:
        for effect in self.rejected:
            progress = effect.age / 1.8
            painter.save()
            painter.setOpacity(1 - progress)
            painter.setPen(QPen(QColor("#dd6464"), 2, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.translate(effect.end)
            painter.scale(1 - progress * 0.7, 1 - progress * 0.7)
            painter.translate(-effect.end)
            painter.drawPath(effect.path)
            painter.restore()
            painter.save()
            painter.setOpacity(1 - progress)
            painter.setPen(QPen(QColor("#dd6464"), 2))
            for index, point in enumerate(effect.fragments):
                drift = QPointF(math.sin(index * 2.4) * progress * 35, progress * 50)
                painter.drawLine(
                    point + drift - QPointF(3, 3), point + drift + QPointF(3, 3)
                )
            painter.drawLine(effect.end - QPointF(7, 7), effect.end + QPointF(7, 7))
            painter.drawLine(effect.end + QPointF(-7, 7), effect.end + QPointF(7, -7))
            text = self._defect_text(effect.defect)
            box = painter.fontMetrics().boundingRect(
                self.rect().adjusted(12, 12, -12, -12), Qt.TextFlag.TextWordWrap, text
            )
            box = box.adjusted(-6, -4, 6, 4)
            box.moveLeft(
                round(min(max(8, effect.end.x() + 16), self.width() - box.width() - 8))
            )
            box.moveTop(
                round(
                    min(max(8, effect.end.y() + 16), self.height() - box.height() - 8)
                )
            )
            painter.fillRect(box, self.palette().brush(QPalette.ColorRole.Base))
            painter.drawRect(box)
            painter.drawText(box.adjusted(6, 4, -6, -4), Qt.TextFlag.TextWordWrap, text)
            painter.restore()

    def _colors(self) -> list[QColor]:
        # Artwork has its own accent colors; controls and field use the host palette.
        return [
            QColor("#ef9865"),
            QColor("#6ac9a8"),
            QColor("#8da6ed"),
            QColor("#e4bd60"),
        ]

    def _draw_target(self, painter: QPainter, target: Target) -> None:
        painter.save()
        painter.translate(target.x, target.y)
        if self.game.mode == "tanks":
            painter.rotate(target.variant * 90)
        half = target.size / 2
        box = QRectF(-half, -half, target.size, target.size)
        hovered = target.contains(self._cursor.x(), self._cursor.y())
        frame = 3 if hovered else int(target.phase * 3) % 12
        self.arcade_painter.sprites.draw(
            painter, self.game.mode, box, frame, target.variant
        )
        if hovered:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(self.palette().color(QPalette.ColorRole.Highlight), 2))
            painter.drawRect(box.adjusted(1, 1, -1, -1))
        painter.restore()
        if self.capture_enabled and not self.recorder.points:
            label = self.tr("Начать")
            box = painter.fontMetrics().boundingRect(label).adjusted(-3, -2, 3, 2)
            box.moveCenter(QPointF(0, 0).toPoint())
            painter.save()
            painter.translate(target.x, target.y)
            fit = min(
                1.0, (target.size - 4) / box.width(), (target.size - 4) / box.height()
            )
            painter.scale(fit, fit)
            painter.fillRect(box, self.palette().brush(QPalette.ColorRole.Base))
            painter.setPen(self.palette().color(QPalette.ColorRole.Text))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, label)
            painter.restore()

    def _draw_preview(self, painter: QPainter) -> None:
        points = [p for track in self.preview for p in track.points]
        if not points:
            return
        left, right = min(p[0] for p in points), max(p[0] for p in points)
        top, bottom = min(p[1] for p in points), max(p[1] for p in points)
        scale = min(
            (self.width() - 36) / max(1, right - left),
            (self.height() - 36) / max(1, bottom - top),
        )
        painter.save()
        painter.translate(
            (self.width() - (right - left) * scale) / 2,
            (self.height() - (bottom - top) * scale) / 2,
        )
        painter.scale(scale, scale)
        painter.translate(-left, -top)
        styles = (
            Qt.PenStyle.SolidLine,
            Qt.PenStyle.DashLine,
            Qt.PenStyle.DotLine,
            Qt.PenStyle.DashDotLine,
        )
        for index, track in enumerate(self.preview):
            label = self.preview_labels[index]
            identity = label - 1
            color = self._colors()[identity % 4]
            pen = QPen(color, 2, styles[identity % 4])
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            path = self._preview_paths[index]
            painter.drawPath(path)
            pen.setStyle(Qt.PenStyle.SolidLine)
            painter.setPen(pen)
            # Hollow start, filled finish, arrows and number also work without color.
            for endpoint, filled in (
                (track.points[0], False),
                (track.points[-1], True),
            ):
                painter.save()
                painter.translate(*endpoint)
                painter.scale(1 / scale, 1 / scale)
                painter.setBrush(
                    color if filled else self.palette().brush(QPalette.ColorRole.Base)
                )
                self._draw_marker(painter, identity, 5)
                painter.restore()
            for fraction in (0.25, 0.5, 0.75):
                point = path.pointAtPercent(fraction)
                painter.save()
                painter.translate(point)
                painter.scale(1 / scale, 1 / scale)
                painter.rotate(-path.angleAtPercent(fraction))
                painter.drawLine(QPointF(-5, -4), QPointF(0, 0))
                painter.drawLine(QPointF(-5, 4), QPointF(0, 0))
                painter.restore()
            elapsed = (self._last_tick * 1000) % (max(1200, track.duration_ms) + 500)
            timestamp = (
                track.times[0]
                + min(1, elapsed / max(1200, track.duration_ms)) * track.duration_ms
            )
            sample = min(len(track.times) - 1, bisect_right(track.times, timestamp))
            painter.save()
            painter.translate(*track.points[sample])
            painter.scale(1 / scale, 1 / scale)
            painter.setBrush(color)
            self._draw_marker(painter, identity, 4)
            painter.restore()
            painter.save()
            painter.translate(*track.points[0])
            painter.scale(1 / scale, 1 / scale)
            tag = f"#{label}"
            box = painter.fontMetrics().boundingRect(tag).adjusted(-3, -2, 3, 2)
            box.moveBottomLeft(QPointF(8, -8).toPoint())
            painter.fillRect(box, self.palette().brush(QPalette.ColorRole.Base))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, tag)
            painter.restore()
        painter.restore()

    @staticmethod
    def _draw_marker(painter: QPainter, identity: int, radius: float) -> None:
        shape = identity % 4
        if shape == 0:
            painter.drawEllipse(QPointF(0, 0), radius, radius)
        elif shape == 1:
            painter.drawRect(QRectF(-radius, -radius, radius * 2, radius * 2))
        else:
            path = QPainterPath(QPointF(0, -radius))
            path.lineTo(radius, radius if shape == 2 else 0)
            path.lineTo(-radius if shape == 2 else 0, radius)
            if shape == 3:
                path.lineTo(-radius, 0)
            path.closeSubpath()
            painter.drawPath(path)

    def _draw_cursor_prop(self, painter: QPainter) -> None:
        if not self.recorder.points or self.game.mode == "classic":
            return
        start = self.recorder.points[0]
        moving = len(self.recorder.points) > 1
        if self.game.mode == "hamster":
            self.arcade_painter.cursor(
                painter, start, self._cursor, moving, self._last_tick
            )
            return
        painter.save()
        painter.translate(*start)
        character = "soldier" if self.game.mode == "tanks" else "cartoons"
        self.arcade_painter.sprites.draw(
            painter, character, QRectF(-16, -16, 32, 32), int(moving), 1
        )
        painter.restore()
        if not moving:
            return
        # Decorative only: the hotspot and complete recorded samples stay intact.
        painter.save()
        painter.translate(self._cursor + QPointF(13, -13))
        painter.rotate((self._last_tick * 200) % 360)
        prop = "grenade" if self.game.mode == "tanks" else "ball"
        self.arcade_painter.sprites.draw(painter, prop, QRectF(-11, -11, 22, 22))
        painter.restore()

    def _draw_backdrop(self, painter: QPainter) -> None:
        revision = (
            self.game.hamster.events
            if self.game.mode == "hamster"
            else self.game.tank_report.hits if self.game.mode == "tanks" else 0
        )
        key = (
            self.width(),
            self.height(),
            self.devicePixelRatioF(),
            self.palette().cacheKey(),
            self.font().toString(),
            self.game.mode,
            revision,
        )
        if self._backdrop_key == key:
            painter.drawPixmap(0, 0, self._backdrop)
            return
        started = time.perf_counter()
        self._backdrop = pixmap_for(self.size(), self.devicePixelRatioF())
        layer = QPainter(self._backdrop)
        layer.setFont(self.font())
        layer.setRenderHint(QPainter.RenderHint.Antialiasing)
        layer.fillRect(self.rect(), self.palette().brush(QPalette.ColorRole.Base))
        if self.game.mode == "hamster":
            bounds = QRectF(self.rect())
            self.arcade_painter.background(
                layer, self.game.hamster, bounds, self.palette()
            )
            self.arcade_painter.dashboard(
                layer, self.game.hamster, bounds, self.palette()
            )
        elif self.game.mode == "tanks":
            self.arcade_painter.tank_report(
                layer, self.game.tank_report, QRectF(self.rect()), self.palette()
            )
        grid = self.palette().color(QPalette.ColorRole.Mid)
        grid.setAlpha(45)
        layer.setPen(grid)
        for x in range(16, self.width(), 32):
            for y in range(16, self.height(), 32):
                layer.drawPoint(x, y)
        layer.end()
        self._backdrop_key = key
        painter.drawPixmap(0, 0, self._backdrop)
        self.performance.measure(
            "backdrop_rebuild_ms", (time.perf_counter() - started) * 1000
        )

    def _draw_arrival(self, painter: QPainter) -> None:
        arrival = self.game.arrival
        if arrival is None:
            return
        painter.save()
        start, end = QPointF(*arrival.start), QPointF(*arrival.end)
        color = self.palette().color(QPalette.ColorRole.Highlight)
        if arrival.age < arrival.FLIGHT_SECONDS:
            progress = 1 - (1 - arrival.age / arrival.FLIGHT_SECONDS) ** 3
            # This travelling outline is decorative; the solid hit area is
            # already fixed at the destination throughout the entire animation.
            for index in range(8):
                head = max(0, progress - (7 - index) * 0.07)
                tail = max(0, head - 0.09)
                color.setAlpha(35 + index * 25)
                painter.setPen(QPen(color, 2 + index * 0.7))
                painter.drawLine(
                    start + (end - start) * tail, start + (end - start) * head
                )
            center = start + (end - start) * progress
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(color, 2))
            painter.drawRect(
                QRectF(
                    center.x() - arrival.size / 2,
                    center.y() - arrival.size / 2,
                    arrival.size,
                    arrival.size,
                )
            )
        remaining = 1 - arrival.age / arrival.TOTAL_SECONDS
        color.setAlpha(round(220 * remaining))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(color, 3))
        radius = arrival.size / 2 + 5 + 20 * (1 - remaining)
        painter.drawRoundedRect(
            QRectF(end.x() - radius, end.y() - radius, radius * 2, radius * 2), 7, 7
        )
        painter.restore()

    def paintEvent(self, event):
        started = time.perf_counter()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        try:
            self._paint_frame(painter)
        finally:
            painter.end()
            self.performance.measure("paint_ms", (time.perf_counter() - started) * 1000)

    def _paint_frame(self, painter: QPainter):
        if self.preview:
            painter.fillRect(self.rect(), self.palette().brush(QPalette.ColorRole.Base))
            self._draw_preview(painter)
            return
        self._draw_backdrop(painter)
        if self.game.mode == "hamster":
            self.arcade_painter.backdrop_pulse(
                painter, self.game.hamster, QRectF(self.rect()), self.palette()
            )
            self.arcade_painter.effects(
                painter, self.game.hamster, QRectF(self.rect()), self.palette()
            )
        elif self.game.mode == "tanks":
            self.arcade_painter.tank_popups(
                painter, self.game.tank_report, QRectF(self.rect()), self.palette()
            )
        self._draw_arrival(painter)
        for target in self.game.targets:
            self._draw_target(painter, target)
        painter.setPen(Qt.PenStyle.NoPen)
        for particle in self.game.particles:
            color = self._colors()[particle.variant]
            color.setAlphaF(min(1, particle.life / 0.65))
            painter.setBrush(color)
            painter.drawRect(QRectF(particle.x - 3, particle.y - 3, 6, 6))
        if self.game.mode == "tanks":
            for particle in self.game.particles[::14]:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(
                    QColor(255, 173, 60, round(160 * particle.life / 0.65))
                )
                radius = (1 - particle.life / 0.65) * 26 + 5
                painter.drawEllipse(QPointF(particle.x, particle.y), radius, radius)
        if self.recorder.points:
            # A bounded fading trail; stored samples remain complete and unchanged.
            points = self.recorder.points[-90:]
            color = self.palette().color(QPalette.ColorRole.Highlight)
            for index in range(1, len(points)):
                color.setAlphaF(0.12 + 0.75 * index / len(points))
                painter.setPen(QPen(color, 1 + 2 * index / len(points)))
                painter.drawLine(QPointF(*points[index - 1]), QPointF(*points[index]))
                if index % 12 == 0:
                    dx = points[index][0] - points[index - 1][0]
                    dy = points[index][1] - points[index - 1][1]
                    painter.save()
                    painter.translate(*points[index])
                    painter.rotate(math.degrees(math.atan2(dy, dx)))
                    painter.drawLine(QPointF(-5, -3), QPointF(0, 0))
                    painter.drawLine(QPointF(-5, 3), QPointF(0, 0))
                    painter.restore()
        self._draw_cursor_prop(painter)
        self._draw_rejections(painter)
        painter.setPen(self.palette().color(QPalette.ColorRole.Text))
        painter.drawText(
            self.rect().adjusted(8, 8, -8, -8),
            Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft,
            self.status_text,
        )
        if self.capture_enabled:
            painter.drawText(
                self.rect().adjusted(8, 8, -8, -8),
                Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter,
                (
                    self.tr("Кликните по мишени «Начать» · Пробел — пауза")
                    if not self.recorder.points
                    else self.tr("Пробел — пауза")
                ),
            )
