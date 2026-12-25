"""Capture package public exports.

Keep UI imports lazy so settings schema registration can stay lightweight.
"""

__all__ = ["ScreenCaptureWidget"]


def __getattr__(name):
    if name == "ScreenCaptureWidget":
        from .widget import ScreenCaptureWidget

        return ScreenCaptureWidget
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
