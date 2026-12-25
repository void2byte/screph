"""A frozen desktop and what can be cut from it: a region, a window or a screen.

The still is taken once, in physical pixels of the virtual desktop, the same
pixels Capture records. Everything the user or an agent picks afterwards is a
rectangle of that still, so a snip has the scale of every other Screph frame
whatever the display scaling of the monitor is. Qt logical coordinates are
only the overlay's own: they are mapped per screen here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
import os
import time

from PySide6.QtCore import QPointF, QRect, QRectF
from PySide6.QtGui import QGuiApplication, QImage, QPixmap

from screph_process.platform_support import current_platform

from screph_capture.contracts import CaptureTargetUnavailableError, PhysicalRect

logger = logging.getLogger(__name__)

SNIP_REGION, SNIP_WINDOW, SNIP_SCREEN = "region", "window", "screen"
SNIP_MODES = (SNIP_REGION, SNIP_WINDOW, SNIP_SCREEN)
MINIMUM_REGION_SIDE = 4  # physical pixels; a smaller drag is a click


@dataclass(frozen=True)
class SnipScreen:
    name: str
    logical: QRect  # Qt geometry of the screen
    physical: PhysicalRect  # the same screen in native pixels
    primary: bool = False
    device_name: str = ""  # the native monitor, when the system names one

    @property
    def scale(self) -> tuple[float, float]:
        return (self.physical.width / max(1, self.logical.width()),
                self.physical.height / max(1, self.logical.height()))

    def to_physical(self, x: float, y: float) -> tuple[int, int]:
        sx, sy = self.scale
        return (self.physical.left + int(round((x - self.logical.x()) * sx)),
                self.physical.top + int(round((y - self.logical.y()) * sy)))

    def to_logical(self, rect: PhysicalRect) -> QRectF:
        sx, sy = self.scale
        return QRectF(self.logical.x() + (rect.left - self.physical.left) / sx,
                      self.logical.y() + (rect.top - self.physical.top) / sy,
                      rect.width / sx, rect.height / sy)


@dataclass(frozen=True)
class SnipWindow:
    native_id: int
    title: str
    process_id: int
    rect: PhysicalRect
    class_name: str = ""


@dataclass(frozen=True)
class SnipSelection:
    mode: str
    rect: PhysicalRect
    screen_name: str = ""
    window: SnipWindow | None = None


class SnipTargetError(ValueError):
    """An explicit snip target that the desktop does not have."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def rect_dict(rect: PhysicalRect) -> dict:
    return {"x": rect.left, "y": rect.top, "w": rect.width, "h": rect.height}


def intersect(first: PhysicalRect, second: PhysicalRect) -> PhysicalRect | None:
    left, top = max(first.left, second.left), max(first.top, second.top)
    right = min(first.left + first.width, second.left + second.width)
    bottom = min(first.top + first.height, second.top + second.height)
    if right <= left or bottom <= top:
        return None
    return PhysicalRect(left, top, right - left, bottom - top)


def bounding_rect(rects) -> PhysicalRect:
    rects = list(rects)
    if not rects:
        raise CaptureTargetUnavailableError("No screen is available for a snip")
    left, top = min(rect.left for rect in rects), min(rect.top for rect in rects)
    right = max(rect.left + rect.width for rect in rects)
    bottom = max(rect.top + rect.height for rect in rects)
    return PhysicalRect(left, top, right - left, bottom - top)


def desktop_screens(*, qt_screens=None, monitors=None) -> tuple[SnipScreen, ...]:
    """Every Qt screen with its native pixel rectangle.

    The native monitor gives the exact rectangle. Qt may name a screen by its
    device or by its model, so a monitor is matched by device name first and
    by the origin of the screen otherwise. Without a monitor the rectangle
    follows from the Qt geometry and pixel ratio.
    """
    screens = list(qt_screens if qt_screens is not None else QGuiApplication.screens())
    if monitors is None:
        try:
            from screph_capture import desktop_targets
            monitors = desktop_targets.enumerate_monitors()
        except Exception:  # the Qt geometry still describes every screen
            logger.info("Native monitors are unavailable for a snip", exc_info=True)
            monitors = ()
    native = {str(monitor.device_name): monitor for monitor in monitors}
    by_origin = {(monitor.rect.left, monitor.rect.top): monitor for monitor in monitors}
    primary = QGuiApplication.primaryScreen() if qt_screens is None else None
    result = []
    for screen in screens:
        geometry = QRect(screen.geometry())
        monitor = native.get(str(screen.name())) or by_origin.get((geometry.x(), geometry.y()))
        if monitor is not None:
            physical = monitor.rect
        else:
            ratio = float(screen.devicePixelRatio() or 1.0)
            physical = PhysicalRect(geometry.x(), geometry.y(),
                                    max(1, int(round(geometry.width() * ratio))),
                                    max(1, int(round(geometry.height() * ratio))))
        result.append(SnipScreen(str(screen.name()), geometry, physical,
                                 bool(getattr(monitor, "primary", screen is primary)),
                                 str(getattr(monitor, "device_name", "") or "")))
    return tuple(result)


