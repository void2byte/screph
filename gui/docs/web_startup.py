"""Initialize the documentation web runtime before creating QApplication."""

from __future__ import annotations

import logging
import sys


_WEBENGINE_MODULES = (
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
)


def documentation_webengine_available() -> bool:
    """Inspect startup readiness without importing native modules late."""
    return all(sys.modules.get(name) is not None for name in _WEBENGINE_MODULES)


def preload_documentation_webengine(*, logger: logging.Logger | None = None) -> bool:
    """Load native bindings only; create no application, page, or renderer.

    A missing runtime leaves the offline documentation usable. Calls after
    application creation only inspect readiness, avoiding Qt's late-import path.
    """
    log = logger or logging.getLogger(__name__)
    try:
        from PySide6.QtCore import QCoreApplication, Qt

        if QCoreApplication.instance() is not None:
            ready = documentation_webengine_available()
            if not ready:
                log.warning("Documentation WebEngine was not initialized before QApplication")
            return ready
        QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        import PySide6.QtWebEngineCore  # noqa: F401
        import PySide6.QtWebEngineWidgets  # noqa: F401
        return True
    except Exception:
        log.warning("Cannot initialize documentation WebEngine; offline help remains available", exc_info=True)
        return False
