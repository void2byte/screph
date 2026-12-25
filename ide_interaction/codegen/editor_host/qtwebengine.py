from __future__ import annotations

import sys
from dataclasses import dataclass


QTWEBENGINE_MODULE = "PySide6.QtWebEngineWidgets"


@dataclass(frozen=True)
class QtWebEngineDiagnostics:
    available: bool
    module_name: str = QTWEBENGINE_MODULE
    error: str = ""


def inspect_qtwebengine(*, import_if_needed: bool = True) -> QtWebEngineDiagnostics:
    if not import_if_needed and QTWEBENGINE_MODULE not in sys.modules:
        return QtWebEngineDiagnostics(
            available=False,
            error="QtWebEngineWidgets is not preloaded; refusing late import.",
        )
    try:
        from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
    except Exception as exc:
        return QtWebEngineDiagnostics(
            available=False,
            error=f"{type(exc).__name__}: {exc}",
        )
    return QtWebEngineDiagnostics(available=True)


def qtwebengine_available(*, import_if_needed: bool = True) -> bool:
    return inspect_qtwebengine(import_if_needed=import_if_needed).available
