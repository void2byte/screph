#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Runtime mode configuration helpers for Screph."""

from __future__ import annotations

import os
import sys
from typing import MutableMapping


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


def get_default_mode_for_runtime(*, frozen: bool | None = None) -> str:
    if frozen is None:
        frozen = getattr(sys, "frozen", False)
    return "prod" if frozen else "dev"


def setup_environment_mode(
    mode: str,
    start_server: bool = True,
    environ: MutableMapping[str, str] | None = None,
) -> None:
    env = os.environ if environ is None else environ

    if mode == "dev":
        env.update(_DEV_ENV)
        print("Запуск в РАЗРАБОТКА режиме (localhost HTTPS)")
        print("   API URL: https://127.0.0.1:8000")
        if start_server:
            print("   Сервер разработки запускается в отдельном процессе...")
        return

    if mode == "prod":
        env.update(_PROD_ENV)
        print("Запуск в ПРОДАКШЕН режиме (screph.com)")
        print("   API URL: https://screph.com")
        return

    raise ValueError(f"Unsupported mode: {mode}")
