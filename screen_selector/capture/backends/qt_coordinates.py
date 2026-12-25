"""Convert Qt logical desktop geometry to physical capture pixels."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QPoint
from PySide6.QtGui import QGuiApplication
from screph_process.platform_support import current_platform

from screph_capture.contracts import CaptureTargetUnavailableError, PhysicalRect


def qt_logical_rect_to_physical(rect, *, screens=None) -> PhysicalRect:
    """Map a Qt logical QRect to a physical virtual-desktop bounding rectangle."""

    if rect is None:
        raise CaptureTargetUnavailableError(QCoreApplication.translate(
            "CaptureMessages",
            "Область захвата не установлена",
        ))
    if not all(hasattr(rect, name) for name in ("x", "y", "width", "height")):
        raise CaptureTargetUnavailableError(
            QCoreApplication.translate(
                "CaptureMessages",
                "Неподдерживаемый формат области захвата: {rect!r}",
            ).format(rect=rect)
        )

    width = int(rect.width())
    height = int(rect.height())
    if width <= 0 or height <= 0:
        raise CaptureTargetUnavailableError(
            QCoreApplication.translate(
                "CaptureMessages",
                "Область захвата имеет неверный размер: {width}x{height}",
            ).format(width=width, height=height)
        )

    available_screens = list(screens if screens is not None else QGuiApplication.screens())
    if not available_screens:
        raise CaptureTargetUnavailableError(
            QCoreApplication.translate(
                "CaptureMessages",
                "Qt не сообщает ни одного экрана для преобразования координат",
            )
        )
    if current_platform() == "linux" and any(float(screen.devicePixelRatio()) != 1.0 for screen in available_screens):
        raise CaptureTargetUnavailableError(
            QCoreApplication.translate(
                "CaptureCoordinates",
                "Захват области X11 с масштабированием Qt пока не поддерживается; выберите монитор целиком.",
            )
        )

    left = int(rect.x())
    top = int(rect.y())
    right = left + width
    bottom = top + height
    physical_corners = [
        _logical_point_to_physical(left, top, available_screens),
        _logical_point_to_physical(right, top, available_screens),
        _logical_point_to_physical(left, bottom, available_screens),
        _logical_point_to_physical(right, bottom, available_screens),
    ]
    physical_left = min(point[0] for point in physical_corners)
    physical_top = min(point[1] for point in physical_corners)
    physical_right = max(point[0] for point in physical_corners)
    physical_bottom = max(point[1] for point in physical_corners)
    return PhysicalRect(
        left=physical_left,
        top=physical_top,
        width=physical_right - physical_left,
        height=physical_bottom - physical_top,
    )


def _logical_point_to_physical(x: int, y: int, screens) -> tuple[int, int]:
    screen = _screen_for_point(x, y, screens)
    geometry = screen.geometry()
    dpr = float(screen.devicePixelRatio() or 1.0)
    if dpr <= 0:
        raise CaptureTargetUnavailableError(
            QCoreApplication.translate(
                "CaptureMessages",
                "Экран {name!r} сообщил неверный DPR={dpr}",
            ).format(name=screen.name(), dpr=dpr)
        )
    return (
        int(round(geometry.x() + (x - geometry.x()) * dpr)),
        int(round(geometry.y() + (y - geometry.y()) * dpr)),
    )


def _screen_for_point(x: int, y: int, screens):
    point = QPoint(x, y)
    for screen in screens:
        if screen.geometry().contains(point):
            return screen

    def distance_squared(screen) -> int:
        geometry = screen.geometry()
        nearest_x = min(max(x, geometry.left()), geometry.right())
        nearest_y = min(max(y, geometry.top()), geometry.bottom())
        return (x - nearest_x) ** 2 + (y - nearest_y) ** 2

    return min(screens, key=distance_squared)
