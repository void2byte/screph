from __future__ import annotations

import logging
from dataclasses import dataclass

from .qtwebengine import QtWebEngineDiagnostics, inspect_qtwebengine


@dataclass(frozen=True)
class MonacoQtWebEnginePreloadResult:
    requested: bool
    diagnostics: QtWebEngineDiagnostics


def preload_monaco_qtwebengine_if_requested(
    logger: logging.Logger | None = None,
) -> MonacoQtWebEnginePreloadResult:
    diagnostics = inspect_qtwebengine(import_if_needed=True)
    log = logger or logging.getLogger(__name__)
    if diagnostics.available:
        log.info("Preloaded QtWebEngine for Screph Code Monaco editor.")
    else:
        log.warning(
            "Failed to preload QtWebEngine for Screph Code Monaco editor: %s",
            diagnostics.error,
        )
    return MonacoQtWebEnginePreloadResult(
        requested=True,
        diagnostics=diagnostics,
    )
