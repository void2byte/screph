"""Opt-in rollout gate for the preview CV Task Catalog surface."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from typing import Any


TASK_CATALOG_FEATURE_FLAG = "SCREPH_CV_TASK_CATALOG_ENABLED"
_FALSE_VALUES = frozenset({"0", "false", "off", "no"})


def is_task_catalog_enabled(
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Keep the preview catalog out of the default CV-panel startup path."""

    source = os.environ if environ is None else environ
    raw = str(source.get(TASK_CATALOG_FEATURE_FLAG, "0") or "0")
    return raw.strip().lower() not in _FALSE_VALUES


def install_task_catalog_surface_if_enabled(
    panel: Any,
    *,
    environ: Mapping[str, str] | None = None,
    installer: Callable[[Any], Any] | None = None,
) -> bool:
    """Install lazily so the disabled path does not import catalog UI code."""

    if not is_task_catalog_enabled(environ):
        return False
    if installer is None:
        from screen_selector.cv.task_catalog.ui import (
            install_task_catalog_surface,
        )

        installer = install_task_catalog_surface
    installer(panel)
    return True


__all__ = [
    "TASK_CATALOG_FEATURE_FLAG",
    "install_task_catalog_surface_if_enabled",
    "is_task_catalog_enabled",
]
