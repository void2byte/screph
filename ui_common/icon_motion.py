"""Shared hover/press motion for Screph icon-bearing buttons.

Mapped Screph vector icons prefer finite semantic SVG sequences.  A small
transform animation remains as the fallback for icons without a structural
sequence.  Both paths render inside the existing icon box, so layouts, hit
targets and iconSize contracts do not move while a control is animated.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from weakref import ref

from PySide6.QtCore import (
    QByteArray,
    QEasingCurve,
    QEvent,
    QObject,
    Property,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
)
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QAbstractButton, QListWidget, QListWidgetItem, QStyle

from . import icon_artwork as artwork
from .icon_catalog import ASSET_GLYPHS, STANDARD_GLYPHS
from .icon_sequence_motion import SequenceSpec, sequence_spec, sequence_svg_bytes
from .widget_events import watch_widget_events


@dataclass(frozen=True, slots=True)
class IconMotionSpec:
    """Screen-space transform targets for one icon interaction family."""

    hover_scale: float = 1.055
    hover_rotation: float = 0.0
    hover_dx: float = 0.0
    hover_dy: float = 0.0
    press_scale: float = 0.88
    press_rotation: float = 0.0
    press_dx: float = 0.0
    press_dy: float = 0.5
    hover_ms: int = 125
    leave_ms: int = 145
    press_ms: int = 65
    release_ms: int = 110


_GENTLE = IconMotionSpec()
_NAVIGATION = IconMotionSpec(hover_scale=1.035, press_scale=0.91, press_dy=0.35)
_PULSE = IconMotionSpec(hover_scale=1.085, press_scale=0.86)
_ROTATE = IconMotionSpec(
    hover_scale=1.025,
    hover_rotation=10.0,
    press_scale=0.89,
    press_rotation=-5.0,
)
_NUDGE_RIGHT = IconMotionSpec(
    hover_scale=1.015,
    hover_dx=1.15,
    press_scale=0.90,
    press_dx=0.35,
)
_NUDGE_LEFT = IconMotionSpec(
    hover_scale=1.015,
    hover_dx=-1.15,
    press_scale=0.90,
    press_dx=-0.35,
)
_NUDGE_UP = IconMotionSpec(
    hover_scale=1.015,
    hover_dy=-1.05,
    press_scale=0.90,
    press_dy=-0.2,
)
_NUDGE_DOWN = IconMotionSpec(
    hover_scale=1.015,
    hover_dy=1.05,
    press_scale=0.90,
    press_dy=0.55,
)


_STATIC_TOKENS = (
    "brand",
    "logo",
    "openai",
    "anthropic",
    "gemini",
    "yandex",
    "messagebox",
    "information",
    "warning",
    "critical",
    "error",
    "status",
    "indicator",
    "swatch",
    "dataset_color",
    "class_color",
    "timeline_mark",
    "game_mode",
)


@dataclass(frozen=True, slots=True)
class _RegisteredIconMotion:
    source: str
    transform: IconMotionSpec | None
    glyph: str = ""
    semantic: str = ""
    surface: str = ""
    sequence: SequenceSpec | None = None


def _normalized_source(source: str) -> str:
    text = source.replace("\\", "/").lower()
    return PurePosixPath(text).name


def _is_static_source(source: str) -> bool:
    stem = _normalized_source(source).rsplit(".", 1)[0]
    return any(token in stem for token in _STATIC_TOKENS)


def _icon_identity(source: str) -> tuple[str, str]:
    """Resolve the production glyph identity represented by *source*."""

    name = PurePosixPath(source.replace("\\", "/")).name
    mapped = ASSET_GLYPHS.get(name) or STANDARD_GLYPHS.get(name)
    if mapped is not None:
        return mapped
    if name in artwork.GLYPHS:
        return name, ""
    return "", ""


def motion_spec_for_source(source: str) -> IconMotionSpec | None:
    """Return the interaction policy for an icon source/alias.

    Motion is intentionally semantic and finite.  Navigation receives only a
    small scale response; actions can use a slightly stronger transform; marks,
    logos and status imagery remain completely static.
    """

    name = _normalized_source(source)
    stem = name.rsplit(".", 1)[0]
    if any(token in stem for token in _STATIC_TOKENS):
        return None
    if stem.startswith("nav_"):
        return _NAVIGATION
    if any(token in stem for token in ("refresh", "reload", "sync")):
        return _ROTATE
    if any(token in stem for token in ("previous", "prev", "back", "left")):
        return _NUDGE_LEFT
    if any(token in stem for token in ("next", "forward", "right")):
        return _NUDGE_RIGHT
    if any(token in stem for token in ("collapse", "chevron_up", "arrow_up")):
        return _NUDGE_UP
    if any(token in stem for token in ("expand", "chevron_down", "arrow_down")):
        return _NUDGE_DOWN
    if any(
        token in stem
        for token in (
            "play",
            "pause",
            "stop",
            "record",
            "mic",
            "target",
            "selector",
            "select",
            "detect",
            "activate",
            "visibility",
            "eye",
        )
    ):
        return _PULSE
    if any(
        token in stem
        for token in (
            "action_",
            "copy",
            "link",
            "unlink",
            "add",
            "remove",
            "delete",
            "edit",
            "save",
            "settings",
            "dependencies",
            "training",
            "assistant",
        )
    ):
        return _GENTLE
    return None


_registered_icons: dict[int, _RegisteredIconMotion] = {}
_manager: _IconMotionManager | None = None


def register_icon_motion(
    icon: QIcon,
    source: str,
    *,
    glyph: str = "",
    semantic: str = "",
    surface: str = "",
) -> QIcon:
    """Associate a loaded QIcon with its animation policy and return it."""

    if icon.isNull():
        return icon
    if _is_static_source(source):
        return icon
    if not glyph:
        glyph, inferred_semantic = _icon_identity(source)
        if not semantic:
            semantic = inferred_semantic
    transform = motion_spec_for_source(source)
    sequence = sequence_spec(glyph) if glyph else None
    has_sequence = sequence is not None
    if transform is None and not has_sequence:
        return icon
    _registered_icons[int(icon.cacheKey())] = _RegisteredIconMotion(
        source=source,
        transform=transform,
        glyph=glyph,
        semantic=semantic,
        surface=surface,
        sequence=sequence,
    )
    ensure_icon_motion_installed()
    return icon


def ensure_icon_motion_installed(app: QApplication | None = None) -> None:
    """Install the application-wide event filter once QApplication exists."""

    global _manager
    application = app or QApplication.instance()
    if application is None:
        return
    if _manager is not None and _manager.parent() is application:
        return
    _manager = _IconMotionManager(application)
    watch_widget_events(
        application, _manager, QEvent.Type.EnabledChange, QEvent.Type.Hide,
        QEvent.Type.Enter, QEvent.Type.Leave, QEvent.Type.MouseButtonPress,
        QEvent.Type.MouseButtonRelease, QEvent.Type.KeyPress, QEvent.Type.KeyRelease,
    )


def _registered_policy(icon: QIcon) -> _RegisteredIconMotion | None:
    if icon.isNull():
        return None
    return _registered_icons.get(int(icon.cacheKey()))


class _ButtonIconMotion(QObject):
    def __init__(
        self,
        button: QAbstractButton,
        base_icon: QIcon,
        policy: _RegisteredIconMotion,
    ) -> None:
        super().__init__(button)
        self.button = button
        self.base_icon = QIcon(base_icon)
        self.policy = policy
        self._hover_progress = 0.0
        self._press_progress = 0.0
        self._sequence_time = 0.0
        self._sequence_clicked = False
        self._motion_cache_key: int | None = None

        self._hover_animation = QPropertyAnimation(self, b"hoverProgress", self)
        self._hover_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._press_animation = QPropertyAnimation(self, b"pressProgress", self)
        self._press_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._sequence_animation = QPropertyAnimation(self, b"sequenceTime", self)
        self._sequence_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self._sequence_animation.finished.connect(self._finish_sequence)

    def sync_external_icon(self) -> bool:
        current = self.button.icon()
        key = int(current.cacheKey())
        if key in {int(self.base_icon.cacheKey()), self._motion_cache_key}:
            return True
        policy = _registered_policy(current)
        if policy is None:
            self._hover_animation.stop()
            self._press_animation.stop()
            self._sequence_animation.stop()
            self._motion_cache_key = None
            return False
        self.policy = policy
        self.base_icon = QIcon(current)
        self._motion_cache_key = None
        return True

    def set_hovered(self, hovered: bool) -> None:
        if self.policy.sequence is not None:
            if hovered:
                self._play_sequence(clicked=False)
            elif not self._sequence_clicked:
                self._reset_sequence()
            return
        spec = self.policy.transform
        if spec is None:
            return
        self._start_animation(
            self._hover_animation,
            self._hover_progress,
            1.0 if hovered else 0.0,
            spec.hover_ms if hovered else spec.leave_ms,
        )

    def set_pressed(self, pressed: bool) -> None:
        if self.policy.sequence is not None:
            if pressed:
                self._play_sequence(clicked=True)
            return
        spec = self.policy.transform
        if spec is None:
            return
        self._start_animation(
            self._press_animation,
            self._press_progress,
            1.0 if pressed else 0.0,
            spec.press_ms if pressed else spec.release_ms,
        )

    def stop_and_restore(self) -> None:
        self._hover_animation.stop()
        self._press_animation.stop()
        self._sequence_animation.stop()
        self._hover_progress = 0.0
        self._press_progress = 0.0
        self._sequence_time = 0.0
        self._sequence_clicked = False
        self.restore()

    def _play_sequence(self, *, clicked: bool) -> None:
        spec = self.policy.sequence
        if spec is None:
            return
        self._hover_animation.stop()
        self._press_animation.stop()
        self._sequence_animation.stop()
        self._sequence_clicked = clicked
        self._sequence_time = 0.0
        duration = spec.duration_for(clicked)
        self._sequence_animation.setDuration(duration)
        self._sequence_animation.setStartValue(0.0)
        self._sequence_animation.setEndValue(float(duration))
        self._sequence_animation.start()

    def _reset_sequence(self) -> None:
        self._sequence_animation.stop()
        self._sequence_time = 0.0
        self._sequence_clicked = False
        self.restore()

    def _finish_sequence(self) -> None:
        self._sequence_time = 0.0
        self._sequence_clicked = False
        self.restore()

    @staticmethod
    def _start_animation(
        animation: QPropertyAnimation,
        current: float,
        target: float,
        duration: int,
    ) -> None:
        animation.stop()
        animation.setDuration(duration)
        animation.setStartValue(current)
        animation.setEndValue(target)
        animation.start()

    def _get_hover_progress(self) -> float:
        return self._hover_progress

    def _set_hover_progress(self, value: float) -> None:
        self._hover_progress = float(value)
        self._render()

    hoverProgress = Property(float, _get_hover_progress, _set_hover_progress)

    def _get_press_progress(self) -> float:
        return self._press_progress

    def _set_press_progress(self, value: float) -> None:
        self._press_progress = float(value)
        self._render()

    pressProgress = Property(float, _get_press_progress, _set_press_progress)

    def _get_sequence_time(self) -> float:
        return self._sequence_time

    def _set_sequence_time(self, value: float) -> None:
        spec = self.policy.sequence
        if spec is None:
            self._sequence_time = 0.0
            return
        self._sequence_time = max(0.0, min(float(spec.duration_ms), float(value)))
        self._render()

    sequenceTime = Property(float, _get_sequence_time, _set_sequence_time)

    def restore(self) -> None:
        if self.button.icon().cacheKey() != self.base_icon.cacheKey():
            self.button.setIcon(self.base_icon)
        self._motion_cache_key = None

    def _render(self) -> None:
        if not self.sync_external_icon():
            return
        if not self.button.isEnabled():
            self.restore()
            return
        has_sequence = self.policy.sequence is not None
        if has_sequence and self._sequence_time <= 0.0001:
            self.restore()
            return
        if (
            not has_sequence
            and self._hover_progress <= 0.0001
            and self._press_progress <= 0.0001
        ):
            self.restore()
            return

        size = self.button.iconSize()
        if not size.isValid() or size.isEmpty():
            return
        pixmap = (
            self._sequence_pixmap(size)
            if has_sequence
            else self._transformed_pixmap(size)
        )
        motion_icon = QIcon(pixmap)
        self.button.setIcon(motion_icon)
        self._motion_cache_key = int(motion_icon.cacheKey())

    def _sequence_pixmap(self, size: QSize) -> QPixmap:
        sequence = self.policy.sequence
        if sequence is None:
            return QPixmap()
        dpr = max(1.0, float(self.button.devicePixelRatioF()))
        physical = QSize(
            max(1, round(size.width() * dpr)),
            max(1, round(size.height() * dpr)),
        )
        pixmap = QPixmap(physical)
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.GlobalColor.transparent)

        palette = QPalette(self.button.palette())
        if self.policy.surface == "timeline":
            palette.setColor(QPalette.ColorRole.Button, QColor("#111827"))
            palette.setColor(QPalette.ColorRole.ButtonText, QColor("#f8fafc"))
        mode = QIcon.Mode.Active if self.button.underMouse() else QIcon.Mode.Normal
        ink, accent = artwork.colors(palette, mode, self.policy.semantic)
        svg = sequence_svg_bytes(
            self.policy.glyph,
            ink,
            accent,
            min(size.width(), size.height()),
            self._sequence_time,
            clicked=self._sequence_clicked,
        )
        renderer = QSvgRenderer(QByteArray(svg))
        painter = QPainter(pixmap)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            renderer.render(
                painter,
                QRectF(0.0, 0.0, float(size.width()), float(size.height())),
            )
        finally:
            painter.end()
        return pixmap

    def _transformed_pixmap(self, size: QSize) -> QPixmap:
        dpr = max(1.0, float(self.button.devicePixelRatioF()))
        physical = QSize(
            max(1, round(size.width() * dpr)),
            max(1, round(size.height() * dpr)),
        )
        pixmap = QPixmap(physical)
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.GlobalColor.transparent)

        spec = self.policy.transform
        if spec is None:
            return pixmap
        h = self._hover_progress
        p = self._press_progress
        hover_scale = 1.0 + (spec.hover_scale - 1.0) * h
        scale = hover_scale + (spec.press_scale - hover_scale) * p
        hover_rotation = spec.hover_rotation * h
        rotation = hover_rotation + (spec.press_rotation - hover_rotation) * p
        hover_dx = spec.hover_dx * h
        dx = hover_dx + (spec.press_dx - hover_dx) * p
        hover_dy = spec.hover_dy * h
        dy = hover_dy + (spec.press_dy - hover_dy) * p

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        cx = size.width() / 2.0
        cy = size.height() / 2.0
        painter.translate(cx + dx, cy + dy)
        painter.rotate(rotation)
        painter.scale(scale, scale)
        painter.translate(-cx, -cy)
        mode = QIcon.Mode.Active if h > 0.0 else QIcon.Mode.Normal
        state = QIcon.State.On if self.button.isChecked() else QIcon.State.Off
        self.base_icon.paint(
            painter,
            QRect(0, 0, size.width(), size.height()),
            Qt.AlignmentFlag.AlignCenter,
            mode,
            state,
        )
        painter.end()
        return pixmap


class _ListItemIconMotion(QObject):
    """Animate one QListWidgetItem without changing row geometry or selection."""

    def __init__(
        self,
        list_widget: QListWidget,
        item: QListWidgetItem,
        base_icon: QIcon,
        policy: _RegisteredIconMotion,
    ) -> None:
        super().__init__(list_widget)
        self.list_widget = list_widget
        self.item = item
        self.base_icon = QIcon(base_icon)
        self.policy = policy
        self._hover_progress = 0.0
        self._press_progress = 0.0
        self._sequence_time = 0.0
        self._sequence_clicked = False
        self._hovered = False
        self._motion_cache_key: int | None = None

        self._hover_animation = QPropertyAnimation(self, b"hoverProgress", self)
        self._hover_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._press_animation = QPropertyAnimation(self, b"pressProgress", self)
        self._press_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._sequence_animation = QPropertyAnimation(self, b"sequenceTime", self)
        self._sequence_animation.setEasingCurve(QEasingCurve.Type.Linear)
        self._sequence_animation.finished.connect(self._finish_sequence)

    def sync_external_icon(self) -> bool:
        current = self.item.icon()
        key = int(current.cacheKey())
        if key in {int(self.base_icon.cacheKey()), self._motion_cache_key}:
            return True
        policy = _registered_policy(current)
        if policy is None:
            self._hover_animation.stop()
            self._press_animation.stop()
            self._sequence_animation.stop()
            self._motion_cache_key = None
            return False
        self.policy = policy
        self.base_icon = QIcon(current)
        self._motion_cache_key = None
        return True

    def set_hovered(self, hovered: bool) -> None:
        self._hovered = bool(hovered)
        if self.policy.sequence is not None:
            if hovered:
                self._play_sequence(clicked=False)
            elif not self._sequence_clicked:
                self._reset_sequence()
            return
        spec = self.policy.transform
        if spec is None:
            return
        _ButtonIconMotion._start_animation(
            self._hover_animation,
            self._hover_progress,
            1.0 if hovered else 0.0,
            spec.hover_ms if hovered else spec.leave_ms,
        )

    def set_pressed(self, pressed: bool) -> None:
        if self.policy.sequence is not None:
            if pressed:
                self._play_sequence(clicked=True)
            return
        spec = self.policy.transform
        if spec is None:
            return
        _ButtonIconMotion._start_animation(
            self._press_animation,
            self._press_progress,
            1.0 if pressed else 0.0,
            spec.press_ms if pressed else spec.release_ms,
        )

    def stop_and_restore(self) -> None:
        self._hover_animation.stop()
        self._press_animation.stop()
        self._sequence_animation.stop()
        self._hover_progress = 0.0
        self._press_progress = 0.0
        self._sequence_time = 0.0
        self._sequence_clicked = False
        self._hovered = False
        self.restore()

    def _play_sequence(self, *, clicked: bool) -> None:
        spec = self.policy.sequence
        if spec is None:
            return
        self._hover_animation.stop()
        self._press_animation.stop()
        self._sequence_animation.stop()
        self._sequence_clicked = clicked
        self._sequence_time = 0.0
        duration = spec.duration_for(clicked)
        self._sequence_animation.setDuration(duration)
        self._sequence_animation.setStartValue(0.0)
        self._sequence_animation.setEndValue(float(duration))
        self._sequence_animation.start()

    def _reset_sequence(self) -> None:
        self._sequence_animation.stop()
        self._sequence_time = 0.0
        self._sequence_clicked = False
        self.restore()

    def _finish_sequence(self) -> None:
        self._sequence_time = 0.0
        self._sequence_clicked = False
        self.restore()

    def _get_hover_progress(self) -> float:
        return self._hover_progress

    def _set_hover_progress(self, value: float) -> None:
        self._hover_progress = float(value)
        self._render()

    hoverProgress = Property(float, _get_hover_progress, _set_hover_progress)

    def _get_press_progress(self) -> float:
        return self._press_progress

    def _set_press_progress(self, value: float) -> None:
        self._press_progress = float(value)
        self._render()

    pressProgress = Property(float, _get_press_progress, _set_press_progress)

    def _get_sequence_time(self) -> float:
        return self._sequence_time

    def _set_sequence_time(self, value: float) -> None:
        spec = self.policy.sequence
        if spec is None:
            self._sequence_time = 0.0
            return
        self._sequence_time = max(0.0, min(float(spec.duration_ms), float(value)))
        self._render()

    sequenceTime = Property(float, _get_sequence_time, _set_sequence_time)

    def restore(self) -> None:
        if self.item.icon().cacheKey() != self.base_icon.cacheKey():
            self.item.setIcon(self.base_icon)
        self._motion_cache_key = None

    def _item_enabled(self) -> bool:
        return bool(self.item.flags() & Qt.ItemFlag.ItemIsEnabled)

    def _render(self) -> None:
        if not self.sync_external_icon():
            return
        if not self.list_widget.isEnabled() or not self._item_enabled():
            self.restore()
            return
        has_sequence = self.policy.sequence is not None
        if has_sequence and self._sequence_time <= 0.0001:
            self.restore()
            return
        if (
            not has_sequence
            and self._hover_progress <= 0.0001
            and self._press_progress <= 0.0001
        ):
            self.restore()
            return

        size = self.list_widget.iconSize()
        if not size.isValid() or size.isEmpty():
            return
        pixmap = (
            self._sequence_pixmap(size)
            if has_sequence
            else self._transformed_pixmap(size)
        )
        motion_icon = QIcon(pixmap)
        self.item.setIcon(motion_icon)
        self._motion_cache_key = int(motion_icon.cacheKey())

    def _sequence_pixmap(self, size: QSize) -> QPixmap:
        sequence = self.policy.sequence
        if sequence is None:
            return QPixmap()
        dpr = max(1.0, float(self.list_widget.devicePixelRatioF()))
        physical = QSize(
            max(1, round(size.width() * dpr)),
            max(1, round(size.height() * dpr)),
        )
        pixmap = QPixmap(physical)
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.GlobalColor.transparent)

        palette = QPalette(self.list_widget.palette())
        mode = QIcon.Mode.Active if self._hovered else QIcon.Mode.Normal
        ink, accent = artwork.colors(palette, mode, self.policy.semantic)
        svg = sequence_svg_bytes(
            self.policy.glyph,
            ink,
            accent,
            min(size.width(), size.height()),
            self._sequence_time,
            clicked=self._sequence_clicked,
        )
        renderer = QSvgRenderer(QByteArray(svg))
        painter = QPainter(pixmap)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            renderer.render(
                painter,
                QRectF(0.0, 0.0, float(size.width()), float(size.height())),
            )
        finally:
            painter.end()
        return pixmap

    def _transformed_pixmap(self, size: QSize) -> QPixmap:
        dpr = max(1.0, float(self.list_widget.devicePixelRatioF()))
        physical = QSize(
            max(1, round(size.width() * dpr)),
            max(1, round(size.height() * dpr)),
        )
        pixmap = QPixmap(physical)
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.GlobalColor.transparent)
        spec = self.policy.transform
        if spec is None:
            return pixmap

        h = self._hover_progress
        p = self._press_progress
        hover_scale = 1.0 + (spec.hover_scale - 1.0) * h
        scale = hover_scale + (spec.press_scale - hover_scale) * p
        hover_rotation = spec.hover_rotation * h
        rotation = hover_rotation + (spec.press_rotation - hover_rotation) * p
        hover_dx = spec.hover_dx * h
        dx = hover_dx + (spec.press_dx - hover_dx) * p
        hover_dy = spec.hover_dy * h
        dy = hover_dy + (spec.press_dy - hover_dy) * p

        painter = QPainter(pixmap)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            cx = size.width() / 2.0
            cy = size.height() / 2.0
            painter.translate(cx + dx, cy + dy)
            painter.rotate(rotation)
            painter.scale(scale, scale)
            painter.translate(-cx, -cy)
            self.base_icon.paint(
                painter,
                QRect(0, 0, size.width(), size.height()),
                Qt.AlignmentFlag.AlignCenter,
                QIcon.Mode.Active if h > 0.0 else QIcon.Mode.Normal,
                QIcon.State.Off,
            )
        finally:
            painter.end()
        return pixmap


class _ListWidgetIconMotionFilter(QObject):
    """Local pointer filter for one list viewport; it never observes spin boxes."""

    def __init__(self, list_widget: QListWidget) -> None:
        super().__init__(list_widget)
        self.list_widget = list_widget
        self.viewport = list_widget.viewport()
        self._controllers: dict[int, _ListItemIconMotion] = {}
        self._hovered_item: QListWidgetItem | None = None
        self._pressed_item: QListWidgetItem | None = None
        self.viewport.setMouseTracking(True)
        self.viewport.installEventFilter(self)

    def _motion_enabled(self) -> bool:
        if not self.list_widget.isEnabled():
            return False
        return bool(
            self.list_widget.style().styleHint(
                QStyle.StyleHint.SH_Widget_Animate,
                None,
                self.list_widget,
            )
        )

    @staticmethod
    def _item_enabled(item: QListWidgetItem | None) -> bool:
        return item is not None and bool(item.flags() & Qt.ItemFlag.ItemIsEnabled)

    def _controller(self, item: QListWidgetItem | None) -> _ListItemIconMotion | None:
        if not self._item_enabled(item):
            return None
        assert item is not None
        key = id(item)
        controller = self._controllers.get(key)
        if controller is not None:
            if controller.sync_external_icon():
                return controller
            self._controllers.pop(key, None)
            controller.deleteLater()
        icon = item.icon()
        policy = _registered_policy(icon)
        if policy is None:
            return None
        controller = _ListItemIconMotion(self.list_widget, item, icon, policy)
        self._controllers[key] = controller
        return controller

    def _set_hover_item(self, item: QListWidgetItem | None) -> None:
        if item is self._hovered_item:
            return
        previous = self._controller(self._hovered_item)
        if previous is not None:
            previous.set_hovered(False)
        self._hovered_item = item if self._item_enabled(item) else None
        current = self._controller(self._hovered_item)
        if current is not None:
            current.set_hovered(True)

    def _stop_all(self) -> None:
        for controller in tuple(self._controllers.values()):
            controller.stop_and_restore()
        self._hovered_item = None
        self._pressed_item = None

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is not self.viewport:
            return False
        event_type = event.type()
        if event_type not in {
            QEvent.Type.MouseMove,
            QEvent.Type.Leave,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
        }:
            return False
        if not self._motion_enabled():
            self._stop_all()
            return False

        if event_type == QEvent.Type.Leave:
            if self._pressed_item is not None:
                pressed = self._controller(self._pressed_item)
                if pressed is not None:
                    pressed.set_pressed(False)
            self._pressed_item = None
            self._set_hover_item(None)
            return False

        item = self.list_widget.itemAt(event.position().toPoint())
        self._set_hover_item(item)
        if event_type == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.LeftButton:
                self._pressed_item = item if self._item_enabled(item) else None
                controller = self._controller(self._pressed_item)
                if controller is not None:
                    controller.set_pressed(True)
        elif event_type == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton:
                controller = self._controller(self._pressed_item)
                if controller is not None:
                    controller.set_pressed(False)
                self._pressed_item = None
        return False


def install_list_widget_icon_motion(list_widget: QListWidget) -> QObject:
    """Enable icon motion for one QListWidget without widening the global filter."""

    attr = "_screph_icon_motion_filter"
    installed = getattr(list_widget, attr, None)
    if isinstance(installed, _ListWidgetIconMotionFilter):
        return installed
    motion_filter = _ListWidgetIconMotionFilter(list_widget)
    setattr(list_widget, attr, motion_filter)
    return motion_filter


class _IconMotionManager(QObject):
    def __init__(self, app: QApplication) -> None:
        super().__init__(app)
        self._controllers: dict[int, _ButtonIconMotion] = {}
        self._watched_button_ids: set[int] = set()

    def _watch_button_destruction(self, button: QAbstractButton, key: int) -> None:
        if key in self._watched_button_ids:
            return
        self._watched_button_ids.add(key)
        manager_ref = ref(self)

        def forget_button(_destroyed=None):
            manager = manager_ref()
            if manager is not None:
                manager._controllers.pop(key, None)
                manager._watched_button_ids.discard(key)

        button.destroyed.connect(forget_button)

    def _motion_enabled(self, button: QAbstractButton) -> bool:
        if not button.isEnabled():
            return False
        return bool(
            button.style().styleHint(
                QStyle.StyleHint.SH_Widget_Animate,
                None,
                button,
            )
        )

    def _controller(self, button: QAbstractButton) -> _ButtonIconMotion | None:
        key = id(button)
        controller = self._controllers.get(key)
        if controller is not None:
            if controller.sync_external_icon():
                return controller
            self._controllers.pop(key, None)
            controller.deleteLater()

        policy = _registered_policy(button.icon())
        if policy is None:
            return None
        controller = _ButtonIconMotion(button, button.icon(), policy)
        self._watch_button_destruction(button, key)
        self._controllers[key] = controller
        return controller

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if not isinstance(event, QEvent) or not isinstance(watched, QObject):
            return False
        if not isinstance(watched, QAbstractButton):
            return False

        event_type = event.type()
        if event_type in {
            QEvent.Type.EnabledChange,
            QEvent.Type.Hide,
        }:
            controller = self._controllers.get(id(watched))
            if controller is not None and not self._motion_enabled(watched):
                controller.stop_and_restore()
            return False

        if event_type not in {
            QEvent.Type.Enter,
            QEvent.Type.Leave,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
            QEvent.Type.KeyPress,
            QEvent.Type.KeyRelease,
        }:
            return False

        controller = self._controller(watched)
        if controller is None:
            return False
        if not self._motion_enabled(watched):
            controller.stop_and_restore()
            return False

        if event_type == QEvent.Type.Enter:
            controller.set_hovered(True)
        elif event_type == QEvent.Type.Leave:
            controller.set_pressed(False)
            controller.set_hovered(False)
        elif event_type == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.LeftButton:
                controller.set_pressed(True)
        elif event_type == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton:
                controller.set_pressed(False)
        elif event_type == QEvent.Type.KeyPress:
            if event.key() in {
                Qt.Key.Key_Space,
                Qt.Key.Key_Return,
                Qt.Key.Key_Enter,
            }:
                controller.set_pressed(True)
        elif event_type == QEvent.Type.KeyRelease:
            if event.key() in {
                Qt.Key.Key_Space,
                Qt.Key.Key_Return,
                Qt.Key.Key_Enter,
            }:
                controller.set_pressed(False)
        return False


__all__ = [
    "IconMotionSpec",
    "ensure_icon_motion_installed",
    "install_list_widget_icon_motion",
    "motion_spec_for_source",
    "register_icon_motion",
]