def desktop_windows(*, exclude_process_id: int | None = None) -> tuple[SnipWindow, ...]:
    """Visible top-level windows, topmost first, in native pixels.

    Minimized, cloaked and Screph's own windows are left out: they are not on
    the still. Platforms without a z-ordered enumeration return no windows.
    """
    if current_platform() != "windows":
        return ()
    from screph_capture import win32_targets
    exclude = os.getpid() if exclude_process_id is None else exclude_process_id
    result = []
    for info in win32_targets.enumerate_top_level_windows(exclude_process_id=exclude, z_order=True):
        try:
            if info.minimized or win32_targets.is_window_cloaked(info.hwnd):
                continue
            rect = win32_targets.get_window_capture_rect(info.hwnd)
        except (CaptureTargetUnavailableError, OSError):
            continue
        result.append(SnipWindow(int(info.hwnd), str(info.title), int(info.process_id), rect,
                                 str(info.class_name)))
    return tuple(result)


class DesktopTargets:
    """What can be picked on a desktop given by ``rect``, ``screens`` and ``windows``.

    The same rules serve the live layout (a preview of an agent's target) and
    the frozen still (the pick itself), so both name the same rectangle.
    """

    rect: PhysicalRect
    screens: tuple[SnipScreen, ...]
    windows: tuple[SnipWindow, ...]

    def screen(self, name: str) -> SnipScreen | None:
        """A screen by its Qt name or by the device name of its monitor."""
        return next((screen for screen in self.screens if name in {screen.name, screen.device_name}), None)

    def primary_screen(self) -> SnipScreen:
        return next((screen for screen in self.screens if screen.primary), self.screens[0])

    def find_window(self, *, window_id: int | None = None, title: str = "") -> SnipWindow | None:
        """The window with this native id, or the topmost one with exactly this title."""
        if window_id is not None:
            return next((window for window in self.windows if window.native_id == int(window_id)), None)
        return next((window for window in self.windows if title and window.title == title), None)

    def select_target(self, target: dict) -> SnipSelection:
        """A target named in data: ``{"kind": "region"|"window"|"screen", ...}``.

        Rectangles are native desktop pixels. Raises ``SnipTargetError`` when
        the desktop has no such window or screen, or nothing of it is visible.
        """
        kind = target.get("kind")
        if kind == SNIP_REGION:
            rect = target.get("rect") or {}
            try:
                wanted = PhysicalRect(int(rect["x"]), int(rect["y"]), int(rect["w"]), int(rect["h"]))
            except (KeyError, TypeError, ValueError) as error:
                raise SnipTargetError("target_invalid", "A region needs rect {x, y, w, h}") from error
            selection = self.select_rect(wanted) if wanted.width > 0 and wanted.height > 0 else None
            if selection is None:
                raise SnipTargetError("target_outside_desktop", "The region is outside the desktop")
            return selection
        if kind == SNIP_WINDOW:
            window = self.find_window(window_id=target.get("window_id"), title=str(target.get("title") or ""))
            if window is None:
                raise SnipTargetError("target_window_missing", "No visible window matches the target")
            selection = self.select_window(window)
            if selection is None:
                raise SnipTargetError("target_outside_desktop", "The window is outside the desktop")
            return selection
        if kind == SNIP_SCREEN:
            name = str(target.get("screen") or "")
            screen = self.screen(name) if name else self.primary_screen()
            if screen is None:
                raise SnipTargetError("target_screen_missing", "No screen has this name")
            return self.select_screen(screen)
        raise SnipTargetError("target_invalid", "The target kind is region, window or screen")

    def describe(self) -> dict:
        """Screens and windows in native pixels, topmost window first."""
        return {
            "desktop": rect_dict(self.rect),
            "screens": [{"name": screen.name, "device_name": screen.device_name, "primary": screen.primary,
                         "rect": rect_dict(screen.physical), "scale": round(max(screen.scale), 4)}
                        for screen in self.screens],
            "windows": [{"window_id": window.native_id, "title": window.title,
                         "class_name": window.class_name, "process_id": window.process_id,
                         "rect": rect_dict(window.rect),
                         "visible_rect": rect_dict(visible)}
                        for window in self.windows
                        if (visible := intersect(window.rect, self.rect)) is not None],
        }

    def window_at(self, x: int, y: int) -> SnipWindow | None:
        for window in self.windows:
            rect = window.rect
            if rect.left <= x < rect.left + rect.width and rect.top <= y < rect.top + rect.height:
                return window if intersect(rect, self.rect) is not None else None
        return None

    def select_region(self, screen: SnipScreen, first: QPointF, second: QPointF) -> SnipSelection | None:
        """A dragged rectangle in the screen's Qt coordinates; ``None`` for a mere click."""
        left, top = screen.to_physical(min(first.x(), second.x()), min(first.y(), second.y()))
        right, bottom = screen.to_physical(max(first.x(), second.x()), max(first.y(), second.y()))
        if right - left < MINIMUM_REGION_SIDE or bottom - top < MINIMUM_REGION_SIDE:
            return None
        rect = intersect(PhysicalRect(left, top, right - left, bottom - top), screen.physical)
        return None if rect is None else SnipSelection(SNIP_REGION, rect, screen.name)

    def select_window(self, window: SnipWindow) -> SnipSelection | None:
        rect = intersect(window.rect, self.rect)
        return None if rect is None else SnipSelection(SNIP_WINDOW, rect, window=window)

    def select_screen(self, screen: SnipScreen) -> SnipSelection:
        return SnipSelection(SNIP_SCREEN, screen.physical, screen.name)

    def select_rect(self, rect: PhysicalRect) -> SnipSelection | None:
        """An explicit rectangle in native desktop pixels, as an agent names it."""
        visible = intersect(rect, self.rect)
        return None if visible is None else SnipSelection(SNIP_REGION, visible)


