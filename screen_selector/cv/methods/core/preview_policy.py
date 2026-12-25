"""Whether CV methods render preview images for the current call.

The interactive panels show a preview with every result. A headless runtime
evaluation publishes detections, values and regions only, so drawing boxes on a
copy of the frame and converting it to a ``QImage`` on every call is wasted
work. Such a caller wraps its run in ``without_previews()``; methods ask
``previews_enabled()`` before rendering. The default keeps previews on.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

_PREVIEWS: ContextVar[bool] = ContextVar("screph_cv_previews", default=True)


def previews_enabled() -> bool:
    return _PREVIEWS.get()


@contextmanager
def without_previews():
    token = _PREVIEWS.set(False)
    try:
        yield
    finally:
        _PREVIEWS.reset(token)
