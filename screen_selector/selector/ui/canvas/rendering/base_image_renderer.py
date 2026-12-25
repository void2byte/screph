"""Base-image render pass with explicit interpolation policy."""

from __future__ import annotations

from PySide6.QtGui import QPainter, QPixmap

VALID_INTERPOLATION_POLICIES = {"auto", "nearest", "smooth"}


def resolve_interpolation(policy: str, scale: float) -> str:
    normalized = str(policy or "auto").strip().lower()
    if normalized not in VALID_INTERPOLATION_POLICIES:
        raise ValueError(f"Unsupported image interpolation policy: {policy!r}")
    if normalized == "auto":
        return "nearest" if float(scale) >= 1.0 else "smooth"
    return normalized


class BaseImageRenderer:
    def draw(
        self,
        painter: QPainter,
        pixmap: QPixmap,
        *,
        scale: float,
        interpolation_policy: str,
    ) -> str:
        resolved = resolve_interpolation(interpolation_policy, scale)
        painter.setRenderHint(
            QPainter.RenderHint.SmoothPixmapTransform,
            resolved == "smooth",
        )
        painter.drawPixmap(0, 0, pixmap)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        return resolved