@dataclass
class FrozenDesktop(DesktopTargets):
    """One still of the whole desktop and the targets that were on it."""

    image: QImage
    rect: PhysicalRect
    screens: tuple[SnipScreen, ...]
    windows: tuple[SnipWindow, ...] = ()
    captured_at_ns: int = field(default_factory=time.time_ns)

    def __post_init__(self) -> None:
        if self.image.isNull() or (self.image.width(), self.image.height()) != (self.rect.width, self.rect.height):
            raise CaptureTargetUnavailableError("The desktop still does not match its rectangle")

    def screen_pixmap(self, screen: SnipScreen) -> QPixmap:
        """The screen's part of the still, sized to cover its Qt geometry exactly."""
        pixmap = QPixmap.fromImage(self.crop(screen.physical))
        pixmap.setDevicePixelRatio(max(screen.scale))
        return pixmap

    def crop(self, rect: PhysicalRect) -> QImage:
        visible = intersect(rect, self.rect)
        if visible is None:
            raise CaptureTargetUnavailableError("The chosen area is outside the desktop")
        return self.image.copy(visible.left - self.rect.left, visible.top - self.rect.top,
                               visible.width, visible.height)

    def capture_context(self, selection: SnipSelection) -> dict:
        """Capture metadata of the snip, in the shape of other Screph screenshots."""
        rect = selection.rect
        target = {"kind": "monitor" if selection.mode == SNIP_SCREEN else "region",
                  "coordinate_space": "screen_physical_px",
                  "rect": {"x": rect.left, "y": rect.top, "w": rect.width, "h": rect.height}}
        screen = self.screen(selection.screen_name) if selection.screen_name else None
        if screen is not None:
            target["monitor_device_name"] = screen.device_name or screen.name
        if selection.window is not None:
            target["window"] = {"title": selection.window.title,
                                "class_name": selection.window.class_name,
                                "process_id": selection.window.process_id}
        return {"capture_provenance": "selector_snip", "capture_scope_mode": "snip_" + selection.mode,
                "capture_origin": {"x": rect.left, "y": rect.top}, "device_pixel_ratio": 1.0,
                "raw_size_px": {"w": rect.width, "h": rect.height},
                "capture_target": target, "captured_at_ns": int(self.captured_at_ns)}


@dataclass(frozen=True)
class DesktopLayout(DesktopTargets):
    """The screens and windows of the desktop as they are now, without pixels."""

    rect: PhysicalRect
    screens: tuple[SnipScreen, ...]
    windows: tuple[SnipWindow, ...] = ()
