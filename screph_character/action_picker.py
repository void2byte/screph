"""QComboBox-compatible action chooser with live, deterministic rig thumbnails.

The caller owns the rows and their UserRole IDs. ``add_catalog`` is a convenience
for score-only consumers; ordinary non-catalog rows remain supported. A single
unattached rig paints only requested visible rows, with no actor or widget world.
"""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QElapsedTimer, QEvent, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import (
    QComboBox, QListView, QStyle, QStyledItemDelegate, QStyleOptionComboBox,
    QStyleOptionViewItem,
)

from .action_catalog import ACTION_BY_NAME, ACTION_CATALOG
from .brand_robot import BrandRobot
from .expression import ExpressionController
from .presentation.recovery import NEUTRAL_ANGLES, natural_palm_angle
from .scripted_motion import envelope, sample


class _ActionDelegate(QStyledItemDelegate):
    def __init__(self, picker):
        super().__init__(picker)
        self.picker = picker

    def sizeHint(self, option, index):
        if index.data(Qt.ItemDataRole.UserRole) not in ACTION_BY_NAME:
            return super().sizeHint(option, index)
        metrics = option.fontMetrics
        return QSize(128 + metrics.horizontalAdvance(str(index.data())) + 28,
                     max(100, metrics.height() * 3 + 20))

    def paint(self, painter, option, index):
        name = index.data(Qt.ItemDataRole.UserRole)
        if name not in ACTION_BY_NAME:
            super().paint(painter, option, index)
            return
        style = QStyleOptionViewItem(option)
        self.initStyleOption(style, index)
        style.text = ""
        self.picker.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, style, painter, option.widget)
        thumbnail = QRectF(option.rect.left() + 8, option.rect.top() + 4, 116, option.rect.height() - 8)
        self.picker.paint_thumbnail(painter, thumbnail, name, self.picker.preview_seconds)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        role = QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
        painter.save()
        painter.setPen(option.palette.color(role))
        text_rect = option.rect.adjusted(132, 14, -12, -12)
        title_rect = QRect(text_rect.left(), text_rect.top(), text_rect.width(), option.fontMetrics.height())
        painter.drawText(title_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         option.fontMetrics.elidedText(str(index.data()), Qt.TextElideMode.ElideRight, title_rect.width()))
        details = self.picker.duration_text(name)
        detail_rect = text_rect.adjusted(0, option.fontMetrics.height() + 7, 0, 0)
        painter.drawText(detail_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, details)
        painter.restore()


