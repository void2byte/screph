#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Runtime mode configuration helpers for Screph."""

from __future__ import annotations

import os
from pathlib import Path
from typing import MutableMapping

from utils.runtime_detection import is_packaged_runtime


_DEV_ENV = {
    "SCREPH_MODE": "development",
    "SCREPH_API_BASE_URL": "https://127.0.0.1:8000",
    "SCREPH_AUTH_CALLBACK_PORT": "8765",
    "SCREPH_USE_HTTPS": "true",
    "SCREPH_LOG_LEVEL": "DEBUG",
    "SCREPH_DEBUG": "true",
    "DJANGO_LOCAL_DEV": "1",
    "DJANGO_SETTINGS_MODULE": "backend.settings",
    "DEBUG": "True",
    "SCREPH_SENTRY_DSN": "",
    "SCREPH_AUTO_UPDATE": "false",
    "SCREPH_TELEMETRY": "false",
    "SCREPH_CACHE_ENABLED": "false",
}

_PROD_ENV = {
    "SCREPH_MODE": "production",
    "SCREPH_API_BASE_URL": "https://screph.com",
    "SCREPH_AUTH_CALLBACK_PORT": "8765",
    "SCREPH_USE_HTTPS": "true",
    "SCREPH_LOG_LEVEL": "WARNING",
    "SCREPH_DEBUG": "false",
    "DJANGO_LOCAL_DEV": "0",
    "DJANGO_SETTINGS_MODULE": "backend.settings",
    "DEBUG": "False",
    "SCREPH_SENTRY_DSN": "",
    "SCREPH_AUTO_UPDATE": "true",
    "SCREPH_TELEMETRY": "true",
    "SCREPH_CACHE_ENABLED": "true",
}


def get_environment_defaults(mode: str) -> dict[str, str]:
    """Return an owned copy of the same defaults used by startup."""
    if mode == "dev":
        return dict(_DEV_ENV)
    if mode == "prod":
        return dict(_PROD_ENV)
    raise ValueError(f"Unsupported mode: {mode}")


def has_backend_checkout(project_root: Path | None = None) -> bool:
    """Tell whether the site backend can be developed next to this source tree.

    A checkout with the backend has the ``WebSite`` submodule folder, even when
    it is empty. The published source code has none, so nothing can answer on
    the local development address there.
    """
    root = project_root or Path(__file__).resolve().parent.parent
    if (root / "WebSite").is_dir():
        return True
    from utils.dev_server_launcher import get_dev_server_start_script

    return get_dev_server_start_script(root).is_file()


def get_default_mode_for_runtime(
    *,
    frozen: bool | None = None,
    compiled: bool | None = None,
    backend_checkout: bool | None = None,
) -> str:
    packaged = is_packaged_runtime(
        frozen=frozen,
        compiled=compiled,
        module_globals=globals(),
    )
    if packaged:
        return "prod"
    if backend_checkout is None:
        backend_checkout = has_backend_checkout()
    return "dev" if backend_checkout else "prod"


def setup_environment_mode(
    mode: str,
    start_server: bool = True,
    environ: MutableMapping[str, str] | None = None,
) -> None:
    env = os.environ if environ is None else environ

    if mode == "dev":
        env.update(get_environment_defaults(mode))
        print("Starting in DEVELOPMENT mode (localhost HTTPS)")
        print("   API URL: https://127.0.0.1:8000")
        if start_server:
            print("   The development server is starting in a separate process...")
        return

    if mode == "prod":
        defaults = get_environment_defaults(mode)
        # An explicit opt-out survives production startup defaults. Source and
        # development runs remain telemetry-free regardless of this preference.
        telemetry = str(env.get("SCREPH_TELEMETRY", "")).strip().lower()
        if telemetry in {"false", "0", "no", "off"}:
            defaults["SCREPH_TELEMETRY"] = "false"
        env.update(defaults)
        print("Starting in PRODUCTION mode (screph.com)")
        print("   API URL: https://screph.com")
        return

    raise ValueError(f"Unsupported mode: {mode}")
