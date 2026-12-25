#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Utilities for working with Screph environment variables.
"""

import os
from typing import Optional

from utils.runtime_mode import get_default_mode_for_runtime, get_environment_defaults


def get_screph_mode() -> str:
    """
    Get the current operating mode of the application.

    Returns:
        str: 'development' or 'production'
    """
    mode = os.environ.get("SCREPH_MODE", "").strip().lower()
    if not mode:
        mode = get_environment_defaults(get_default_mode_for_runtime())["SCREPH_MODE"]
    if mode not in {"development", "production"}:
        raise ValueError(f"Unsupported SCREPH_MODE: {mode}")
    return mode


def _environment_value(key: str) -> str:
    mode = "prod" if is_production() else "dev"
    return os.environ.get(key, get_environment_defaults(mode)[key])


def is_production() -> bool:
    """
    Check whether the application runs in production.

    Returns:
        bool: True for production, False for development
    """
    return get_screph_mode() == "production"


def is_development() -> bool:
    """
    Check whether the application runs in development mode.

    Returns:
        bool: True for development, False for production
    """
    return get_screph_mode() == "development"


def get_api_base_url() -> str:
    """
    Get the base API URL.

    Returns:
        str: Server URL; the default matches the HTTPS startup mode.
    """
    return _environment_value("SCREPH_API_BASE_URL").strip().rstrip("/")


def get_auth_callback_port() -> int:
    """
    Get the port for the authentication callback server.

    Returns:
        int: Port number
    """
    port = int(_environment_value("SCREPH_AUTH_CALLBACK_PORT"))
    if not 1 <= port <= 65535:
        raise ValueError("SCREPH_AUTH_CALLBACK_PORT must be between 1 and 65535")
    return port


def use_https() -> bool:
    """
    Check whether HTTPS is used.

    Returns:
        bool: True for HTTPS, False for HTTP
    """
    return _environment_value("SCREPH_USE_HTTPS").strip().lower() == "true"


def is_debug_enabled() -> bool:
    """
    Check whether debug mode is enabled.

    Returns:
        bool: True if debugging is enabled
    """
    return _environment_value("SCREPH_DEBUG").strip().lower() == "true"


def get_log_level() -> str:
    """
    Get the logging level.

    Returns:
        str: Logging level (DEBUG, INFO, WARNING, ERROR)
    """
    return _environment_value("SCREPH_LOG_LEVEL")


def is_auto_update_enabled() -> bool:
    """
    Check whether auto-updates are enabled.

    Returns:
        bool: True if auto-updates are enabled
    """
    return _environment_value("SCREPH_AUTO_UPDATE").strip().lower() == "true"


def is_telemetry_enabled() -> bool:
    """
    Check whether telemetry is enabled.

    Returns:
        bool: True if telemetry is enabled
    """
    return _environment_value("SCREPH_TELEMETRY").strip().lower() == "true"


def is_cache_enabled() -> bool:
    """
    Check whether caching is enabled.

    Returns:
        bool: True if caching is enabled
    """
    return _environment_value("SCREPH_CACHE_ENABLED").strip().lower() == "true"


def get_sentry_dsn() -> Optional[str]:
    """
    Get the DSN for Sentry (error monitoring).

    Returns:
        Optional[str]: DSN string or None
    """
    dsn = os.environ.get("SCREPH_SENTRY_DSN", "").strip()
    return dsn if dsn else None


def get_config_dir() -> Optional[str]:
    """
    Get the configuration directory.

    Returns:
        Optional[str]: Path to the directory or None
    """
    config_dir = os.environ.get("SCREPH_CONFIG_DIR", "").strip()
    return config_dir if config_dir else None


def get_environment_info() -> dict:
    """
    Get full information about the environment variables.

    Returns:
        dict: Dictionary with the environment settings
    """
    return {
        "mode": get_screph_mode(),
        "is_production": is_production(),
        "api_base_url": get_api_base_url(),
        "auth_callback_port": get_auth_callback_port(),
        "use_https": use_https(),
        "debug_enabled": is_debug_enabled(),
        "log_level": get_log_level(),
        "auto_update_enabled": is_auto_update_enabled(),
        "telemetry_enabled": is_telemetry_enabled(),
        "cache_enabled": is_cache_enabled(),
        "sentry_dsn": get_sentry_dsn(),
        "config_dir": get_config_dir(),
    }


def print_environment_info():
    """
    Print information about the current environment settings.
    """
    info = get_environment_info()

    print("🔧 Screph environment settings:")
    print(f"   Mode: {info['mode'].upper()}")
    print(f"   API URL: {info['api_base_url']}")
    print(f"   Callback port: {info['auth_callback_port']}")
    print(f"   HTTPS: {'✅' if info['use_https'] else '❌'}")
    print(f"   Debugging: {'✅' if info['debug_enabled'] else '❌'}")
    print(f"   Log level: {info['log_level']}")
    print(f"   Auto-updates: {'✅' if info['auto_update_enabled'] else '❌'}")
    print(f"   Telemetry: {'✅' if info['telemetry_enabled'] else '❌'}")
    print(f"   Caching: {'✅' if info['cache_enabled'] else '❌'}")

    if info["sentry_dsn"]:
        print(f"   Sentry: ✅ Configured")
    else:
        print(f"   Sentry: ❌ Not configured")

    if info["config_dir"]:
        print(f"   Configuration directory: {info['config_dir']}")


if __name__ == "__main__":
    # Usage demonstration
    print_environment_info()