class AnimatedActionPicker(QComboBox):
    """Normal combo API; UserRole contains stable action IDs, never labels.

    ``paint_thumbnail(painter, rect, action_id, seconds)`` is also deterministic
    for component evidence. No frame caches, per-row timers or native overlays
    are created. Hiding the picker suspends the single animation clock.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("skrepAnimatedActionPicker")
        self._robot = BrandRobot()
        self._robot.setParent(self)
        self._faces = {}
        for emotion in {action.emotion for action in ACTION_CATALOG}:
            expression = ExpressionController()
            self._faces[emotion] = expression.advance(.2, emotion, gestures_allowed=False)
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._advance_preview)
        self.setView(QListView(self))
        self.view().setUniformItemSizes(False)
        self.view().setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.setItemDelegate(_ActionDelegate(self))
        self.setMaxVisibleItems(6)
        self.currentIndexChanged.connect(self._restart_preview)
        self.retranslate_ui()

    @property
    def preview_seconds(self):
        return self._clock.elapsed() / 1000 if self._clock.isValid() else 0.

    def add_catalog(self, *, include_targets=False):
        for action in ACTION_CATALOG:
            if include_targets or not action.target:
                self.addItem(QCoreApplication.translate("CharacterActionCatalog", action.label), action.name)

    def duration_text(self, name):
        return self.tr("{seconds} с").format(seconds=f"{ACTION_BY_NAME[name].seconds:g}")

    def retranslate_ui(self):
        self.setAccessibleName(self.tr("Действие Скрепа"))
        self.setToolTip(self.tr("Откройте список, чтобы увидеть движения. Выберите действие мышью или стрелками и Enter."))
        for row in range(self.count()):
            action = ACTION_BY_NAME.get(self.itemData(row))
            if action is not None:
                self.setItemText(row, QCoreApplication.translate("CharacterActionCatalog", action.label))
        self.updateGeometry()
        self.update()

    def _restart_preview(self, *_):
        self._clock.start()
        self.update()

    def _advance_preview(self):
        # The view clips paint requests to its viewport and asks its delegate
        # only for visible indices; hidden catalog entries do no frame work.
        self.update()
        if self.view().isVisible():
            self.view().viewport().update()

    def showEvent(self, event):
        super().showEvent(event)
        self._restart_preview()
        self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()
        self._clock.invalidate()
        self.hidePopup()
        super().hideEvent(event)

    def showPopup(self):
        self._restart_preview()
        # Account for long translated labels without widening the form itself.
        width = max((self.itemDelegate().sizeHint(QStyleOptionViewItem(), self.model().index(row, 0)).width()
                     for row in range(self.count())), default=self.width())
        screen = self.screen()
        available = screen.availableGeometry().width() if screen is not None else width
        self.view().setMinimumWidth(min(max(self.width(), width + 24), available))
        super().showPopup()

    def sizeHint(self):
        size = super().sizeHint()
        return QSize(size.width() + 76, max(size.height(), 64))

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, event):
        name = self.currentData()
        if name not in ACTION_BY_NAME:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        self.style().drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option, painter, self)
        field = self.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, option,
                                           QStyle.SubControl.SC_ComboBoxEditField, self)
        painter.save()
        painter.setClipRect(field)
        self.paint_thumbnail(painter, QRectF(field.left(), field.top(), 72, field.height()), name,
                             self.preview_seconds)
        field.adjust(80, 0, 0, 0)
        text = self.fontMetrics().elidedText(self.currentText(), Qt.TextElideMode.ElideRight, field.width())
        self.style().drawItemText(painter, field, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                                  option.palette, self.isEnabled(), text, QPalette.ColorRole.ButtonText)
        painter.restore()
        painter.end()

    def paint_thumbnail(self, painter, rect, name, seconds):
        action = ACTION_BY_NAME[name]
        # A short neutral beat separates repetitions; every frame is sampled
        # from the same pure score as EditorAction, never incrementally evolved.
        fraction = min(1., (seconds % (action.seconds + .4)) / action.seconds)
        frame = sample(name, fraction, action.seconds, target=(65., -60.), region=(-65., -60., 65., 0.))
        weight = envelope(fraction)
        robot = self._robot
        angles = {key: initial + ((frame.angles[key] - initial + 180) % 360 - 180) * weight
                  for key, initial in NEUTRAL_ANGLES.items()}
        robot.pose(angles, frame.hands if weight > .2 else {"l": "relaxed", "r": "relaxed"})
        robot.hand_angles = {side: NEUTRAL_ANGLES[side + "a"] + NEUTRAL_ANGLES[side + "f"] +
                            ((frame.palms.get(side, natural_palm_angle(robot, side)) -
                              NEUTRAL_ANGLES[side + "a"] - NEUTRAL_ANGLES[side + "f"] + 180) % 360 - 180) * weight
                            for side in ("l", "r")}
        robot.head_pitch, robot.face_tilt, robot.head_yaw = frame.pitch * weight, frame.tilt * weight, frame.yaw * weight
        robot.emotion = action.emotion
        robot.expression = self._faces[action.emotion]
        robot.time = seconds
        robot.set_action_props(frame.props)
        painter.save()
        painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = min(rect.width() / 260., rect.height() / 290.)
        painter.translate(rect.center().x(), rect.top() + 160 * scale)
        painter.scale(scale, scale)
        painter.translate(0, frame.bob * weight)
        painter.translate(0, 100)
        painter.rotate(frame.lean * weight)
        painter.scale(1, 1 + (frame.squash - 1) * weight)
        painter.translate(0, -100)
        robot.paint(painter, None)
        painter.restore()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        elif event.type() in (QEvent.Type.PaletteChange, QEvent.Type.FontChange):
            self.updateGeometry()
            self.update()
            self.view().viewport().update()
